# 08 · MCP 接口与外部调用

**入口**　Stdio 为默认传输。Streamable HTTP 仅回环监听，端点 `/mcp`。两种方式共享应用服务、工具定义、数据权限和错误映射。Stdio 的 stdout 只输出 MCP 协议消息，普通日志使用 stderr 或本地持久化。

| 工具 | 必要输入与边界 | 返回重点 |
|---|---|---|
| list_collections | 可选 cursor、limit | 可访问集合和分页游标 |
| list_documents | collection，限制 page size | 文档标识、版本与标题 |
| get_document_metadata | document_id，可选版本 | 来源、状态、页码是否可用 |
| search_knowledge | query、collection，可选 top_k、filters、mode、max_tokens | 证据、来源、状态、trace_id |
| get_chunk | chunk_id、集合或已授权证据句柄 | 指定版本原文和范围 |
| get_related_chunks | chunk_id、受限窗口 | 同版相邻片段，含引用 |
| read_document | 授权文档版本与页码或字符范围 | 有界原文，超限标 truncated |
| ask_knowledge | question、collection，可选 filters、policy | 回答、证据状态、degraded、缺口、引用、trace_id |

默认仅提供前七个只读工具。`search_knowledge` 始终直达检索。调用者不能传入路径、Provider 凭据、插件实现或任意本地命令。查询必须以配置允许的集合、预算和策略为上限。禁止通过只读工具触发导入、删除、重建和配置写入。

## 本地 Stdio

按[单路 Dense 导入](14-deployment.md#单路-dense-导入)准备持久工作区。让每个客户端在同一份 `config.yaml` 所在目录启动 `knowledge-hub mcp`，可显式加 `--transport stdio`。本地配置需要开启 `features.mcp`。当前使用 Unix 域套接字，适配器退出时取消本连接的请求，最后一端断开后核心释放工作区。再次导入前先关闭所有适配器。查询期间可另开终端运行 `knowledge-hub trace show TRACE_ID`。

`knowledge-hub core-status` 查询现有核心，不启动新实例。需要固定连接目标时，将诊断中的 `workspace_id` 和 `interface_version` 分别传给 `mcp --workspace-id` 和 `--interface-version`。启动时工作区正被占用，适配器会向 stderr 报告一次 `CORE_WAITING_FOR_WORKSPACE`，并在等待期限内重试。就绪超时可用 `--ready-timeout-ms` 调整。工作区的 `core.jsonl` 记录初始化和取消事件。连接拒绝时检查配置指纹是否一致，切换配置需重启。每次调用都会重新检查集合权限，撤权无需重启。扩大权限需重启核心。

核心就绪时，`core-status` 的 `active_requests` 和 `request_limit` 分别表示占用中的工具请求数和并发上限。已取消的请求会占用名额直到后台工作结束。并发已满时返回可重试的 `CORE_BUSY`。

用 `list_documents` 的 `document_id` 和 `document_version_id` 调用 `read_document`，传入规范化正文的零基字符区间 `[start, end)`。每次最多读取 4096 个字符，按返回的 `source_ranges` 末端继续。用命中的 `collection` 和 `chunk_id` 回读原块或同版窗口。仅开放活动快照中的版本，失效引用返回 `EVIDENCE_UNAVAILABLE`。compact 节选最多 160 个字符，`evidence_id` 与引用区间都对应所示文本。

[启用问答](07-agent-runtime.md#启用有界问答)且配置 `mcp.expose_ask: true` 后，客户端可发现并调用 `ask_knowledge`。例如传入 `{"question":"演示服务发生超时时最多重试几次？","collection":"demo","policy":"strict"}`。默认 `partial` 仅回答有依据的部分，`strict` 在缺证据时拒答。任一轮检索或语义判定降级时，`degraded` 为真。返回的 `citations` 包含文档和版本 ID，可按每个 `source_ranges` 的 `start`、`end` 调用 `read_document`。根 `trace_id` 供本机复盘，工具响应不附执行记录。

## 本机 HTTP

在同一配置目录运行 `knowledge-hub start`。终端打印的回环地址是管理入口。`--port` 覆盖 `mcp.port`，默认 8000。在启动进程和受信任的 MCP 客户端中设置同一个随机环境变量 `HUB_MCP_TOKEN`，客户端访问该地址的 `/mcp` 时使用 Bearer 授权。未设置令牌或关闭 `features.mcp` 时管理入口仍可用，协议请求被拒绝。仅需协议端点时用 `knowledge-hub mcp --transport http`，必须设置令牌。切换令牌时重启相应监听入口。

若客户端提供 Origin，必须与监听地址一致。可用 `X-Workspace-Id` 和 `X-Interface-Version` 固定连接目标，值取自 `core-status`。多个入口用不同端口，共享现有核心，最后一个入口退出后释放工作区。令牌只供协议调用，浏览器使用[本地管理会话](11-dashboard.md#本地-api-约定)。

## 请求与响应示意

```json
{"query":"演示服务发生超时时最多重试几次？","collection":"demo","mode":"standard","top_k":5,"max_tokens":1024}
```

```json
{
  "trace_id": "trace-example",
  "snapshot_id": "snapshot-demo-1",
  "status": "success",
  "degraded": false,
  "truncated": false,
  "results": [{
    "evidence_id": "ev-a",
    "chunk_id": "chunk-a",
    "collection": "demo",
    "document_version_id": "demo-a-v1",
    "rank": 1,
    "text": "演示服务发生超时时最多重试两次。",
    "source_ranges": [[19,35]],
    "source": {"file":"guide.md","title":"演示服务使用手册"}
  }]
}
```

标准模式返回预算内正文及来源。compact 模式用受限节选替换正文，保留回读 ID 与截断标识。传输层从同一对象生成 MCP 结构化内容和兼容文本，不在返回中附上全量 Trace。无命中返回空列表。执行失败返回稳定错误码，访问越权不泄露其他集合的内容或内部路径。

## 客户端验收

按 [R30](../planning/decision-record.md#r30) 对每套配置分别测试 Stdio 与 HTTP。每次列集合、查样例、回读命中区间、对照 Trace，在禁用 Agent 时检查工具列表。另测超时、无命中和失效引用。各阶段范围见[客户端验收记录](../planning/acceptance-criteria.md#客户端验收记录)。客户端的独立安装说明见 [外部使用指南](15-external-skill.md)。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
