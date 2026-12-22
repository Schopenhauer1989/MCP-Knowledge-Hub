# 05 · 文档摄取与增量同步

**默认行为**　导入文件后，保留从源文档到每个索引条目的可追溯关系。检索只读取已发布代次。全部成功自动发布，部分失败保留草稿。

| 阶段 | 处理内容 | 需要追踪的证据 |
|---|---|---|
| Discovery | 限制在选定根目录，枚举文件并识别格式 | 文件数、不支持格式、扫描完整性 |
| Change Detection | 比较来源、字节 Hash 和处理指纹 | 新增、修改、未变、缺失、失败原因 |
| Load / Normalize | Markdown、TXT、文本 PDF、静态 HTML 转 Block | 页数、Block 数、解析警告 |
| Split | 标题和 Block 优先，超限时逐级递归 | 切分参数、Chunk 数、原文区间 |
| Transform | 从标题与章节构造 retrieval_text | 规则版本、增强前后长度 |
| Dense / Sparse | 查询缓存、向量化、分词、更新倒排索引 | 批次、缓存命中、失败项 |
| Stage / Publish | 验证索引引用、提交清单与发布指针 | 草稿代次、校验计数、发布结果 |

## 两种切分

- Recursive 依次按段落、句子和字符边界回退，以目标模型 Token 计长度。默认起点为 512 tokens，重叠 64。强制 `0 ≤ overlap < chunk_size`。超长无断点内容也要保证切分位置前进。
- Structure-aware 默认保留标题路径，以章节组织 Block。代码与表格尽量不跨块拆开，过长时保留表头或代码上下文并记录切分原因。实际输入还要预留标题增强与模型特殊 Token 的空间。
- HTML 不执行脚本、不自动下载外部资源。没有文本层的 PDF 返回 `no_text_layer`，不把空内容当作成功导入。通用 TXT 允许只有段落。LLM 内容增强和 OCR 均为后续。

### 配置与计数

通过 `bootstrap.build_splitter(config, counter).split(version)` 得到 Chunk Set。`ingestion.splitter.provider` 选择 `recursive` 或 `structure_aware`。`ingestion.transform` 从 `metadata_enrichment` 改为 `none` 只关闭标题增强。两种策略都在章节切换处停止重叠，块间尽量重用完整块，超长块内缩短重叠以保证新增正文。结构感知模式在超长表格或代码的续片中补充表头或代码上下文，`metadata.split_reason` 记录原因。

计数器必须按目标模型实际预处理计数，禁用截断。用 `add_special_tokens=True` 核对完整检索输入，用 `False` 计算重叠正文。实际预算取配置和 `max_input_tokens` 的较小值。计数器的 `fingerprint` 应随分词器修订或计数规则变化，以隔离切分产物。标题路径保存在 `metadata.heading_path`，回读时只拼接来源区间。

当计数器能保证任意检索输入的原始码点数不超过实际 Token 数乘以 `max_chars_per_token` 时，可声明该上界。单码点超限时，切分器只在这个范围内继续寻找可合并的前缀。预处理可能丢弃任意长度的字符时应省略上界，避免误拒合法输入。此时无法仅凭一次计数证明剩余前缀都超限，失败路径仍可能产生平方级工作量。

## 缓存失效与同步

| 变化 | 最少需要重算 |
|---|---|
| 文件、配置无变化 | 记录 skip，不调用模型 |
| 文件变化 | 解析与切分，复用相同检索文本的向量，删除新代次中失效的旧引用 |
| 标题增强变化 | 对受影响的 retrieval_text 重算向量与分词 |
| Embedding 模型或向量空间变化 | Dense，保留兼容的 Sparse |
| 分词器或词典变化 | Sparse，保留 Dense |
| RRF、候选数、Reranker 变化 | 只改查询配置 |

文件缓存用文件 Hash 加解析、切分及相关处理指纹。向量缓存对 `retrieval_text + provider + model_revision + preprocess + dimension + normalization` 做规范化指纹。未知模型修订只在同一次导入中复用。切换向量空间时，未选中但仍保留的来源也要按新空间重新编码，避免同一索引混入不同空间的向量。

`ingest` 报告中，`skipped` 按文件计，文档 Trace 的 `reason=unchanged` 区分未变文件和不支持的输入。全部有效输入均未变时沿用原代次。`cache_hits` 按复用向量的 Chunk 计，包含同批重复项，不含跳过的文件。`encoded` 和 `tokenized` 分别计实际编码和分词的检索文本数，`written` 与 `copied` 分别计写入和继承的向量条目。

`import` 语义由 `ingest` 命令提供，源文件移除不触发自动删除。`sync --dry-run` 展示差异，正式同步仅对绑定来源的完整成功扫描处理删除。根目录不可访问、扫描中断或权限异常时禁止推导批量删除。重命名首版按新增和失效处理，内容缓存可复用。跳过的路径及其子项不计入缺失。正式删除在切换活动代次时撤销该文档全部历史引用。工作区保存已撤销的版本和文档 ID，原路径重新导入相同内容也会生成新版本。

## 失败与恢复

检查点按文档持久化。暂时故障在总预算内有限退避，解析损坏、配置错误等不可重试失败保留原因。恢复时复核来源和处理指纹，改变的输入不复用原草稿。已完成的暂存结果可重用。部分发布时失败的更新保留上一已发布版本，首次导入失败的文件不加入。详见 [原子发布](12-storage.md)。

---

[返回总览](../README.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
