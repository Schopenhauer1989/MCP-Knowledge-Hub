# 14 · 本地部署、打包与诊断

**交付目标**　一个 Python 主发行包附预构建的前端。基础安装包含 CLI、MCP、可用的轻量本地检索路径和 Dashboard，终端用户不需要安装 Node.js。可选安装组 local 增加完整本地推理支持，agent 增加问答决策能力，eval 在真实框架接入后提供对应依赖，all 汇总已发布组。发布前实际检查包名、模型授权、修订和安装体积。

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

`doctor` 显示配置来源、已启用组件及插件能力、所需凭据状态与配置指纹。两次 `run` 均输出 `abc!` 和各自的根 `trace_id`。只有首次写入工作区的 [events.jsonl](10-observability.md#m0-本地记录)。按根 ID 筛选可核对阶段版本和配置指纹。将配置中的 `hub_stage_fixture.Append` 换成 `hub_stage_fixture.Broken` 再运行，可见阶段名及安全错误。退出码 0 表示成功，1 表示阶段失败，2 表示用法、工作区或配置错误。当前仅执行已启用的文本阶段，不启动模型或存储服务。开启追踪时只支持 `jsonl` 后端，其他后端在诊断和执行前都会报配置错误。

## 本地向量模型

在仓库根目录运行。准备命令独立于工作区配置，默认仅在本机显示[模型清单](../src/mcp_knowledge_hub/infrastructure/bge.py)的名称、修订、总字节数、缓存目录和缺失或损坏的文件。只有显式加上 `--download` 才会从 [Hugging Face](https://huggingface.co/Xenova/bge-small-zh-v1.5) 补齐这些文件。下载前打印计划，逐个校验大小与 SHA-256 后替换。

```bash
uv run --locked knowledge-hub prepare-model
uv run --locked knowledge-hub prepare-model --download
uv run --locked knowledge-hub prepare-model
```

离线机器需先安装锁定依赖。将联网机器的整个修订目录复制到离线机器预览显示的 `cache`，保留子目录。再次预览时 `required` 应为空。若指定 `--cache-dir`，请把同一缓存根目录填入 [local 配置](../examples/config/local.yaml) 的 `providers.embedding.bge_local.path`。编码只读本地文件，首次加载时重新校验。

```bash
uv run --locked python - <<'PYTHON'
from pathlib import Path
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import ContractError, ExecutionContext

context = ExecutionContext(trace_id="offline")
with Registry(resolve_config(Path("examples/config/local.yaml"), environ={})) as registry:
    encoder = registry.embedding()
    documents = encoder.embed_documents(["重试三次", "检查网络"], context)
    if isinstance(documents, ContractError):
        raise SystemExit(documents.model_dump_json())
    query = encoder.embed_query("超时后怎么办", context, expected_space=documents[0].space)
    if isinstance(query, ContractError):
        raise SystemExit(query.model_dump_json())
    print(len(documents), len(query.values), query.space.id)
PYTHON
```

换成 [test 配置](../examples/config/test.yaml) 即可运行替身。文档和查询采用相同处理，本地模型计入特殊 Token，取首位置向量并做 L2 归一化。替身按 Unicode 码点计数。批次与输入上限见实例的 `batch_size`、`max_input_tokens`。首次建立索引时保存 `space`，追加文档和查询时传入 `expected_space`，避免混用不同修订、预处理或维度的向量。

## 拟定命令

```bash
knowledge-hub demo
knowledge-hub ingest ./documents
knowledge-hub sync ./documents --dry-run
knowledge-hub search "如何配置新的重排组件？" --collection default
knowledge-hub trace show TRACE_ID
knowledge-hub evaluate --dataset ./datasets/test.jsonl
knowledge-hub start
knowledge-hub mcp --transport stdio
knowledge-hub mcp --transport http
knowledge-hub diagnostics export
```

命令用于接口验收，未发布的项目不能据此认定已可安装。`demo` 使用单独样例集合，不触碰用户已有知识库。首次下载前显示模型身份、修订、大小与缓存位置。网络不可用时列出离线准备步骤，禁止隐式切换云服务。模型已缓存的情况下断网验证导入、检索、Trace 和静态页面。

## 构建与启动

- 源码以 uv 管理 Python 依赖，pnpm 管理前端开发依赖。前端构建在 wheel 构建前完成，资源、图标、字体和脚本随包提供。安装检查在仓库外运行。
- `start` 提供本地 Core、API 与 Dashboard。`mcp` 复用现有工作区核心或按需启动，默认 Stdio。HTTP 的建议初始端口为 8000，可由配置覆盖。端口占用时提供诊断，不静默切换工作区。
- Dockerfile 采用独立前端构建阶段，运行阶段使用非特权用户和可持久化数据卷。若容器内部需绑定全部接口，仅显式容器模式允许，宿主示例限制到回环，服务端校验 Origin 与访问授权。重建容器后数据可恢复。

## doctor 与自愿反馈

doctor 检查配置来源、插件能力、凭据是否存在、模型缓存、存储权限、端口、工作区身份和索引一致性。只有用户显式选择才发真实 API 测试。诊断导出默认仅保留版本、系统类型、组件标识、脱敏错误码、计数与 Trace 摘要。禁止原文、完整查询、绝对路径、令牌、请求头与密钥。落地前展示导出范围，导出后由用户决定是否分享。系统不自动上传。

---

[返回总览](../README.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
