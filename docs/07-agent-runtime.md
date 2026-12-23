# 07 · 可选 Agent 与回答策略

**责任范围**　内置 Agent 在同一 Python 运行时调用本地应用服务。默认配置中关闭，基础安装不导入它。它包含 Tool Registry、事件化循环和证据策略。外部分发的项目指南不属于运行时。

## 一次请求的状态

```mermaid
flowchart TD
    Q["问题与权限"] --> R["首次检索"]
    R --> A["判断证据充分性"]
    A -->|缺少证据且有预算| B["改写缺口并补检一次"]
    B --> M["合并原始证据"]
    M --> A
    A -->|充分| G["生成带引用回答"]
    A -->|用尽预算或证据冲突| F["部分回答、拒答或标识冲突"]
```

- 入口先建立 run_id、截止时间、工具白名单与剩余预算。一个根 trace_id 贯穿请求。首次检索和补检分别有 pipeline_trace_id，并记录 parent_run_id。模型请求、失败、取消也必须留下终止事件。
- 模型只得到必要指令、当前用户输入、预算内证据和工具结果摘要。候选全集和诊断数据留在执行状态及 Trace 中。工具参数须通过 Schema、权限、集合范围及预算校验。
- 只允许本地查集合、检索、读片段及授权范围内原文等只读操作。首次检索计入次数。任意模型工具调用都不能绕过检索计数。读取片段亦受工具总量和文本预算控制。请求重放不重置计数。
- 默认上限建议为检索 2 次、工具 5 次、总时间 60 秒。每次工具调用前检查预算。LLM 判断和输出调用也受总时限、模型轮数及 Token 预算限制。重复改写没有产生新信息时提前停止。

## R20 与 R21

规则先查空结果、显式要求的对象、文档和时间约束。需要语义判断的任务由 LLMAssessor 输出 sufficient、missing_aspects、evidence_ids、suggested_query。校验引用 ID 和结构，拒绝未见过的证据。异常时依据可信的规则结果保守处理，记录降级，禁止默认判为充分。补查只能针对缺失部分，沿用原快照和硬过滤。

| 状态 | 响应行为 |
|---|---|
| complete | 必要方面均有支持，给出引用 |
| partial | 默认策略只输出有据部分，列出缺失方面 |
| insufficient | 没有可支持内容或 strict 模式下依据不足，停止推断 |
| conflicting | 明确展示相互冲突的来源，不擅自消解 |
| error | 工具、模型或服务故障，保留诊断标识 |

## Basic RAG

关闭 Agent 时，应用调用 `Registry.search` 取得纯检索结果。启用 [generation](02-configuration.md) 并选好 `active.llm` 后，用相同的工作区、问题和集合调用 `Registry.ask` 可做一次检索和一次生成。空证据直接返回 `insufficient`。模型故障或引用无效时返回带根 `trace_id` 的 `ContractError`，可据此定位失败阶段。

生成模型只收到最终可见证据。它必须按[回答契约](../src/mcp_knowledge_hub/contracts/answer.py)输出 JSON，逐条复制所引证据的完整引用字段。引用只对应合并、截断后的可见区间，可用 `read` 按 `evidence_id` 回查。此校验不能证明回答在语义上得到原文支持。可运行[离线示例](../tests/test_basic_rag.py)检查请求和回读。

## 启用有界问答

在源码仓库运行 `uv sync --locked --no-dev --extra agent`，用该环境的 `.venv/bin/knowledge-hub` 运行命令。沿用 Basic RAG 的生成配置，设置 `features.agent: true`，用 `doctor` 检查依赖。调用 `Registry.ask_agent` 时可传入 `policy="strict"`。通过 [Stdio](08-mcp-server.md#本地-stdio) 提供问答还需允许 `mcp.expose_ask`。停用时先关闭 `features.agent` 并重启服务，再运行 `uv sync --locked --no-dev` 移除可选包。开发依赖包含 Agent，验证卸载时请保留 `--no-dev`。

同一请求沿用首轮快照、集合和过滤条件，补检只能增加当前权限下可见的证据。活动版变化不切换快照，已删除的版本返回 `EVIDENCE_UNAVAILABLE`。用根 ID [回查决策和检索](10-observability.md#按-id-复盘)，或用固定样本[比较覆盖](09-evaluation.md#对照流程)。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
