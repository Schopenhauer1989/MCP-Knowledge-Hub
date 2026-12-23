# 08: M6-08　用可选导航指南复测 Codex 两套配置的两种传输

**What to build:** 用户可按客户端配置示例接入已安装的服务，自行选择是否安装独立指南。两种情况下都能查询样例、回读两份原文并核对检索记录。

**Blocked by:** M6-07

Status: ready-for-agent

Progress: completed

Commits: d277034,51243a3,25e1fc0,f5ea13b,b568cd9

Verification: docs/verification/M6-08.md

[原任务与模块规格 08、15](../../../planning/tasks/M6-release.md#m6-08)　｜　**设计决策**　[R04](../../../planning/decision-record.md#r04)、[R22](../../../planning/decision-record.md#r22)、[R23](../../../planning/decision-record.md#r23)、[R30](../../../planning/decision-record.md#r30)　｜　**验收场景**　[AC19 发行审核](../../../planning/acceptance-criteria.md)

**范围**　以 [M6-07](07-clean-install.md#验收条件) 的安装产物为准。同一份双文档任务验证指南是否可选，四格分别保留有无指南的结果。M2 记录仅供对照。由 [M6-09](09-release-candidate.md#验收条件) 核对 AC19 的实测证据与支持声明。

## 测试边界

用户已确认（2026-12-23）

- 通过 [R30](../../../planning/decision-record.md#r30) 两套配置下真实 Codex 的连接、工具发现、Stdio 与 Streamable HTTP 调用、原文回读及 CLI 或 Dashboard 的 Trace，检查有无指南与关闭 Agent 时的结果。排除 Pi、服务端加载指南和以替身代替客户端实测。

## 验收条件

- [x] 提供一份面向使用者的独立 SKILL.md，覆盖安装与 doctor、Profile、导入与同步预览、MCP 接入、检索回读、Trace、评估和排障。由客户端选用，服务与 Python 运行包均不安装、发现、注册或执行该指南。
- [x] 提供两套客户端配置示例，同一客户端的两种传输使用不同别名，HTTP 对应实际回环地址，示例不含令牌，不覆盖用户配置。按所测版本核对安装与移除指南的步骤。
- [x] 在独立环境对 Codex 配置 A、B 各测 Stdio 与 Streamable HTTP。每格先无指南，再装指南重复。逐轮记录构建、客户端版本、日期、连接、工具发现、查询、原文回读、Trace ID 与关闭 Agent 后的结果，留存四格共八轮实测证据。
- [x] 每轮通过 CLI 准备样例，关闭项目端生成和 Agent，默认仅发现七个只读工具。外部客户端分别查出超时最多重试两次、连续三次探测失败触发告警，回读两份对应原文及区间。核对根 Trace，服务内 Agent 事件为零。
- [x] 另问样例未提供的值班电话，分别记录检索结果与客户端是否正确使用证据。补测超时、零命中、失效引用和集合越权，区分错误、空结果与拒绝，确认不会借只读入口执行导入或删除。
- [x] 把各轮结果和证据关联到[客户端验收记录](../../../planning/acceptance-criteria.md#客户端验收记录)。连接成功与完成查证分别记录，未跑标待测、失败记明原因，不能以 M2 结果或另一格成功补齐。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。

## Comments

2026-12-23　[实测与复现步骤](../../../docs/verification/M6-08-clients.md)。Codex 两种传输有无指南均完成查证和故障补测。Claude Code 四轮均连接并发现七个只读工具，但 OAuth 登录过期、刷新失败，未发生工具调用。待有效登录后用同一候选包重跑 Claude Code 四轮及补测，核对原文、区间和客户端调用对应的根 Trace。若候选包变更，需按新构建复测。AC19 仍未通过。

2026-12-23　用户确认按 [R30 临时决定](../../../planning/decision-record.md#r30) 调整客户端范围，解除上述阻塞。保留同一构建的 Codex 四轮为 A，B 另建项目和配置重跑，逐轮核对根 Trace。

2026-12-23　[八轮实测](../../../docs/verification/M6-08-clients.md#codex)均完成查证和补测，48 条根 Trace 互不重复。已更新[客户端验收记录](../../../planning/acceptance-criteria.md#客户端验收记录)。AC19 的候选包与支持声明联验留给 M6-09。
