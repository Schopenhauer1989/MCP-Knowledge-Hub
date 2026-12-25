[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

# MCP Knowledge Hub

**AI アシスタントのためのローカル知識ベース。**

手元の文書を検索できる知識ベースにまとめ、MCP 経由で AI アシスタントに接続できます。どの検索結果からも、根拠となった原文をたどれます。

## 活用例

| 用途 | 試せること |
| --- | --- |
| ローカルの技術文書 | [Git コマンドを探し](#クイックスタート)、Kubernetes のワークロードの選び方も調べます。 |
| 個人のナレッジベース | [メモを登録](#自分の文書を検索する)し、再起動後に再試行の上限を原文で確認します。 |
| AI コーディング支援 | [Codex に依頼](#codex-に接続する)して、コマンドとその根拠を示してもらいます。 |
| LLM Wiki | 公開前に[下書きの記述を検証](#llm-wiki)し、出典を添えます。 |
| RAG の開発と改善 | [検索漏れを調べ](#検索漏れの調査と比較実験)、同じ質問で検索設定を比較します。 |

## 画面プレビュー

次のコミットに含まれる変更を確認するには？ [インストール版の Dashboard](#画面で試す) で、Git のページから `git diff --staged` の説明まで、1 回の検索をたどってみましょう。

| [1. ナレッジベース](docs/screenshots/ja-library.png) | [2. 検索結果](docs/screenshots/ja-results.png) |
| --- | --- |
| ![ナレッジベースで demo の ja/git-diff.md と登録済みのバージョンを確認。](docs/screenshots/ja-library.png) | ![プレイグラウンドにステージ済みの変更を表示するコマンドとトレースへのリンクが表示されます。](docs/screenshots/ja-results.png) |

| [3. トレース](docs/screenshots/ja-trace.png) | [4. 引用元](docs/screenshots/ja-source.png) |
| --- | --- |
| ![同じトレースでベクトル検索、BM25 検索、統合、コンテキスト選択の所要時間を確認。](docs/screenshots/ja-trace.png) | ![引用を開くと文書のバージョン、文字範囲、日本語のコマンド例が表示されます。](docs/screenshots/ja-source.png) |

## クイックスタート

各手順はこのリリース候補のソースツリーのルートで、`MKH__` の設定がない Bash から始めます。インストールの検証は Linux x86_64（WSL2 上の Ubuntu）と Chromium で行いました。ネイティブの Windows、macOS、ARM、その他のブラウザーは未検証です。

初回の依存関係の取得、ビルド、埋め込みモデルのダウンロードにはネット接続が必要です。準備後の検索はオフラインで実行でき、生成モデル、Agent、Codex、API キーは不要です。

uv と Python 3.13 を使います。Python のソースを直接インストールすると CLI と MCP サーバーが使えます。ビルド済みの Dashboard は含まれません。

```bash
uv sync --locked --no-dev
source .venv/bin/activate
knowledge-hub prepare-model --download
knowledge-hub prepare-model --check
```

モデルのチェックで `"required": []` を確認します。同梱の [tldr Git](src/mcp_knowledge_hub/showcase/git/NOTICE.txt) 日本語版 59 ページを検索します。

```bash
sample=$(mktemp)
knowledge-hub demo --dataset git --lang ja | tee "$sample"
```

取り込み結果が `published` になったら、`answers` の 質問 **git diff でステージ済みの変更だけを表示するには？** を探します。`ja/git-diff.md` で「ステージ済み (追加済みだが未コミット) の変更のみを表示する」の下にあるのが `git diff --staged` です。`git diff` だけではステージ前の変更が表示されます。

デモを実行するたびに新しい `workspace` が作られます。パスを控え、同じシェルで引用を読み直してトレースを開きます。`document_version_id`、`source_ranges`、`text` がデモの根拠と一致し、同じ `trace_id` と `success` が表示されることを確認します。詳細は `knowledge-hub trace show ID` で確認できます。

```bash
workspace=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
cd "$workspace"
python - "$sample" <<'PY'
import json, subprocess, sys
for answer in json.load(open(sys.argv[1]))["answers"]:
    subprocess.run(["knowledge-hub", "read", answer["evidence"]["evidence_id"]], check=True)
    trace = json.loads(subprocess.check_output(["knowledge-hub", "trace", "show", answer["trace_id"]]))
    print(trace["trace_id"], trace["status"])
PY
```

長い文書でも試せます。上のデモコマンドを `knowledge-hub demo --dataset kubernetes --lang ja | tee "$sample"` に替えて同じ手順で確かめます。**Pod が再スケジュールされても安定したネットワーク識別子と永続ストレージが必要な場合、どのワークロードを使いますか？** `ja/controllers/statefulset.md` で **StatefulSet** の「安定した一意のネットワーク識別子」と「安定した永続ストレージ」の両方を探し、再スケジュール時の説明も確認します。

引用は同梱の文書に対応します。[Kubernetes v1.34 のワークロード](src/mcp_knowledge_hub/showcase/kubernetes/NOTICE.txt)は各言語 20 ページで、サイト用の記法を取り除いてあります。引数なしの `demo` は英語の Git を使います。どちらの資料でも `--lang` で `en`、`zh-CN`、`ja`、3 言語混在の `all` を選べます。

## 画面で試す

リポジトリのルートで新しい Bash を開き、次のどちらかを選びます。Dashboard からローカルデータを管理できるため、信頼できるマシンとネットワークで使い、ポートはループバックにだけ公開してください。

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
"${hub[@]}" "$image" demo --dataset git --lang ja | tee "$sample"
workspace=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
echo "$volume $workspace"
"${hub[@]}" -w "$workspace" -p 127.0.0.1:18008:18008 "$image" start --container --port 18008
```

表示されたボリューム名とコンテナ内のパスを控えます。再開時はそれぞれを `volume` と `workspace` に設定し、同じマウントと起動コマンドを使います。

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
knowledge-hub demo --dataset git --lang ja | tee demo.json
workspace=$(python -c 'import json; print(json.load(open("demo.json"))["workspace"])')
cd "$workspace"
knowledge-hub start --port 18008
```

### 検索結果を確かめる

<http://127.0.0.1:18008/> を開きます。初回は英語です。サイドバーの **Language** で **日本語** を選びます。再読み込み後も設定は残ります。表示言語を変えても、検索語と引用の原文は翻訳されません。

1. **ナレッジベース** で `demo` を選び、`git-diff.md` を開きます。出典が `ja/git-diff.md` であることを確かめ、**バージョン** を控えます。
2. **プレイグラウンド** で `demo` を選び、`git diff でステージ済みの変更だけを表示するには？` と入力して **検索を実行** を押します。`git diff --staged` を含む段落が上から何番目か確認します。
3. **検索結果** の横の **トレース** を開き、リンクの ID と詳細画面上部の ID を照合します。CLI での検索も含め、検索ごとに別の ID が付きます。
4. **コンテキスト** で同じ番号の **コンテキストの引用** を開きます。**ドキュメントのバージョン** と文字範囲 `[start, end)`（末尾を含まない）が、この作業領域の作成時に出力された根拠と一致するか確認します。引用を開いたまま言語を切り替えても、コマンドと日本語の説明はそのままです。

Ctrl+C で停止します。wheel の場合、インストール先の環境を有効にし、同じ `workspace` で再起動します。

## 検索漏れの調査と比較実験

コマンドが見つからなければ、そのトレースの **候補の順位** を見ます。ベクトル検索か BM25 で対象ページを取得できたか、統合後に順位が下がったか、コンテキストから外れたり途中で切れたりしたかを順に調べます。検索が正常に完了しても、必要な事実がすべて引用に含まれるかは別途確認します。

クイックスタートでは、安定してヒットする質問を選びました。複数の質問で必要な根拠がどこまでそろうか、CLI の環境を有効にして調整用の質問だけで比べてみましょう。独立した検証用の質問は候補を決めた後に使います。

### 2 つの設定を比べる

まず `dataset=git`、次に `dataset=kubernetes` に替えて実行します。表示される作業ディレクトリをそれぞれ控え、後で `cd` で各ディレクトリに移動して結果を調べます。資料ごとに同じ索引と質問を使います。`config.yaml` で初期値を確認できます。環境変数でそのコマンドの設定を 1 項目だけ変更し、`--variable` で変更項目を指定します。保存済みの設定は変わりません。

```bash
dataset=git
lang=ja
(
  set -e
  sample=$(mktemp)
  knowledge-hub demo --dataset "$dataset" --lang "$lang" > "$sample"
  workspace=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
  cd "$workspace"
  pwd
  knowledge-hub evaluate --showcase tuning --variant-id control > base.json
  case "$dataset" in
    git)
      MKH__RETRIEVAL__FUSION__RANK_CONSTANT=1 knowledge-hub evaluate --showcase tuning \
        --variant-id rrf1 --baseline base.json --variable retrieval.fusion.rank_constant > trial.json ;;
    kubernetes)
      MKH__RETRIEVAL__CONTEXT__MAX_TOKENS=512 knowledge-hub evaluate --showcase tuning \
        --variant-id short --baseline base.json --variable retrieval.context.max_tokens > trial.json ;;
  esac
)
```

### 日本語での実測結果

| 最終コンテキスト | Git · RRF の定数 60 → 1 | Kubernetes · トークン上限 4096 → 512 |
| --- | --- | --- |
| MRR | 0.825 → 0.906 | 0.531 → 0.469 |
| ヒットした質問数 | 16 → 16 | 10 → 8 |
| 根拠がすべてそろった質問数 | 13 → 16 | 9 → 4 |
| 再現率 | 90.63% → 100% | 59.38% → 37.50% |
| 根拠の網羅率 | 90.63% → 100% | 59.38% → 37.85% |
| コンテキストの合計トークン数 | 33,023 → 32,141 | 32,494 → 10,240 |
| リクエストの P99（ミリ秒） | 290 → 331 | 359 → 318 |

各回 20 問すべての検索が正常に完了しました。品質を比べるのは両方で有効な 16 問です。キーワード、言い換え、類似概念の区別、複数の根拠が必要な質問が 4 問ずつあります。指定範囲がすべて見えている根拠が 1 つでもあれば Hit、全部そろえば Full Hit です。MRR は最初にヒットした順位の逆数の平均で、ヒットなしは 0 です。再現率は必要な根拠のうちヒットした割合を質問ごとに求めて平均します。網羅率は部分的に見えた文字も数えます。答えのない 4 問はコストのみに含めました。検索だけでは回答を控えたかどうかは判定できません。

Git では類似概念の区別 2 問と複数の根拠を要する 1 問で最初のヒットの順位が上がり、残りは横ばいでした。Kubernetes では上限を下げるとキーワード 1 問、類似概念の区別 2 問、複数の根拠を要する 2 問で Full Hit を失い、新たな Full Hit はありませんでした。`jobs-01-ja` ではベクトル検索と統合の結果も異なり、すべての差を上限だけで説明することはできません。

### 両方のトレースをたどる

`base.json` と `trial.json` の `snapshot_id` と `dataset_hash` が一致し、`comparison.changed` が指定した 1 項目のみで、`comparison.incompatible` と `comparison.excluded` が空か確認します。`issues`、`quality_exclusions`、質問ごとの状態、`comparison.new_failures` も点検します。実行に失敗した場合や比較条件が合わない場合は、順位の悪化とは判定できません。

`comparison.metrics` の `custom.context.evidence.*` と `custom.request.latency_p99_ms` を開き、比較できない指標や差分が `null` の項目を除きます。各指標で対になった `cases` だけを比べます。分母は `common` です。応答時間の比較に使った質問 ID について両レポートの `cases[id].tokens_used` をそれぞれ合計します。分類は `showcase.groups[].ids` で確認できます。次のコマンドは 1 問の比較結果と対象範囲、範囲に重なる両方の BM25 のチャンク ID を表示します。

```bash
python - <<'PY'
import json
r = json.load(open("trial.json"))
case, i = ("history-08-ja", 0) if r["showcase"]["dataset"] == "git" else ("selection-05-ja", -1)
metric = r["comparison"]["metrics"]["custom.context.evidence.recall"]
row = next(x for x in metric["cases"] if x["case_id"] == case)
print(row)
target = r["showcase"]["targets"][case]["evidence"][i]
print(target)
for name in ("base", "trial"):
    hits = json.load(open(name + ".json"))["cases"][case]["stages"]["bm25"]["hits"]
    for h in hits:
        if h["document_version_id"] == target["document_version_id"] and any(
            s["start"] < target["end_char"] and s["end"] > target["start_char"]
            for s in h["source_ranges"]
        ):
            print(name, h["chunks"][0]["chunk_id"])
PY
```

まず `baseline_trace_id` と base のチャンク、次に `trace_id` と trial のチャンクを使い、実際の ID に置き換えて実行します。

```bash
knowledge-hub trace show TRACE_ID
knowledge-hub trace show TRACE_ID --chunk-id CHUNK_ID
knowledge-hub read EVIDENCE_ID
```

`stages.bm25.reference.evidence_id` で元のチャンクを、存在すれば `stages.context.reference.evidence_id` で返された部分を読み直します。文書のバージョンを照合し、見えている `source_ranges` を合わせて対象の文字範囲（終端を除く）を覆うか確認します。`events[].fusion` で各経路の寄与を、`events[].context.hits` で切り詰めの有無を確認します。再ランキングはどちらの実験でも無効です。両経路に該当箇所がなければ、取得上限内で見つからなかったことまでしか分かりません。

- **Git · `history-08-ja`** はマージ済みブランチの一覧とコミット数を求めます。`git for-each-ref --merged HEAD refs/heads/` は両方でベクトル検索 28 位、BM25 で 1 位。RRF は経路ごとに `1/(定数 + 順位)` を加算します。定数 60 では統合後 6 位でコンテキストの上限 5 件から外れました。1 にすると BM25 の首位がより強く効き、統合後もコンテキストでも 3 位になりました。`[292,337)` に必要な `[293,335)` が含まれます。`git rev-list` はどちらも首位なので、この質問の順位の逆数は変わらず、根拠が 2 つそろったことは Full Hit に表れます。
- **Kubernetes · `selection-05-ja`** は DaemonSet の Pod と Node の選択条件を区別する質問です。Node 側の根拠は両方でベクトル検索 11 位、BM25 で 1 位、統合後もコンテキストでも 3 位です。上限 4096 では `[2601,2974)` に必要な `[2601,2763)` が収まりました。512 では `max_tokens` により `[2601,2619)` で切れ、`.spec.temp` までしか読めません。Pod 側は残り、再現率は ½、網羅率は (1 + 18/162) ÷ 2 ≈ 55.56% です。

表は各設定で 1 回ずつオフライン実行した結果です。新しい作業領域で再試行すると、上記の 2 例は再現できましたが、Git の MRR は 0.856 → 0.938 でした。

Wheel 0.1.0、WSL2 上の Ubuntu 22.04、i7-14650HX、RAM ディスク上の作業領域、Python 3.13.14、Chroma 1.5.9、Xenova/bge-small-zh-v1.5 リビジョン `75c43b069aac4d136ba6bc1122f995fedcfd2781` を使用しました。ベクトル検索と BM25 は各 30 件、統合後は 20 件、コンテキストは 5 グループまでです。クエリキャッシュとウォームアップなし、同時実行数 1。20 件の P99 は最大値です。順位や時間は変動するため、少数の質問から普遍的な効果は判断できません。

## 検索漏れを再テストする

上の比較実験のワークスペースで `knowledge-hub diagnose trial.json` を実行し、完全にヒットしなかった設問を確認します。Kubernetes では `--case-id selection-05-ja` を追加してノード選択の説明を開き、`knowledge-hub diagnose base.json --case-id selection-05-ja` と比べます。順位が同じ場合も、表示された範囲を確かめます。

日本語の Git デモで調整用の設問 `history-08-ja` を試します。**リリースノートを書くため、HEAD にマージ済みのローカルブランチを一覧表示し、タグ v2.0 から HEAD までのコミット数を数えるには？** Top-K を 1 にして、結果を 1 件に絞ります。`git-for-each-ref.md`（A）の `git for-each-ref --merged HEAD refs/heads/` と `git-rev-list.md`（B）の `git rev-list {{タグ名}}..HEAD --count` を探します。以下では A が見つからなかった場合を扱います。順位が異なるときは、実際に漏れた箇所を記録してください。

画面と CLI のどちらでも進められます。同じローカルワークスペースを使うため、CLI を使う前にサーバーを停止します。生成モデルも Agent も不要です。**フィードバックの保存時に検索文は保存されません。** 今回の検索結果を調べるだけなら、診断までで十分です。

### ダッシュボード

1. 「プレイグラウンド」で `demo` を選び、上の質問を入力し、Top-K を 1 にして検索します。「検索フィードバック」で「見落とした原文」を選びます。検索時の文書 A でコマンドだけを選択し、「選択範囲を追加」「フィードバックを保存」「診断を表示」の順に進みます。
2. 再テストするには「評価に使用」から「許可内容を確認」を開きます。質問、絞り込み条件、範囲を確認し、「保存を許可して審査へ」を選びます。「トレース」の「保存済みのフィードバック」から過去の質問を手入力することもできます。条件が不明なら「元の絞り込み条件は不明」を選びます。
3. 「評価」の「質問の審査」で候補を選びます。「質問を編集」で B のコマンドも根拠に追加し、「審査に提出」を押します。原文を読み、それぞれ「この箇所を確認済み」にチェックを入れます。両方の根拠で質問に答えられることを確かめてから「承認」を押します。
4. 「個人用チューニングセット」で `demo` のこの設問を選び、Top-K を 1 にして「チューニングセットを評価」を押します。「実行診断」で失敗したステージに絞り込み、設問 ID を開いて新しいトレースで A と B のカバー率を比べます。別途保存するには「エクスポート内容を確認」から「JSONL をダウンロード」を選びます。

### CLI

CLI の仮想環境を有効にして Git デモのディレクトリで実行します。`TRACE` は検索結果の `trace_id` に置き換えます。

```bash
query='リリースノートを書くため、HEAD にマージ済みのローカルブランチを一覧表示し、タグ v2.0 から HEAD までのコミット数を数えるには？'
MKH__RETRIEVAL__CONTEXT__TOP_K=1 knowledge-hub search "$query" --collection demo
knowledge-hub trace documents TRACE
```

`DOC_A VER_A` と `DOC_B VER_B` は、それぞれの文書の `document_id` と `document_version_id` に置き換えます。範囲は Unicode コードポイントを 0 から数え、終端は含めません。コマンドを両方確認してから、漏れを記録します。`MARK` は返された `feedback_id` に置き換えます。

```bash
knowledge-hub trace select TRACE --range DOC_A VER_A 293 335 --range DOC_B VER_B 455 489
knowledge-hub feedback missing TRACE --range DOC_A VER_A 293 335
knowledge-hub feedback list --trace-id TRACE
knowledge-hub feedback diagnose MARK
```

公開の質問を保存する前に内容を確認します。ここで `{}` は絞り込みなしを表します。条件が不明なら `filters` を省略します。

```bash
printf -v draft '{"query":"%s","filters":{}}' "$query"
knowledge-hub candidate from-feedback MARK <<< "$draft"
```

保存に同意する場合だけ、`TOKEN` をプレビューの `confirmation` に置き換えます。返された `candidate_id` が `ID` です。フィードバックは A のみを対象にしているので、設問には B も追加します。両方とも元の版を使います。

```bash
knowledge-hub candidate from-feedback MARK --confirm TOKEN <<< "$draft"
knowledge-hub candidate show ID
knowledge-hub candidate review ID <<JSON
{"revision":1,"action":"edit","query":"$query","filters":{},"answerable":true,
 "ranges":[{"document_id":"DOC_A","document_version_id":"VER_A","start":293,"end":335},
           {"document_id":"DOC_B","document_version_id":"VER_B","start":455,"end":489}]}
JSON
knowledge-hub candidate show ID
```

`originals` を順に照合し、`candidate.revision` を確認してから承認します。以下は新しい設問を 1 回編集した例です。`usable` に含まれることを確認します。

```bash
knowledge-hub candidate review ID <<'JSON'
{"revision":2,"action":"approve","originals":["git for-each-ref --merged HEAD refs/heads/","git rev-list {{タグ名}}..HEAD --count"]}
JSON
knowledge-hub candidate tuning-set --collection demo
MKH__RETRIEVAL__CONTEXT__TOP_K=1 knowledge-hub evaluate --personal --collection demo --case-id ID > personal.json
knowledge-hub diagnose personal.json
knowledge-hub diagnose personal.json --case-id ID
```

完全にヒットしなかった正例が 1 件あるはずです。すべての検索経路を考慮し、失敗を確認できた最初のステージに各設問を 1 回だけ計上します。`counts`、`incomplete`、`n_valid` と各箇所の原文を確認します。無関係な結果が 1 件あっても、コレクションに答えがないとは判断できません。記録が欠けると診断には限界があります。表示されたステージは調査の手がかりです。原因の断定や設定の自動変更は行いません。

### 保存と外部送信の管理

- フィードバックは削除するまでローカルに残ります。トレースの期限が切れると確認できる内容が限られます。根拠の版が変わると承認済みの設問が使えなくなることがあります。回答なしの設問は対象範囲の資料が変わったら再審査します。
- `knowledge-hub candidate export tuning.jsonl --collection demo --case-id ID` で、質問、絞り込み条件、根拠の位置を含むコピーの内容を確認します。保存する場合は、そのプレビューの確認値を使って `--confirm TOKEN` を付けて再実行します。シェルの履歴、レポート、ダウンロードしたファイルは保護し、コピーは自分で削除してください。
- 元のワークスペースで `knowledge-hub evaluate --dataset tuning.jsonl --collection demo` を実行して再評価します。読み込み時に各行の署名を検証するため、元のフィードバックデータベースが必要です。コレクションと根拠も再確認します。
- 設問に使ったフィードバックを削除するには、審査画面で「提供元の許可を取り消す」を選びます。提供元が 1 つのこの例では `knowledge-hub candidate withdraw ID ID` でも操作できます。影響を確認してから「取り消しを確定」を押すか、今回の `--confirm TOKEN` を付けて再実行します。この設問は削除されます。統合した設問は再審査になる場合があります。元の記録は別途「フィードバックを削除」または `knowledge-hub feedback delete MARK` で削除します。

### モデルによる質問の生成（任意）

同じループバックで Ollama が動作し、モデルをキャッシュ済みなら、以下の例に合わせて `config.yaml` の該当項目を更新します。`active` と `providers` の埋め込みモデルとベクトルストアの設定は残してください。モデルのタグ、版、コンテキスト長、対応機能は実際の値に合わせます。画面に反映するにはサーバーを再起動します。

```yaml
features: {generation: true, agent: false}
active: {llm: questions}
models:
  local: {name: "MODEL_TAG", revision: "REVISION"}
providers:
  llm:
    questions:
      provider: ollama
      model_ref: local
      endpoint: http://127.0.0.1:11434/v1
      capabilities: {structured_output: true}
      context_tokens: 4096
question_generation: {output_tokens: 512}
```

「評価」の「質問を生成」で、短い公開の文章、質問の言語、種類、数を選び、「生成計画を確認」を押します。CLI では次のように A からキーワードの設問を 1 件生成する計画を確認できます。

```bash
knowledge-hub candidate generate <<'JSON'
{"collection":"demo","selections":[{"document_id":"DOC_A","document_version_id":"VER_A","span":{"start":293,"end":335}}],
 "language":"ja","kind":"keyword","count":1}
JSON
```

毎回、モデル、接続先、選択範囲、バッチ数、送信メッセージを確認します。同意する場合だけ「生成を開始」を押すか、`knowledge-hub candidate generate --confirm TOKEN` に同じ入力を渡します。外部モデルへの送信には別途許可が必要です（CLI では `--allow-remote`）。料金が発生することがあります。送信済みの資料は取り戻せません。「質問の審査」または `knowledge-hub candidate list` と `knowledge-hub candidate show ID` で新しい候補を開き、根拠を確認してから承認します。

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

`scan_complete` と `changes.missing` の各パスを確認します。スキャンが完了し、すべて削除してよい場合に限り `knowledge-hub sync notes` を実行します。同期時に再スキャンが行われます。空のディレクトリを同期すると、その取り込み元の文書がすべて削除され、過去の引用もすべて無効になる場合があります。

## Codex に接続する

まず公開デモで試してください。Codex CLI にはログインが必要です。検索語や取得した原文が外部モデルに送られ、料金が発生する場合があります。個人文書を接続する前に共有の許可を確認してください。ローカル検索の索引と Trace の履歴は作業領域に保存されます。メモや `result.json` とともに大切に管理してください。

Stdio で接続するには以下の設定を Codex のユーザー設定ファイル（通常は `~/.codex/config.toml`）に追加します。2 か所のパスを、仮想環境を有効にして `command -v knowledge-hub` で調べた絶対パスと、ホスト上の Git デモの `config.yaml` がある `workspace` に置き換えます。設定を変更したら Codex を再起動します。

```toml
[mcp_servers.knowledge-hub]
command = "/absolute/path/to/.venv/bin/knowledge-hub"
args = ["mcp"]
cwd = "/absolute/path/to/demo-workspace"
```

> `demo` コレクションで「git diff でステージ済みの変更だけを表示するには？」を検索し、引用元を読み直してください。コマンドと説明の原文、文書のバージョン、検索の `trace_id` を示してください。根拠が足りなければその旨を伝えてください。

`ja/git-diff.md` でコマンドと説明を確かめます。接続を切り、同じ作業領域で `knowledge-hub trace show ID` を実行します。過去に確認したのは、Codex CLI 0.179.0 から Stdio と Streamable HTTP で従来の中国語マニュアルを調べる手順です。今回の Git の調査と下記の Wiki 作成は利用例です。

## LLM Wiki

原資料は `notes` に置き、Wiki の下書きはその外に保存します。メモを共有する権限を確認してから、`cwd` を `~/my-hub` の絶対パスに替え、クライアントを再起動します。`default` から再試行の上限を調べ、原文と文書のバージョン、引用 ID を添えて Wiki の下書きを作るよう依頼します。接続を切って `~/my-hub` で `knowledge-hub read ID` を実行し、根拠のない記述は保留します。

このプロジェクトの MCP ツールは読み取り専用です。編集と公開は Wiki 側の権限に従ってレビューしてください。メモを更新して再度取り込んだ後は、引用を確認し直します。

## オプション

- モデルを変更したり、ベクトル検索とキーワード検索を組み合わせたりできます。オプションの `zh` と `ja` は追加の分かち書きに使えます。この手順では不要です。
- 回答を生成するにはモデルの接続先を設定します。オプションの依存関係 `agent` を指定すると、追加検索用の `mcp-knowledge-hub-agent` がインストールされます。有効にする前に外部に送る内容を確認してください。
- `knowledge-hub evaluate --dataset PATH` で正解を付けた独自の JSONL 質問集を評価できます。設定の自動提案、適用、ロールバックは今後の機能です。

## 困ったときは

`config.yaml` がある場所で `knowledge-hub doctor` を実行します。

| 症状 | 対処方法 |
| --- | --- |
| モデルが見つからない | 同じユーザーと CLI で `knowledge-hub prepare-model --download`、続けて `knowledge-hub prepare-model --check` を実行します。オフラインで使う場合は、モデルのリビジョンディレクトリ全体を `knowledge-hub prepare-model` が示す `cache` にコピーします。 |
| `BUSY` | 取り込み前にサーバーを停止し、その作業領域を使っている MCP クライアントを切断します。 |
| 画面が開かない | 表示されたポートを確認し、Docker か wheel のビルドをデモの作業領域から起動します。 |
| 結果がない | 取り込み結果が `published` であることを確認し、デモなら `demo`、メモなら `default` を選んで、例の検索語をもう一度試します。 |
