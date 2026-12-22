# 01: M4-01　重启后查询 Trace 并安全导出历史记录

**What to build:** 维护者能按批次、请求、状态和组件找回执行记录，即使插件已升级或卸载，也能按当时的 Schema 解读历史值，并只导出获准保留的信息。

**Blocked by:** M0-04、M1-04

Status: ready-for-agent

Progress: completed

Commits: adf039f98713049e52ca02da302963b20038fde9,73719ab4cd0efe7502659bb8ba792fc951712373

Verification: docs/verification/M4-01.md

[原任务与模块规格 10、12](../../../planning/tasks/M4-evaluation.md#m4-01)　｜　**设计决策**　[R37](../../../planning/decision-record.md#r37)、[R43](../../../planning/decision-record.md#r43)　｜　**验收场景**　[AC12 双链路](../../../planning/acceptance-criteria.md)

**范围**　用已有成功、失败和中断事件独立验收。双链路采集、恢复发布和旧引用回读由 [M4-02 联验](02-trace-replay.md#验收条件)。

## 测试边界

用户已确认（2026-12-22）

- 通过 `trace show`、本地分页查询、JSONL 导出和清理入口，检查重启后的记录、历史字段含义、缺失状态与脱敏。排除 SQLite 内部表结构和前端渲染。

## 验收条件

- [x] 在同一工作区写入多批事件，其中几条时间戳相同，重启后从 SQLite 查询。按 `run_id`、`trace_id`、状态、组件和时间筛选，固定数据翻页无重漏。关闭可选 JSONL 日志仍能按 ID 回查。
- [x] 重复投递同一 `event_id` 不产生重复事件。按 `seq` 读出父子 Span 和最新根终态，区分 `not_found` 与 `incomplete`。中断写入或观测故障可诊断，业务结果和发布状态不受影响。
- [x] 更换或卸载组件后，旧记录仍能给出当时的组件版本、展示 Schema、字段值和单位。缺描述或遇到未知类型时保留安全通用值，无需加载插件或执行其内容。
- [x] 用合成密钥、鉴权头、令牌和正文哨兵检查持久记录、可选日志和显式 JSONL 导出。落库、写文件和导出前均脱敏，默认不存原文、完整查询、Prompt 或回答。
- [x] 调整保留期并触发清理，过期详情不可再取，未过期记录仍可查。删除内容时一并清理关联内容快照和可识别摘要，旧 Trace 仅保留允许的结构和元数据。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。
