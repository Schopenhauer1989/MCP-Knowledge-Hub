# 03 · 插件接口与模型适配

**注册规则**　每个插件使用 `(category, name, version)` 标识，配置显式声明导入路径、参数和启用状态。只从受信任的本地配置导入。默认不扫描第三方包。重名冲突、抽象方法缺失、参数非法时在运行前报告。新增实现只需安装、注册和选择。

```yaml
plugins:
  - name: demo_ranker
    category: reranker
    version: "1.0"
    implementation: local_plugins.demo.DemoRanker
    enabled: true
    params: {limit: 10}
```

以上为接口示例，示例类须由开发者提供。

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

## 调用契约

公共请求携带类型化参数、执行上下文和取消信号。领域接口返回类型化 DTO，禁止向上传递 SDK 原始对象。统一错误含 `code, stage, retryable, safe_message, trace_id`。网络调用由适配器翻译错误，调度器拥有总超时和重试预算，防止多层重试相乘。

- LLM 输入字段为 messages、model_alias、generation_options、tool_specs 和 output_schema。输出含 text、tool_calls、usage、finish_reason、provider_request_id。usage 不可用时记 null。Azure 的 deployment、各家的身份认证、流式事件和参数映射限制在适配器内。
- 能力按实际模型实例声明，如 streaming、tools、structured_output、max_input_tokens、batch_size、filter_ops。必需能力缺失则在组装阶段失败，可选能力仅使用配置允许的降级方式，日志记录原因。
- 组件描述包含参数 Schema、所需和产出的字段、版本、展示 Schema。Runner 在启动时验证阶段依赖，在运行时验证真实输入输出。阶段可重排、插入、关闭，关闭造成下游缺字段时拒绝该配置。
- 执行级 Stage 与上下文不得保存其他请求状态。应用级资源按模型、版本、设备、配置、工作区隔离并按需加载，关闭时释放。并发不安全模型由资源管理器限流。
- 独立插件的首版验收见 [测试矩阵](13-testing.md)。替身通过不代表真实供应商已可用。

---

[返回总览](../README.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
