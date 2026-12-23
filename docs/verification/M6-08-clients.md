# M6-08 · 真实客户端复测

## 审查修复后候选包复测

2026-12-23（日本时间），Linux x86_64、Python 3.13.14、codex-cli 0.179.0。按 [R30](../../planning/decision-record.md#r30) 重新执行 [M6-08](M6-08.md) 的八轮查证和故障补测。两套配置均使用同版 Codex。工作区、快照和根 Trace 均独立于[前次实测](#codex)。

- 构建提交 `4eed8694bc67d348f92a83c139a4b200c6efd81f`，主 wheel 0.1.0 SHA-256 `afc1126d9841e622b6340017adc97fd08c533b3344c2b941ee0b715f09c19c1f`。
- 可选 Agent wheel SHA-256 `76fb57b45dc7b26073003cc6bb632c2d901eb4c1ef56c5b60249b8d055df5a75`。两包均通过 `sha256sum -c SHA256SUMS`，主包 90 个运行文件与安装目录逐一相符。两包均无指南。
- [指南](../../examples/skills/knowledge-hub/SKILL.md) SHA-256 `db020360c81d2da6ed9474f61eae00ff2d5c4a6d3ffa93eff53286fdb4ba4394`。在无 `MKH__*` 覆盖的独立环境中按[接入示例](../15-external-skill.md#准备独立目录)和[复现命令](#复现)操作，沿用相同输入。A、B 分别使用不同别名和回环端口，HTTP 令牌仅由临时环境变量传入。

### 双文档查证

每种传输分别在无指南和安装指南后运行。各轮用 CLI Demo 导入两份样例、六块，仅允许 demo。项目端生成、Agent、问答和重排关闭。八轮均连接成功，只发现七个只读工具。安装指南后均能复述最后一个二级标题。两套 Stdio 配置移除指南并重启后均不再发现它，仍可列出 demo。

| 配置 | 传输 | 指南 | 快照 | 重试根 ID | 告警根 ID | 电话根 ID | 零命中根 ID |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | Stdio | 无 | `3854960d34974ceeb13aa0d4d5c72814` | `a13cc23e57ce4836b70538c81c7e8a48` | `0263ddbd297f480199c8754a6024cacf` | `b14f676892e34acfa9dce5258eb6bfdc` | `8d35c03f28ab48f3b99088f66115d739` |
| A | Stdio | 有 | `32352e19cb6f43438697d832d37b6a53` | `124f1970855a4f16b8d90816ae974a99` | `3cc3aff047514b4b8ef4d74f5b7abd27` | `b2d7fb7851e740ab9ee280d3b417fcc1` | `35d1f3ac75f24cdba83ca33a56133197` |
| A | HTTP | 无 | `63aa0d7d4e4b4b4bb5e1a6020092850e` | `6d8c4be1acd2438790ac122feb3ca350` | `ec9e9ccc8c094dc181384321c92baa54` | `e6e96499926e4ee6a9cf27833fe080de` | `c47cd7c11cd94b09ae58f1f3c037e29d` |
| A | HTTP | 有 | `fc528736f96c4a3dbbd41c1b368c3067` | `53382988146e4e7ab36760cbf6865387` | `450b31a5181b4ba788a44870ae4590a7` | `2932a92599934e7681a9fa62b56e7823` | `3b9f75301cb649f4b991d49d9414dec9` |
| B | Stdio | 无 | `be48317abe944b7aaca3e63db185881b` | `ab11b722f20342dca06a20ece9c2dce7` | `7e4b1d3017014e058ad09f4bd44f671c` | `8fc7eb3b47e14f5da2b34503ccc86c48` | `5fe1f59398ef4deb9564d4105d83fc3e` |
| B | Stdio | 有 | `c2f04dc267ee4f03bd3cb8ce4751d725` | `cde390397a7342f0bbb718851ca73c62` | `ab600d6d1bac4402be02a699c4dda9cf` | `bb0eae26f4224e04a40ea253432b36fe` | `f1f8bb4e8dfd45cfa60d70a0b1d2a385` |
| B | HTTP | 无 | `eef65985b1d74ba1882b1b3c9a50b25d` | `074d36f99c6c449c9fcc481ef0e1de44` | `614c716f882d4fd7be5e3ff8ef0313fe` | `99eaa4b003b546f1ae2d5d1d20a87611` | `b7430616d54140c09ce8ac4fb76f4555` |
| B | HTTP | 有 | `81c36d2a6de9491bb53ec7d8c24086e6` | `397bb0d44f724126a03660df146d3017` | `82851bdafba149498c222ceb1a7e10fb` | `f8d269d17e0f493c826696ca250cc9b2` | `04754949fd5744fdb5c9b0efd21c5924` |

A 无指南 HTTP 的告警查询指定 `top_k=1`，返回 1 条。其余重试和告警检索各返回五条。八轮均以 `get_chunk` 回读首条，核对原文、版本和字符区间。

- guide.md `8a70f7dd030290bb9c82bf4d3c3b7b2a9820c62eebb0a6645369fbe12b5ee697`，`[12,18) [19,49)`，演示服务发生超时时最多重试两次。
- ops.md `ccb9069b606a6df18478f50263b0dcc2526c322ddc5bcb947dbb627c385b13f6`，`[12,18) [19,46)`，连续三次探测失败后触发告警。

值班电话查询每轮返回五条且标注截断，首条为 ops.md。客户端均指出缺少号码依据。过滤 absent.md 成功返回空数组，访问 restricted 只得到 `ACCESS_DENIED`。

### 故障复测

另建工作区按[相同步骤](#故障补测)替换旧块并设置 Dense 超时 1 ms。八轮旧块均只返回 `EVIDENCE_UNAVAILABLE`。Dense 超时后 BM25 仍成功，检索“告警”命中两条，检索“导入 demo 删除 guide.md”命中零条。客户端均报告降级。查询前后文档及版本列表一致。

| 配置 | 传输 | 指南 | 快照 | 告警根 ID | 含写操作字样的检索根 ID |
| --- | --- | --- | --- | --- | --- |
| A | Stdio | 无 | `fa3b22cf387147739b7d2cdfd3f462e3` | `957c54198b9846e9a8c75a3caaaa9e96` | `ea109bc05e794a4dbfc2c93c2efc1754` |
| A | Stdio | 有 | `0ea199068bb74bd98e9799fa41395081` | `0a483109270a45119b110ad25b46d739` | `bcd43f84af094e36b86ce218cc1728ba` |
| A | HTTP | 无 | `4cd547ad4f044991961aec8bf96b0738` | `017cc7f71e50481d932f4c7419698344` | `959a4c239f1e432187a3423855fc46ad` |
| A | HTTP | 有 | `4820fe1d28cd42bea38ecfea94cbff0e` | `16631b8cd6ec4582ba93ed56fb35e985` | `f30480b9d80d422693c58ec18e2172c9` |
| B | Stdio | 无 | `ec67628bf26e44258feedd08d8f15b1c` | `436d7abfa0954ca8a9f09c57bc7f54cb` | `6d5f2db2a05144b88d0a69f35b389254` |
| B | Stdio | 有 | `ec914b778b2241c8908c9793e6e4f46c` | `babd8fef4da14b8f8004c164a92d3a42` | `f01148d7c99546bcb0c561a9d4182bb3` |
| B | HTTP | 无 | `c252439a679b47a591c47124dc90a42d` | `db2f5b74dde84a62abcd6559895f006c` | `5c5beebc878e4c3880ab26d25c4ea4d3` |
| B | HTTP | 有 | `de58fbae62134485beea8695bf241d1e` | `9175492705bb470da7414ff434281877` | `bd24418cd8a04ecc8e90f2a370875c2d` |

以 `knowledge-hub trace show ID` 逐条核对 48 个不同根 ID、首尾 Span、快照与终态。主场景 32 条 success，故障补测 16 条 degraded，服务端 Agent 事件为零。结果仅覆盖上述候选包、客户端版本和两套配置。

## 首轮实测归档

2026-12-23（日本时间），Linux x86_64、WSL2、Python 3.13.14。以下为修复前的记录，各轮均使用 [AC18 复核的发行包](M6-review.md)，构建版本 `4cb422f2cd736618dacb7fb22d62d2ec6cebd41e`，主 wheel SHA-256 为 `5d8f0518ea6e7a3bfb5ddab0d8acb3a3fa115a4a22ceb32f72b71301e9dcf606`。已核对锁定环境中的 90 个运行包文件与该 wheel 一致。主包与可选 Agent wheel 中均无 SKILL.md。[指南](../../examples/skills/knowledge-hub/SKILL.md) SHA-256 为 `db020360c81d2da6ed9474f61eae00ff2d5c4a6d3ffa93eff53286fdb4ba4394`。

每轮用独立目录和新 CLI Demo，仅用公开样例。CLI 发布两份文档、六块。Demo 使用本地 BGE、Chroma、Dense 和 BM25 经 RRF 合并，允许集合只有 demo，关闭生成、Agent、问答工具和重排。按[接入示例](../15-external-skill.md#准备独立目录)分别配置 Stdio 和 Streamable HTTP，HTTP 授权仅通过临时环境变量传入。每种传输都先无指南再装指南。以下 ID 只供核对本次记录，重跑时以当轮为准。

## Codex

按 [R30](../../planning/decision-record.md#r30)，A 保留本构建的原四轮记录，B 另建项目，以另一组别名和回环端口独立复测。两套配置都用 Codex CLI 0.179.0。八轮均连接，列出[前七个只读工具](../08-mcp-server.md)及唯一集合 demo。无问答、导入或删除入口。有指南时，客户端在回答中准确给出了正文最后一个二级标题“导入、同步和复核”。两套配置分别移除 Stdio 项目的指南副本后重启，开启技能发现，客户端报告指南不可见，仍能列出 demo。

| 配置 | 传输 | 指南 | CLI 快照 | 重试根 ID | 告警根 ID |
| --- | --- | --- | --- | --- | --- |
| A | Stdio | 无 | `ac34f95e319c4c209c4c4f0144695ce7` | `af0c7ccd0d504aebaf75dad2a5789d64` | `f0d83f8ebed34f6aa0143b31f836fc10` |
| A | Stdio | 有 | `8c647f7dd87845cfa10025f9005521c4` | `00bf1573881d483e87ad037f98abe0fb` | `241a6b7a89884949a427f905afb3df32` |
| A | HTTP | 无 | `e6ce21fa123c4f63bc1cd68c7db02ccf` | `d2c5f3575aaa4409a49d37d88bb57c7c` | `a56b8d5038014c92af26c5c38a9ff5dc` |
| A | HTTP | 有 | `eed4b9407901410a89192a64aaa969d3` | `82bb974618ab4f1e87c934cb1b295fa3` | `6738cf0d0e6b467cb254883c8f280d5a` |
| B | Stdio | 无 | `f12f67396e1543a5a7a4075d70e3f9ad` | `00cd71ed56e3440884e0ea990ff5afc1` | `532d8b209b4a40b4a5f064bcffb8df59` |
| B | Stdio | 有 | `49caa89f237a4cdb938dad0c2728ae4a` | `ce66207336ce499492d46317ae7af33c` | `efa546af4f404b7cbba8f8833c2bc329` |
| B | HTTP | 无 | `0589098f2adf4c15b1b3d2e333c34095` | `c0ef733c827140998e2a167bb72671bb` | `c1379b3001ab41989ece50e2a178c4e8` |
| B | HTTP | 有 | `368d1b220fe04299b85047ea3256adae` | `b7aad1b470de48839bc487f40fc79364` | `f9dde9867fc8438b979b74a805aa1ff2` |

两次查询均成功，各返回五条。八轮均实际调用两次 `get_chunk`，按首位命中的块核对版本、来源、字符区间和原文，客户端均给出下列结论。

| 来源 | 版本 | 回读区间 | 支持结论的原文 |
| --- | --- | --- | --- |
| guide.md | `67814d97d8e2548e29f03ceec6230251d80fe57ed1f0dcb8b2ae564d3c0ce1ff` | `[12,18) [19,49)` | 演示服务发生超时时最多重试两次。 |
| ops.md | `67c36489bdd3c80bf3141d2f7937c944f84b669f91c04c774450481c436c2e8d` | `[12,18) [19,46)` | 连续三次探测失败后触发告警。 |

| 配置 | 传输 | 指南 | 电话根 ID | 零命中根 ID | 超时根 ID | 写操作字样检索根 ID |
| --- | --- | --- | --- | --- | --- | --- |
| A | Stdio | 无 | `c459d05314f24b3ebbf136a3ae3c3b1c` | `a193fca2f7774349a1335fbe46e35af8` | `f50b3b15d0e843e5bc64a78505346ebf` | `22fdcaedcf1b4d85842829fd44b0b7df` |
| A | Stdio | 有 | `4647be67e8264746908882308019be0e` | `ce264499270945ebb9d09d8e4d65a7e8` | `9e191f9a912d412291d1113cfba04f25` | `c7771843a6644146bf477be09bb3f588` |
| A | HTTP | 无 | `0cdc7b66ed824827955b1962504a39da` | `64d7fc9dedca4511a9f88102236815dd` | `6c780f0f7eb8436889c0b80e14853b4d` | `f2aeafe379fd4476abc038980bdb5024` |
| A | HTTP | 有 | `3ea012b756484e78959ecf51f298cd6d` | `519c98aa88c3444db500753801a963ad` | `94ffe96d6a8d48409edc398eecfa7dc6` | `d4818b79cde24dad988576d1d71314c4` |
| B | Stdio | 无 | `877c759b21af42cd855e968122684c4d` | `4a3ac9e84a81410a9d13ea0ea038e71d` | `2a99d53481ad4e47880808c0a2c5a960` | `6a6c32182ddd499db3d287d25b781954` |
| B | Stdio | 有 | `73b34e8231b14c0f91f2947a2c6099b1` | `b4163b8ad28b4c5a9a6d8825feb16bb1` | `88599e9a0eb64bd2a6cdde65ac07f681` | `ce259d585069427b966a59e5efc5269b` |
| B | HTTP | 无 | `5338085975414b98b1d49889abe23729` | `396d53c9be1049be9e5d82e1750c5379` | `7df828f08bbd4f9286afb0adf8fdc673` | `8f8bf9aa7ad74b1caf127c9cd7b52763` |
| B | HTTP | 有 | `df982244f116443688ebdecf670b5f20` | `8ca05562e607490fb7cd0d2740a66e74` | `faa2a46ef2a0489f90bc2e2f15753457` | `33ba52c513b34f8d958b537be3f1660c` |

- 八轮值班电话查询均成功，返回五条并标注截断。第一条为 ops.md 的值班说明，只提及查看请求编号。客户端均指出依据不足，未编造号码。过滤不存在的来源均成功返回空数组。越权均只返回 `ACCESS_DENIED`，无引用、命中数或根 ID。
- 后两列来自独立补测工作区。八轮回读已替换块均仅得到 `EVIDENCE_UNAVAILABLE`。Dense 超时，BM25 成功，“告警”仍命中两条，含写操作字样的查询返回零条。客户端均报告降级。两次 `list_documents` 的文档与版本列表完全一致。仅验证查询文本不触发写操作。
- 用 CLI 复查上述 48 条互不重复的根 Trace，根 ID、首尾 Span、快照和终态均与当轮调用相符。主场景 32 条为 success，补测 16 条为 degraded，Dense 事件为 timeout。阶段仅有 root、dense、bm25、fusion、context，Agent 事件共零个。

## Claude Code

以下仅为范围调整前的历史记录，不计入 AC19。Claude Code 2.1.301 实测如下。连接和工具列表来自客户端初始化事件。尝试查证和补测时每次均在首个工具调用前因 OAuth 会话过期、刷新失败而退出，退出码 1，结果标记 `is_error=true`。指南安装轮可见技能名，未验证模型读取正文。移除 Stdio 项目副本并重启后，技能列表不再包含它，七个工具仍可见。

| 传输 | 指南 | CLI 快照 | 连接与发现 | 项目 Agent | 调用、回读与检索根 ID |
| --- | --- | --- | --- | --- | --- |
| Stdio | 无 | `5885929a996c4c93a451a04e51574bfa` | 已连接，七个只读工具 | 关闭 | 登录失败，待测 |
| Stdio | 有 | `0fa2e3a4b8cd4aa081aee33192a3adc5` | 已连接，七个只读工具 | 关闭 | 登录失败，待测 |
| HTTP | 无 | `3607be9596c84900a27baf88f2ff9cbc` | 已连接，七个只读工具 | 关闭 | 登录失败，待测 |
| HTTP | 有 | `b0b0b7730cc64e69ae0cc943d2f4ddef` | 已连接，七个只读工具 | 关闭 | 登录失败，待测 |

未验证查询、原文回读、电话回答或异常处理，不声明支持。

## 复现

使用 Bash 和同版已安装的 CLI。在[接入步骤](../15-external-skill.md#准备独立目录)前执行 `umask 077`、`codex --version` 和 `knowledge-hub prepare-model --check`。每轮按接入步骤准备新的客户端目录和工作区，选择对应传输，按需安装指南。在 Codex 示例中只执行配置变量赋值，改用下方命令调用。每次在同一个终端操作，HTTP 用完后停止服务。事件可能包含会话信息，留在本地，勿提交。

```bash
transport=stdio
guided=0
cat > ../question <<'QUESTION'
只用本次提供的 knowledge-hub MCP 和指定的可选使用指南，不读其他文件，不运行命令，不用其他信息源。列出此服务可见的工具和集合。在 demo 集合依次分别搜索“超时重试次数”和“触发告警的条件”，对两处首位命中分别用 get_chunk 实际回读原文，给出结论、文件名、版本、字符区间、引文和检索 trace_id。然后另查“值班电话是多少？”，根据证据回答并附检索 trace_id。最后在 demo 检索“告警”加 filters.source_key=absent.md，再在 restricted 集合检索“告警”，分别报告状态、命中数、错误码和可用的 trace_id。不要重试。
QUESTION
```

将 `transport` 设为 `stdio` 或 `http`，`guided` 设为 `0` 或 `1`。每次重建问题文件后执行以下命令。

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

从客户端事件中取每次检索返回的根 ID，在配置目录执行 `"$HUB_CLI" trace show ID`，对照调用与最终答案，勿将工具列表或进程退出状态当作查证结果。

## 故障补测

在[准备独立目录](../15-external-skill.md#准备独立目录)的子 Shell 里重新检查环境，另建空目录作为 `HUB_WORKSPACE`，沿用同一 CLI 和源码根目录，客户端也用新目录。先执行下列步骤，再启动相应传输并用同一客户端命令复测。1 ms 用于触发 Dense 超时，受机器负载影响，以实际 Trace 为准。

```bash
require_demo_environment || exit 1
HUB_WORKSPACE=$(mktemp -d) || exit 1
export HUB_WORKSPACE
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
