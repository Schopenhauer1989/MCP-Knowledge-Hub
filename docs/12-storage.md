# 12 · 持久化、发布与故障恢复

**三个存储域**　SQLite 管清单、任务与 Trace，Chroma 管向量，文件目录管规范化文本、稀疏索引和可选快照。它们没有共同事务。采用先构建不可变代次、后切换活动清单的发布协议。

| 建议表或目录 | 关键索引和约束 |
|---|---|
| collections、snapshots、snapshot_members | collection_id + generation 唯一，active_snapshot_id 使用版本比较更新 |
| documents、versions、chunk_sets、chunks | 来源内 source_key 唯一，版本与区间不可原地更改 |
| index_builds、embedding_cache | 构建指纹、内容指纹、状态，缓存复用不改变来源 |
| jobs、job_documents | run_id + doc_id 唯一，检查点关联输入版本 |
| traces、spans、events | 按 trace_id、run_id、时间、状态及组件建索引，event_id 唯一 |
| eval_runs、case_results | run_id + case_id + variant_id 唯一，重试独立 attempt |
| 本地目录 | artifacts、indexes、debug、exports、logs 相互分离，导出不含密钥 |

## 发布与恢复协议

1. 捕获 current_snapshot，构建唯一 draft_id。未变数据复用引用。所有新向量与倒排条目放入独立命名空间或不可变分片，普通查询不可见。
2. 对每个文档写暂存状态。验证受影响的 Chunk ID 集合、索引尺寸与指纹一致，完成后才设为 ready。已配置两路索引时不允许单路写成功就发布。
3. 全部成功时在单一 SQLite 事务中比较父代次并替换活动指针。冲突则停止并重新验证草稿，禁止覆盖较新的发布。部分失败时，用户可重试、丢弃或显式发布成功部分。后者先重建包含旧有效版本的完整清单并重新校验。
4. 查询进入时读取活动 ID 并持有租约，直到响应或取消。发布后的新查询使用新代次，旧查询可读完旧代次。读取权限仍按当前用户检查。显式删除的访问授权立即失效。
5. 仅清理无活跃租约、无保留引用的构建。磁盘清理失败单列告警。普通 Trace 记录指纹与可用引用，不承诺永久保存历史全文和所有旧索引。
6. 重启时区分“提交前崩溃”和“提交后清理失败”。前者保留原指针并恢复草稿，后者保留新指针并重试清理。不得用日志时间戳推断活动代次。

**本地保留窗口**　为了让刚替换的引用仍可回读，保留每个集合的活动代次及其直接父代次。可恢复的导入草稿及其父代次继续保留。目录同步失败或中断后需要重新扫描，未提交的同步草稿可在清理时回收。共享向量、切分产物和版本文件等最后一处引用释放后才回收。单写者在打开工作区或发布后尝试清理，工作区内有读者时推迟到下次清理。导入报告中的 `warnings` 出现 `CLEANUP_FAILED` 表示清理需重试，发布结果仍以 `status` 为准。

**故障验收**　在向量写入后、稀疏写入后、指针切换前后分别注入崩溃。每次重启可读到一份完整代次，两个入口查看的版本一致。重复恢复不新增重复向量。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
