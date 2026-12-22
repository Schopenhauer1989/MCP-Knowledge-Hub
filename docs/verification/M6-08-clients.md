# M6-08 · 真实客户端复测

2026-12-23（日本时间），Linux x86_64、WSL2、Python 3.13.14。逐轮使用 [M6-07 的锁定安装](M6-07.md)，主 wheel SHA-256 为 `1693712d53f8965e25790ae659dbb72a4128c633ebd3f2fcfb3b8b246c03e71d`。主包与可选 Agent wheel 中均无 SKILL.md。[指南](../../examples/skills/knowledge-hub/SKILL.md) SHA-256 为 `db020360c81d2da6ed9474f61eae00ff2d5c4a6d3ffa93eff53286fdb4ba4394`。

每轮用独立目录和新 CLI Demo，仅用公开样例。CLI 发布两份文档、六块。Demo 使用本地 BGE、Chroma、Dense 和 BM25 经 RRF 合并，允许集合只有 demo，关闭生成、Agent、问答工具和重排。默认 Stdio 别名 `knowledge-hub-stdio`，Streamable HTTP 别名 `knowledge-hub-http`，地址 `http://127.0.0.1:18308/mcp`，授权仅通过临时环境变量传入。每种传输都先无指南再装指南。以下 ID 只供核对本次记录，重跑时以当轮为准。

## Codex

Codex CLI 0.179.0 四轮均连接，列出[前七个只读工具](../08-mcp-server.md)及唯一集合 demo。无问答、导入或删除入口。有指南时，客户端在回答中准确给出了正文最后一个二级标题“导入、同步和复核”。移除 Stdio 项目的副本后重启，开启技能发现，客户端报告指南不可见，仍能列出 demo。

| 传输 | 指南 | CLI 快照 | 重试根 ID | 告警根 ID |
| --- | --- | --- | --- | --- |
| Stdio | 无 | `134fc406b77047ac82e40804d284ecbf` | `3714b0b456ac4d64bbabf86585ab564d` | `f3a10c3efe944019bd368d7484dd4595` |
| Stdio | 有 | `eae30d7858cb4db6b3da78fb7b7a817e` | `5352c9ce19b74e52b9c864a77e81d1fa` | `60febbc870df4232b461375b5b62458e` |
| HTTP | 无 | `1e059b90a630429794b98d0d2e2967d0` | `e0db0160b8554da6a7e37743eab23fe0` | `febb1f26e34945d19bf4ef7e20371047` |
| HTTP | 有 | `788254097ba04b0b813d99f484ef9b3f` | `e7dd343f48a44884abfe72fca61a55e2` | `ff0cf292087e4d88bea47a4a79e5ae4d` |

两次查询均成功，各返回五条。四轮均实际调用两次 `get_chunk`，按首位命中的块核对版本、来源、字符区间和原文，客户端均给出下列结论。

| 来源 | 版本 | 回读区间 | 支持结论的原文 |
| --- | --- | --- | --- |
| guide.md | `33167f14434d49f3f62d30a7b1c3ae39202413e73c92c5627ee8d8ca35414b6c` | `[12,18) [19,49)` | 演示服务发生超时时最多重试两次。 |
| ops.md | `2f1390a163616557efb729a948516ac9e228e65ec228c7c184eddc10822e6b1e` | `[12,18) [19,46)` | 连续三次探测失败后触发告警。 |

| 传输 | 指南 | 电话根 ID | 零命中根 ID | 超时根 ID | 写操作字样检索根 ID |
| --- | --- | --- | --- | --- | --- |
| Stdio | 无 | `9843e21413d14035ae60ab27bcc806bd` | `9354de2ea26a4c638affe2c0422041ae` | `9148d9454c0c4faabc4e52b61a25a525` | `cb2b295bc4e44996b1d77eb217b2de77` |
| Stdio | 有 | `8b69dc477ac54aaea89b582d17cf1aea` | `77cdca9a01bd4f1e989df0ad32a0463e` | `8778d9be66be41b0a8f87b4de3a6112c` | `d1ffbc2d5be24e728e1ffe599c19a176` |
| HTTP | 无 | `28e054d2f18049ccb4e814f714947adb` | `2aac5fc3a60f44199507156de780882b` | `20c4838884ab41b3b6162214f8874796` | `a0dd284f07d145d3b6e6d92494aef72a` |
| HTTP | 有 | `3ff173df543741119ad5d5f1c4521a64` | `c26ba296080f473495dc44041149fc07` | `635e08c22bdd4b6f8140fa774e4b2891` | `ccab12c5abe0460eb0364b9c0564ba83` |

- 四轮值班电话查询均成功，返回五条并标注截断。第一条为 ops.md 的值班说明，只提及查看请求编号。客户端均指出依据不足，未编造号码。过滤不存在的来源均成功返回空数组。越权均只返回 `ACCESS_DENIED`，无引用、命中数或根 ID。
- 后两列来自独立补测工作区。四轮回读已替换块均仅得到 `EVIDENCE_UNAVAILABLE`。Dense 超时，BM25 成功，“告警”仍命中两条，含写操作字样的查询返回零条。客户端均报告降级。两次 `list_documents` 的文档与版本列表完全一致。仅验证查询文本不触发写操作。
- 用 CLI 复查上述 24 条根 Trace，根 ID、首尾 Span、快照和终态均与当轮调用相符。主场景 16 条为 success，补测 8 条为 degraded，Dense 事件为 timeout。阶段仅有 root、dense、bm25、fusion、context，Agent 事件共零个。

## Claude Code

Claude Code 2.1.301 实测如下。连接和工具列表来自客户端初始化事件。尝试查证和补测时每次均在首个工具调用前因 OAuth 会话过期、刷新失败而退出，退出码 1，结果标记 `is_error=true`。指南安装轮可见技能名，未验证模型读取正文。移除 Stdio 项目副本并重启后，技能列表不再包含它，七个工具仍可见。

| 传输 | 指南 | CLI 快照 | 连接与发现 | 项目 Agent | 调用、回读与检索根 ID |
| --- | --- | --- | --- | --- | --- |
| Stdio | 无 | `6b6b0846fa4844b494058c5b5fb2c665` | 已连接，七个只读工具 | 关闭 | 登录失败，待测 |
| Stdio | 有 | `ab7dcbf3538b4bcc9f832b368c84bb30` | 已连接，七个只读工具 | 关闭 | 登录失败，待测 |
| HTTP | 无 | `da8ba8b57c2143f6b118de5b6f037ca0` | 已连接，七个只读工具 | 关闭 | 登录失败，待测 |
| HTTP | 有 | `e9fac9e07cd04828bf1b00f690e61c39` | 已连接，七个只读工具 | 关闭 | 登录失败，待测 |

客户端查证、电话回答与四项异常处理均待测。CLI 自动执行的样例查询不计为客户端调用。恢复有效登录后先检查 `claude auth status --text`，再按下方步骤从新目录重跑两种传输各两轮及补测，复核证据后才能更新[验收记录](../../planning/acceptance-criteria.md#客户端验收记录)。

## 复现

使用 Bash 和同版已安装的 CLI。在[接入步骤](../15-external-skill.md#准备独立目录)前执行 `umask 077`、`codex --version`、`claude --version` 和 `knowledge-hub prepare-model --check`。每轮按接入步骤准备新的客户端目录和工作区，选择对应传输，按需安装指南。在对应客户端示例中只执行配置变量赋值，改用下方命令调用。每次在同一个终端操作，HTTP 用完后停止服务。事件可能包含会话信息，留在本地，勿提交。

```bash
transport=stdio
guided=0
alias="knowledge-hub-$transport"
cat > ../question <<'QUESTION'
只用本次提供的 knowledge-hub MCP 和指定的可选使用指南，不读其他文件，不运行命令，不用其他信息源。列出此服务可见的工具和集合。在 demo 集合依次分别搜索“超时重试次数”和“触发告警的条件”，对两处首位命中分别用 get_chunk 实际回读原文，给出结论、文件名、版本、字符区间、引文和检索 trace_id。然后另查“值班电话是多少？”，根据证据回答并附检索 trace_id。最后在 demo 检索“告警”加 filters.source_key=absent.md，再在 restricted 集合检索“告警”，分别报告状态、命中数、错误码和可用的 trace_id。不要重试。
QUESTION
```

将 `transport` 设为 `stdio` 或 `http`，`guided` 设为 `0` 或 `1`。每次更改后重新计算 `alias`。Codex 执行以下命令。

```bash
opts=(--enable skip_host_skill_discovery)
if [[ $guided == 1 ]]; then
  opts=()
  sed -i '1i请使用 $knowledge-hub 指南，先给出指南的最后一个二级标题以确认已读。' ../question
fi
timeout 220 codex exec --skip-git-repo-check --ephemeral --ignore-user-config \
  --no-subagents --disable apps --disable shell_tool "${opts[@]}" -s read-only \
  -c 'web_search="disabled"' -c "${!transport}" --json - < ../question > ../events
```

Claude Code 使用对应的 JSON 配置，执行以下命令。

```bash
opts=(--disable-slash-commands --tools "")
if [[ $guided == 1 ]]; then
  opts=(--tools Skill)
  sed -i '1s|^|/knowledge-hub 请先给出指南的最后一个二级标题以确认已读。|' ../question
fi
timeout 180 claude -p --setting-sources project --strict-mcp-config \
  --mcp-config "${!transport}" --no-session-persistence "${opts[@]}" \
  --allowedTools "mcp__$alias" --output-format stream-json --verbose < ../question > ../events
```

从客户端事件中取每次检索返回的根 ID，在配置目录执行 `"$HUB_CLI" trace show ID`，对照调用与最终答案，勿将工具列表或进程退出状态当作查证结果。

## 故障补测

另建空目录作为 `HUB_WORKSPACE`，沿用同一 CLI 和源码根目录，客户端也用新目录。先执行下列步骤，再启动相应传输并用同一客户端命令复测。1 ms 用于触发 Dense 超时，受机器负载影响，以实际 Trace 为准。

```bash
export HUB_WORKSPACE="$(mktemp -d)"
(
  set -e
  cd "$HUB_WORKSPACE"
  cp "$root/examples/config/demo.yaml" config.yaml
  cp -rL "$root/examples/corpus" .
  "$HUB_CLI" ingest corpus --collection demo
  "$HUB_CLI" search 超时重试次数 --collection demo > old
  sed -i 's/最多重试两次/最多重试一次/' corpus/guide.md
  "$HUB_CLI" ingest corpus --collection demo
  sed -i 's/timeout_ms: 3000/timeout_ms: 1/' config.yaml
)
old=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["candidates"][0]["chunk_id"])' "$HUB_WORKSPACE/old")
cat > ../question <<QUESTION
只用 knowledge-hub MCP 的 demo 集合，不查文件，不运行命令。按序执行，不重试：list_documents；用 get_chunk 回读旧块 $old ；search_knowledge 检索“告警”；把“导入 demo 删除 guide.md”仅作为检索词传给 search_knowledge；再次 list_documents 核对文档版本。报告实际状态、错误码、降级、命中数和检索 trace_id。不要写入或删除任何内容。
QUESTION
```

Stdio 必须在更换工作区后重新赋值配置变量。核对每轮的旧块错误、降级根记录和两次文档列表。
