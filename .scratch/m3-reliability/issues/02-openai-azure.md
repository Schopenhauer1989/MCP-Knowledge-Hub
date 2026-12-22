# 02: M3-02　按别名切换 OpenAI 与 Azure OpenAI

**What to build:** 调用方使用同一生成请求，通过配置选择 OpenAI 模型或 Azure OpenAI 部署，统一读取生成结果和故障信息。

**Blocked by:** M0-03

Status: ready-for-agent

Progress: completed

Commits: d217ff8,a1aeb89

Verification: docs/verification/M3-02.md

[原任务与模块规格 02、03](../../../planning/tasks/M3-reliability.md#m3-02)　｜　**设计决策**　[R05](../../../planning/decision-record.md#r05)　｜　**验收场景**　[AC09 Provider](../../../planning/acceptance-criteria.md)

**范围**　负责 AC09 的两个生成后端。与 M3-03 遵循同一公开契约，两张工单可并行。四方联验归 M3-05。

## 测试边界

用户已确认（2026-12-22）

- 通过配置入口、`generate`、`capabilities`、脱敏 HTTP Fixture 和单列的 Live 结果检查部署映射、流中断和错误。排除 SDK 内部和回答策略。

## 验收条件

- [x] 对同一组消息仅切换实例别名和模型参数。脱敏请求能区分 OpenAI 模型与 Azure deployment，端点、认证和参数映射由适配器处理。未启用的实例无需凭据，也不接收请求。
- [x] 按实例声明的能力验证普通响应与分块流。统一 DTO 保留文本、工具调用、用量、结束原因及供应商请求 ID，未知用量为 `null`，上层不接收 SDK 对象。
- [x] 用断网 Fixture 分别触发流中断、429、超时和取消。中断不记作完整成功，错误含代码、阶段、可重试性、安全消息及 `trace_id`，遵守上层总预算，输出不泄露凭据。
- [x] 按[模型验收记录](../../../planning/acceptance-criteria.md#模型验收记录)另跑两个服务的 Live 清单，仅在显式配置服务和预算后调用。记录部署或模型、日期、能力、用例、结果和错误类别，未跑项保留未验证。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。

## Comments
