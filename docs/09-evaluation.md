# 09 · 检索评估与回归比较

**输入隔离**　一次评估拆成只供检索使用的请求与仅供评分使用的标注。请求只允许 query、显式 user_filters、集合与实验配置。tags、参考答案、required_evidence、答案可得性和人工筛选条件不传入查询。

[评估集加载与导出](../src/mcp_knowledge_hub/application/dataset.py)使用 JSONL 与可选的[别名清单](../examples/manifest.json)共同确定数据集版本。文档目标写文档版本 ID 或清单别名，Chunk 目标写 `{"chunk_set_id":"…","chunk_id":"…"}`。重复 ID 的所有行都排除。授权后用 `export_pending` 将真实查询另存到新文件，保留 `origin: "trace"`。人工核实证据或确认无答案、填好标注后才将 `reviewed` 设为 `true`。

## Evaluator 契约

```python
class BaseEvaluator(Protocol):
    def required_fields(self) -> set[str]: ...
    async def evaluate(self, batch: EvaluationBatch) -> dict[str, MetricResult]: ...
```

EvaluationBatch 包含 case_id、只读检索/生成结果、可用阶段记录、标注与版本。每个适配器声明所需字段和支持的阶段。指标键带命名空间，冲突即报配置错误。首版交付 Custom。为 Ragas、DeepEval 和用户插件提供协议与测试替身，真实适配器后续接入。未启用时不初始化或产生模型费用。

```json
{
  "custom.full_hit_at_5":{"value":0.5,"unit":"ratio","higher_is_better":true,"status":"success","n_valid":2,"stage":"context"},
  "custom.latency_p99_ms":{"value":215,"unit":"ms","higher_is_better":false,"status":"success","n_valid":3,"stage":"request"},
  "custom.abstention_rate":{"value":null,"unit":"ratio","higher_is_better":true,"status":"skipped","n_valid":0,"reason":"no_answer_decision","stage":"answer"}
}
```

示例数值仅演示字段结构。每项还可携带 case_values 或独立逐题明细引用。缺少字段、无可评分样本、执行出错分别记录原因，不能填零掩盖。

## 标注与指标

- 每条 JSONL 包含 id、query。answerable 为真时标注 evidence 或 relevant_chunks 或 relevant_documents。证据使用文档版本与非空半开区间，低精度格式只作各自粒度评价。Chunk 标注绑定 Chunk Set。未知版本、越界、过期指针与同一问题重复 ID 均在运行前列出。
- 对每个必要证据 E，取同一文档版本的已返回真实区间 R。`coverage(E) = length(E ∩ union(R)) / length(E)`。重复区间只算一次。默认严格阈值 1，配置调整后在报告中显式记录。固定版本测试中替代证据组不自动推断。
- 对每道可评分问题，n 为必要目标数，h 为达到阈值的目标数。Hit 为 h>0，Full 为 h=n，Partial 为 0<h<n，Miss 为 h=0。Recall 为 h/n。各项在有效问题上做宏平均，另报连续覆盖率，即各证据覆盖率的题内均值再跨题平均。
- MRR 采用最早使任一目标达到阈值的排名前缀的倒数，未命中记零。Precision 仅在有可比候选级相关性标注时计算，nDCG 需要分级相关性。文档级、Chunk 级和证据级结果分开报告，不合并排行。
- 召回路线、融合、重排与实际上下文分别使用该阶段保留的区间。比较标明 cutoff、Token 预算和截断。Agent 单列补检前后差值。无答案题不进入正例分母，只有具备回答判定时才统计正确拒答与错误作答。
- P99 采用升序耗时的第 `ceil(0.99 × n)` 项。注明样本量、缓存状态、预热与并发，超时和错误独立计数。严格模式下 degraded、error 和 skipped 不混入常规质量均值，同时列出总题数、各原因和有效分母。停用的阶段无分数。

## 对照流程

使用 [样例](../examples/cases.jsonl) 生成结果，再用同一输入与另一配置运行 `evaluate --baseline`。记录 dataset_hash、snapshot_id、组件/配置指纹、Git revision（可用时）、指标版本、逐题状态、trace_id 和共同样本数。默认只比较同一题、标注、条件与预算，声明的实验变量除外。分母变化要报告新增失败与缺失题，禁止静默求差。比例用百分点，耗时按毫秒。先列退化题，再列改善和无变化。真实模型阈值本期不阻断合并。

---

[返回总览](../README.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
