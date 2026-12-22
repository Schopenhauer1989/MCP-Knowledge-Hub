# 02: M6-02　从概览查看运行状况与外部组件的历史指标

**What to build:** 用户能在 Overview 选择时间窗口、定位近期失败，并在 Components 了解当前组件能力。插件升级或卸载后，历史指标仍保留当时的含义。

**Blocked by:** M4-01、M0-03

Status: ready-for-agent

Progress: completed

Commits: 09b6b89666df623fbd9fb19ac7db40e79d2cf837,2103cf392c824e1ea7720ef8534b4ee822cb36ae,74138b2450e06122c6dc568a32798c2cead70169

Verification: docs/verification/M6-02.md

[原任务与模块规格 10、11](../../../planning/tasks/M6-release.md#m6-02)　｜　**设计决策**　[R39](../../../planning/decision-record.md#r39)、[R41](../../../planning/decision-record.md#r41)、[R42](../../../planning/decision-record.md#r42)、[R43](../../../planning/decision-record.md#r43)、[R49](../../../planning/decision-record.md#r49)、[R50](../../../planning/decision-record.md#r50)　｜　**验收场景**　[AC16 后台与管理](../../../planning/acceptance-criteria.md)

**范围**　用固定 OpenAPI 样本驱动 React、TypeScript 和 Vite 页面，形成 [M6-03](03-document-ingestion.md#验收条件) 与 [M6-04](04-playground-traces.md#验收条件) 可复用的展示和轮询行为。AC16 的真实插件与管理操作由 [M6-05](05-evaluation-integration.md#验收条件) 联验。

## 测试边界

用户已确认（2026-12-23）

- 通过契约样本生成的客户端类型、浏览器可见内容、导航目标及请求记录，检查窗口筛选、只读发现、历史快照、安全回退和轮询。排除真实服务联调和前端内部状态。

## 验收条件

- [x] 固定字段由 OpenAPI 样本生成类型，扩展值按运行时 Schema 校验。Overview 按时间窗口显示请求量、成功率、P50/P95/P99、组件状态和近期失败，能跳转到对应 Trace。空样本和缺失统计明确显示不可用。
- [x] Components 按 Registry 描述只读展示名称、能力、状态、参数摘要和版本。仅改变外部插件样本即可显示新字段，缺少可选组件不影响其他卡片。
- [x] 用展示描述将 0.87 显示为 87%，同时自动显示整数 128。移除描述后仍能读到两个原始值。更换描述版本或卸载插件后，历史记录按原快照显示值与单位。
- [x] 将脚本、HTML 和未知展示提示放入标签或字段。页面只使用内置渲染器，危险内容不执行，不加载插件模块。未知对象可折叠、长数组可分页，单个字段异常不阻断同页内容。
- [x] 概览可定期更新，浏览器隐藏时停止轮询，恢复可见后继续。接口失败时显示上次成功时间和重试入口，重试成功后更新对应窗口。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。
