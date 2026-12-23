# M4 · 评估与排障

[里程碑目标](../milestones.md) · [开发首页](../../DEVELOPMENT.md) · [并行依赖](../dependency-map.md) · [验收矩阵](../acceptance-criteria.md)

## M4-01

**持久化 Trace 与 Schema**　观测 · 完整首版 · 第 5 批 · [通过](../../docs/verification/M4-01.md)

**前置**　[M0-04](../tasks/M0-foundation.md#m0-04)、[M1-04](../tasks/M1-first-rag.md#m1-04)

**输入**　一次成功、一次失败均产生配对事件。两个存储遵循同一检索边界，工作区只允许一位写者。

**实现**　提供 SQLite 分页、Schema 快照、JSONL 导出与过期清理。

- [x] 交付 按 run、trace、状态和组件稳定查询。
- [x] 验收 导出前检查敏感哨兵值，清理后旧 Trace 仍能显示允许的元数据。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[10 · 双链路追踪与数据保护](../../docs/10-observability.md) · [12 · 持久化、发布与故障恢复](../../docs/12-storage.md)

**决策**　[R37](../decision-record.md#r37)、[R43](../decision-record.md#r43)

**直接后续**　[M4-02](../tasks/M4-evaluation.md#m4-02)、[M6-02](../tasks/M6-release.md#m6-02)

## M4-02

**采集完整候选轨迹**　观测 · 完整首版 · 第 10 批 · [通过](../../docs/verification/M4-02.md)

**前置**　[M4-01](../tasks/M4-evaluation.md#m4-01)、[M2-05](../tasks/M2-hybrid-mcp.md#m2-05)、[M3-09](../tasks/M3-reliability.md#m3-09)

**输入**　按 run、trace、状态和组件稳定查询。分别返回 RetrievalResult 与 ContextResult。恢复命令与任务状态可查询。

**实现**　补齐各阶段数量、分布、时间、排名、淘汰和发布终态。

- [x] 交付 从单请求能追到候选从何而来及首次消失位置。
- [x] 验收 使用受控重排数据，查到跌出 Top-K 的片段，跳过和失败文档有原因。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[06 · 多路召回与上下文构建](../../docs/06-retrieval.md) · [10 · 双链路追踪与数据保护](../../docs/10-observability.md)

**决策**　[R38](../decision-record.md#r38)、[R40](../decision-record.md#r40)

**直接后续**　[M4-05](../tasks/M4-evaluation.md#m4-05)、[M6-04](../tasks/M6-release.md#m6-04)

## M4-03

**加载评估集并隔离标注**　评估 · 完整首版 · 第 5 批 · [通过](../../docs/verification/M4-03.md)

**前置**　[M0-03](../tasks/M0-foundation.md#m0-03)、[M1-02](../tasks/M1-first-rag.md#m1-02)

**输入**　外部 fixture 仅用配置加入并在阶段列表中执行。返回带区间与标题路径的 Chunk Set。

**实现**　校验 JSONL，支持文档、Chunk、证据及无答案，导出未标注的查询。

- [x] 交付 测试输入与标注分开且有版本映射。
- [x] 验收 检查故意写入的答案标记未进入检索请求，过期或越界标注列出原因。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[04 · 数据模型与证据坐标](../../docs/04-data-models.md) · [09 · 检索评估与回归比较](../../docs/09-evaluation.md)

**决策**　[R31](../decision-record.md#r31)、[R34](../decision-record.md#r34)

**直接后续**　[M4-04](../tasks/M4-evaluation.md#m4-04)

## M4-04

**实现标准 Evaluator 和工程指标**　评估 · 完整首版 · 第 6 批 · [通过](../../docs/verification/M4-04.md)

**前置**　[M4-03](../tasks/M4-evaluation.md#m4-03)

**输入**　测试输入与标注分开且有版本映射。

**实现**　实现协议、自定义评分、区间并集、分阶段结果与延迟统计。

- [x] 交付 统一指标字典与扩展接口测试。
- [x] 验收 微型样本得出约定值，缺少参考字段时 skipped，单位、方向、有效分母齐全。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[09 · 检索评估与回归比较](../../docs/09-evaluation.md)

**决策**　[R32](../decision-record.md#r32)、[R33](../decision-record.md#r33)、[R34](../decision-record.md#r34)

**直接后续**　[M4-05](../tasks/M4-evaluation.md#m4-05)、[M5-03](../tasks/M5-agent.md#m5-03)

## M4-05

**执行与比较评估结果**　评估 · 完整首版 · 第 11 批 · [通过](../../docs/verification/M4-05.md)

**前置**　[M4-02](../tasks/M4-evaluation.md#m4-02)、[M4-04](../tasks/M4-evaluation.md#m4-04)

**输入**　从单请求能追到候选从何而来及首次消失位置。统一指标字典与扩展接口测试。

**实现**　CLI 批跑、逐题结果、版本摘要、Baseline 差异与退化 Trace。

- [x] 交付 两份报告可比较，差异条件被标注。
- [x] 验收 构造一改善一退化，逐题定位，分母不同比较列出不相交案例。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[09 · 检索评估与回归比较](../../docs/09-evaluation.md) · [10 · 双链路追踪与数据保护](../../docs/10-observability.md)

**决策**　[R35](../decision-record.md#r35)

**直接后续**　[M5-04](../tasks/M5-agent.md#m5-04)、[M6-01](../tasks/M6-release.md#m6-01)、[M6-06](../tasks/M6-release.md#m6-06)
