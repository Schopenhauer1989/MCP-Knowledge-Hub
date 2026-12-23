# 14 · 本地部署、打包与诊断

**交付目标**　一个 Python 主发行包附预构建的前端。基础安装包含 CLI、MCP、可用的轻量本地检索路径和 Dashboard，终端用户不需要安装 Node.js。本地模型运行库随基础包安装，权重独立准备。可选组 `local` 合并中日文分词支持，`agent` 增加问答决策能力，`all` 汇总已发布组。`eval` 留待[真实框架接入](09-evaluation.md)后提供。发布前实际检查包名、模型授权、修订和安装体积。

## M0 本地验证

在仓库根目录用 Bash 运行以下命令。临时目录就是工作区。`init` 创建离线 local 配置，已有 `config.yaml` 时拒绝覆盖。独立插件只在追加[本机信任的配置](03-plugin-system.md#本地阶段执行)后加载。

```bash
set -eu
root=$PWD
work=$(mktemp -d)
UV_PROJECT_ENVIRONMENT="$work/venv" uv sync --locked --no-dev --no-editable
uv pip install --python "$work/venv/bin/python" --no-deps examples/stage_fixture
cd "$work"
unset PYTHONPATH
cli="$work/venv/bin/knowledge-hub"
"$cli" init
cat "$root/examples/stage_fixture/plugins.yaml" >> config.yaml
"$cli" doctor
"$cli" run abc
MKH__FEATURES__OBSERVABILITY=false "$cli" run abc
```

`doctor` 显示配置来源、已启用组件及插件能力、所需凭据状态与配置指纹。两次 `run` 均输出 `abc!` 和各自的根 `trace_id`。只有首次写入工作区的 [SQLite 历史和可选日志](10-observability.md#数据保留与回溯)。按根 ID 筛选可核对阶段版本和配置指纹。将配置中的 `hub_stage_fixture.Append` 换成 `hub_stage_fixture.Broken` 再运行，可见阶段名及安全错误。退出码 0 表示成功，1 表示阶段失败，2 表示用法、工作区或配置错误。`run` 仅执行已启用的文本阶段，不启动模型或存储服务。

## 本地向量模型

在仓库根目录运行。省略 `--model` 时选择 BGE，重排使用 `--model cross-encoder`。准备命令独立于工作区配置，默认仅在本机显示[模型清单](../src/mcp_knowledge_hub/infrastructure/model_files.py)的名称、修订、总字节数、缓存目录和缺失或损坏的文件。只有显式加上 `--download` 才会从 [Hugging Face](https://huggingface.co) 补齐这些文件。下载前打印计划，逐个校验大小与 SHA-256 后替换。

```bash
uv run --locked knowledge-hub prepare-model
uv run --locked knowledge-hub prepare-model --download
uv run --locked knowledge-hub prepare-model --check
uv run --locked knowledge-hub prepare-model --model cross-encoder --download
uv run --locked knowledge-hub prepare-model --model cross-encoder --check
```

离线机器需先安装锁定依赖。将联网机器的整个修订目录复制到离线机器预览显示的 `cache`，保留子目录。只读检查 `--check` 在文件缺失或损坏时列出 `required` 并以状态码 1 退出。若指定 `--cache-dir`，请把同一缓存根目录填入 [local 配置](../examples/config/local.yaml) 的 `providers.embedding.bge_local.path` 或[重排模块](../examples/rerank.yaml)的 `providers.reranker.cpu.path`。推理只读本地文件，首次加载时重新校验。

用[编码示例](../examples/check_embedding.py)编码两条文档和一个查询，输出文档数、查询向量维度和空间 ID。

```bash
uv run --locked python examples/check_embedding.py
```

需要验证真实断网运行时，在支持用户和网络命名空间的 Linux 上执行 `make check-embedding-offline`。它需要 BGE 和 Cross-Encoder 的默认缓存，分别在隔离网络、清空云凭据环境变量的新进程中检查缓存、运行示例和执行本地模型与 AC04 持久化测试。缺少缓存或无法建立隔离环境时命令失败。

换成 [test 配置](../examples/config/test.yaml) 即可运行替身。文档和查询采用相同处理，本地模型计入特殊 Token，取首位置向量并做 L2 归一化。替身按 Unicode 码点计数。批次与输入上限见实例的 `batch_size`、`max_input_tokens`。首次建立索引时保存 `space`，追加文档和查询时传入 `expected_space`，避免混用不同修订、预处理或维度的向量。

## 单路 Dense 导入

准备好 BGE 后，在仓库根目录用 Bash 建立临时持久工作区。`init` 的固定向量与内存索引适合单次试跑，退出后不会保留索引。以下命令使用本地 BGE、Chroma 和 JSONL 事件。

```bash
set -eu
root=$PWD
work=$(mktemp -d)
uv sync --locked
cd "$work"
cp "$root/examples/config/local.yaml" config.yaml
cat >> config.yaml <<'YAML'
retrieval:
  routes: [{provider: dense, top_k: 30, timeout_ms: 3000}]
observability: {backend: jsonl}
YAML
"$root/.venv/bin/knowledge-hub" ingest "$root/examples/corpus/guide.md"
```

`ingest PATH [--collection default]` 可选单个文件或递归目录。目录扫描跳过符号链接和不支持的格式。文件以所在目录为来源根，目录以自身为根，来源根和相对路径共同确定文档身份。导入时请保持来源根一致。未选中的文档保留在新代次中。可选单路 Dense 或[本地混合检索](06-retrieval.md#本地混合检索)，仅在全部成功时自动发布。

返回的 `loaded` 按文档计，`split`、`encoded` 和 `written` 分别按本次切分、编码和写入的 Chunk 计，`copied` 单列从父代次复制的向量。用 `knowledge-hub job status RUN` 查看文档检查点。导入失败时，之前的发布继续可读。详见[恢复与部分发布命令](05-ingestion.md#失败与恢复)。

## 同步目录

先运行 `knowledge-hub sync ./documents --collection default --dry-run`，核对来源根和 `changes.missing` 列出的相对路径。去掉 `--dry-run` 会重新扫描，按本次结果发布。空目录也能移除同一来源的全部文档。扫描失败时 `scan_complete=false`，查看 `error.code` 排查原因。详见[同步与引用撤销规则](05-ingestion.md#缓存失效与同步)。

## 搜索和回读原文

在上一步的工作区继续执行。重新打开终端后，回到同一个含 `config.yaml` 的目录，用同一条 `read` 命令可复查原文。

```bash
hub="$root/.venv/bin/knowledge-hub"
"$hub" search "演示服务发生超时时最多重试几次？" --collection default | tee result.json
ref=$(python3 -c 'import json; print(json.load(open("result.json"))["context"][0]["evidence_id"])')
trace=$(python3 -c 'import json; print(json.load(open("result.json"))["trace_id"])')
"$hub" read "$ref"
"$hub" trace show "$trace"
```

用 `chunk_ids` 将 `context` 中的[可见证据](06-retrieval.md#可见证据与回读)与 `candidates` 中的排序候选对照。回读遵循[原文区间约定](04-data-models.md#文本与引用)。引用绑定已发布的切分产物，源版本不可用时返回 `EVIDENCE_UNAVAILABLE`。

本地配置的 `retrieval.allowed_collections` 可限制搜索和回读范围。省略时允许工作区内所有集合，空列表拒绝全部访问。每次调用按当前配置检查，超出范围返回 `ACCESS_DENIED`。这项限制依赖本机配置和文件系统访问权。

`trace show` 读取[本地历史](10-observability.md#数据保留与回溯)。`incomplete` 表示有记录缺失或观测故障，业务结果以搜索响应为准。没有匹配事件时返回 `not_found`。如需关闭采集，设置 `features.observability: false`。

在同一配置目录运行 `knowledge-hub mcp` 即可使用 [Stdio 与工作区诊断](08-mcp-server.md#本地-stdio)。

用 `knowledge-hub evaluate --dataset PATH` 批跑并保存逐题报告。参见[Baseline 对照流程](09-evaluation.md#对照流程)。

## 离线样例

按[本地向量模型](#本地向量模型)准备默认 BGE 缓存后，直接运行 `knowledge-hub demo`。它忽略当前目录的配置和 `MKH__` 覆盖，使用[随包配置](../examples/config/demo.yaml)导入两份手册，分别查证重试次数和告警条件。每次运行都在用户数据目录下新建工作区，保留索引和历史供复查。

进入输出中的 `workspace` 目录，按 `answers` 中每项的 `evidence.evidence_id` 和 `trace_id` 运行 `knowledge-hub read ID` 和 `knowledge-hub trace show ID`。这些常规命令会读取环境变量，请先移除其他工作区的覆盖。复查结束后可以删除这次生成的样例目录。

## 构建与启动

### 安装发行包

从源码发布时用 `make wheel`。它按锁文件检查前端与 OpenAPI，构建 Dashboard 后在临时目录组装发行包。直接运行 Python 构建后端不会编译前端。将 `dist` 中的主 wheel 复制到仓库外，在干净目录里安装。

```bash
uv venv --python 3.13
uv pip install mcp_knowledge_hub-*.whl
source .venv/bin/activate
knowledge-hub prepare-model --check
knowledge-hub demo
```

若检查失败，先[准备模型](#本地向量模型)。进入样例返回的 `workspace`，按[本机 HTTP](08-mcp-server.md#本机-http)启动服务。只需浏览器即可打开终端给出的地址。

### 容器与持久卷

以下 Bash 示例适用于非 root 的 Linux 用户。先在宿主准备模型，构建时传入本机 UID，以便非特权进程读取只读模型缓存。

```bash
docker build --build-arg HUB_UID="$(id -u)" -t knowledge-hub .
docker volume create hub-data
hub=(docker run --rm -v hub-data:/data -v "$HOME/.cache/mcp-knowledge-hub:/home/hub/.cache/mcp-knowledge-hub:ro")
"${hub[@]}" knowledge-hub demo
```

把返回的 `workspace` 绝对路径保存到宿主变量 `workspace`。重建镜像后保留卷名和容器内挂载路径，直接重复启动命令。再次运行 `demo` 会创建新工作区。

```bash
"${hub[@]}" -w "$workspace" -e HUB_MCP_TOKEN -p 127.0.0.1:8000:8000 knowledge-hub start --container
```

`--container` 把容器内监听扩大到所有接口。宿主仅发布到回环，保持内外端口相同，以便校验 Host 与 Origin。只在受信任的容器网络中使用。MCP 令牌与浏览器会话沿用[本机 HTTP](08-mcp-server.md#本机-http)约定。

## doctor 与自愿反馈

在配置目录运行 `knowledge-hub doctor` 检查模型缓存、存储权限、端口和工作区。可用 `--port` 指定待测端口。核对 `workspace_id` 与 `core-status` 输出是否一致。遇到 `BUSY` 时先停用占用该工作区的服务。出现 `INDEX_MISMATCH` 时先核对索引位置、向量模型和分词器，再决定是否重建。仅 `--test-api llm` 会向已启用的生成服务发送固定测试消息，可能产生费用。

`knowledge-hub diagnostics export` 预览范围。加 `--confirm` 才写入本地 `diagnostics.json`，可用 `--output PATH` 改名，不覆盖已有文件。文件仅含版本、系统类型、组件标识、脱敏错误计数和按终态汇总的根 Trace 数。批次与每份文档各有独立根记录。指定 `--report PATH` 可附加一份[评估报告](09-evaluation.md#对照流程)的逐题状态计数。系统不会上传，分享前请自行检查文件。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
