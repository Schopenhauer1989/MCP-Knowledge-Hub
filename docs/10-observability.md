# 10 · 双链路追踪与数据保护

**验收核心**　用户能从一次请求找到每个阶段的耗时、输入输出变化和异常，定位正确证据最后出现的位置。只能据事件指出发生在哪一步，不把检索相关性或某一步的淘汰等同于因果结论。

## 注入与标识

`PipelineRunner` 接收显式注入的 Tracer 和 Event Dispatcher。组件边界自动建立 Span，插件只在需要时发补充事件。`NoOpTracer` 关闭采集后业务结果不变。日志或订阅者失败不能篡改业务结果，应计数并告警，Trace 标记 incomplete。业务状态提交独立于观测事件。

| 层次 | 标识与约束 |
|---|---|
| 批次 | run_id 关联一批文档或一次评估，发布与共享构建单独记录批次 Trace |
| 单文档 | 一个 trace_id 贯穿发现、加载、切分、缓存、索引暂存与最终发布结果。跳过和失败都有终态 |
| 单次用户查询 | 根 trace_id 覆盖 Query 输入到 Response 输出，含所有预算、引用与降级信息 |
| 多次内部检索 | 独立 pipeline_trace_id 通过根 trace_id 与 parent_run_id 链接，含 attempt 和 variant_id。普通单次检索可共用根 ID |
| 阶段 | span_id、parent_span_id 组成树，event_id 用于幂等，seq 为执行内排序，UTC 时间与单调时钟耗时并存 |

## 最小采集内容

| 场景 | 字段与事件 |
|---|---|
| 摄取 | file_id、version、加载/解析/切分耗时、chunk_count、命中缓存、跳过原因、失败文件与阶段、写入数、发布状态 |
| 每路召回 | component_id/version、过滤条件来源、耗时、候选数、各自原始分数、排名、min/p50/max 或无值标识 |
| 融合与重排 | 输入和输出 ID、排名贡献、分数、前后排名、丢弃阶段、限制值与原因 |
| 上下文与回答 | 区间合并关系、Token 使用、截断区间、引用、补检次数、最终状态 |
| Agent | 工具名、经脱敏的参数摘要、证据状态、缺失方面、改写结果摘要、退出原因。只记录可观测决策与结果 |
| 异常 | timeout、cancelled、failed、degraded、retry_attempt 与安全错误摘要，保证退出路径都有结束事件 |

并行分支以真实起止时间画瀑布图。请求总耗时按根跨度计算，不能累加并发路线。候选数仅包含该阶段实际返回项，未入榜时用 null。跨组件的原始分数不能共用量纲。

## M0 本地记录

[固定操作](../tests/test_tracing.py)使用同步回调。调用方为每次执行生成独立的非秘密 `trace_id`，在父阶段返回前等待分支结束。业务适配器负责把底层异常转换为安全的公共错误。Tracer 原样返回业务结果或传播业务异常，事件使用固定错误摘要。

使用 `observability.trace_key(trace_id)` 取得本地记录中的标识（不符合允许格式的值会被替换）。按此标识筛选 JSONL 后按 `seq` 排序。按 `seq` 取最后一条根终态的 `kind` 作为业务结果。恢复发布暂存文档或在交付前撤销访问时，沿用原 Trace 追加终态，保留先前记录。`incomplete` 表示观测缺失。若写入中断，缺少根终态的记录也应视为不完整。Debug 详情只在本机进程的 `LocalDebug` 实例中可读，期限从实例创建时开始。即使另行授权查询正文，详情也不进入订阅者和 JSONL。

## 按 ID 复盘

用 `TraceHistory(workspace).query(run_id=...)` 关联批次与文档。以任务状态中的 `trace_id` 找到当前尝试。文档根事件的 `kind` 反映本次发布结果，`ingest.status` 表示文档进度。一份文档的解析失败可阻止整批发布，其他已暂存文档仍为 `staged`。核对各自的 `ingest.failure_stage` 和 `reason`。恢复时沿原暂存文档追加发布终态，部分发布的批次标为 `partial`。

用 `knowledge-hub trace show TRACE_ID --chunk-id CHUNK_ID` 对照各阶段排名。未入榜的排名、缺失的分数均为 `null`，未执行的阶段不列出。只有记录了淘汰原因才标出 `first_drop`。保留截断组中仍可见的贡献者，按 `reference.source_ranges` 核对实际可见部分。用 `knowledge-hub read EVIDENCE_ID` 按当前权限回读该版本。路线引用指向原块，上下文引用仅指向交付的区间。

调用 `Registry.search` 时可通过 `pipeline` 传入 `contracts.execution.PipelineLink`，用非敏感的 `run_id`、`parent_run_id`、`variant_id` 及从 1 开始的 `attempt` 关联多次尝试。每次返回独立根 ID，内部检索 ID 见事件的 `pipeline_trace_id`。传入 `debug=LocalDebug(ttl=...)` 仅开启本机详情，读取查询文本还需在实例上显式授权 `allow_query_text=True`。

[问答](07-agent-runtime.md#启用有界问答)的根阶段为 `agent`。用 `knowledge-hub trace show TRACE_ID` 按 `attempt` 和 `pipeline_trace_id` 区分各轮候选与可见区间。看 `decision` 终态中的 `agent.gaps` 指纹和 `rewrite_chars` 长度核对缺口及改写建议。根终态的 `agent` 字段给出预算消耗、引用 ID、回答状态和停止原因。

## 数据保留与回溯

默认记录原文引用、ID、实际版本、排名分数和脱敏 Query 摘要，关闭全文、Prompt 与完整回答快照。Debug 由本机显式开启，有独立过期时间。两种模式都在落库、写文件及导出前去除密钥、鉴权头和令牌。无权限或旧版本已清理的展示状态为“原文不可用”，仍保留允许查看的历史结构。删除内容时联动清理关联快照与可识别摘要。

工作区的 `traces.sqlite3` 保存权威记录。使用 `observability.backend: sqlite` 时，`export_jsonl: true` 才会另写 `events.jsonl`。兼容配置 `backend: jsonl` 同时写两者。首次建立数据库时导入已有日志中的有效事件。历史展示保留插件输出中的数值、布尔值及相应的安全展示提示，缺失或未知提示时可直接读取原始指标。

- `knowledge-hub trace show TRACE_ID` 无需加载插件。Python 入口 `mcp_knowledge_hub.observability.TraceHistory(workspace).query(...)` 按开始时间倒序、同一时刻按 Trace ID 升序分页。可组合 `run_id`、`trace_id`、`status`、`component`（阶段名）及带时区的 `since`（含）、`before`（不含），用 `limit`、`offset` 翻页。
- `knowledge-hub trace export history.jsonl [--trace-id TRACE_ID]` 新建脱敏导出文件，副本由导出者保管和清理。
- `knowledge-hub trace cleanup` 按 `observability.retention_days`（默认 30 天）清除过期 Trace 和相应日志。执行清理时需独占工作区。同步删除文档时，发布事务同时登记待清理的文档和删除时间。发布后清理此前摄取记录中的内容标识与摘要，保留阶段、时间和终态。历史库或日志故障不会撤回发布，内存向量存储使用磁盘历史时，失败的清理项会另存到工作区。修复后重新打开工作区、再次同步或执行 `trace cleanup` 可重试。

外部客户端获得业务结果和 trace_id，不附带完整的内部执行记录。Dashboard 查完整轨迹无需独立监控服务器。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
