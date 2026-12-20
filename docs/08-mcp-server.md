# 08 · MCP 接口与外部调用

**入口**　Stdio 为默认传输。Streamable HTTP 仅回环监听，建议端点 `/mcp`。两种方式共享应用服务、工具定义、数据权限和错误映射。Stdio 的 stdout 只输出 MCP 协议消息，普通日志使用 stderr 或本地持久化。

| 工具 | 必要输入与边界 | 返回重点 |
|---|---|---|
| list_collections | 可选 cursor、limit | 可访问集合和分页游标 |
| list_documents | collection，限制 page size | 文档标识、版本与标题 |
| get_document_metadata | document_id，可选版本 | 来源、状态、页码是否可用 |
| search_knowledge | query、collection，可选 top_k、filters、mode、max_tokens | 证据、来源、状态、trace_id |
| get_chunk | chunk_id、集合或已授权证据句柄 | 指定版本原文和范围 |
| get_related_chunks | chunk_id、受限窗口 | 同版相邻片段，含引用 |
| read_document | 授权文档版本与页码或字符范围 | 有界原文，超限标 truncated |
| ask_knowledge | 显式开放时接收问题与范围 | 回答、证据状态、缺口、引用、trace_id |

前七个为默认只读工具，最后一个按开关注册。调用者不能传入路径、Provider 凭据、插件实现或任意本地命令。查询必须以配置允许的集合、预算和策略为上限。禁止通过只读工具触发导入、删除、重建和配置写入。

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

两个客户端分别测试 Stdio 与 HTTP。每次列集合、查样例、回读命中区间、对照 Trace，再禁用 Agent 检查工具列表。另测超时、无命中和失效引用。M2 先验收 Stdio，M6 补齐 HTTP。客户端的独立安装说明见 [外部使用指南](15-external-skill.md)。

---

[返回总览](../README.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
