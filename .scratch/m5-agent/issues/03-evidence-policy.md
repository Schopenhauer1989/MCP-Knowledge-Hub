# 03: M5-03　按证据缺口选择部分作答、严格拒答或展示冲突

**What to build:** 给定问题和可见证据，调用方能获知哪些方面有依据、哪些仍缺失、哪些来源冲突，并依据策略决定可回答的范围。

**Blocked by:** M4-04、M3-02

Status: ready-for-agent

Progress: completed

Commits: 3251b55ddd0c700569374e4c7c4bbd2e20d1453e,fbd7c912626892f55cb4b3bb53021b63283a4d11,aa5d1b0473b5a922bf2c49c70f0a03a1da4cd332,31d31c066c948b7b810520a53a96d986aa4b66c4

Verification: docs/verification/M5-03.md

[原任务与模块规格 07、09](../../../planning/tasks/M5-agent.md#m5-03)　｜　**设计决策**　[R20](../../../planning/decision-record.md#r20)、[R21](../../../planning/decision-record.md#r21)　｜　**验收场景**　[AC15 问答](../../../planning/acceptance-criteria.md)

**范围**　使用固定证据和语义判定替身即可验证，不依赖 M5-01 或 M5-02 的运行结果。补检后重新判定、实际回答与覆盖对照由 [M5-04 联验](04-bounded-ask.md#验收条件)。

## 测试边界

用户已确认（2026-12-23）

- 通过公开证据判定结果、固定规则样本、语义替身和 `BaseEvaluator` 评分结果，检查五种回答状态、支持证据、缺口和异常降级。排除真实模型评分与实际补检。

## 验收条件

- [x] 先检查空结果及问题显式指定的对象、文档和时间约束。规则足以判断时不调用语义模型。对高分但无关的片段不能只凭分数判充分。
- [x] 需要语义判断时校验 `LLMAssessor` 返回的 `sufficient`、`missing_aspects`、`evidence_ids` 和 `suggested_query`。只接受本次可见的证据 ID，改写建议只针对已识别的缺口。分别注入坏 JSON、错误结构、未见或越权 ID，保留降级标记，按可信规则保守判断，不默认充分。
- [x] 充分时返回 `complete` 和支持证据。缺一项时默认 `partial` 只允许有据部分并列出缺口，切到 `strict` 返回 `insufficient`。无可支持内容时两种策略均停止推断。
- [x] 证据相互矛盾时返回 `conflicting` 并列出冲突来源。无法继续的工具、模型或服务故障返回 `error` 和诊断标识，区别于可降级的语义判定异常。
- [x] 固定无答案样本经评估器分别验证正确拒答和错误作答。无答案题不进入正例分母，缺少回答判定时跳过相应统计。评分标注不进入判定请求。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。
