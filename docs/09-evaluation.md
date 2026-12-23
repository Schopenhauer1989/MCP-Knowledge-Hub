# 09 · 检索评估与回归比较

**输入隔离**　一次评估拆成只供检索使用的请求与仅供评分使用的标注。请求只允许 query、显式 user_filters、集合与实验配置。tags、参考答案、required_evidence、答案可得性和人工筛选条件不传入查询。

[评估集加载与导出](../src/mcp_knowledge_hub/application/dataset.py)使用 JSONL 与可选的[别名清单](../examples/manifest.json)共同确定数据集版本。文档目标写文档版本 ID 或清单别名。多个来源使用相同相对路径时，别名需通过路径和规范化文本指纹唯一确定版本。无法确定时只将引用该别名的题目标为 `stale`。Chunk 目标写 `{"chunk_set_id":"…","chunk_id":"…"}`。重复 ID 的所有行都排除。授权后用 `export_pending` 将真实查询另存到新文件，保留 `origin: "trace"`。人工核实证据或确认无答案、填好标注后才将 `reviewed` 设为 `true`。

## Evaluator 契约

把同一快照和变体的最终尝试组成只读 [EvaluationBatch](../src/mcp_knowledge_hub/contracts/evaluation.py)，保留加载时的 issues，每个 case_id 只出现一次。调用 [`await evaluate(batch, config.evaluation)`](../src/mcp_knowledge_hub/bootstrap/evaluation.py) 汇总启用的评估器。按实际排名填写各阶段保留的 RankedHit，合并上下文只填写仍可见的 Chunk 和截断后的 source_ranges。省略未执行的阶段，已执行但无命中传 `StageResult(hits=())`。

首版内置 [Custom](../src/mcp_knowledge_hub/plugins/evaluation.py)。插件实现 BaseEvaluator，声明必需字段和支持阶段，通过 `factories` 按 provider 登记延迟构造函数。指标键以 `provider.` 开头，冲突即报配置错误。停用时不初始化或产生模型费用。Ragas、DeepEval 和用户插件共用[契约测试替身](../tests/test_evaluation.py)，真实框架后续接入。

```json
{
  "custom.context.evidence.full_hit_rate":{"value":0.5,"unit":"ratio","higher_is_better":true,"status":"success","n_valid":2,"stage":"context"},
  "custom.request.latency_p99_ms":{"value":215,"unit":"ms","higher_is_better":false,"status":"success","n_valid":3,"stage":"request"},
  "custom.answer.abstention_rate":{"value":null,"unit":"ratio","higher_is_better":true,"status":"skipped","n_valid":0,"reason":"no_answer_decision","stage":"answer"}
}
```

示例只列部分字段。Custom 用 case_values 给出有效题目的分值或请求耗时。总数和状态计数按输入行统计，同一行多条诊断只计一次。缺少字段、无可评分样本、执行出错分别记录原因，不能填零掩盖。

## 标注与指标

- 每条 JSONL 包含 id、query。answerable 为真时标注 evidence 或 relevant_chunks 或 relevant_documents。证据使用文档版本与非空半开区间，低精度格式只作各自粒度评价。Chunk 标注绑定 Chunk Set。未知版本、越界、过期指针与同一问题重复 ID 均在运行前列出。
- 对每个必要证据 E，取同一文档版本的已返回真实区间 R。`coverage(E) = length(E ∩ union(R)) / length(E)`。重复区间只算一次。默认严格阈值 1，配置调整后在报告中显式记录。阈值为 0 时仍须有交集。固定版本测试中替代证据组不自动推断。
- 对每道可评分问题，n 为必要目标数，h 为达到阈值的目标数。Hit 为 h>0，Full 为 h=n，Partial 为 0<h<n，Miss 为 h=0。Recall 为 h/n。各项在有效问题上做宏平均，另报连续覆盖率，即各证据覆盖率的题内均值再跨题平均。
- MRR 采用最早使任一目标达到阈值的排名前缀的倒数，未命中记零。文档级、Chunk 级和证据级结果分开报告，不合并排行。
- 可选的 `candidate_labels` 在每个 Chunk 目标上增加 `relevance`（布尔值或非负整数）。当每个返回项唯一对应一个已标注 Chunk 且无重复时，Precision 统计其中正相关的比例。全为整数且理想增益大于零时另算 nDCG，以全体标注按相关性降序取同样长度为理想排序，增益为 `2^relevance − 1`，第 r 位除以 `log2(r+1)`。
- 召回路线、融合、重排与实际上下文分别使用该阶段保留的区间。比较标明 cutoff、Token 预算和截断。Agent 单列补检前后差值。无答案题不进入正例分母，只有具备回答判定时才统计正确拒答与错误作答。
- P99 采用成功或降级请求的升序耗时的第 `ceil(0.99 × n)` 项。注明样本量、缓存状态、预热与并发，超时和错误独立计数。严格模式下 degraded、error 和 skipped 不混入常规质量均值，同时列出总题数、各原因和有效分母。停用的阶段无分数。

## 对照流程

在仓库根目录用 Bash 运行。临时工作区用固定向量、持久化 Chroma 和单路 Dense。两次运行复用同一份[样例](../examples/cases.jsonl)和已发布快照，只把上下文预算改为 32 Token。

```bash
set -eu
root=$PWD
uv sync --locked
work=$(mktemp -d)
cd "$work"
hub="$root/.venv/bin/knowledge-hub"
"$hub" init
sed -i 's/provider: memory/provider: chroma/' config.yaml
"$hub" ingest "$root/examples/corpus" --collection demo
args=(evaluate --dataset "$root/examples/cases.jsonl" --manifest "$root/examples/manifest.json" --collection demo)
"$hub" "${args[@]}" --variant-id control > base.json
MKH__RETRIEVAL__CONTEXT__MAX_TOKENS=32 "$hub" "${args[@]}" --variant-id short \
  --baseline base.json --variable retrieval.context.max_tokens > short.json
python3 - <<'PY'
import json
report = json.load(open("short.json"))
print(report["comparison"]["metrics"]["custom.context.evidence.hit_rate"])
PY
```

- 集合默认 `default`，直接标注文档版本时可省略 `--manifest`。保留 Trace 采集。默认每题独立纯检索，`--retry` 只对可重试错误再试一次。按运行、变体和 `cases` 中的题号定位，`attempts` 保留每次根 ID，只有最后一次计入指标。题号和变体请使用不含敏感信息的短标识。
- [启用 Agent](07-agent-runtime.md#启用有界问答)后，`evaluate` 会调用已配置的生成模型。标注只在评分时使用。对有有效证据标注的正例，`cases` 中的 `agent_coverage` 分别给出首轮覆盖 `initial`、合并可见区间后的覆盖 `final` 及两者之差 `delta`，单位均为比例。召回、融合与重排展示首轮，`context` 使用最终可见的证据并集。预算按轮生效，`tokens_used` 累计两轮上下文用量。补检属于同一根请求，两轮候选和最终引用可按根 ID 回查。
- 报告可直接作为下一轮 `--baseline`。用 `--variable` 声明一个配置叶字段，支持 `retrieval`、`active`、`evaluation` 下的路径，列表下标从 0 开始。阶段 Top-K 与记录配置矛盾的 Baseline 会被拒绝。其余配置、重试策略、快照、构建、向量空间、稀疏索引、组件或指标版本不同，见 `comparison.incompatible`。由声明变量直接引起的组件变化（如启用重排）允许比较。数据集哈希变化时按题核对请求和解析后的标注，差异见 `excluded`。Git 修订仅供追溯。
- 按 `cutoffs` 核对各阶段 Top-K，另查 `max_tokens` 和每题的 `tokens_used`、`truncated`。分阶段有效分数见 `metrics` 的 `case_values`。`issues` 保留同一行的多条诊断，总题数和异常计数按输入行统计。对照 `comparison.baseline_issues`、`comparison.current_issues`、`quality_exclusions`、`new_failures` 和各指标的 `baseline_only`、`current_only` 核对分母。无共同有效样本时差值为 null。
- 各指标按退化、改善、无变化排序。差值是当前减基线，比例用百分点（pp），耗时用毫秒。用 `baseline_trace_id`、`trace_id`，以及原报告中 `cases` → 题号 → `stages` → 阶段 → `hits` → `chunks` 的 `chunk_id` 分别[回查排名与可见区间](10-observability.md#按-id-复盘)。淘汰记录只解释证据在哪一步消失。真实模型的 CI 质量门槛暂缓。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
