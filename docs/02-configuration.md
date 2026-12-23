# 02 · 配置与运行模式

**配置来源**　按内置默认值、模块 YAML、Profile、环境变量、CLI 参数的顺序覆盖。映射递归合并，列表整体替换。未知字段、重复键、引用不存在的实例、依赖不满足均报告具体路径。只解析已启用组件需要的环境变量，未启用的云端凭据允许缺省。

| Profile | 目标 | 默认行为 |
|---|---|---|
| demo | 无生成模型密钥体验 | 样例语料、轻量本地向量、BM25、RRF、关闭重排和生成 |
| local | 用户文档就地处理 | 本地模型与嵌入式存储，Ollama 与 Agent 按需开启 |
| cloud | 显式使用远端模型 | 配置已命名的云模型，仅向选中的服务发出请求 |
| test | 自动化 | 确定性替身、隔离临时存储、禁用外网 |

详见 [示例配置](../examples/config/demo.yaml)。示例表示解析后的合并结构，允许拆分为 settings、providers、ingestion、retrieval、evaluation、observability 等模块。模型名和修订通过清单固定，不默认为浮动的 latest。

## 静态解析入口

从仓库根目录运行 `uv run --locked python`，可用以下代码查看[四个独立样例](../examples/README.md#四种-profile-的静态样例)。解析过程不加载插件、不访问网络、不创建目录。

```python
from pathlib import Path
from mcp_knowledge_hub.bootstrap import resolve_config

for profile in sorted(Path("examples/config").glob("*.yaml")):
    env = {"HUB_CHAT_KEY": "fixture"} if profile.stem == "cloud" else {}
    config = resolve_config(profile, environ=env)
    print(config.summary)
```

- `modules=[Path("settings.yaml"), ...]` 按顺序加载模块，再用 Profile 文件覆盖模块设置。每个 YAML 文档根节点为映射，键为字符串，不支持 YAML 锚点引用。重复键在合并前检查，字段类型和引用在合并后检查。`ConfigError.path` 使用点分路径和从零开始的列表下标。
- `environ` 省略时读取进程环境。以 `MKH__` 开头的变量用于覆盖配置，双下划线分层，字段转为小写，值按 YAML 读取。例如 `MKH__RETRIEVAL__CONTEXT__TOP_K=8`。最后可传入 `cli={"retrieval": {"context": {"top_k": 9}}}`。这些输入只允许来自本机启动参数。
- `active` 在同类别的 `providers` 中选择实例。`model_ref` 指向 `models` 中固定名称和修订的条目。远端实例需开启 `allow_network`，显式指定不含认证信息、查询串或片段的 `endpoint`，并通过 `api_key_env` 指定凭据变量名。凭据变量名仅用大写字母、数字和下划线，不以数字或保留前缀 `MKH__` 开头。仅检查启用实例所需的凭据，原值不存入配置。
- `config.components` 给出启用的实例，`config.summary` 包含 Profile、实例别名、Provider、模型修订与指纹。`config.model_dump_json()` 导出合并配置，保留未选中的声明和凭据变量名。指纹对同一导出内容按键排序、无多余空白、非 ASCII 字符不转义后，以 UTF-8 字节计算。`runtime.started_at` 与 `runtime.temp_dir` 不参与导出或指纹。`test` 通过 `:temporary:` 声明临时工作区，实际目录生命周期由运行层管理。该样例禁用缓存，使用内存存储，检索和模型只能选择替身，启用评估器时也只允许替身。

## 独立开关

| 模式 | generation | agent | 必需依赖 |
|---|---|---|---|
| Retrieval Only | 关 | 关 | 选中的检索、分词与索引组件 |
| Basic RAG | 开 | 关 | 上述组件加生成 Provider |
| Agentic RAG | 开 | 开 | 再加 Agent 可选安装组与策略 |

`skills` 不属于服务器配置项。启用 Agent 但关闭 generation 时拒绝启动该模式并指出修复选项。纯检索若显式选用 LLM Reranker，只为该组件校验凭据，默认演示无需该凭据。

## 解析与复现

- 核心引用实例别名，如 `active.llm`。切换已注册的四个 Provider 时修改别名和对应模型参数，其余调用代码不变。MVP 通过重启加载配置。
- 启动时检查向量维度、模型修订、Tokenizer 和过滤能力。旧索引不兼容时给出重建计划，拒绝混用。切换纯生成模型不重建向量索引。
- 输出脱敏生效配置、组件版本与配置指纹。指纹取规范化 JSON 的 SHA-256，排除密钥、运行时间与进程临时路径。模型版本、预处理参数和影响输出的端点身份需保留。
- 默认地址为回环地址。配置与插件来源由本机操作者管理，MCP 参数不能覆盖端点、环境变量、文件路径或插件实现路径。

**验收**　缺少未激活供应商的密钥仍可启动 demo。拼错参数时提示精确字段。切换 Profile 后 Trace 中的组件和配置指纹与实际加载内容一致。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
