[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

# MCP Knowledge Hub

**AI アシスタントのためのローカル知識ベース。**

手元の文書を検索できる知識ベースにまとめ、MCP 経由で AI アシスタントに接続できます。どの検索結果からも、根拠となった原文をたどれます。

| はじめに | 試せること |
| --- | --- |
| [クイックスタート](#クイックスタート) | コマンドラインでマニュアルを 2 冊検索し、原文を照合する。 |
| [画面で試す](#画面で試す) | Docker または wheel で Dashboard を構築し、検索結果から原文をたどる。 |

![ナレッジベースの demo に guide.md と ops.md が並び、選択した guide.md の登録済みバージョンが表示されています。](docs/screenshots/ja-library.png)

文書の保存と検索は手元のマシンで行います。引用から文書の版と該当箇所を確認し、Trace で順位が決まった経緯を調べられます。モデルの変更やベクトル検索とキーワード検索の併用も可能です。

各手順はこのリリース候補のソースツリーのルートで、`MKH__` の設定がない Bash から始めます。[インストールの検証](docs/verification/M6-07.md)は Linux x86_64（WSL2 上の Ubuntu）と Chromium で行いました。ネイティブの Windows、macOS、ARM、その他のブラウザーは未検証です。

初回の依存関係の取得、ビルド、埋め込みモデルのダウンロードにはネット接続が必要です。準備後の検索はオフラインで実行でき、生成モデル、Agent、Codex、API キーは不要です。

## クイックスタート

uv と Python 3.13 を使います。Python のソースを直接インストールすると CLI と MCP サーバーが使えます。ビルド済みの Dashboard は含まれません。

```bash
uv sync --locked --no-dev
source .venv/bin/activate
knowledge-hub prepare-model --download
knowledge-hub prepare-model --check
sample=$(mktemp)
knowledge-hub demo | tee "$sample"
```

モデルの確認で `"required": []`、デモの取り込みで `published` が表示されます。実行のたびに新しい作業領域ができるので、`workspace` のパスを控えてください。`answers` の 2 件を中国語のマニュアルと照合します。

| 検索語 | 原文 | 意味 |
| --- | --- | --- |
| 超时重试次数 | 演示服务发生超时时最多重试两次。 | タイムアウト時の再試行は最大 2 回。 |
| 触发告警的条件 | 连续三次探测失败后触发告警。 | 監視のチェックが 3 回連続で失敗するとアラートが出る。 |

同じシェルで各結果の `evidence.evidence_id` から原文を読み直し、`trace_id` から検索過程を確認します。`text` と `document_version_id` がデモと一致し、両方の Trace に `success` が表示されれば成功です。

```bash
workspace=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
cd "$workspace"
python - "$sample" <<'PY'
import json, subprocess, sys
for answer in json.load(open(sys.argv[1]))["answers"]:
    subprocess.run(["knowledge-hub", "read", answer["evidence"]["evidence_id"]], check=True)
    subprocess.run(["knowledge-hub", "trace", "show", answer["trace_id"]], check=True)
PY
```

## 画面で試す

新しいシェルで次のどちらかを選びます。Dashboard からローカルデータを管理できるため、信頼できるマシンとネットワークで使い、ポートはループバックにだけ公開してください。

### Docker

Linux の一般ユーザーで Docker を使い、Python 3 でデモの出力を読み取ります。ビルド時にユーザー ID を渡すと、コンテナからホストのキャッシュにモデルを保存できます。準備後は読み取り専用でマウントします。

```bash
image=$(docker build -q --build-arg HUB_UID="$(id -u)" .)
cache="$HOME/.cache/mcp-knowledge-hub"
mkdir -p "$cache"
mount="$cache:/home/hub/.cache/mcp-knowledge-hub"
docker run --rm -v "$mount" "$image" prepare-model --download
volume=$(docker volume create)
hub=(docker run --rm -v "$mount:ro" -v "$volume:/data")
sample=$(mktemp)
"${hub[@]}" "$image" demo | tee "$sample"
workspace=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
echo "$volume $workspace"
"${hub[@]}" -w "$workspace" -p 127.0.0.1:18008:18008 "$image" start --container --port 18008
```

表示されたボリューム名とコンテナ内のパスを控えます。再開時はそれぞれを `volume` と `workspace` に設定し、同じマウントと起動コマンドを使います。[コンテナと永続ボリューム](docs/14-deployment.md#容器与持久卷)も参照してください。

### Wheel

Python 3.13、uv、GNU Make、Node 22、[指定バージョンの pnpm](frontend/package.json) を使います。`dist` に古い成果物がない状態で画面をビルドし、リポジトリの外に wheel をインストールします。

```bash
make wheel
app=$(mktemp -d "$HOME/hub-app-XXXXXXXX")
cp dist/mcp_knowledge_hub-*.whl "$app/"
cd "$app"
uv venv --python 3.13
source .venv/bin/activate
uv pip install mcp_knowledge_hub-*.whl
knowledge-hub prepare-model --download
knowledge-hub demo | tee demo.json
workspace=$(python -c 'import json; print(json.load(open("demo.json"))["workspace"])')
cd "$workspace"
knowledge-hub start --port 18008
```

### 検索結果を確かめる

サーバーを起動したまま <http://127.0.0.1:18008/> を開きます。サイドバーで **日本語** を選び、**ナレッジベース** を開きます。冒頭の画面のように `demo` で絞り込み、`guide.md` を選んで **バージョン** を控えてください。

**プレイグラウンド** で `demo` を選び、`超时重试次数` と入力して **検索を実行** を押します。

![demo で超时重试次数を検索すると、利用マニュアルの接続に関する箇所が先頭に表示され、右側にトレースへのリンクがあります。](docs/screenshots/ja-results.png)

**検索結果** の右側にある **トレース** を開き、画面上部の ID がリンクの ID と一致することを確認します。ID は検索ごとに変わります。

![同じ検索のトレースの詳細で、ベクトル検索、BM25 検索、結果の統合、コンテキストの各段階が成功しています。](docs/screenshots/ja-trace.png)

下にスクロールし、**コンテキスト** で **コンテキストの引用 #1** を開きます。**ドキュメントのバージョン** を先ほど控えた `guide.md` のバージョンと照合し、タイムアウト時の再試行が最大 2 回であることを中国語の原文で確かめます。

![最初の引用にマニュアルのバージョン、原文の範囲と「演示服务发生超时时最多重试两次。」という記述が表示されています。](docs/screenshots/ja-source.png)

Ctrl+C で停止できます。wheel の場合は同じ仮想環境を有効にして元の `workspace` で起動コマンドを再実行します。

## 自分の文書を検索する

クイックスタートの後、新しい Bash でリポジトリのルートに戻り、専用ディレクトリに UTF-8 のメモを 1 件作成します。`~/my-hub` が既にある場合はここで止め、以下のパスをすべて新しい名前に変更してください。[ローカル設定](examples/config/local.yaml)では設定ファイルと同じ階層の `data/local` が作業領域です。Chroma の索引はここに保存され、元の文書を置く `notes` と分かれています。`init` のメモリ内の索引はプロセス終了時に消えます。

```bash
source .venv/bin/activate
(
  set -e
  mkdir "$HOME/my-hub"
  cp examples/config/local.yaml "$HOME/my-hub/config.yaml"
  cd "$HOME/my-hub"
  mkdir notes
  printf '%s\n' 'タイムアウト時の再試行は最大2回です。' > notes/network.md
  knowledge-hub ingest notes
)
```

`published` が表示されたら `default` コレクションを検索し、最初の引用から原文を読みます。シェルを閉じ、リポジトリのルートで新しいシェルを開いて、**次の部分だけ**をもう一度実行してください。メモの文、版、引用範囲がどちらも一致すれば成功です。この例は指定モデルでの再現性を確認するもので、言語をまたぐ検索の品質は評価しません。

```bash
source .venv/bin/activate
cd "$HOME/my-hub"
knowledge-hub search "タイムアウト時に何回まで再試行できますか？" --collection default | tee result.json
ref=$(python -c 'import json; print(json.load(open("result.json"))["context"][0]["evidence_id"])')
knowledge-hub read "$ref"
```

### 更新と同期

`notes/network.md` を編集し、`~/my-hub` で `knowledge-hub ingest notes` を再実行します。取り込み元のディレクトリは変えないでください。取り込みだけではディスクから消えた文書も索引に残ります。同期で削除される文書は事前に確認できます。

```bash
knowledge-hub sync notes --dry-run
```

`scan_complete` と `changes.missing` の各パスを確認します。スキャンが完了し、すべて削除してよい場合に限り `knowledge-hub sync notes` を実行します。同期時に[再スキャン](docs/05-ingestion.md#缓存失效与同步)が行われます。空のディレクトリを同期すると、その取り込み元の文書がすべて削除され、過去の引用もすべて無効になる場合があります。

## Codex に接続する

まず公開デモで試してください。Codex CLI にはログインが必要です。検索語や取得した原文が外部モデルに送られ、料金が発生する場合があります。個人文書を接続する前に共有の許可を確認してください。ローカル検索の索引と Trace の履歴は作業領域に保存されます。メモや `result.json` とともに大切に管理してください。

Stdio で接続するには以下の設定を Codex のユーザー設定ファイル（通常は `~/.codex/config.toml`）に追加します。2 か所のパスを、仮想環境を有効にして `command -v knowledge-hub` で調べた絶対パスと、デモの `config.yaml` がある `workspace` に置き換えます。設定を変更したら Codex を再起動します。

```toml
[mcp_servers.knowledge-hub]
command = "/absolute/path/to/.venv/bin/knowledge-hub"
args = ["mcp"]
cwd = "/absolute/path/to/demo-workspace"
```

> `demo` コレクションで `超时重试次数` と `触发告警的条件` を検索して、それぞれの原文を読み直してください。再試行の上限とアラート条件を、中国語の原文と各検索の `trace_id` を添えて教えてください。

上の表と引用を照合し、その作業領域で各 ID を `knowledge-hub trace show ID` に渡します。自分のメモを調べる場合は `cwd` を `~/my-hub` の絶対パスに変更し、`default` を指定します。[一時的な接続方法](docs/15-external-skill.md#仅本次连接)と [Codex CLI 0.179.0 の検証済み設定](docs/verification/M6-08-clients.md)も参照してください。検証範囲は記載された候補ビルドと通信方式に限られます。

## オプション

- 回答が必要なら[生成モデルを設定](docs/07-agent-runtime.md#basic-rag)し、追加検索には [Agent を有効化](docs/07-agent-runtime.md#启用有界问答)できます。原文を送る前にプロバイダーの設定を確認してください。
- 正解を付けた JSONL の質問集で `knowledge-hub evaluate --dataset PATH` を実行し、[検索を評価](docs/09-evaluation.md#对照流程)します。根拠をどれだけ取得できたか、どれくらい時間がかかったかを比較できます。サンプルの採点スクリプトは開発時の検証専用です。

## 困ったときは

`config.yaml` がある場所で `knowledge-hub doctor` を実行します。詳しくは中国語の[導入と診断](docs/14-deployment.md)を参照してください。

| 症状 | 対処方法 |
| --- | --- |
| モデルが見つからない | 同じユーザーと CLI で `knowledge-hub prepare-model --download`、続けて `knowledge-hub prepare-model --check` を実行します。オフラインのマシンには[キャッシュをコピー](docs/14-deployment.md#本地向量模型)できます。 |
| `BUSY` | 取り込み前にサーバーを停止し、その作業領域を使っている MCP クライアントを切断します。 |
| 画面が開かない | 表示されたポートを確認し、Docker か wheel のビルドをデモの作業領域から起動します。 |
| 結果がない | 取り込み結果が `published` であることを確認し、マニュアルなら `demo`、メモなら `default` を選んで、例の検索語をもう一度試します。 |

---

[開発者ガイド（中国語）](DEVELOPMENT.md) · 進捗状況、仕様、オフラインの開発マニュアル、サンプルの採点方法。
