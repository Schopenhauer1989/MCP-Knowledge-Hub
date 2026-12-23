# 04 · 数据模型与证据坐标

**坐标约定**　同一文档来源、内容版本和切分产物是三种身份。相同文本可以复用计算，但必须保留各自引用。所有 `[start, end)` 为指定解析版本中 Unicode 码点的左闭右开区间，不能用 UTF-8 字节数或浏览器 UTF-16 下标替代。

| 实体 | 关键字段 | 不变量 |
|---|---|---|
| Collection | id, name, active_snapshot_id | 每个查询固定一个已发布快照 |
| Document | id, collection_id, source_id, source_key | 来源根与相对路径确定逻辑文件，改内容不换 ID |
| DocumentVersion | id, document_id, file_hash, parser_fingerprint, normalized_text_hash | 解析文本与坐标版本不可原地覆盖 |
| DocumentBlock | block_id, kind, range, page?, heading_path | 段落、标题、表格、代码、列表，页码未知时为 null |
| Snapshot | id, parent_id, manifest, published_at | 记录发布时文档版本集合及索引引用 |
| ChunkSet | id, document_version_id, splitter_fingerprint | 变更切分器生成新集合 |
| Chunk | id, chunk_set_id, source_ranges, original_text, retrieval_text, metadata | 引用只基于 original_text 和实际区间 |
| IndexBuild | id, kind, manifest_hash, component_fingerprint, state | Dense 与 Sparse 分开建，发布时成对校验 |
| Candidate | chunk_id, route_ranks, scores, stage_rank, extensions | 以稳定 ID 合并，保留每路贡献 |
| ContextItem | evidence_id, source_ranges, chunk_ids, text, truncated | 区间精确反映最终可见原文 |
| QueryResult | trace_id, snapshot_id, status, candidates, context, warnings | 原始召回与压缩后的上下文分别保留 |

## 文本与引用

1. Loader 对解析文本执行确定性换行规范化与 NFC，按版本保存标准化文本，再计算 Block 和 Chunk 区间。不要在计算坐标后做 trim 或全角替换。PDF 的逐页提取结果以一个 LF 连接，空页仍占页位。引用的 `source_ranges[].page` 为从 1 起算的物理页码，区间按整份文档计数。HTML 以静态正文为坐标基准，每块末尾加一个 LF，标题路径用于定位和检索，回读不补入上级标题。
2. UI 接收的区间需按码点映射到渲染文本，转义 HTML 后仍以原文计数。加入中文、日文、emoji、组合字符、CRLF 的往返测试。
3. 引用含 collection、document_version_id、source_ranges 与可读标题。evidence_id 绑定不可变版本。读取时再次检查当前可访问集合。版本已清理或权限撤销时返回明确状态，禁止改指最新文档。
4. 一个版本跨多个区间时逐段记录真实位置，合并时不要把中间未返回内容算入覆盖。插件扩展字段位于 `extensions.<plugin_id>`，指标在 `scores.<route>`，禁止覆盖框架保留字段。

## 例子

[微型样本](../examples/cases.jsonl) 中的 `demo-a-v1` 是数据集别名。导入时由文件指纹映射到实际 DocumentVersion。若已不匹配，先标记 stale，再由人工确认新映射。答案标注、标签和 gold evidence 绝不进入 Retriever。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
