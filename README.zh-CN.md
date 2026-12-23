[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

# MCP Knowledge Hub

**为 AI 助手打造的本地知识库。**

将本地文档构建为可检索的知识库，通过 MCP 接入 AI 助手，随时追溯每一次检索的原文依据。

| 从这里开始 | 你将完成 |
| --- | --- |
| [快速上手](#快速上手) | 在命令行检索两本手册，核对两段原文。 |
| [完整体验](#完整体验) | 用 Docker 或 wheel 构建 Dashboard，从检索结果追溯到原文。 |

![知识库列出 demo 中的 guide.md 和 ops.md，选中的 guide.md 已索引，右侧显示版本。](docs/screenshots/zh-CN-library.png)

文档存储和检索都在本机完成。你可以按引用核实文档版本和原文区间，用 Trace 查看排序过程，也可以更换模型、组合向量检索与关键词检索。

以下各条路径都从这份候选源码的仓库根目录开始，使用没有 `MKH__` 覆盖项的 Bash。[安装实测](docs/verification/M6-07.md)覆盖 Linux x86_64（WSL2 上的 Ubuntu）与 Chromium。原生 Windows、macOS、ARM 与其他浏览器尚未测试。

首次安装依赖、构建和下载本地向量模型需要联网。准备好后可离线检索，无需生成模型、Agent、Codex 或 API 密钥。

## 快速上手

需要 uv 和 Python 3.13。直接安装 Python 源码可以使用 CLI 和 MCP 服务，没有构建好的 Dashboard。

```bash
uv sync --locked --no-dev
source .venv/bin/activate
knowledge-hub prepare-model --download
knowledge-hub prepare-model --check
sample=$(mktemp)
knowledge-hub demo | tee "$sample"
```

模型检查应返回 `"required": []`，Demo 导入应显示 `published`。每次运行都会新建工作区，请记下 `workspace` 路径。对照两本手册核实 `answers` 中的两条结果。

| 查询 | 手册原文 |
| --- | --- |
| 超时重试次数 | 演示服务发生超时时最多重试两次。 |
| 触发告警的条件 | 连续三次探测失败后触发告警。 |

在同一终端用各条结果的 `evidence.evidence_id` 回读原文，用 `trace_id` 查看检索过程。核对 `text` 和 `document_version_id` 与 Demo 一致，两条 Trace 都应显示 `success`。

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

## 完整体验

在新终端任选一条路径。Dashboard 可以管理本地数据，请在可信的机器和网络中使用，只将端口发布到回环地址。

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
"${hub[@]}" "$image" demo | tee "$sample"
workspace=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$sample")
echo "$volume $workspace"
"${hub[@]}" -w "$workspace" -p 127.0.0.1:18008:18008 "$image" start --container --port 18008
```

记下打印的卷名与容器内路径。重新打开时把它们赋给 `volume` 和 `workspace`，沿用原挂载和启动命令。详见[容器与持久卷](docs/14-deployment.md#容器与持久卷)。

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
knowledge-hub demo | tee demo.json
workspace=$(python -c 'import json; print(json.load(open("demo.json"))["workspace"])')
cd "$workspace"
knowledge-hub start --port 18008
```

### 核实一次检索

保持服务运行，打开 <http://127.0.0.1:18008/>。在侧边栏选择 **简体中文**，进入 **知识库**。像页首预览那样筛选 `demo`，选择 `guide.md`，记下 **版本**。

进入 **检索实验室**，选择 `demo`，输入 `超时重试次数`，点击 **运行检索**。

![在 demo 中检索超时重试次数，首条结果来自使用手册的连接一节，右侧是追踪记录链接。](docs/screenshots/zh-CN-results.png)

点击 **检索结果** 右侧的 **追踪记录**。核对详情页顶部的 ID 与链接中的一致。每次检索都有自己的 ID。

![同一次检索的 Trace 详情显示向量检索、BM25 检索、结果融合与上下文阶段均成功。](docs/screenshots/zh-CN-trace.png)

向下滚动到 **上下文**，展开 **上下文引用 #1**。核对 **文档版本** 与刚才记下的 `guide.md` 版本一致，确认原文规定超时最多重试两次。

![首条引用展示手册版本、原文区间及原句“演示服务发生超时时最多重试两次。”](docs/screenshots/zh-CN-source.png)

用 Ctrl+C 停止服务。使用 wheel 时，重新激活安装环境，在原 `workspace` 中运行启动命令即可复查。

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

核对 `scan_complete` 和 `changes.missing` 列出的每条路径。确认扫描完整、确实要删除这些文档后，再运行 `knowledge-hub sync notes`。正式同步会[重新扫描](docs/05-ingestion.md#缓存失效与同步)。空目录可能移除该来源的全部文档，撤销它们的所有历史引用。

## 接入 Codex

先用公开 Demo 试用。Codex CLI 需要登录，可能把查询和检索到的原文发送给外部模型并产生费用。接入个人文档前请确认分享权限。本地检索的索引和 Trace 历史保存在工作区，请妥善保护工作区、笔记和 `result.json`。

将以下片段加入 Codex 用户配置（通常是 `~/.codex/config.toml`）即可建立最小 Stdio 连接。请将两处路径分别换成激活环境后 `command -v knowledge-hub` 显示的绝对路径和 Demo 中含有 `config.yaml` 的 `workspace` 目录。更改配置后重启 Codex。

```toml
[mcp_servers.knowledge-hub]
command = "/absolute/path/to/.venv/bin/knowledge-hub"
args = ["mcp"]
cwd = "/absolute/path/to/demo-workspace"
```

> 在 `demo` 集合中检索 `超时重试次数` 和 `触发告警的条件`，分别回读原文。说明重试上限与告警条件，附上两段中文原文和各次检索的 `trace_id`。

对照上表核实原文。在同一工作区把返回的标识分别代入 `knowledge-hub trace show ID`。查个人笔记时，把 `cwd` 改为 `~/my-hub` 的绝对路径，指定 `default` 集合。参见[仅本次连接](docs/15-external-skill.md#仅本次连接)与 [Codex CLI 0.179.0 实测配置](docs/verification/M6-08-clients.md)。结果仅覆盖所列候选构建和传输方式。

## 可选功能

- [配置生成模型](docs/07-agent-runtime.md#basic-rag)用于回答问题，[启用 Agent](docs/07-agent-runtime.md#启用有界问答)进行补检。发送原文前先核对服务商配置。
- 用有标注的 JSONL 题集运行 `knowledge-hub evaluate --dataset PATH`，[评估检索](docs/09-evaluation.md#对照流程)并比较多次运行的证据覆盖率和耗时。样例评分脚本仅供开发验证。

## 常见问题

在 `config.yaml` 所在目录运行 `knowledge-hub doctor`，详见[部署与诊断](docs/14-deployment.md)。

| 现象 | 下一步 |
| --- | --- |
| 缺少模型 | 用同一用户和 CLI 执行 `knowledge-hub prepare-model --download` 后再执行 `knowledge-hub prepare-model --check`。离线机器可[复制缓存](docs/14-deployment.md#本地向量模型)。 |
| `BUSY` | 先停止服务，断开占用该工作区的 MCP 客户端，再导入。 |
| 界面打不开 | 核对终端打印的端口，使用 Docker 或 wheel 构建，在 Demo 工作区启动。 |
| 没有命中 | 确认导入显示 `published`。手册选 `demo`，个人笔记选 `default`，再试一次示例中的查询。 |

---

[开发总览](DEVELOPMENT.md) · 项目进度、模块规格、离线手册与样例评分。
