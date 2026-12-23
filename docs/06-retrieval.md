# 06 · 多路召回与上下文构建

**检索输入**　query、collection、显式 filters、retrieval_mode、top_k 与返回预算。进入应用层时固定 snapshot_id，标准化问题和显式过滤条件，保留原始输入摘要。纯检索路径不隐式调用 Agent。

```mermaid
flowchart TD
    Q["查询与显式硬过滤"] --> D["Dense · 30"]
    Q --> B["BM25 · 30"]
    D --> R["按 Chunk ID 合并并计算 RRF · 20"]
    B --> R
    R --> X["可选重排 · 10"]
    X --> C["区间合并与预算 · 最多 5"]
    C --> O["上下文、引用与 Trace ID"]
```

数值是可改的初始值。重排关闭时，融合输出直接进入上下文阶段。少于上限时返回所有满足约束的结果，不以低质量重复项补齐。

## 路线执行

1. 每条路线同时接收相同集合范围与硬过滤。每个条件记录来源。后端不能下推时，仅允许在受限候选域内执行等价搜索。若无法实现，停用该路线并报告。任何失败都不得放宽权限或过滤条件。
2. Dense 使用与当前索引兼容的查询编码器。BM25 使用与建库一致的 Tokenizer 指纹。英文与标识符保留 `C++`、`get_chunk` 等完整词项，中文和日文默认通用 CJK Bigram，可选 Jieba 和 SudachiPy。记录实际回退。
3. 并行执行，独立超时，可串行调试。成功但无命中与执行失败分别记录。必选路线失败或成功数低于下限返回错误。可选路线故障时响应标记 degraded 与失败路线。严格评估单列降级请求。
4. 每路同一 Chunk 只保留最佳位置，从 1 开始计排名。对任一候选 d，`RRF(d) = Σ 1/(k + rank_r(d))`，只累加命中的路线，默认 k = 60。先按快照内唯一 Chunk 身份累加，再截断。并列按最优单路排名和稳定 ID 排序。不同分数空间不直接比较。
5. 重排器只重排已输入的候选。LLM 返回未知 ID、重复 ID 或丢项时校验失败，按配置明确报错或退回融合排序并标记降级，保留原始排名。
6. 对同一文档版本的重叠范围求并集，保留全部来源 ID。按最高优先候选排序，在上下文条数及 Token 双预算内装入。相同文本来自不同来源时保留来源清单。截断内容必须同步裁剪引用区间。预算用尽时标注删减原因。

## RRF 融合

调用 `build_fusion(config).fuse(routes, limit)` 时，调用方负责固定快照。`routes` 将路线名映射到该路的候选序列，名称与候选的 `route_ranks` 和 `scores` 中的键一致。省略 `limit` 时使用 `retrieval.fusion.top_k`，显式传入只能缩小上限。

融合后的 `stage_rank` 是新名次，`route_ranks` 和 `scores` 保留各路最佳位置及其原始分数。读取 `extensions["rrf"]` 中的 `contributions` 和 `score` 可复核各路贡献与总分。排序用精确分数判定并列，输出浮点数，避免舍入误差改变并列顺序。

## 切换模型

[cloud 样例](../examples/config/cloud.yaml)提供两个独立开关。远端地址、模型名和维度是[断网示例](../tests/test_remote_retrieval.py)的占位值。启用前请确认允许发送相应文本，按实际服务替换配置并提供对应凭据。

- `active.embedding` 从 `local_index` 改为 `api`，会把检索文本和查询分别发到 `endpoint` 下的 OpenAI 兼容 `/embeddings`。设置 `dimension` 为模型的实际输出维度。响应须回传所选模型名，每个输入对应一个从零起的唯一索引和非零有限向量。端点、模型、修订或维度改变时，先用新配置重新导入整个集合。查询旧快照会提示重建，即使 BM25 可用。
- 设置 `active.reranker: judge` 和 `retrieval.reranker.enabled: true`，即可把查询与融合候选的 ID 和原文一次发到该实例的 `/chat/completions`。可同时关闭 `features.generation` 和 `features.agent`，无需回答模型凭据。LLM 只返回按相关性降序排列的完整 ID 数组。得分记为空，校验失败报 `INVALID_PERMUTATION`。切换重排器或回答模型无需重建向量索引。

## 本地重排

[独立示例](../examples/check_rerank.py) 将[重排模块](../examples/rerank.yaml)与 local Profile 合并。使用 `registry.reranker().rerank(query, candidates, texts=..., context=..., parent=...)`，传入已排序的候选、同一快照内按 Chunk ID 索引的正文、执行上下文与父 Span。启用重排后，`search` 自动将同一快照的候选原文送入重排器。回退时查询状态为 `degraded`，`warnings` 包含重排错误码。

- 关闭时返回 `skipped`，直接透传全部候选。启用时空输入成功，无需加载模型。
- Cross-Encoder 在 CPU 上按 `batch_size` 对问题与正文配对，合计超过 512 tokens 时优先截短较长的一侧。按原始 logit 降序全局排序，同分沿用输入顺序，最后应用 `top_k`。返回的 `stage_rank` 是新名次，`extensions.rerank` 保存 `original_rank` 和 `score`。阶段结束事件的 `rerank.hits` 包含全部名次，被剔除项标记 `drop_reason=top_k`。
- `retrieval.reranker.timeout_ms` 覆盖等待、加载与全部批次。超时停止等待，正在执行的本地调用可能继续，后续批次跳过。关闭 Registry 会等待资源归还。`on_error: fail` 返回阶段错误，`fallback` 返回带错误的 `degraded` 并保留完整原序。取消始终返回错误。

按[本地模型准备步骤](14-deployment.md#本地向量模型)选择 `--model cross-encoder`。如需单独复现重排冒烟，可在 Linux 上断网运行以下命令。

```bash
unshare -Urn env UV_OFFLINE=1 uv run --locked python examples/check_rerank.py
```

## 单路 BM25

将 `retrieval.routes` 设为 `[{provider: bm25, top_k: 30, timeout_ms: 1000}]`。仅做 BM25 召回时，查询不请求向量。导入仍构建 Dense 索引，查询时仍检查快照的向量空间并按当前编码器计上下文预算。已有双路索引可以直接切换，只有 Dense 的快照需重新导入。

在 BM25 路线的 `tokenizer` 选择 `cjk_mixed`（默认）、`jieba`（安装 `zh` 扩展）或 `sudachipy`（安装 `ja` 扩展，含核心词典）。缺少所选插件依赖时组装失败。显式配置 `tokenizer_fallback: cjk_mixed` 可允许回退并记录警告。通过 `build_tokenizer(config)` 返回的 `requested` 与 `effective` 核对实际选择。专用分词只处理连续的中日文，英文与标识符统一忽略大小写。

在持久工作区用 `workspace.sparse.build(collection_id, generation, chunks, tokenizer)` 对检索文本建库。重开时用 `workspace.sparse.open(collection_id, generation, tokenizer)`，再调用 `index.retrieve(text, limit=route.top_k)`。分词配置、实际插件或词典内容变化时，需另建代次。安装原先缺失的插件也会触发这项检查。

## 本地混合检索

按[单路 Dense 导入](14-deployment.md#单路-dense-导入)准备持久工作区，省略示例的整个 `retrieval` 段即可使用默认双路。切换到双路后重新导入，旧快照没有 BM25 构建。部分更新会从新快照的全部检索文本重建 BM25，包括未改动的文档。任一路写入或回读校验失败，原活动快照保持不变。

```bash
hub="$root/.venv/bin/knowledge-hub"
"$hub" search "演示服务发生超时时最多重试几次？" --filter source_key=guide.md
```

`--filter` 支持 `source_key`、`source_id`、`document_id`、`document_version_id` 和 `chunk_id` 精确匹配。不同字段可重复使用该选项，条件取交集。Python 调用通过 `Registry.search(..., filters={"source_key": "guide.md"})` 传入。路线开始事件的 `filter_sources` 只记录字段与来源，省略值。

`retrieval.execution` 可设为 `serial`。各路的 `timeout_ms` 从各自启动时算起，Dense 包含问题编码。超时后丢弃迟到结果，无法中断的本地调用可能延迟资源关闭。用路线的 `required` 和 `retrieval.min_successful_routes` 指定成功要求。降级响应的 `failed_routes` 映射路线名到错误码。默认 `evaluation.strict_routes` 使这类结果的 `evaluation_eligible` 为假，评估时单列。

## 可见证据与回读

`Registry.search` 成功或降级时返回 `QueryResult`。用 `result.retrieval` 取得排序后的 `RetrievalResult`，用 `result.context_result` 取得含 `items` 和 `tokens_used` 的 `ContextResult`。两者共享 `snapshot_id` 和根 `trace_id`。CLI 分别输出 `candidates`、`context` 和 `tokens_used`。

同版区间通过重叠相连时合为一条证据，取最高排名决定装入顺序，内部按原文顺序展示。`chunk_ids` 记录合并前的所有贡献者。计算覆盖范围只使用最终的 `source_ranges`。将 `evidence_id` 原样传给 `read`，可复读同一版的可见前缀。

按 `retrieval.context.top_k` 和 `max_tokens` 限制输出。Token 消耗为各条可见原文单独编码后的总和，使用当前 Embedding 分词器，排除模型特殊 Token、增强标题和引用元数据。测试用 fixed-vector 和远端 API 每码点计一个单位。远端的切分及上下文预算是估算值，服务端的实际分词可能不同。截断时以可容纳的 Token 结束位置裁剪原文，再对前缀重新计数。

在 `trace show` 中按 Chunk ID 对照融合与重排的 `drop_reason`。`context.hits` 每组列出合并的 Chunk ID 和实际消耗。截断组的 `omitted_chunk_ids` 标出与可见区间完全没有交集的块。无 `rank` 表示未装入，`truncated` 表示只装入前缀，`reason` 区分条数上限和 Token 不足。

## 可解释性验收

对源样本设定 Dense 为 A、B，BM25 为 B、C。B 累积 `1/62 + 1/61`，应排在 A 和 C 前。若重排后 B 跌出限制，Trace 必须显示最终出现排名与首次淘汰位置。没有被召回显示为空，不能写成分数零。固定 Top-K 与固定上下文预算分列报告，默认基础回归使用 Top-K。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
