[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md)

# MCP Knowledge Hub

**Your local knowledge base for AI assistants.**

Turn your documents into a searchable knowledge base, connect it to AI assistants through MCP, and trace every retrieval back to its source.

Store and search documents locally. Check the exact version and passage behind each citation, or inspect a Trace to see how it ranked. You can change models and combine vector and keyword search.

| Start here | What you'll do |
| --- | --- |
| [Quick Start](#quick-start) | Search two manuals from the command line and verify both passages. |
| [Full Experience](#full-experience) | Build the Dashboard with Docker or a wheel and follow a search to its source. |

Start each path at the root of this source checkout in Bash without `MKH__` overrides. This is a candidate build. [Installation tests](docs/verification/M6-07.md) covered Linux x86_64 (Ubuntu on WSL2) and Chromium. Native Windows, macOS, ARM and other browsers are untested.

Allow network access for the initial dependencies, builds and local embedding model. Once prepared, search runs offline without a generative model, Agent, Codex or API key.

## Quick Start

Use uv and Python 3.13. This source install includes the CLI and MCP server. The Dashboard requires a separate build.

```bash
uv sync --locked --no-dev
source .venv/bin/activate
knowledge-hub prepare-model --download
knowledge-hub prepare-model --check
sample=$(mktemp)
knowledge-hub demo | tee "$sample"
```

Look for `"required": []` in the model check and `published` in the Demo. Each run creates a new `workspace`. Keep this path for later. Check both entries in `answers` against the Chinese manuals.

| Query | Original passage | Meaning |
| --- | --- | --- |
| 超时重试次数 | 演示服务发生超时时最多重试两次。 | At most two retries after a timeout. |
| 触发告警的条件 | 连续三次探测失败后触发告警。 | Three consecutive failed probes trigger an alert. |

In the same shell, use each answer's `evidence.evidence_id` to read the passage and `trace_id` to inspect the search. Compare `text` and `document_version_id` with the Demo. Both Traces should show `success`.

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

## Full Experience

Choose one route in a fresh shell. Use a trusted machine and network. The Dashboard can manage local data. Only publish the loopback port.

### Docker

Use Docker on Linux as a non-root user, with Python 3 to read the Demo output. Build locally with your user ID so the container can prepare the model in your cache. After setup, mount that cache read-only.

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

Keep the printed volume name and container path. To reopen, reuse them as `volume` and `workspace` with the same mounts and start command. See [container storage](docs/14-deployment.md#容器与持久卷).

### Wheel

Use Python 3.13, uv, GNU Make, Node 22 and [the pinned pnpm version](frontend/package.json). Start with a clean `dist` directory. Build the interface and install the wheel outside the checkout.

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

### Verify a search

Open <http://127.0.0.1:18008/> while the server runs. In **Playground**, select `demo` and search for `超时重试次数`. Follow the result's **Trace** link, then click the top context hit’s Chunk ID and check the two-retry limit against the table above. Stop with Ctrl+C. For the wheel, restart from the same `workspace` with the wheel environment active.

## Your own library

Use the source checkout after Quick Start. In a fresh Bash at the repository root, create a new directory for a single UTF-8 note. If `~/my-hub` already exists, stop and choose a new name throughout. The [local configuration](examples/config/local.yaml) keeps the Chroma index in `data/local` under the configuration directory. Keep that workspace separate from the source folder `notes`. The in-memory index from `init` lasts only one process.

```bash
source .venv/bin/activate
(
  set -e
  mkdir "$HOME/my-hub"
  cp examples/config/local.yaml "$HOME/my-hub/config.yaml"
  cd "$HOME/my-hub"
  mkdir notes
  printf '%s\n' 'After a timeout, retry at most twice.' > notes/network.md
  knowledge-hub ingest notes
)
```

After `published`, search the `default` collection and read the first citation. Then close the shell, open a new one at the repository root and repeat **only this block**. Look for the same sentence, version and source ranges both times. The single-note example checks reproducibility with the selected model. It doesn't measure cross-language retrieval quality.

```bash
source .venv/bin/activate
cd "$HOME/my-hub"
knowledge-hub search "How many retries are allowed after a timeout?" --collection default | tee result.json
ref=$(python -c 'import json; print(json.load(open("result.json"))["context"][0]["evidence_id"])')
knowledge-hub read "$ref"
```

### Update and sync

Edit `notes/network.md` and rerun `knowledge-hub ingest notes` from `~/my-hub`. Keep the same source directory. Ingest keeps documents missing from disk. To see what a full sync would remove, preview first.

```bash
knowledge-hub sync notes --dry-run
```

Check `scan_complete` and every path in `changes.missing`. Only when the scan is complete and those deletions are intended, run `knowledge-hub sync notes`. It [scans again](docs/05-ingestion.md#缓存失效与同步). An empty folder can remove every document from this source and revoke all their past citations.

## Connect Codex

Start with the public Demo. Codex CLI requires sign-in and may send queries and retrieved passages to its model, which can incur charges. Check permission before sharing personal data. Local searches keep the index and Trace history in the workspace. Protect it, your notes and `result.json` as private files.

For a minimal Stdio connection, add this section to the Codex user configuration (normally `~/.codex/config.toml`) after replacing both paths. Use the absolute path from `command -v knowledge-hub` in the activated environment and the Demo's `workspace` containing `config.yaml`. Restart Codex after changing the configuration.

```toml
[mcp_servers.knowledge-hub]
command = "/absolute/path/to/.venv/bin/knowledge-hub"
args = ["mcp"]
cwd = "/absolute/path/to/demo-workspace"
```

> Search the `demo` collection for `超时重试次数` and `触发告警的条件`. Read back each source. Report the retry limit and alert condition with the original Chinese passages and each search's `trace_id`.

Check the quotes against the table above. Run `knowledge-hub trace show ID` in that workspace with each returned ID. For your own notes, switch `cwd` to the absolute path of `~/my-hub` and ask for `default`. See [session-only setup](docs/15-external-skill.md#仅本次连接) and [tested Codex CLI 0.179.0 configurations](docs/verification/M6-08-clients.md). Those results apply only to the listed candidate builds and transports.

## Optional features

- [Configure a generative model](docs/07-agent-runtime.md#basic-rag) for answers and [enable the Agent](docs/07-agent-runtime.md#启用有界问答) for follow-up retrieval. Review provider settings before sending evidence.
- [Evaluate retrieval](docs/09-evaluation.md#对照流程) on labeled JSONL questions using `knowledge-hub evaluate --dataset PATH`. Compare evidence coverage and latency across runs. The fixture scoring script is for development only.

## Troubleshooting

Run `knowledge-hub doctor` in the directory containing `config.yaml`. More [deployment and diagnostics](docs/14-deployment.md) details are available in Chinese.

| Symptom | Next step |
| --- | --- |
| Missing model | Run `knowledge-hub prepare-model --download` with the same CLI and user, then `knowledge-hub prepare-model --check`. For an offline machine, [copy the cache](docs/14-deployment.md#本地向量模型). |
| `BUSY` | Stop the server and disconnect MCP clients using that workspace before importing. |
| Dashboard won't open | Check the printed port, launch from the Demo workspace and use the Docker or wheel build. |
| No hits | Verify the import says `published`, select `demo` for the manuals or `default` for your note, and retry the exact sample query. |

---

[离线开发手册](#本地检查)汇集规格、任务进度和公开样例。各阶段的验收范围和实测结果见[验收矩阵](planning/acceptance-criteria.md)。

## 从这里开始

| 现在要做什么 | 建议入口 |
|---|---|
| 试用候选包 | [安装、支持范围与自愿反馈](docs/verification/M6-candidate.md) · [候选检查](docs/13-testing.md#持续集成) |
| 想先看开发边界 | [首批试用与完整首版](planning/mvp-scope.md) · [一致性审查](planning/consistency-review.md) |
| 开始开发 | [本地检查](#本地检查) · [M0 工单](.scratch/m0-foundation/issues/) · [04 · 数据模型与证据坐标](docs/04-data-models.md) |
| 尽快获得反馈 | [16 · 开发路线与首次试用](docs/16-development-roadmap.md) · [客户端验收记录](planning/acceptance-criteria.md#客户端验收记录) |
| 查看进度与依赖 | [里程碑](planning/milestones.md) · [并行与直接依赖](planning/dependency-map.md) · [任务表](planning/tasks.csv) |
| 从决策追到验证方法 | [决策记录](planning/decision-record.md) · [验收矩阵](planning/acceptance-criteria.md) · [对应关系表](planning/traceability.csv) |
| 核对评估算法 | [样例使用方法](examples/README.md) · [示例配置](examples/config/demo.yaml) |

## 模块规格

| 主题 | 规格文件 |
| --- | --- |
| 边界与结构 | [00 · 产品范围与首条使用路径](docs/00-overview.md) · [01 · 运行架构与依赖边界](docs/01-architecture.md) |
| 配置与契约 | [02 · 配置与运行模式](docs/02-configuration.md) · [03 · 插件接口与模型适配](docs/03-plugin-system.md) · [04 · 数据模型与证据坐标](docs/04-data-models.md) |
| 主流程 | [05 · 文档摄取与增量同步](docs/05-ingestion.md) · [06 · 多路召回与上下文构建](docs/06-retrieval.md) · [07 · 可选 Agent 与回答策略](docs/07-agent-runtime.md) · [08 · MCP 接口与外部调用](docs/08-mcp-server.md) |
| 质量与数据 | [09 · 检索评估与回归比较](docs/09-evaluation.md) · [10 · 双链路追踪与数据保护](docs/10-observability.md) · [11 · 本地 Dashboard 与动态展示](docs/11-dashboard.md) · [12 · 持久化、发布与故障恢复](docs/12-storage.md) |
| 交付与使用 | [13 · 测试矩阵与持续集成](docs/13-testing.md) · [14 · 本地部署、打包与诊断](docs/14-deployment.md) · [15 · 独立使用指南与客户端接入](docs/15-external-skill.md) · [16 · 开发路线与首次试用](docs/16-development-roadmap.md) |

## 本地检查

安装 uv 和 GNU Make 后，在仓库根目录运行 `make check`。uv 根据 [`.python-version`](.python-version) 选择解释器，按 `uv.lock` 准备项目环境。首次安装需要包索引或本地缓存，依赖就绪后可用 `UV_OFFLINE=1 make check` 复跑。单独运行测试可用 `uv run --locked pytest -q tests/test_evidence.py`。无需激活其他项目的 Python 环境。

用 `uv run --locked python -m tools.progress M2 summary` 查找正式工单、未完成依赖、测试边界确认状态、可启动工单、[里程碑验收](docs/agents/issue-tracker.md#milestone-acceptance)覆盖的提交和发行缺口。将 M2 替换为目标里程碑编号。

运行 `make docs` 在仓库根目录生成或更新 `MCP-Knowledge-Hub.html`，用浏览器打开即可离线阅读。Git 忽略这份本地手册。提交 Markdown、样例、CSV 和模板等源文件即可。`make check-docs` 在内存中验证构建，`tools.progress` 更新任务状态时同步刷新已有的本地手册。

离线手册复用与 Mermaid 源码匹配的 SVG。流程图变更后，手册会显示新源码，直到补上对应的 SVG。

## 样例评分

解压后在本文件所在目录使用 Python 3.13。只需要标准库。脚本会检查语料指纹和区间，复算预设预测的指标，并与预期值比较。

```bash
python examples/check_fixture.py
```

预期三个有答案的案例中完整命中、部分命中、未命中各一题。另有一题无答案，单独计数。样例不连接模型，没有测量真实系统的检索准确率。

## 使用约定

以模块说明查接口，以验收矩阵查结果。任务表可用于分配负责人和记录证据。修改契约时同步更新相关验收场景和决策映射。项目名称、包名、模型别名及工程默认数值是开发起点，待实测后确定。
