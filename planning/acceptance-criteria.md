# 验收矩阵

下表定义跨任务场景及通过条件。用[里程碑摘要](../DEVELOPMENT.md#本地检查)查集成验收版本和[任务表](tasks.csv)中的逐项证据。发行条件还需核对[客户端](#客户端验收记录)和[模型](#模型验收记录)的实测记录。评分样例仅覆盖 AC13 的部分计算。

| 场景 | 操作或故障注入 | 通过条件 | 对应任务 |
| --- | --- | --- | --- |
| AC01 · 核心隔离 | 无 Agent 和云 SDK 的最小环境，注册独立插件，切换 NoOp 并注入失败订阅者 | 插件可执行，正常和关闭观测时业务输出相同，错误可诊断 | [M0-01](tasks/M0-foundation.md#m0-01)、[M0-03](tasks/M0-foundation.md#m0-03)、[M0-04](tasks/M0-foundation.md#m0-04)、[M0-05](tasks/M0-foundation.md#m0-05) |
| AC02 · 配置 | 关闭云端后删除密钥，再增加未知字段和不支持的能力 | 前者启动成功，后者按字段报错。摘要中无秘密 | [M0-02](tasks/M0-foundation.md#m0-02)、[M0-03](tasks/M0-foundation.md#m0-03) |
| AC03 · 定位 | 含 CRLF、组合字符、emoji 与嵌套标题的文档切分后回读 | 正文与规范化文本的区间逐字相等，无标题增强泄漏 | [M1-01](tasks/M1-first-rag.md#m1-01)、[M1-02](tasks/M1-first-rag.md#m1-02)、[M1-06](tasks/M1-first-rag.md#m1-06) |
| AC04 · 持久化 | 缓存模型后离线导入。重启持久存储，再用同一夹具验证内存存储 | 持久版能复读，两个实现遵循同一搜索契约，写入故障不污染旧代次 | [M1-03](tasks/M1-first-rag.md#m1-03)、[M1-04](tasks/M1-first-rag.md#m1-04)、[M1-05](tasks/M1-first-rag.md#m1-05) |
| AC05 · 混合召回 | Dense 返回 A、B，BM25 返回 B、C。再令一路超时、两路失败、过滤后为空 | B 融合第一。另三种状态依次为可选路降级、错误、成功零命中 | [M2-01](tasks/M2-hybrid-mcp.md#m2-01)、[M2-02](tasks/M2-hybrid-mcp.md#m2-02)、[M2-03](tasks/M2-hybrid-mcp.md#m2-03) |
| AC06 · 重排与预算 | 用重排替身颠倒候选，再截断同版重叠片段 | 前后排名和截断原因可查，引用范围与可见文本相符 | [M2-04](tasks/M2-hybrid-mcp.md#m2-04)、[M2-05](tasks/M2-hybrid-mcp.md#m2-05) |
| AC07 · 首批试用 | 关闭生成和 Agent，不装指南。Codex 经 Stdio 查询、回读，再试越权集合 | 默认七个工具，成功返回原文与根 ID，拒绝越权，无导入和删除工具 | [M2-06](tasks/M2-hybrid-mcp.md#m2-06)、[M2-07](tasks/M2-hybrid-mcp.md#m2-07) |
| AC08 · 格式与复用 | 导入 HTML、文本 PDF、扫描 PDF，重跑，再仅改变分词器 | 脚本未执行，扫描 PDF 失败明确，未变不重复编码，更换分词器时只重建稀疏索引 | [M3-01](tasks/M3-reliability.md#m3-01)、[M3-06](tasks/M3-reliability.md#m3-06) |
| AC09 · Provider | 同一用例仅改配置轮换四种 LLM、两种 Embedding、两种存储、两种召回和两种重排 | 返回契约一致。真实调用逐项列证据，向量空间变化触发重建提示 | [M3-02](tasks/M3-reliability.md#m3-02)、[M3-03](tasks/M3-reliability.md#m3-03)、[M3-04](tasks/M3-reliability.md#m3-04)、[M3-05](tasks/M3-reliability.md#m3-05) |
| AC10 · 崩溃恢复 | 分别在两类索引写后、发布指针切换前后中断，再恢复两次 | 只读到完整旧版或新版。无重复向量，部分失败留草稿，全部成功自动发布 | [M3-07](tasks/M3-reliability.md#m3-07)、[M3-09](tasks/M3-reliability.md#m3-09) |
| AC11 · 同步保护 | 删除一个源文件后执行 ingest、sync 预览、扫描中断与完整同步 | 仅最后一次产生正式删除，影响范围受来源绑定限制 | [M3-08](tasks/M3-reliability.md#m3-08) |
| AC12 · 双链路 | 混合导入跳过项和失败项。构造已召回但被重排淘汰的证据 | 能按 ID 找到文件状态、耗时、候选分布、排名变化及首次淘汰原因 | [M4-01](tasks/M4-evaluation.md#m4-01)、[M4-02](tasks/M4-evaluation.md#m4-02) |
| AC13 · 评分隔离 | 运行微型样例，另加入过期版本、重复案例和标注哨兵 | 样例指标与 expected.json 相符，错误单列，检索输入无标注字段 | [M4-03](tasks/M4-evaluation.md#m4-03)、[M4-04](tasks/M4-evaluation.md#m4-04) |
| AC14 · 回归报告 | 固定数据与快照，改变一个变量，引入一题执行失败 | 逐题差异可回溯，单列有效分母与错误，禁止缺失项按零比较 | [M4-05](tasks/M4-evaluation.md#m4-05) |
| AC15 · 问答 | 测试充分、缺一项、冲突、无答案、无效工具和重复改写 | 只允许一次补检。部分与严格策略明确，答复仅引用实际证据，关掉 Agent 后 Basic 可用 | [M5-01](tasks/M5-agent.md#m5-01)、[M5-02](tasks/M5-agent.md#m5-02)、[M5-03](tasks/M5-agent.md#m5-03)、[M5-04](tasks/M5-agent.md#m5-04) |
| AC16 · 后台与管理 | 并发打开管理入口与客户端，接入陌生插件并移除，在文档页导入和重试 | 单写者，历史字段可读，危险文本不执行，刷新不重复提交任务 | [M6-01](tasks/M6-release.md#m6-01)、[M6-02](tasks/M6-release.md#m6-02)、[M6-03](tasks/M6-release.md#m6-03) |
| AC17 · 界面复盘 | 在浏览器从退化案例进入 Trace，再打开原文。切入终态和后台页 | 七页均可访问，排名与原文相符，终态轮询停止，类型生成无漂移 | [M6-04](tasks/M6-release.md#m6-04)、[M6-05](tasks/M6-release.md#m6-05) |
| AC18 · 发行物 | 仓库外安装 wheel，移除 Node，复测 Docker 持久卷和诊断导出 | 页面静态资源齐全，重建后数据在，导出不含哨兵且无自动上传 | [M6-06](tasks/M6-release.md#m6-06)、[M6-07](tasks/M6-release.md#m6-07) |
| AC19 · 发行审核 | 按 [R30](decision-record.md#r30) 对两套配置、两种传输分别验证有无指南，核对 Live 与 CI 报告 | 四格逐项有版本与结果，未测不标支持，维护者决定是否公开 | [M6-08](tasks/M6-release.md#m6-08)、[M6-09](tasks/M6-release.md#m6-09) |
| AC20 · 三语上手 | 分别按三份 README 跑样例，导入同语言资料，重启后对照截图复查 | 文档链接与命令可用，读者能定位个人库和同版原文 | [M7-04](tasks/M7-onboarding-i18n.md#m7-04)、[M7-05](tasks/M7-onboarding-i18n.md#m7-05)、[M7-06](tasks/M7-onboarding-i18n.md#m7-06) |
| AC21 · 离线界面 | 断网打开安装包中的七页，在检索、追踪与错误状态下切换三语并刷新 | 默认英文，切换保留操作状态，刷新保留语言，引用与诊断标识不变 | [M7-01](tasks/M7-onboarding-i18n.md#m7-01)、[M7-02](tasks/M7-onboarding-i18n.md#m7-02)、[M7-03](tasks/M7-onboarding-i18n.md#m7-03)、[M7-06](tasks/M7-onboarding-i18n.md#m7-06) |

## 客户端验收记录

| 客户端 | 传输 | 最早验收 | 版本与日期 | 无指南 | 有指南 | 证据 |
| --- | --- | --- | --- | --- | --- | --- |
| Codex A | Stdio | M2，M6 复测 | 0.179.0 · 2026-12-23 | 连接、查证通过 | 连接、查证通过 | [M6-08](../docs/verification/M6-08-clients.md#审查修复后候选包复测) |
| Codex A | Streamable HTTP | M6 | 0.179.0 · 2026-12-23 | 连接、查证通过 | 连接、查证通过 | [M6-08](../docs/verification/M6-08-clients.md#审查修复后候选包复测) |
| Codex B | Stdio | M6 | 0.179.0 · 2026-12-23 | 连接、查证通过 | 连接、查证通过 | [M6-08](../docs/verification/M6-08-clients.md#审查修复后候选包复测) |
| Codex B | Streamable HTTP | M6 | 0.179.0 · 2026-12-23 | 连接、查证通过 | 连接、查证通过 | [M6-08](../docs/verification/M6-08-clients.md#审查修复后候选包复测) |

A、B 是同一版本 Codex 的两套独立项目配置。[M2 首测](../docs/verification/M2-07.md)及 [Claude Code 登录失败记录](../docs/verification/M6-08-clients.md#claude-code)仅作历史对照。

## 模型验收记录

2026-12-22，[M3-05](tasks/M3-reliability.md#m3-05) 按[公共契约](../tests/test_provider_matrix.py)切换实例。Fake 单独运行一次，`fixed-reply` 对 Tokyo 返回 OK。四个生成适配器在断网 HTTP Fixture 中对同一请求均返回 Tokyo、stop，未提供 usage。另用[分块与故障用例](../tests/test_chat.py)核对流式工具调用及错误映射。

| LLM | Fixture 模型或部署 | Fixture 通过的能力 | Live 模型或部署 | Live 普通生成（Reply with OK.） | Live 错误类别 |
| --- | --- | --- | --- | --- | --- |
| Azure OpenAI | 部署 east | 普通、流、工具 | 未指定 | 未验证 | 未调用 |
| OpenAI | chat-model | 普通、流、工具、结构化输出 | gpt-5.4-mini-2026-03-17 | OK，stop | 无 |
| DeepSeek | deepseek-model | 普通、流、工具 | deepseek-flash | OK，stop | 无 |
| Ollama | local-model:fixture | 普通、流、工具 | qwen2.5:1.5b | OK，stop | 首次预热 TIMEOUT，复测通过 |

| 组件 | 真实本地运行通过 | 真实远端运行通过 |
| --- | --- | --- |
| Embedding | BGE | text-embedding-3-small，1536 维 |
| VectorStore | Chroma、内存精确检索 | — |
| Retriever | Dense、BM25 | — |
| Reranker | Cross-Encoder | LLM，gpt-5.4-mini-2026-03-17 |

**完整首版缺口**　2026-12-22 [Live 补验](../docs/verification/M3-live.md)后，AC09 的真实连接清单仅余 Azure OpenAI 未验证。生成实测限普通响应，流、工具及结构化输出仍按 Fixture 列记录。缺凭据或未运行记为未验证，调用失败单列错误类别，替身和关闭开关不计入实现数。

## 执行入口

- 本规格包可直接执行 `python examples/check_fixture.py`。
- 以下命令是开发仓库拟提供的入口。普通测试 `uv run pytest -m "not live"`，指定真实 Provider 后显式运行 `uv run pytest -m live`，浏览器测试 `pnpm --dir frontend exec playwright test`。
- 为每次验收保存构建版本、配置摘要、平台、日期、输入、实际结果、断言与失败原因。涉及真实用户时只保留获得同意的脱敏信息。

[测试分层](../docs/13-testing.md) · [外部使用指南](../docs/15-external-skill.md) · [开发首页](../DEVELOPMENT.md)
