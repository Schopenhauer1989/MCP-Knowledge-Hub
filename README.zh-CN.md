[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

# MCP Knowledge Hub

**为 AI 助手打造的本地知识库。**

将本地文档构建为可检索的知识库，通过 MCP 接入 AI 助手，随时追溯每一次检索的原文依据。

## 应用场景

| 手头的资料或工具 | 你可以做什么 |
| --- | --- |
| 本地技术文档 | [快速查找 Git 命令](#快速上手)，再查 Kubernetes 工作负载的选型依据。 |
| 个人知识库 | [导入笔记](#建立个人库)，重启后回读规定重试次数的原文。 |
| AI 编程助手 | [让 Codex 查证](#接入-codex)，给出命令和出处。 |
| LLM Wiki | [核实草稿](#llm-wiki)中的说法，为每一项补上原文依据。 |
| RAG 工程与优化 | [定位漏查](#诊断漏查与对照实验)，用同一组问题比较检索配置。 |

## 界面预览

下次提交会包含哪些改动？在[安装版 Dashboard](#完整体验) 中，沿同一次检索从 Git 速查页追溯到解释 `git diff --staged` 的原文。

| [1. 知识库](docs/screenshots/zh-CN-library.png) | [2. 检索结果](docs/screenshots/zh-CN-results.png) |
| --- | --- |
| ![知识库中 demo 集合的 zh-CN/git-diff.md 及已索引版本。](docs/screenshots/zh-CN-library.png) | ![检索实验室找到查看已暂存更改的命令，右上角可打开追踪记录。](docs/screenshots/zh-CN-results.png) |

| [3. 追踪记录](docs/screenshots/zh-CN-trace.png) | [4. 引用原文](docs/screenshots/zh-CN-source.png) |
| --- | --- |
| ![本次 Trace 显示向量检索、BM25 检索、融合与上下文选择的耗时。](docs/screenshots/zh-CN-trace.png) | ![展开的引用显示文档版本、字符区间和中文命令示例。](docs/screenshots/zh-CN-source.png) |

## 快速上手

以下各条路径都从这份候选源码的仓库根目录开始，使用没有 `MKH__` 覆盖项的 Bash。安装实测覆盖 Linux x86_64（WSL2 上的 Ubuntu）与 Chromium。原生 Windows、macOS、ARM 与其他浏览器尚未测试。

首次安装依赖、构建和下载本地向量模型需要联网。准备好后可离线检索，无需生成模型、Agent、Codex 或 API 密钥。

需要 uv 和 Python 3.13。直接安装 Python 源码可以使用 CLI 和 MCP 服务，没有构建好的 Dashboard。

```bash
uv sync --locked --no-dev
source .venv/bin/activate
knowledge-hub prepare-model --download
knowledge-hub prepare-model --check
```

确认模型检查返回 `"required": []`。检索随包提供的 59 篇中文 [tldr Git 速查页](src/mcp_knowledge_hub/showcase/git/NOTICE.txt)。

```bash
sample=$(mktemp)
knowledge-hub demo --dataset git --lang zh-CN | tee "$sample"
```

确认导入状态为 `published`，在 `answers` 中找到 **git diff 如何只显示已暂存的更改？** 对照 `zh-CN/git-diff.md`，在“仅显示已暂存（添加过但未提交）的更改”下方能看到 `git diff --staged`。单独用 `git diff` 查的是未暂存更改。

每次演示都会新建 `workspace`，请记下路径。在同一终端回读引用并查看检索 Trace。将 `document_version_id`、`source_ranges` 和 `text` 与演示返回的证据逐一核对。最后应显示同一个 `trace_id` 和 `success`。可用 `knowledge-hub trace show ID` 查看完整 Trace。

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

换成长文档试试。把上面的演示命令换成 `knowledge-hub demo --dataset kubernetes --lang zh-CN | tee "$sample"`，重复核对。**Pod 重新调度之后还要保留稳定的网络标识和持久存储，该用哪种工作负载？** 打开 `zh-CN/controllers/statefulset.md`，核实 **StatefulSet** 的两项特性“稳定的、唯一的网络标识符”和“稳定的、持久的存储”，再读关于 Pod 调度或重调度的说明。

引用以随包分发的快照为准，其中 [Kubernetes v1.34《工作负载》](src/mcp_knowledge_hub/showcase/kubernetes/NOTICE.txt)每语 20 篇，已清理站点标记。无参数 `demo` 使用英文 Git。两套语料均可用 `--lang` 选择 `en`、`zh-CN`、`ja` 或三语混合库 `all`。

## 完整体验

在仓库根目录新开 Bash，任选一条路径。Dashboard 可以管理本地数据，请在可信的机器和网络中使用，只将端口发布到回环地址。

### Docker

在 Linux 上以非 root 用户运行 Docker，用 Python 3 读取 Demo 输出。构建时传入当前用户 ID，方便容器把模型下载到宿主缓存。准备好后只读挂载该缓存。

```bash
image=$(docker build -q --build-arg HUB_UID="$(id -u)" .)
cache="$HOME/.cache/mcp-knowledge-hub"
mkdir -p "$cache"
mount="$cache:/home/hub/.cache/mcp-knowledge-hub"
docker run --rm -v "$mount" "$image" prepare-model --download
volume=$(docker volume create)
hub=(docker run --rm -v "$mount:ro" -v "$volume:/data")
sample=$(mktemp)
"${hub[@]}" "$image" demo --dataset git --lang zh-CN | tee "$sample"
workspace=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
echo "$volume $workspace"
"${hub[@]}" -w "$workspace" -p 127.0.0.1:18008:18008 "$image" start --container --port 18008
```

记下打印的卷名与容器内路径。重新打开时把它们赋给 `volume` 和 `workspace`，沿用原挂载和启动命令。

### Wheel

需要 Python 3.13、uv、GNU Make、Node 22 和[项目指定的 pnpm 版本](frontend/package.json)。从干净的 `dist` 目录开始，构建界面后在仓库外安装 wheel。

```bash
make wheel
app=$(mktemp -d "$HOME/hub-app-XXXXXXXX")
cp dist/mcp_knowledge_hub-*.whl "$app/"
cd "$app"
uv venv --python 3.13
source .venv/bin/activate
uv pip install mcp_knowledge_hub-*.whl
knowledge-hub prepare-model --download
knowledge-hub demo --dataset git --lang zh-CN | tee demo.json
workspace=$(python -c 'import json; print(json.load(open("demo.json"))["workspace"])')
cd "$workspace"
knowledge-hub start --port 18008
```

### 核实一次检索

打开 <http://127.0.0.1:18008/>。首次界面为英文，在侧栏 **Language** 选择 **简体中文**，刷新后仍会保留选择。切换界面语言不会翻译问句和引用原文。

1. 在 **知识库** 中选择 `demo`，点击 `git-diff.md`，确认来源是 `zh-CN/git-diff.md`，记下 **版本**。
2. 到 **检索实验室** 选择 `demo`，输入 `git diff 如何只显示已暂存的更改？`，点击 **运行检索**。记下含有 `git diff --staged` 的段落是第几条。
3. 点击 **检索结果** 旁的 **追踪记录**，核对链接与详情页顶部的标识。每次检索都有独立的标识，包括先前的命令行检索。
4. 在 **上下文** 中展开相同序号的 **上下文引用**。对照启动这个工作区时输出的证据，核对 **文档版本** 和左闭右开的字符区间 `[start, end)`。保持引用展开并切换语言，命令和中文说明应保持不变。

按 Ctrl+C 停止。使用 wheel 时，重新激活安装环境，在原 `workspace` 中重启服务。

## 诊断漏查与对照实验

如果没找到命令，在该次 Trace 的 **候选排名** 中逐步检查。向量检索或 BM25 是否找到目标页？融合后排名是否下降？最终上下文是否排除或截断了这段原文？检索成功只说明操作顺利执行，还要逐项核实引用是否包含所需事实。

快速上手选的是稳定命中的问句。换成一组调优题，能找全多少证据？在已激活的 CLI 环境中分别试跑下面两组实验，只用调优集。独立验收题留到选定方案后再用。

### 运行对照实验

先用 `dataset=git`，再换成 `dataset=kubernetes` 重跑。记下每次打印的工作区路径，再分别用 `cd` 进入对应目录做下文的复查。每组在同一索引上跑两次相同的题。先核对 `config.yaml` 的默认值。环境变量只改本次命令的一个参数，`--variable` 声明改动项。实验不会改写已保存的配置。

```bash
dataset=git
lang=zh-CN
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

### 中文实测

| 最终上下文 | Git · RRF 常数 60 → 1 | Kubernetes · Token 预算 4096 → 512 |
| --- | --- | --- |
| MRR | 0.885 → 0.885 | 0.596 → 0.500 |
| 命中题数 | 16 → 16 | 13 → 9 |
| 完全命中题数 | 16 → 16 | 12 → 6 |
| 召回率 | 100% → 100% | 78.13% → 48.75% |
| 证据覆盖率 | 100% → 100% | 78.13% → 48.75% |
| 上下文 Token 总数 | 30,512 → 30,345 | 39,198 → 10,240 |
| 请求 P99（毫秒） | 302 → 305 | 354 → 360 |

每次 20 题均执行成功。质量只看两次都有效的 16 道正例，精确关键词、自然语言改写、相似概念辨别、多证据各 4 道。单个目标要覆盖完整标注区间才算命中。命中任一目标即为 Hit，全部命中才算 Full Hit。MRR 取首次命中排名的倒数再求平均，未命中记零。召回率先算每题命中的目标占比再平均，证据覆盖率则给局部可见的文字计分。4 道无答案题只计入开销，纯检索无法判断拒答是否正确。

Git 四类题的首次命中排名均未改变。Kubernetes 缩短上下文后，关键词、改写和多证据各少了 2 道完全命中，辨别题持平，没有新增完全命中。`jobs-07-zh-CN` 和 `selection-07-zh-CN` 的向量候选列表和融合结果也有变化，不能把所有差异都归因于预算。

### 回查两次 Trace

对照 `base.json` 和 `trial.json`。确认 `snapshot_id`、`dataset_hash` 一致，`comparison.changed` 只有声明项，`comparison.incompatible` 和 `comparison.excluded` 为空。另查 `issues`、`quality_exclusions`、逐题状态和 `comparison.new_failures`。执行失败或条件不可比时，不能据此判定排名退化。

在 `comparison.metrics` 下查 `custom.context.evidence.*` 和 `custom.request.latency_p99_ms`。跳过不可比的指标和差值为 `null` 的项。各指标只比较配对的 `cases`，分母见 `common`。按延迟指标的配对题号分别汇总两份报告的 `cases[id].tokens_used`。用 `showcase.groups[].ids` 按题型分组。以下命令打印一条逐题对照、目标区间和两次 BM25 召回中与之相交的片段 ID。

```bash
python - <<'PY'
import json
r = json.load(open("trial.json"))
case, i = ("history-08-zh-CN", 0) if r["showcase"]["dataset"] == "git" else ("updates-07-zh-CN", -1)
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

先用 `baseline_trace_id` 和 base 片段，再用 `trace_id` 和 trial 片段。用实际 ID 替换占位符。

```bash
knowledge-hub trace show TRACE_ID
knowledge-hub trace show TRACE_ID --chunk-id CHUNK_ID
knowledge-hub read EVIDENCE_ID
```

用 `stages.bm25.reference.evidence_id` 回读原片段，有上下文引用时再读 `stages.context.reference.evidence_id`。核对文档版本，看可见 `source_ranges` 的并集能否覆盖左闭右开的目标字符区间。在 `events[].fusion` 查各路贡献，在 `events[].context.hits` 查截断。两组均未执行重排。如果两路都没返回匹配片段，只能确认在各自的召回上限内未找到它。

- **Git · `history-08-zh-CN`** 要列出已合并分支并统计提交次数。`git for-each-ref --merged HEAD refs/heads/` 两次向量第 6、BM25 第 4。RRF 对各路的 `1/(常数 + 排名)` 求和。常数降至 1 后，有两条候选反超了目标，它们都在一路排第 2、另一路排第 12。目标从融合第 2 落到第 4。上下文名次随之下降，但两次都能在 `[248,293)` 读到目标 `[249,291)`。`git rev-list` 计数命令一直第 1，MRR 看不出另一条证据的退步。
- **Kubernetes · `updates-07-zh-CN`** 问上线停滞时会不会自动回滚。对应片段两次均为向量第 5、BM25 第 2、融合第 1，合并后仍排第 1。预算 4096 时，`[28301,28434)` 包含目标 `[28301,28381)` 中的“Deployment 不执行任何操作”。预算 512 时，`max_tokens` 让可见区间止于 28295。五项证据只剩四项，只看排名就会漏掉这次截断。

表中每种设置取一次离线实测。另建工作区复跑时，上述两个案例均可复现，但 Kubernetes 的 MRR 变为 0.627 → 0.531。

实测环境为 Wheel 0.1.0，WSL2 上的 Ubuntu 22.04，i7-14650HX，工作区位于内存盘，Python 3.13.14，Chroma 1.5.9，Xenova/bge-small-zh-v1.5 修订 `75c43b069aac4d136ba6bc1122f995fedcfd2781`。向量和 BM25 各取前 30，融合取 20，上下文最多 5 组。无查询缓存、无预热、并发 1。20 次请求的 P99 就是最大值。排名和耗时会波动，小样本不足以证明普遍收益。

## 建立个人库

完成快速上手后，另开 Bash 回到仓库根目录，在新目录中创建一份 UTF-8 笔记。若 `~/my-hub` 已存在，请停下，统一改用新目录名。[本地配置](examples/config/local.yaml)将 Chroma 索引保存在配置目录下的 `data/local` 工作区中，与原始资料目录 `notes` 分开。`init` 的内存索引只在当前进程有效。

```bash
source .venv/bin/activate
(
  set -e
  mkdir "$HOME/my-hub"
  cp examples/config/local.yaml "$HOME/my-hub/config.yaml"
  cd "$HOME/my-hub"
  mkdir notes
  printf '%s\n' '超时后最多重试两次。' > notes/network.md
  knowledge-hub ingest notes
)
```

看到 `published` 后，搜索 `default` 集合，回读第一条引用。关闭终端，在仓库根目录新开终端，**只重复下面这段**。两次都应读到笔记原文，版本和区间一致。单文档示例只验证当前模型下的可复现性，不衡量跨语言检索质量。

```bash
source .venv/bin/activate
cd "$HOME/my-hub"
knowledge-hub search "超时后最多重试几次？" --collection default | tee result.json
ref=$(python -c 'import json; print(json.load(open("result.json"))["context"][0]["evidence_id"])')
knowledge-hub read "$ref"
```

### 更新与同步

修改 `notes/network.md` 后，在 `~/my-hub` 中重新执行 `knowledge-hub ingest notes`。保持来源目录不变。导入会保留磁盘上已经缺失的文档。要了解同步会移除哪些文档，先预览。

```bash
knowledge-hub sync notes --dry-run
```

核对 `scan_complete` 和 `changes.missing` 列出的每条路径。确认扫描完整、确实要删除这些文档后，再运行 `knowledge-hub sync notes`。正式同步会重新扫描。空目录可能移除该来源的全部文档，撤销它们的所有历史引用。

## 接入 Codex

先用公开 Demo 试用。Codex CLI 需要登录，可能把查询和检索到的原文发送给外部模型并产生费用。接入个人文档前请确认分享权限。本地检索的索引和 Trace 历史保存在工作区，请妥善保护工作区、笔记和 `result.json`。

将以下片段加入 Codex 用户配置（通常是 `~/.codex/config.toml`）即可建立最小 Stdio 连接。请将两处路径分别换成激活环境后 `command -v knowledge-hub` 显示的绝对路径和本机 Git 演示中含有 `config.yaml` 的 `workspace` 目录。更改配置后重启 Codex。

```toml
[mcp_servers.knowledge-hub]
command = "/absolute/path/to/.venv/bin/knowledge-hub"
args = ["mcp"]
cwd = "/absolute/path/to/demo-workspace"
```

> 在 `demo` 集合中检索“git diff 如何只显示已暂存的更改？” 回读引用原文。给出命令，引用命令说明，附文档版本与本次检索的 `trace_id`。若证据不足请指出。

对照 `zh-CN/git-diff.md` 核对命令及说明。断开连接后，在同一工作区执行 `knowledge-hub trace show ID`。此前实测使用 Codex CLI 0.179.0，通过 Stdio 和 Streamable HTTP 查证原有中文手册。这里的 Git 任务和下方 Wiki 流程是使用示例。

## LLM Wiki

原始笔记放在 `notes`，Wiki 草稿放在该目录之外。确认有权分享笔记后，将 `cwd` 改为 `~/my-hub` 的绝对路径，重启客户端。请助手在 `default` 中查证重试上限，起草 Wiki 条目，附上原文、文档版本和引用标识。断开客户端后，在 `~/my-hub` 中用 `knowledge-hub read ID` 核对，将依据不足的说法留待审核。

本项目的 MCP 工具只读。修改与发布请按 Wiki 自身的权限流程审核。笔记更新并重新导入后，再核查引用。

## 可选功能

- 可更换模型，组合向量与关键词检索。可选依赖 `zh`、`ja` 提供额外分词器，上述步骤无需安装。
- 生成回答需要配置模型服务。选择 `agent` 可选依赖组会安装 `mcp-knowledge-hub-agent`，用于补检。启用前请确认服务商会收到哪些内容。
- 用 `knowledge-hub evaluate --dataset PATH` 评估自己的已标注 JSONL 题集。自动推荐、应用配置与回滚属于后续规划。

## 常见问题

在 `config.yaml` 所在目录运行 `knowledge-hub doctor`。

| 现象 | 下一步 |
| --- | --- |
| 缺少模型 | 用同一用户和 CLI 执行 `knowledge-hub prepare-model --download` 后再执行 `knowledge-hub prepare-model --check`。离线使用时，将完整的模型修订目录复制到 `knowledge-hub prepare-model` 显示的 `cache` 路径。 |
| `BUSY` | 先停止服务，断开占用该工作区的 MCP 客户端，再导入。 |
| 界面打不开 | 核对终端打印的端口，使用 Docker 或 wheel 构建，在 Demo 工作区启动。 |
| 没有命中 | 确认导入显示 `published`。演示资料选 `demo`，个人笔记选 `default`，再试一次示例中的查询。 |
