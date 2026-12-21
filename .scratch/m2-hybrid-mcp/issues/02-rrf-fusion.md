# 02: M2-02　实现 RRF 排序融合

**What to build:** 将同一快照的多路候选按 Chunk ID 融合，保留可复盘的排名与贡献。

**Blocked by:** M0-03

Status: ready-for-agent

Progress: completed

Commits: ce1959a,4b6a5bf

Verification: docs/verification/M2-02.md

[原任务、规格与决策](../../../planning/tasks/M2-hybrid-mcp.md#m2-02) · AC05 的排序部分。并发、过滤与降级归 M2-03，重排归 M2-04。

## 测试边界

用户已确认（2026-12-21）

- 通过公开的 `fuse(routes, limit)` 和配置入口检查 A/B 与 B/C 融合后 B 居首、逐路原排名和贡献、重复项、单路及空输入、稳定并列、可配置常数与合并后截断。排除检索后端、并发过滤、重排及内部实现。

## 验收条件

- [x] A/B 与 B/C 融合后 B 居首，每个 Chunk 只出现一次，可查各命中路线的原排名、融合贡献和总分。
- [x] 同路重复只取最佳排名，单路、空输入及并列结果符合规格。
- [x] 按配置应用排名常数和融合上限，先累加再截断。
- [x] 留存可复现的命令、环境、结果和已知限制。

## Comments
