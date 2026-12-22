# 04: M3-04　切换向量编码器与重排器

**What to build:** 操作者能单独替换 Embedding 或 Reranker，在检索时识别旧索引不兼容或模型返回无效排序的情况。

**Blocked by:** M3-02、M2-04

Status: ready-for-agent

Progress: completed

Commits: 6fda316,8847af0,035dacf,d92bc86

Verification: docs/verification/M3-04.md

[原任务与模块规格 03、06](../../../planning/tasks/M3-reliability.md#m3-04)　｜　**设计决策**　[R08](../../../planning/decision-record.md#r08)　｜　**验收场景**　[AC09 Provider](../../../planning/acceptance-criteria.md)

**范围**　两类替换分别验收，共同交付可配置的检索路径。M3-05 用这两组实现联验完整矩阵。

## 测试边界

用户已确认（2026-12-22）

- 通过 `embed_documents`、`embed_query`、`rerank` 和 `search` 核对向量空间兼容性、重建提示、候选身份、排名和降级。排除模型内部与全矩阵联验。

## 验收条件

- [x] 用相同文档和查询分别选择本地 BGE 与远端 Embedding API。核对文档向量与输入一一对应、维度正确、查询与建库空间一致，异常响应不能写入可用索引。
- [x] 用新向量空间查询旧索引时拒绝混用并提示重建，重建后可检索。仅更换生成模型或重排器时，原本兼容的向量索引仍可用。
- [x] 在相同融合候选上按配置切换 Cross-Encoder 和 LLM 重排。仅启用 LLM 重排时无需开启回答生成或 Agent。有效排列先核对输入 ID，再应用条数上限，保留前后排名和耗时。
- [x] 分别注入缺项、重复和伪造 ID。严格策略报错，允许回退时保留融合顺序并在检索结果中标记 `degraded` 和原因。无效排列不能产生新证据，关闭重排不计作有效实现。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。

## Comments
