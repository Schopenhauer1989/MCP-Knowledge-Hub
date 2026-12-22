# 03: M3-03　按实例能力切换 DeepSeek 与 Ollama

**What to build:** 同一生成调用可选择 DeepSeek 或本地 Ollama。操作者能看到当前模型支持的能力、缺失的用量与中断结果。

**Blocked by:** M0-03

Status: ready-for-agent

Progress: completed

Commits: 961c34b

Verification: docs/verification/M3-03.md

[原任务与模块规格 02、03](../../../planning/tasks/M3-reliability.md#m3-03)　｜　**设计决策**　[R05](../../../planning/decision-record.md#r05)　｜　**验收场景**　[AC09 Provider](../../../planning/acceptance-criteria.md)

**范围**　以规格 03 的请求和响应为准，复用兼容的协议行为，无需等待 M3-02。真实连接汇总归 M3-05。

## 测试边界

用户已确认（2026-12-22）

- 通过配置入口、`generate`、`capabilities` 与端点 Fixture 核对实例能力、用量缺失、断连和取消。排除自动回退到云端的功能与模型质量评价。

## 验收条件

- [x] 同一请求只改配置即可发往选中的 DeepSeek 或 Ollama 端点。选择本地服务无需云端凭据，本地服务断连时不转发到云端。
- [x] 按模型实例报告能力。缺少必需能力时在发请求前指出配置问题，可选能力仅按显式策略降级且原因可见。
- [x] 两种响应映射到同一 DTO，文本、工具调用、结束原因和请求标识可核对。分别验证已报告用量和缺少用量，后者为 `null`，不能填零。
- [x] 用离线样本覆盖分块流、断连、超时、取消和服务错误。取消后停止等待，不把残缺结果记作成功，错误可按阶段和 `trace_id` 追查且已脱敏。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。

## Comments
