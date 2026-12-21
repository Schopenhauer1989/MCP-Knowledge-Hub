# M1 · 单文档检索

用本地模型导入 guide.md，搜索超时重试次数，凭引用回读原文，重启后可复查。

**6 项任务**　[开发首页](../../README.md) · [并行依赖](../dependency-map.md) · [验收矩阵](../acceptance-criteria.md)

## M1-01

**加载 Markdown 与 TXT**　摄取 · 首批试用 · 第 2 批 · [通过](../../docs/verification/M1-01.md)

**前置**　[M0-01](../tasks/M0-foundation.md#m0-01)

**输入**　contracts 可独立导入，公共对象往返序列化。

**实现**　按版本规范化原文，识别标题、段落与代码。

- [x] 交付 可用偏移量回读对应原文。
- [x] 验收 混合文字、CRLF、emoji、空文件及标题嵌套用例通过。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[04 · 数据模型与证据坐标](../../docs/04-data-models.md) · [05 · 文档摄取与增量同步](../../docs/05-ingestion.md)

**决策**　[R02](../decision-record.md#r02)、[R14](../decision-record.md#r14)

**直接后续**　[M1-02](../tasks/M1-first-rag.md#m1-02)

## M1-02

**构建两类切分器**　摄取 · 首批试用 · 第 4 批 · [通过](../../docs/verification/M1-02.md)

**前置**　[M1-01](../tasks/M1-first-rag.md#m1-01)、[M0-03](../tasks/M0-foundation.md#m0-03)

**输入**　可用偏移量回读对应原文。外部 fixture 仅用配置加入并在阶段列表中执行。

**实现**　实现递归和结构优先切分，以及标题增强与输入预算。

- [x] 交付 返回带区间与标题路径的 Chunk Set。
- [x] 验收 超长块不会死循环，原文与检索文本分离，长度含增强内容。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[05 · 文档摄取与增量同步](../../docs/05-ingestion.md)

**决策**　[R15](../decision-record.md#r15)、[R16](../decision-record.md#r16)

**直接后续**　[M1-05](../tasks/M1-first-rag.md#m1-05)、[M2-01](../tasks/M2-hybrid-mcp.md#m2-01)、[M3-01](../tasks/M3-reliability.md#m3-01)、[M4-03](../tasks/M4-evaluation.md#m4-03)

## M1-03

**接入本地向量模型**　模型 · 首批试用 · 第 4 批 · [通过](../../docs/verification/M1-03.md)

**前置**　[M0-03](../tasks/M0-foundation.md#m0-03)

**输入**　外部 fixture 仅用配置加入并在阶段列表中执行。

**实现**　准备本地 BGE 类模型，定义模型清单、批处理和确定性测试替身。

- [x] 交付 文档与查询编码器共享已验证的向量空间。
- [x] 验收 命中缓存时断网可运行，输入过长、模型缺失、维度异常均可诊断。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[03 · 插件接口与模型适配](../../docs/03-plugin-system.md) · [14 · 本地部署、打包与诊断](../../docs/14-deployment.md)

**决策**　[R08](../decision-record.md#r08)

**直接后续**　[M1-05](../tasks/M1-first-rag.md#m1-05)、[M2-04](../tasks/M2-hybrid-mcp.md#m2-04)

## M1-04

**实现本地索引与工作区锁**　存储 · 首批试用 · 第 4 批 · [通过](../../docs/verification/M1-04.md)

**前置**　[M0-03](../tasks/M0-foundation.md#m0-03)

**输入**　外部 fixture 仅用配置加入并在阶段列表中执行。

**实现**　实现 SQLite 清单、内存存储、嵌入式 Chroma 及写者互斥。

- [x] 交付 两个存储遵循同一检索边界，工作区只允许一位写者。
- [x] 验收 执行插入、重入、检索、删除、空结果、错误维度及双进程竞争测试。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[01 · 运行架构与依赖边界](../../docs/01-architecture.md) · [12 · 持久化、发布与故障恢复](../../docs/12-storage.md)

**决策**　[R08](../decision-record.md#r08)、[R45](../decision-record.md#r45)

**直接后续**　[M1-05](../tasks/M1-first-rag.md#m1-05)、[M2-01](../tasks/M2-hybrid-mcp.md#m2-01)、[M4-01](../tasks/M4-evaluation.md#m4-01)

## M1-05

**跑通首条摄取链路**　应用 · 首批试用 · 第 5 批 · [通过](../../docs/verification/M1-05.md)

**前置**　[M1-02](../tasks/M1-first-rag.md#m1-02)、[M1-03](../tasks/M1-first-rag.md#m1-03)、[M1-04](../tasks/M1-first-rag.md#m1-04)、[M0-05](../tasks/M0-foundation.md#m0-05)

**输入**　返回带区间与标题路径的 Chunk Set。文档与查询编码器共享已验证的向量空间。两个存储遵循同一检索边界，工作区只允许一位写者。在仓库外可运行命令，对测试插件输出 trace_id。

**实现**　导入到独立代次，写入 Dense 索引并切换指针。

- [x] 交付 最小 ingest 命令、文档检查点、可查询代次。
- [x] 验收 模拟存储失败，旧代次仍可读，正常导入能够看到阶段计数。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[05 · 文档摄取与增量同步](../../docs/05-ingestion.md) · [12 · 持久化、发布与故障恢复](../../docs/12-storage.md)

**决策**　[R02](../decision-record.md#r02)、[R19](../decision-record.md#r19)

**直接后续**　[M1-06](../tasks/M1-first-rag.md#m1-06)、[M3-06](../tasks/M3-reliability.md#m3-06)

## M1-06

**交付单路检索与引用回查**　应用 · 首批试用 · 第 6 批 · [通过](../../docs/verification/M1-06.md)

**前置**　[M1-05](../tasks/M1-first-rag.md#m1-05)

**输入**　最小 ingest 命令、文档检查点、可查询代次。

**实现**　执行 Dense 搜索、显示片段和原文范围，提供 trace show。

- [x] 交付 CLI 完成导入、查询、引用、查看轨迹。
- [x] 验收 重启后回读片段和版本一致，无结果有结束事件，Agent 未加载。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[06 · 多路召回与上下文构建](../../docs/06-retrieval.md) · [10 · 双链路追踪与数据保护](../../docs/10-observability.md)

**决策**　[R01](../decision-record.md#r01)、[R36](../decision-record.md#r36)

**直接后续**　[M2-03](../tasks/M2-hybrid-mcp.md#m2-03)
