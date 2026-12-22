# 04: M6-04　从 Playground 追到候选首次淘汰阶段与同版原文

**What to build:** 用户运行检索或可选问答后，可以沿根 Trace 查看候选排名变化，找出目标片段为何没进入最终上下文，并核对当时可见的证据。

**Blocked by:** M6-02、M4-02

Status: ready-for-agent

Progress: completed

Commits: c4281c1b852b982869373e4cab9dbfa1f9941da5,09592829a0c3b89577327c6ed8af735fa4752d0a,5f25adbd656beb50c3328841fc0dba33ebae6b0a

Verification: docs/verification/M6-04.md

[原任务与模块规格 06、10、11](../../../planning/tasks/M6-release.md#m6-04)　｜　**设计决策**　[R39](../../../planning/decision-record.md#r39)、[R40](../../../planning/decision-record.md#r40)、[R41](../../../planning/decision-record.md#r41)　｜　**验收场景**　[AC17 界面复盘](../../../planning/acceptance-criteria.md)

**范围**　使用 [M6-02](02-overview-components.md#验收条件) 的页面能力和 M4-02 的固定候选轨迹独立演示。原文用契约样本回读，无需等待文档页。由 [M6-05](05-evaluation-integration.md#验收条件) 执行 AC17 真实评估、Trace 与原文联验。

## 测试边界

用户已确认（2026-12-23）

- 通过 Playground、Traces、样本响应及浏览器请求记录，检查请求选项、排名、淘汰、同版回读、失效提示与轮询。排除重新计算排序和真实服务联调。

## 验收条件

- [x] 选择集合、Top-K、硬过滤和重排后核对请求。检索与可选问答分开，关闭问答仍能搜索。零命中、降级和执行失败有不同提示，结果可按根 ID 进入本次 Trace。
- [x] 从时间瀑布、分数分布和排名表对照各路召回、融合、重排与上下文。令融合第一的候选在重排后跌出 Top-K，能定位首次淘汰阶段及原因。未召回的分数留空，未执行的阶段不虚构排名。
- [x] 若问答发生补检，能在同一根 Trace 下区分两轮检索及各自候选。点击被淘汰行可查看原块，点击上下文引用只显示实际可见区间，重叠合并和预算截断均可解释。
- [x] 按样本模拟无权访问或旧版本已清理，显示“原文不可用”，保留允许查看的历史结构，不改读当前版本。
- [x] 从活动列表进入历史详情、任务终态或隐藏页面后，相关轮询停止。回到可见的活动列表才恢复刷新，失败时可重试。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。
