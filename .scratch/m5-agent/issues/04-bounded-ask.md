# 04: M5-04　按缺口最多补检一次并验证问答可独立关闭

**What to build:** 调用方能显式启用问答，按证据缺口补查一次，用一个根 ID 回查回答依据和停止原因。维护者可以比较补检前后的证据覆盖，并验证移除 Agent 后仍能导入、检索和单次生成。

**Blocked by:** M5-01、M5-02、M5-03、M4-05

Status: ready-for-agent

Progress: completed

Commits: 6ec3d521e43d163b2dea07d8bae2711ac9fd75a0

Verification: docs/verification/M5-04.md

[原任务与模块规格 07、08、10](../../../planning/tasks/M5-agent.md#m5-04)　｜　**设计决策**　[R03](../../../planning/decision-record.md#r03)、[R24](../../../planning/decision-record.md#r24)、[R28](../../../planning/decision-record.md#r28)　｜　**验收场景**　[AC15 问答](../../../planning/acceptance-criteria.md)

**范围**　负责 AC15 联验。复用 [M5-01](01-basic-rag.md) 的引用校验、[M5-02](02-readonly-tool-loop.md) 的工具预算、[M5-03](03-evidence-policy.md) 的回答策略和 [M4-05](../../m4-evaluation/issues/05-baseline-comparison.md) 的逐题报告。交付后供 M6-01 复用。

## 测试边界

用户已确认（2026-12-23）

- 通过 Stdio 工具发现和调用、CLI 导入与检索、Basic RAG 应用入口，检查开关、调用次数、停止策略、引用回读和移除可选组后的行为。排除 M6 的 HTTP、界面和真实客户端矩阵。
- 通过根 Trace 查询、逐题评估报告与公开调用记录，检查跨轮权限、快照、取消、补检前后覆盖、观测故障和脱敏。排除私有状态与存储布局。

## 验收条件

- [x] 默认只列七个只读工具。仅在 Agent 已启用且 `mcp.expose_ask` 明确允许时，Stdio 客户端才能发现和调用 `ask_knowledge`。任一条件缺失时直接点名调用也不能执行。开启 Agent 却关闭生成时，配置检查指出修复方式。
- [x] 用同一问题依次验证纯检索、Basic RAG 和 Agentic RAG。`search_knowledge` 始终直达检索。关闭 Agent 时无 Agent 事件。移除 Agent 可选组后，CLI `ingest`、`search` 和 MCP 检索仍可用，配置生成模型后 Basic RAG 仍能单次作答。
- [x] 首次证据充分时直接作答。缺一项且有预算时只针对缺口改写，最多补检一次，合并原始证据后重新判断。无新信息的重复改写提前停止，无效工具或请求重放不能增加额度。每次请求含首次在内最多检索两次，退出原因可查。
- [x] 补齐时返回 `complete`。仍缺一项时核对默认部分作答和 `strict` 拒答，冲突时展示双方来源，无答案时停止推断。核对回答、状态、缺口、引用和根 `trace_id`，每条有效引用均可回读到最终可见的同版原文。
- [x] 在两轮间分别改变活动快照、撤销集合权限或取消请求。补检沿用原快照和硬过滤，不扩大授权。原版不可用时明确报告，不能改读新版。撤权后不交付受限内容，取消后不再发起工具或模型调用，终态可查。
- [x] 从响应的根 `trace_id` 回查两轮各自的 `pipeline_trace_id`、`parent_run_id`、`attempt` 与 `variant_id`，可区分候选、缺口、改写摘要、预算、引用及停止原因。外部响应不附完整 Trace。
- [x] 在固定快照上用含重叠和截断的证据逐题核算首次与补检后覆盖及差值。仅按同版可见区间并集计分，重复片段不增分，截掉的部分不计入。分别构造补齐缺口和仅重复命中的样本，前者覆盖提高，后者差值为零。对照两轮 Trace 与最终引用，标注不进入改写或工具请求。
- [x] 让观测订阅者失败，业务回答与正常采集时一致，故障可诊断且 Trace 标为 `incomplete`。在工具参数和错误提示中放入合成秘密，核对响应、事件、持久记录和启用的导出不泄露哨兵，默认记录不含正文、完整回答或 Prompt。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。
