# 04: M7-04　编写三语 README 与可复现示例

Status: ready-for-agent

Progress: completed

Commits: ea3a4918b141c9207f94b1562753fcf0f9bad48e

Verification: docs/verification/M7-04.md

**Blocked by:** M6-09

[用户引导与国际化规格](../spec.md) · [任务与决策](../../../planning/tasks/M7-onboarding-i18n.md#m7-04)

按两种首次体验组织安装、个人库和 Codex 接入指南。

## 测试边界

用户已确认（2026-12-23）

- 通过三份 README 的链接、命令、输出及重启后的检索与回读检查可执行性和持久化。排除跨语言检索质量评估和未经验证的客户端兼容性。

## 验收条件

- [x] 三份首页互链，定位、功能和限制一致。分别列出源码、Docker 与 wheel 的前提和操作，区分已验证平台和未测环境。
- [x] 按 Quick Start 运行内置 Demo，能核实两条中文原文和 Trace。按 Full Experience 能在正确工作区打开 Dashboard。
- [x] 每种语言用同语言的小文档和查询实际导入、搜索并回读，重启仍可复查。说明如何更新、预览同步和识别删除影响。
- [x] 提供 Codex 配置与查证示例、可选模型与 Agent 配置入口、评估说明、数据与隐私边界和常见问题。在开发入口迁移前保留现有链接目标。
