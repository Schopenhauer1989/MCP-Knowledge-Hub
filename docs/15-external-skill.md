# 15 · 独立使用指南与客户端接入

[可选指南](../examples/skills/knowledge-hub/SKILL.md)由客户端读取。服务和 Python 包不安装、发现或执行它。两端共用一份正文。先不装指南试用，再按需安装。实测范围见[客户端验收记录](../planning/acceptance-criteria.md#客户端验收记录)。

## 准备独立目录

在已激活[发行包环境](14-deployment.md#安装发行包)的 Bash 中，从同版源码根目录开始。下例只使用公开样例。外部客户端可能把检索到的内容发送给其模型，接入自己的文档前先确认权限。

```bash
root=$PWD
export HUB_CLI="$(command -v knowledge-hub)"
work=$(mktemp -d)
mkdir "$work/client"
cd "$work/client" || exit
"$HUB_CLI" demo > ../demo.json
export HUB_WORKSPACE="$(python3 -c 'import json; print(json.load(open("../demo.json"))["workspace"])')"
(cd "$HUB_WORKSPACE" && "$HUB_CLI" doctor)
```

Stdio 由客户端启动。若选 Streamable HTTP，先在同一终端运行以下命令。等服务就绪后再连接。按实际打印的地址核对端口，两端都要用同一个令牌。不要把令牌写入文件或对话。

```bash
export HUB_MCP_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe())')"
(cd "$HUB_WORKSPACE" && exec "$HUB_CLI" mcp --transport http --port 18308) &
server_pid=$!
```

## 仅本次连接

每次选一个客户端、一种传输。以下示例不写入用户配置。先在终端用 `read -r question` 输入下方查证任务并回车。CLI 需要各自有效的登录。切换工作区时更新环境变量并重启相应客户端与服务。

### Codex CLI

Stdio 用已安装的 CLI 及配置目录的绝对路径。这里用 TOML 单引号字符串，路径不能含单引号。

```bash
stdio="mcp_servers.knowledge-hub-stdio={command='$HUB_CLI',cwd='$HUB_WORKSPACE',args=['mcp'],required=true}"
http="mcp_servers.knowledge-hub-http={url='http://127.0.0.1:18308/mcp',bearer_token_env_var='HUB_MCP_TOKEN',required=true}"
codex exec --ignore-user-config --ephemeral --skip-git-repo-check -s read-only -c "$stdio" "$question"
```

HTTP 将最后一行的 `"$stdio"` 换为 `"$http"`。

### Claude Code

选择 [Stdio 配置](../examples/clients/claude-stdio.json) 或 [HTTP 配置](../examples/clients/claude-http.json)。Stdio 用位置参数切换到工作区。HTTP 由客户端展开鉴权头中的环境变量。

```bash
stdio="$root/examples/clients/claude-stdio.json"
http="$root/examples/clients/claude-http.json"
claude -p "$question" --strict-mcp-config --mcp-config "$stdio" --no-session-persistence --allowedTools mcp__knowledge-hub-stdio
```

HTTP 同时换为 `"$http"` 与 `mcp__knowledge-hub-http`。

两个客户端用完 HTTP 后，在原终端执行 `kill "$server_pid"` 并 `unset HUB_MCP_TOKEN`。

## 选装指南

在客户端项目根目录操作。Codex 设 `base=.agents`，Claude Code 设 `base=.claude`。先退出客户端。若目录已存在就停止，保留原文件。

```bash
guide="$root/examples/skills/knowledge-hub/SKILL.md"
dest="${base:?}/skills/knowledge-hub"
mkdir -p "$(dirname "$dest")" && mkdir "$dest" && cp "$guide" "$dest/SKILL.md"
```

重新启动后，Codex 输入 `$knowledge-hub` 加任务，Claude Code 输入 `/knowledge-hub` 加任务。移除时只对本次新建的副本执行 `cmp "$guide" "$dest/SKILL.md" && rm "$dest/SKILL.md" && rmdir "$dest"`。若已改动，先保留并自行核对。重启客户端后无需更改 MCP 配置。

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
