# M2 · Stdio 首次试用

用 Codex 经 Stdio 核对两份原文，项目端不使用生成模型。

**7 项任务**　[开发首页](../../README.md) · [并行依赖](../dependency-map.md) · [验收矩阵](../acceptance-criteria.md)

## M2-01

**建立稀疏检索路径**　检索 · 首批试用 · 第 5 批 · [通过](../../docs/verification/M2-01.md)

**前置**　[M1-02](../tasks/M1-first-rag.md#m1-02)、[M1-04](../tasks/M1-first-rag.md#m1-04)

**输入**　返回带区间与标题路径的 Chunk Set。两个存储遵循同一检索边界，工作区只允许一位写者。

**实现**　实现 BM25、英语标识符和 CJK 混合分词，可选中日分词插件。

- [x] 交付 构建可持久化稀疏索引及分词配置指纹。
- [x] 验收 中日英和代码标识符用例通过，切换分词器后拒用旧索引。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[05 · 文档摄取与增量同步](../../docs/05-ingestion.md) · [06 · 多路召回与上下文构建](../../docs/06-retrieval.md)

**决策**　[R01](../decision-record.md#r01)、[R10](../decision-record.md#r10)

**直接后续**　[M2-03](../tasks/M2-hybrid-mcp.md#m2-03)、[M3-06](../tasks/M3-reliability.md#m3-06)

## M2-02

**实现 RRF 排序融合**　检索 · 首批试用 · 第 4 批 · [通过](../../docs/verification/M2-02.md)

**前置**　[M0-03](../tasks/M0-foundation.md#m0-03)

**输入**　外部 fixture 仅用配置加入并在阶段列表中执行。

**实现**　合并同一 ID 的多路排名，计算贡献并作稳定并列处理。

- [x] 交付 返回唯一候选、各路原始排名与融合贡献。
- [x] 验收 以 A/B 和 B/C 两路验证 B 居首，验证重复、单路和空列表。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[06 · 多路召回与上下文构建](../../docs/06-retrieval.md)

**决策**　[R01](../decision-record.md#r01)、[R12](../decision-record.md#r12)

**直接后续**　[M2-03](../tasks/M2-hybrid-mcp.md#m2-03)

## M2-03

**并发调度与过滤**　检索 · 首批试用 · 第 7 批 · [通过](../../docs/verification/M2-03.md)

**前置**　[M2-01](../tasks/M2-hybrid-mcp.md#m2-01)、[M2-02](../tasks/M2-hybrid-mcp.md#m2-02)、[M1-06](../tasks/M1-first-rag.md#m1-06)

**输入**　构建可持久化稀疏索引及分词配置指纹。返回唯一候选、各路原始排名与融合贡献。CLI 完成导入、查询、引用、查看轨迹。

**实现**　同代发布两类索引，执行硬过滤、独立超时和降级。

- [x] 交付 正常、部分失败、全部失败的状态可区分。
- [x] 验收 噪声文档占满未过滤榜单时仍能在目标集合检索，任一路失败不会放宽过滤。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[06 · 多路召回与上下文构建](../../docs/06-retrieval.md) · [12 · 持久化、发布与故障恢复](../../docs/12-storage.md)

**决策**　[R01](../decision-record.md#r01)、[R09](../decision-record.md#r09)、[R11](../decision-record.md#r11)

**直接后续**　[M2-05](../tasks/M2-hybrid-mcp.md#m2-05)、[M3-07](../tasks/M3-reliability.md#m3-07)

## M2-04

**接入本地重排器**　模型 · 首批试用 · 第 5 批 · [通过](../../docs/verification/M2-04.md)

**前置**　[M1-03](../tasks/M1-first-rag.md#m1-03)

**输入**　文档与查询编码器共享已验证的向量空间。

**实现**　支持关闭或加载 Cross-Encoder，统一批量打分与超时。

- [x] 交付 保留重排前后名次和耗时。
- [x] 验收 替身用例改变候选次序可复盘，本地实际模型另作冒烟。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[03 · 插件接口与模型适配](../../docs/03-plugin-system.md) · [06 · 多路召回与上下文构建](../../docs/06-retrieval.md)

**决策**　[R01](../decision-record.md#r01)、[R12](../decision-record.md#r12)

**直接后续**　[M2-05](../tasks/M2-hybrid-mcp.md#m2-05)、[M3-04](../tasks/M3-reliability.md#m3-04)

## M2-05

**合并重叠证据与预算**　检索 · 首批试用 · 第 8 批 · [通过](../../docs/verification/M2-05.md)

**前置**　[M2-03](../tasks/M2-hybrid-mcp.md#m2-03)、[M2-04](../tasks/M2-hybrid-mcp.md#m2-04)

**输入**　正常、部分失败、全部失败的状态可区分。保留重排前后名次和耗时。

**实现**　组合重排、同源区间合并、引用和真实 Token 截断。

- [x] 交付 分别返回 RetrievalResult 与 ContextResult。
- [x] 验收 同一来源不重复计数，两个不同来源不丢，截断后的覆盖率按实际范围计算。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[04 · 数据模型与证据坐标](../../docs/04-data-models.md) · [06 · 多路召回与上下文构建](../../docs/06-retrieval.md)

**决策**　[R12](../decision-record.md#r12)、[R13](../decision-record.md#r13)

**直接后续**　[M2-06](../tasks/M2-hybrid-mcp.md#m2-06)、[M3-05](../tasks/M3-reliability.md#m3-05)、[M4-02](../tasks/M4-evaluation.md#m4-02)

## M2-06

**接入 Stdio 与共享核心**　接口 · 首批试用 · 第 9 批 · [通过](../../docs/verification/M2-06.md)

**前置**　[M2-05](../tasks/M2-hybrid-mcp.md#m2-05)

**输入**　分别返回 RetrievalResult 与 ContextResult。

**实现**　提供七个只读工具、轻量适配器、共享实例发现与有界回读。

- [x] 交付 客户端可检索并取回同版本证据。
- [x] 验收 stdout 无非协议日志，两个进程只初始化一份持久化实例，退出一个后另一个可用。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[01 · 运行架构与依赖边界](../../docs/01-architecture.md) · [08 · MCP 接口与外部调用](../../docs/08-mcp-server.md)

**决策**　[R26](../decision-record.md#r26)、[R27](../decision-record.md#r27)、[R28](../decision-record.md#r28)、[R29](../decision-record.md#r29)、[R45](../decision-record.md#r45)

**直接后续**　[M2-07](../tasks/M2-hybrid-mcp.md#m2-07)、[M5-02](../tasks/M5-agent.md#m5-02)、[M6-01](../tasks/M6-release.md#m6-01)

## M2-07

**用 Codex 完成双文档查证**　集成 · 首批试用 · 第 10 批 · [通过](../../docs/verification/M2-07.md)

**前置**　[M2-06](../tasks/M2-hybrid-mcp.md#m2-06)

**输入**　客户端可检索并取回同版本证据。

**实现**　在干净工作区用 Codex 经 Stdio 运行无指南试用场景。

- [x] 交付 Codex 实测记录和可复现的失败清单。
- [x] 验收 项目端关闭生成、重排与 Agent，列集合、查询、回读、核对 Trace 和越权拒绝，未执行项注明待测。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[08 · MCP 接口与外部调用](../../docs/08-mcp-server.md) · [15 · 独立使用指南与客户端接入](../../docs/15-external-skill.md) · [16 · 开发路线与首次试用](../../docs/16-development-roadmap.md)

**决策**　[R30](../decision-record.md#r30)、[R54](../decision-record.md#r54)、[R56](../decision-record.md#r56)

**直接后续**　[M6-06](../tasks/M6-release.md#m6-06)
