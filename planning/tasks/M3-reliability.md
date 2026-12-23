# M3 · 可替换与可恢复

[里程碑目标](../milestones.md) · [开发首页](../../DEVELOPMENT.md) · [并行依赖](../dependency-map.md) · [验收矩阵](../acceptance-criteria.md)

## M3-01

**扩展 PDF 与 HTML 摄取**　摄取 · 完整首版 · 第 5 批 · [通过](../../docs/verification/M3-01.md)

**前置**　[M1-02](../tasks/M1-first-rag.md#m1-02)

**输入**　返回带区间与标题路径的 Chunk Set。

**实现**　提取文本 PDF 页码和 HTML 标题块，屏蔽脚本及外部资源。

- [x] 交付 四类文档都可进入同一流水线。
- [x] 验收 文本 PDF 引用页码正确，图像 PDF 明确提示无文本，HTML 脚本不执行。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[04 · 数据模型与证据坐标](../../docs/04-data-models.md) · [05 · 文档摄取与增量同步](../../docs/05-ingestion.md)

**决策**　[R02](../decision-record.md#r02)

**直接后续**　[M3-09](../tasks/M3-reliability.md#m3-09)

## M3-02

**适配 OpenAI 与 Azure OpenAI**　模型 · 完整首版 · 第 4 批 · [通过](../../docs/verification/M3-02.md)

**前置**　[M0-03](../tasks/M0-foundation.md#m0-03)

**输入**　外部 fixture 仅用配置加入并在阶段列表中执行。

**实现**　封装身份验证、endpoint、deployment、流事件与错误。

- [x] 交付 两个配置别名可在同一上层调用间切换。
- [x] 验收 脱敏 Fixture 验证部署映射、流中断和错误类型，另跑真实服务清单。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[02 · 配置与运行模式](../../docs/02-configuration.md) · [03 · 插件接口与模型适配](../../docs/03-plugin-system.md)

**决策**　[R05](../decision-record.md#r05)

**直接后续**　[M3-04](../tasks/M3-reliability.md#m3-04)、[M5-03](../tasks/M5-agent.md#m5-03)

## M3-03

**适配 DeepSeek 与 Ollama**　模型 · 完整首版 · 第 4 批 · [通过](../../docs/verification/M3-03.md)

**前置**　[M0-03](../tasks/M0-foundation.md#m0-03)

**输入**　外部 fixture 仅用配置加入并在阶段列表中执行。

**实现**　复用兼容协议，隔离本地端点与能力声明。

- [x] 交付 生成结果满足统一 DTO 和 usage 语义。
- [x] 验收 不支持能力明确处理，未给 usage 不填零，断连可取消。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[02 · 配置与运行模式](../../docs/02-configuration.md) · [03 · 插件接口与模型适配](../../docs/03-plugin-system.md)

**决策**　[R05](../decision-record.md#r05)

**直接后续**　[M3-05](../tasks/M3-reliability.md#m3-05)

## M3-04

**补齐 Embedding 和 Reranker 替换**　模型 · 完整首版 · 第 6 批 · [通过](../../docs/verification/M3-04.md)

**前置**　[M3-02](../tasks/M3-reliability.md#m3-02)、[M2-04](../tasks/M2-hybrid-mcp.md#m2-04)

**输入**　两个配置别名可在同一上层调用间切换。保留重排前后名次和耗时。

**实现**　接远端 Embedding 与 LLM 重排，校验输入 ID 和返回排列。

- [x] 交付 两类组件各有两个真实实现可配置。
- [x] 验收 切换向量空间产生重建提示，缺项、重复、伪造 ID 都有可观察的处理。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[03 · 插件接口与模型适配](../../docs/03-plugin-system.md) · [06 · 多路召回与上下文构建](../../docs/06-retrieval.md)

**决策**　[R08](../decision-record.md#r08)

**直接后续**　[M3-05](../tasks/M3-reliability.md#m3-05)

## M3-05

**验证插件替换与真实连接**　测试 · 完整首版 · 第 9 批 · [通过](../../docs/verification/M3-05.md)

**前置**　[M3-03](../tasks/M3-reliability.md#m3-03)、[M3-04](../tasks/M3-reliability.md#m3-04)、[M2-05](../tasks/M2-hybrid-mcp.md#m2-05)

**输入**　生成结果满足统一 DTO 和 usage 语义。两类组件各有两个真实实现可配置。分别返回 RetrievalResult 与 ContextResult。

**实现**　同一管线切换所有核心后端，记录四个生成 Provider 的实际结果。

- [x] 交付 契约、替身、真实记录分别归档。
- [x] 验收 无需改业务代码，未运行的 Live 项不得显示成功。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[03 · 插件接口与模型适配](../../docs/03-plugin-system.md) · [13 · 测试矩阵与持续集成](../../docs/13-testing.md)

**决策**　[R06](../decision-record.md#r06)、[R08](../decision-record.md#r08)、[R48](../decision-record.md#r48)、[R49](../decision-record.md#r49)

**直接后续**　[M5-01](../tasks/M5-agent.md#m5-01)、[M6-09](../tasks/M6-release.md#m6-09)

## M3-06

**实现文件与向量缓存**　存储 · 完整首版 · 第 6 批 · [通过](../../docs/verification/M3-06.md)

**前置**　[M1-05](../tasks/M1-first-rag.md#m1-05)、[M2-01](../tasks/M2-hybrid-mcp.md#m2-01)

**输入**　最小 ingest 命令、文档检查点、可查询代次。构建可持久化稀疏索引及分词配置指纹。

**实现**　记录处理指纹和内容指纹，分离计算缓存与来源。

- [x] 交付 报告 skip、命中和重算数。
- [x] 验收 相同文本在两份文档中只复用计算，引用仍区分，改模型强制向量重算。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[05 · 文档摄取与增量同步](../../docs/05-ingestion.md) · [12 · 持久化、发布与故障恢复](../../docs/12-storage.md)

**决策**　[R17](../decision-record.md#r17)

**直接后续**　[M3-07](../tasks/M3-reliability.md#m3-07)

## M3-07

**实现代次发布与清理**　存储 · 完整首版 · 第 8 批 · [通过](../../docs/verification/M3-07.md)

**前置**　[M2-03](../tasks/M2-hybrid-mcp.md#m2-03)、[M3-06](../tasks/M3-reliability.md#m3-06)

**输入**　正常、部分失败、全部失败的状态可区分。报告 skip、命中和重算数。

**实现**　增加草稿校验、租约、条件提交和旧索引清理。

- [x] 交付 所有读请求始终固定在可用快照。
- [x] 验收 分别在 Dense、Sparse、切换前后崩溃，重启无混代且不重复写入。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[12 · 持久化、发布与故障恢复](../../docs/12-storage.md)

**决策**　[R19](../decision-record.md#r19)

**直接后续**　[M3-08](../tasks/M3-reliability.md#m3-08)、[M3-09](../tasks/M3-reliability.md#m3-09)

## M3-08

**实现目录同步与删除预览**　应用 · 完整首版 · 第 9 批 · [通过](../../docs/verification/M3-08.md)

**前置**　[M3-07](../tasks/M3-reliability.md#m3-07)

**输入**　所有读请求始终固定在可用快照。

**实现**　区分 ingest 与 sync，添加 dry-run、删除和清理。

- [x] 交付 仅同步来源内明确失效的内容。
- [x] 验收 目录不可读或扫描中断无批量删除，成功同步后旧内容不在当前结果中。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[05 · 文档摄取与增量同步](../../docs/05-ingestion.md) · [12 · 持久化、发布与故障恢复](../../docs/12-storage.md)

**决策**　[R18](../decision-record.md#r18)

**直接后续**　[M6-01](../tasks/M6-release.md#m6-01)、[M6-03](../tasks/M6-release.md#m6-03)

## M3-09

**恢复检查点与草稿操作**　应用 · 完整首版 · 第 9 批 · [通过](../../docs/verification/M3-09.md)

**前置**　[M3-07](../tasks/M3-reliability.md#m3-07)、[M3-01](../tasks/M3-reliability.md#m3-01)

**输入**　所有读请求始终固定在可用快照。四类文档都可进入同一流水线。

**实现**　支持文档级重试、取消、继续、手动发布成功部分和丢弃草稿。

- [x] 交付 恢复命令与任务状态可查询。
- [x] 验收 导入含损坏文件的一批文档，全成功自动发布，部分发布保留失败更新的旧版。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[05 · 文档摄取与增量同步](../../docs/05-ingestion.md) · [12 · 持久化、发布与故障恢复](../../docs/12-storage.md)

**决策**　[R19](../decision-record.md#r19)

**直接后续**　[M4-02](../tasks/M4-evaluation.md#m4-02)、[M6-01](../tasks/M6-release.md#m6-01)、[M6-03](../tasks/M6-release.md#m6-03)
