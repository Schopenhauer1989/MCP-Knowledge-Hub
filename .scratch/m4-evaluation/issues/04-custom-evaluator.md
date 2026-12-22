# 04: M4-04　用 Custom 评估器分阶段计算检索质量和延迟

**What to build:** 评估者能对同一批固定结果逐阶段复算命中、证据覆盖和延迟，并从每项指标看到可用样本数、缺失原因与优劣方向。

**Blocked by:** M4-03

Status: ready-for-agent

Progress: completed

Commits: fafa4fc6bad357f6d3e48664818299c8b531469b,b682eaf6fc15e63d71937be72411188ce6e3be2e

Verification: docs/verification/M4-04.md

[原任务与模块规格 09](../../../planning/tasks/M4-evaluation.md#m4-04)　｜　**设计决策**　[R32](../../../planning/decision-record.md#r32)、[R33](../../../planning/decision-record.md#r33)、[R34](../../../planning/decision-record.md#r34)　｜　**验收场景**　[AC13 评分隔离](../../../planning/acceptance-criteria.md)

**范围**　与 [M4-03](03-dataset-isolation.md) 联验 AC13。以只读阶段样本验证评分，无需等待 M4-02。实际批跑和退化回查由 [M4-05 联验](05-baseline-comparison.md#验收条件)。

## 测试边界

用户已确认（2026-12-22）

- 通过 `BaseEvaluator`、固定 `EvaluationBatch`、扩展替身与返回的指标字典，检查分阶段评分、有效分母、缺失处理和延迟。排除真实 Ragas、DeepEval 接入和模型质量门槛。

## 验收条件

- [x] Custom 与 Ragas、DeepEval、用户插件的契约替身经同一协议声明必需字段和支持阶段，读取只读批次。指标键带命名空间，冲突时报配置错误。未启用的适配器不初始化、不产生调用，缺少可选框架仍可评分。
- [x] 对[微型样例](../../../examples/README.md)的预设预测运行 Custom，逐题分类、有效分母和全部聚合值与 [expected.json](../../../examples/expected.json) 一致。另加入过期版本、重复 ID 与标注哨兵，核对运行前诊断、实际检索请求无标注、无效题不污染分母。
- [x] 分别计算召回各路、融合、重排和最终上下文的指标，文档、Chunk、证据分开报告。仅合并同版实际可见区间，重叠只算一次，空隙、异版与截掉的部分不计入覆盖。默认阈值为 1，变更时可追溯。
- [x] 核对 Hit、Full、Partial、Miss、宏 Recall、连续覆盖率和 MRR。用分段命中验证 MRR 取首个使任一目标达标的排名前缀，未命中为零。Precision 和 nDCG 分别要求可比候选标注和分级相关性。
- [x] 每项返回值、单位、优劣方向、阶段、状态和 `n_valid`。缺参考或无有效样本为 `skipped` 并附原因，停用阶段无分数。无答案题仅在有回答判定时另计拒答与错误作答。按总题数分别列出过期、降级、跳过和执行失败，严格模式下不将其混入正例均值。
- [x] 对已知耗时序列按升序第 `ceil(0.99 × n)` 项复核 P99，列明样本量、缓存、预热和并发条件，超时与错误独立计数。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。
