# 03 · 插件接口与模型适配

**注册规则**　每个插件使用 `(category, name, version)` 标识，配置显式声明导入路径、参数和启用状态。只从受信任的本地配置导入。默认不扫描第三方包。重名冲突、抽象方法缺失、参数非法时在运行前报告。新增实现只需安装、注册和选择。

## 本地阶段执行

[独立测试插件](../examples/stage_fixture/) 随开发依赖安装。最小安装可单独安装该目录构建的 wheel。使用[本地模块](../examples/stage_fixture/plugins.yaml)和 test Profile，从仓库根目录运行下例。

```bash
uv run --locked python - <<'PYTHON'
from pathlib import Path
from mcp_knowledge_hub.bootstrap import Registry, resolve_config
from mcp_knowledge_hub.contracts import ExecutionContext, StageData

config = resolve_config(
    Path("examples/config/test.yaml"),
    modules=[Path("examples/stage_fixture/plugins.yaml")],
    environ={},
)
with Registry(config) as registry:
    runner = registry.runner(input_fields={"text"})
    result = runner.run(StageData(fields={"text": "abc"}), ExecutionContext(trace_id="t"))
    print(result.model_dump_json())
PYTHON
```

- `plugins` 列表同时决定顺序。插入或移动条目即可改变执行顺序，`enabled: false` 跳过导入与执行。只有受信任的本地操作者可以设置此列表，插件在进程内执行。`params` 会进入配置导出和指纹，只填非秘密值。
- `required_capabilities: [uppercase]` 要求该实例具备大写转换能力。示例的 `params.model` 为 `upper` 时支持，默认 `plain` 时拒绝。可选能力可用 `optional_capabilities: {uppercase: skip}` 明确允许缺失时继续，`fail` 则拒绝。降级原因可从日志和 `registry.degradations` 查看。
- 组装时检查插件构造、同步调用签名与实例能力，此时不应加载模型。每次执行创建新 Stage，`run` 只返回声明的产出字段，使用 `StageData` 封装。同名字段更新，其余输入保留。调用方按返回类型区分成功与 `ContractError`。每次调用传入独立的 `ExecutionContext`，执行期间可设置其取消信号。
- 需要复用的模型由阶段通过 `with resources.use(...)` 借用，加载器返回负责释放资源的上下文管理器。同一实例、模型、版本和设备的借用串行执行。应用在所有请求结束后关闭 Registry。参见[插件实现](../examples/stage_fixture/src/hub_stage_fixture/__init__.py)。

## 统一能力与专用接口

| 类型 | 关键操作 | MVP 的有效实现 |
|---|---|---|
| BaseLLM | generate(request)、capabilities() | Azure OpenAI、OpenAI、DeepSeek、Ollama |
| BaseEmbedding | embed_documents(texts)、embed_query(text) | 本地 BGE、远程 Embedding API |
| BaseVectorStore | upsert、search、delete、inspect | Chroma、内存精确检索 |
| BaseRetriever | retrieve(query, filters, limit) | Dense、BM25 |
| BaseFusion | fuse(routes, limit) | RRF |
| BaseReranker | rerank(query, candidates) | Cross-Encoder、LLM 排序，另有关闭开关 |
| BaseLoader / BaseSplitter | load(source)、split(document) | 四类文档、两类切分 |
| BaseTokenizer / BaseTransform | tokenize(text)、transform(chunk) | 通用、CJK、可选分词插件，确定性标题增强 |
| BaseEvaluator | evaluate(batch)、required_fields() | Custom，Ragas、DeepEval 保留适配点 |
| BaseAgent / BaseTool | run(request, context)、execute(args, context) | 轻量运行时、本地检索工具 |
| BaseTracer / BaseTraceExporter | span、export | Default / NoOp，SQLite 与可选 JSONL |

## 生成适配器

[cloud 样例](../examples/config/cloud.yaml)的 `endpoint` 指向 Chat Completions 的 API 基址。Azure OpenAI v1 使用实例的 `deployment`，OpenAI、[DeepSeek](https://api-docs.deepseek.com/api/create-chat-completion/) 和 [Ollama](https://docs.ollama.com/api/openai-compatibility) 使用模型清单的 `name`。样例地址与模型仅用于断网测试。

本地 Ollama 使用 `/v1` 兼容接口。选择本机已安装的模型，端点限回环 IP 或 `localhost`，无需打开 `allow_network`，不要设置 `api_key_env`。适配器只访问选定实例，断连时直接返回错误。若要求完全离线，还需在 Ollama 服务端禁用云端功能。

按模型实例填写 `capabilities`，未声明的流、工具和结构化输出默认关闭。生成实例沿用[阶段能力策略](#本地阶段执行)。例如 `required_capabilities: [tools]` 在解析时拒绝缺少工具的实例。仅显式设置 `optional_capabilities: {streaming: skip}` 才允许缺少流能力时记录原因并使用普通响应。缺少工具或结构化输出时，`skip` 分别省略工具定义或输出约束。需要保证输出结构的调用应将 `structured_output` 设为必需能力。

调用 `await build_llm(config).generate(request)` 时，传入[生成请求](../src/mcp_knowledge_hub/contracts/generation.py)的 `model_alias` 必须与 `active.llm` 一致，`timeout_ms` 为本次调用剩余预算。启用流时，适配器在收到结束原因和流终止标志后返回汇总结果。可通过 `request.context.cancellation.set()` 中止等待。替身调用见[断网 HTTP 用例](../tests/test_chat.py)。

## 调用契约

公共请求携带类型化参数、执行上下文和取消信号。领域接口返回类型化 DTO，禁止向上传递 SDK 原始对象。统一错误含 `code, stage, retryable, safe_message, trace_id`。网络调用由适配器翻译错误，调度器拥有总超时和重试预算，防止多层重试相乘。

- LLM 输入字段为 messages、model_alias、generation_options、tool_specs 和 output_schema。输出含 text、tool_calls、usage、finish_reason、provider_request_id。usage 不可用时记 null。Azure 的 deployment、各家的身份认证、流式事件和参数映射限制在适配器内。
- 能力按实际模型实例声明，如 streaming、tools、structured_output、max_input_tokens、batch_size、filter_ops。必需能力缺失则在组装阶段失败，可选能力仅使用配置允许的降级方式，日志记录原因。
- 组件描述包含参数 Schema、所需和产出的字段、版本、展示 Schema。Runner 在启动时验证阶段依赖，在运行时验证真实输入输出。阶段可重排、插入、关闭，关闭造成下游缺字段时拒绝该配置。
- 执行级 Stage 与上下文不得保存其他请求状态。应用级资源按模型、版本、设备、配置、工作区隔离并按需加载，关闭时释放。并发不安全模型由资源管理器限流。
- 独立插件的首版验收见 [测试矩阵](13-testing.md)。替身通过不代表真实供应商已可用。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
