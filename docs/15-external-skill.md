# 15 · 独立使用指南与客户端接入

**独立交付物的范围**　为安装项目的用户提供一份可选的项目使用指南，供 Codex 和 Claude Code 读取。它与 Python 运行包、服务端注册表和 Agent 循环相互独立。服务器不安装、不发现也不执行该指南。这里规定安装与验收，不发布尚未实现的工具。

| 客户端 | 可选的项目级安装位置 | 本地传输 |
|---|---|---|
| Codex CLI | `.agents/skills/knowledge-hub/SKILL.md` | Stdio、Streamable HTTP |
| Claude Code | `.claude/skills/knowledge-hub/SKILL.md` | Stdio、Streamable HTTP |

两端共享一份指南正文。仅入口命令、所在目录与客户端配置示例按客户端区分。使用者按需安装，不更改其现有配置。正文覆盖安装与 doctor、选择 Profile、导入与同步预览、MCP 接入、检索与回读、查看 Trace、评估和故障定位。支持文件按需加载，不包含开发行为规范。

## 待 CLI 实现后使用的客户端命令

选用与实际启动方式对应的一组命令。同一客户端测试两个传输时使用不同别名以免覆盖。运行前确认命令指向正确环境，HTTP URL 使用实际服务地址。

```bash
codex mcp add knowledge-hub -- knowledge-hub mcp --transport stdio
claude mcp add --transport stdio knowledge-hub -- knowledge-hub mcp --transport stdio

codex mcp add knowledge-hub-http --url http://127.0.0.1:8000/mcp
claude mcp add --transport http knowledge-hub-http http://127.0.0.1:8000/mcp
```

HTTP 如需认证，在用户本地配置注入凭据，不将令牌写入示例。各阶段范围见[客户端验收记录](../planning/acceptance-criteria.md#客户端验收记录)。安装与运行行为按发布时实际客户端再验证。

## 四格手测

对每个“客户端 × 传输”分别记录版本、日期、连接、工具发现、检索、回读、Trace 对应和关闭 Agent 后的结果。先不装指南，确认 MCP 服务本身可用。再安装指南，重复下列任务。导入通过 CLI 完成，完整轨迹也从 CLI 或 Dashboard 查看。MCP 只负责读取集合、搜索并回读原文。

> 在已导入样例的 demo 集合中查出超时重试次数和触发告警的条件。为两个结论分别给出原文，再定位对应的检索记录。

预期为两次与连续三次探测失败，两个来源分别指向 guide.md 和 ops.md。外部客户端负责组织答案，服务内 Agent 事件数为零。另问值班电话，样例中没有该信息。未测试的格子标记待测。

## 官方参考

- [Codex 的 MCP 配置](https://developers.openai.com/codex/mcp/) 与 [目录规则](https://developers.openai.com/codex/skills/)
- [Claude Code 的 MCP 配置](https://code.claude.com/docs/en/mcp) 与 [目录规则](https://code.claude.com/docs/en/skills)
- [MCP 传输规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports) 与 [工具规范](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)

---

[返回总览](../README.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
