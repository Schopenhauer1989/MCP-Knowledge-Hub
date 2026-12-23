# 15 · 独立使用指南与客户端接入

[可选指南](../examples/skills/knowledge-hub/SKILL.md)由客户端读取。服务和 Python 包不安装、发现或执行它。先不装指南试用，再按需安装。实测范围见[客户端验收记录](../planning/acceptance-criteria.md#客户端验收记录)。

## 准备独立目录

在已激活[发行包环境](14-deployment.md#安装发行包)的 Bash 中，从同版源码根目录开始。下例只使用公开样例。[R30](../planning/decision-record.md#r30) 的两套 Codex 配置共用下列步骤。每轮从源码根目录另建项目，配置 A 用第一组变量，配置 B 用第二组。外部客户端可能把检索到的内容发送给其模型，接入自己的文档前先确认权限。

先单独执行 `bash --noprofile --norc`，在这个子 Shell 中完成一轮，用完执行 `exit`。下面的检查会在存在配置覆盖时提前退出，防止常规命令读写其他工作区，原终端的设置不变。

```bash
require_demo_environment() {
  python3 -I -c 'import os, sys
if any(key.startswith("MKH__") for key in os.environ):
    sys.exit("检测到 MKH__ 覆盖，已停止。请使用无覆盖的终端。")'
}
require_demo_environment || exit 1
root=$PWD
prefix=knowledge-hub
port=18308
HUB_CLI=$(command -v knowledge-hub) || exit 1
work=$(mktemp -d) || exit 1
mkdir "$work/client" && cd "$work/client" || exit 1
XDG_DATA_HOME="$work" "$HUB_CLI" demo > ../demo.json || exit 1
HUB_WORKSPACE=$(python3 -c 'import json; print(json.load(open("../demo.json"))["workspace"])') || exit 1
export HUB_CLI HUB_WORKSPACE
(cd "$HUB_WORKSPACE" && "$HUB_CLI" doctor)
```

配置 B 在准备独立目录后执行以下赋值，覆盖本终端的 A 变量。

```bash
prefix=knowledge-hub-b
port=18318
```

Stdio 由客户端启动。若选 Streamable HTTP，先在同一终端运行以下命令。等服务就绪后再连接。按实际打印的地址核对端口，两端都要用同一个令牌。不要把令牌写入文件或对话。

```bash
export HUB_MCP_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe())')"
(cd "$HUB_WORKSPACE" && exec "$HUB_CLI" mcp --transport http --port "$port") &
server_pid=$!
```

## 仅本次连接

每次选择一种传输。以下示例不写入用户配置。先在终端用 `read -r question` 输入下方查证任务并回车。Codex CLI 需要有效登录。切换工作区时更新环境变量并重启相应客户端与服务。

Stdio 用已安装的 CLI 及配置目录的绝对路径。这里用 TOML 单引号字符串，路径不能含单引号。

```bash
stdio="mcp_servers.$prefix-stdio={command='$HUB_CLI',cwd='$HUB_WORKSPACE',args=['mcp'],required=true}"
http="mcp_servers.$prefix-http={url='http://127.0.0.1:$port/mcp',bearer_token_env_var='HUB_MCP_TOKEN',required=true}"
codex exec --ignore-user-config --ephemeral --skip-git-repo-check -s read-only -c "$stdio" "$question"
```

HTTP 将最后一行的 `"$stdio"` 换为 `"$http"`。用完 HTTP 后，在原终端执行 `kill "$server_pid"` 并 `unset HUB_MCP_TOKEN`。

## 选装指南

在客户端项目根目录操作。先退出客户端。若目录已存在就停止，保留原文件。

```bash
guide="$root/examples/skills/knowledge-hub/SKILL.md"
dest=".agents/skills/knowledge-hub"
mkdir -p "$(dirname "$dest")" && mkdir "$dest" && cp "$guide" "$dest/SKILL.md"
```

重新启动后，Codex 输入 `$knowledge-hub` 加任务。移除时只对本次新建的副本执行 `cmp "$guide" "$dest/SKILL.md" && rm "$dest/SKILL.md" && rmdir "$dest"`。若已改动，先保留并自行核对。重启客户端后无需更改 MCP 配置。

## 四格手测

对每个“配置 × 传输”分别记录版本、日期、连接、工具发现、检索、回读、Trace 对应和关闭 Agent 后的结果。先不装指南，确认 MCP 服务本身可用。再安装指南，重复下列任务。导入通过 CLI 完成，完整轨迹也从 CLI 或 Dashboard 查看。MCP 只负责读取集合、搜索并回读原文。

> 在已导入样例的 demo 集合中查出超时重试次数和触发告警的条件。为两个结论分别给出原文，再定位对应的检索记录。

预期为两次与连续三次探测失败，两个来源分别指向 guide.md 和 ops.md。外部客户端负责组织答案，服务内 Agent 事件数为零。另问值班电话，样例中没有该信息。未测试的格子标记待测。

## 官方参考

- [Codex 的 MCP 配置](https://developers.openai.com/codex/mcp/) 与 [目录规则](https://developers.openai.com/codex/skills/)
- [MCP 传输规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports) 与 [工具规范](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)

---

[返回总览](../README.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
