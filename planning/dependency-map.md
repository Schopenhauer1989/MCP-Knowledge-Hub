# 依赖关系与并行安排

单人开发建议按里程碑顺序完成。多人并行时按直接依赖选任务。批次取最长依赖路径的层数，同批任务互不依赖。批次不代表工期，后续任务满足自己的前置后就可以开始，无需等整批完成。

**首次试用**　优先选择 M0～M2 的 18 项任务。例如 M0-01 完成后可以并行开发配置、事件和加载器。M2-07 不依赖 M3～M6。

**完整首版**　M6-09 依赖另外 44 项任务。UI 可按固定契约样本提前开发，M6-05 再切到真实 API。M3 的模型适配也可以在 M0-03 后提前启动。

## 按最早可启动的批次

| 批次 | 同批可并行 |
| --- | --- |
| 1 | [M0-01](tasks/M0-foundation.md#m0-01) |
| 2 | [M0-02](tasks/M0-foundation.md#m0-02)、[M0-04](tasks/M0-foundation.md#m0-04)、[M1-01](tasks/M1-first-rag.md#m1-01) |
| 3 | [M0-03](tasks/M0-foundation.md#m0-03) |
| 4 | [M0-05](tasks/M0-foundation.md#m0-05)、[M1-02](tasks/M1-first-rag.md#m1-02)、[M1-03](tasks/M1-first-rag.md#m1-03)、[M1-04](tasks/M1-first-rag.md#m1-04)、[M2-02](tasks/M2-hybrid-mcp.md#m2-02)、[M3-02](tasks/M3-reliability.md#m3-02)、[M3-03](tasks/M3-reliability.md#m3-03) |
| 5 | [M1-05](tasks/M1-first-rag.md#m1-05)、[M2-01](tasks/M2-hybrid-mcp.md#m2-01)、[M2-04](tasks/M2-hybrid-mcp.md#m2-04)、[M3-01](tasks/M3-reliability.md#m3-01)、[M4-01](tasks/M4-evaluation.md#m4-01)、[M4-03](tasks/M4-evaluation.md#m4-03) |
| 6 | [M1-06](tasks/M1-first-rag.md#m1-06)、[M3-04](tasks/M3-reliability.md#m3-04)、[M3-06](tasks/M3-reliability.md#m3-06)、[M4-04](tasks/M4-evaluation.md#m4-04)、[M6-02](tasks/M6-release.md#m6-02) |
| 7 | [M2-03](tasks/M2-hybrid-mcp.md#m2-03)、[M5-03](tasks/M5-agent.md#m5-03) |
| 8 | [M2-05](tasks/M2-hybrid-mcp.md#m2-05)、[M3-07](tasks/M3-reliability.md#m3-07) |
| 9 | [M2-06](tasks/M2-hybrid-mcp.md#m2-06)、[M3-05](tasks/M3-reliability.md#m3-05)、[M3-08](tasks/M3-reliability.md#m3-08)、[M3-09](tasks/M3-reliability.md#m3-09) |
| 10 | [M2-07](tasks/M2-hybrid-mcp.md#m2-07)、[M4-02](tasks/M4-evaluation.md#m4-02)、[M5-01](tasks/M5-agent.md#m5-01)、[M5-02](tasks/M5-agent.md#m5-02)、[M6-03](tasks/M6-release.md#m6-03) |
| 11 | [M4-05](tasks/M4-evaluation.md#m4-05)、[M6-04](tasks/M6-release.md#m6-04) |
| 12 | [M5-04](tasks/M5-agent.md#m5-04)、[M6-06](tasks/M6-release.md#m6-06) |
| 13 | [M6-01](tasks/M6-release.md#m6-01) |
| 14 | [M6-05](tasks/M6-release.md#m6-05) |
| 15 | [M6-07](tasks/M6-release.md#m6-07) |
| 16 | [M6-08](tasks/M6-release.md#m6-08) |
| 17 | [M6-09](tasks/M6-release.md#m6-09) |
| 18 | [M7-01](tasks/M7-onboarding-i18n.md#m7-01)、[M7-04](tasks/M7-onboarding-i18n.md#m7-04) |
| 19 | [M7-02](tasks/M7-onboarding-i18n.md#m7-02) |
| 20 | [M7-03](tasks/M7-onboarding-i18n.md#m7-03) |
| 21 | [M7-05](tasks/M7-onboarding-i18n.md#m7-05) |
| 22 | [M7-06](tasks/M7-onboarding-i18n.md#m7-06) |

## 按直接前置查找

| 编号 | 工作 | 直接前置 | 直接后续 |
| --- | --- | --- | --- |
| [M0-01](tasks/M0-foundation.md#m0-01) | 设计核心契约与隔离边界 | 无 | [M0-02](tasks/M0-foundation.md#m0-02)、[M0-04](tasks/M0-foundation.md#m0-04)、[M1-01](tasks/M1-first-rag.md#m1-01) |
| [M0-02](tasks/M0-foundation.md#m0-02) | 解析多层配置与 Profile | [M0-01](tasks/M0-foundation.md#m0-01) | [M0-03](tasks/M0-foundation.md#m0-03) |
| [M0-03](tasks/M0-foundation.md#m0-03) | 注册并组装外部组件 | [M0-02](tasks/M0-foundation.md#m0-02) | [M0-05](tasks/M0-foundation.md#m0-05)、[M1-02](tasks/M1-first-rag.md#m1-02)、[M1-03](tasks/M1-first-rag.md#m1-03)、[M1-04](tasks/M1-first-rag.md#m1-04)、[M2-02](tasks/M2-hybrid-mcp.md#m2-02)、[M3-02](tasks/M3-reliability.md#m3-02)、[M3-03](tasks/M3-reliability.md#m3-03)、[M4-03](tasks/M4-evaluation.md#m4-03)、[M5-02](tasks/M5-agent.md#m5-02)、[M6-02](tasks/M6-release.md#m6-02) |
| [M0-04](tasks/M0-foundation.md#m0-04) | 注入追踪与结构化事件 | [M0-01](tasks/M0-foundation.md#m0-01) | [M0-05](tasks/M0-foundation.md#m0-05)、[M4-01](tasks/M4-evaluation.md#m4-01)、[M5-02](tasks/M5-agent.md#m5-02) |
| [M0-05](tasks/M0-foundation.md#m0-05) | 最小 CLI 与持续集成 | [M0-03](tasks/M0-foundation.md#m0-03)、[M0-04](tasks/M0-foundation.md#m0-04) | [M1-05](tasks/M1-first-rag.md#m1-05) |
| [M1-01](tasks/M1-first-rag.md#m1-01) | 加载 Markdown 与 TXT | [M0-01](tasks/M0-foundation.md#m0-01) | [M1-02](tasks/M1-first-rag.md#m1-02) |
| [M1-02](tasks/M1-first-rag.md#m1-02) | 构建两类切分器 | [M1-01](tasks/M1-first-rag.md#m1-01)、[M0-03](tasks/M0-foundation.md#m0-03) | [M1-05](tasks/M1-first-rag.md#m1-05)、[M2-01](tasks/M2-hybrid-mcp.md#m2-01)、[M3-01](tasks/M3-reliability.md#m3-01)、[M4-03](tasks/M4-evaluation.md#m4-03) |
| [M1-03](tasks/M1-first-rag.md#m1-03) | 接入本地向量模型 | [M0-03](tasks/M0-foundation.md#m0-03) | [M1-05](tasks/M1-first-rag.md#m1-05)、[M2-04](tasks/M2-hybrid-mcp.md#m2-04) |
| [M1-04](tasks/M1-first-rag.md#m1-04) | 实现本地索引与工作区锁 | [M0-03](tasks/M0-foundation.md#m0-03) | [M1-05](tasks/M1-first-rag.md#m1-05)、[M2-01](tasks/M2-hybrid-mcp.md#m2-01)、[M4-01](tasks/M4-evaluation.md#m4-01) |
| [M1-05](tasks/M1-first-rag.md#m1-05) | 跑通首条摄取链路 | [M1-02](tasks/M1-first-rag.md#m1-02)、[M1-03](tasks/M1-first-rag.md#m1-03)、[M1-04](tasks/M1-first-rag.md#m1-04)、[M0-05](tasks/M0-foundation.md#m0-05) | [M1-06](tasks/M1-first-rag.md#m1-06)、[M3-06](tasks/M3-reliability.md#m3-06) |
| [M1-06](tasks/M1-first-rag.md#m1-06) | 交付单路检索与引用回查 | [M1-05](tasks/M1-first-rag.md#m1-05) | [M2-03](tasks/M2-hybrid-mcp.md#m2-03) |
| [M2-01](tasks/M2-hybrid-mcp.md#m2-01) | 建立稀疏检索路径 | [M1-02](tasks/M1-first-rag.md#m1-02)、[M1-04](tasks/M1-first-rag.md#m1-04) | [M2-03](tasks/M2-hybrid-mcp.md#m2-03)、[M3-06](tasks/M3-reliability.md#m3-06) |
| [M2-02](tasks/M2-hybrid-mcp.md#m2-02) | 实现 RRF 排序融合 | [M0-03](tasks/M0-foundation.md#m0-03) | [M2-03](tasks/M2-hybrid-mcp.md#m2-03) |
| [M2-03](tasks/M2-hybrid-mcp.md#m2-03) | 并发调度与过滤 | [M2-01](tasks/M2-hybrid-mcp.md#m2-01)、[M2-02](tasks/M2-hybrid-mcp.md#m2-02)、[M1-06](tasks/M1-first-rag.md#m1-06) | [M2-05](tasks/M2-hybrid-mcp.md#m2-05)、[M3-07](tasks/M3-reliability.md#m3-07) |
| [M2-04](tasks/M2-hybrid-mcp.md#m2-04) | 接入本地重排器 | [M1-03](tasks/M1-first-rag.md#m1-03) | [M2-05](tasks/M2-hybrid-mcp.md#m2-05)、[M3-04](tasks/M3-reliability.md#m3-04) |
| [M2-05](tasks/M2-hybrid-mcp.md#m2-05) | 合并重叠证据与预算 | [M2-03](tasks/M2-hybrid-mcp.md#m2-03)、[M2-04](tasks/M2-hybrid-mcp.md#m2-04) | [M2-06](tasks/M2-hybrid-mcp.md#m2-06)、[M3-05](tasks/M3-reliability.md#m3-05)、[M4-02](tasks/M4-evaluation.md#m4-02) |
| [M2-06](tasks/M2-hybrid-mcp.md#m2-06) | 接入 Stdio 与共享核心 | [M2-05](tasks/M2-hybrid-mcp.md#m2-05) | [M2-07](tasks/M2-hybrid-mcp.md#m2-07)、[M5-02](tasks/M5-agent.md#m5-02)、[M6-01](tasks/M6-release.md#m6-01) |
| [M2-07](tasks/M2-hybrid-mcp.md#m2-07) | 用 Codex 完成双文档查证 | [M2-06](tasks/M2-hybrid-mcp.md#m2-06) | [M6-06](tasks/M6-release.md#m6-06) |
| [M3-01](tasks/M3-reliability.md#m3-01) | 扩展 PDF 与 HTML 摄取 | [M1-02](tasks/M1-first-rag.md#m1-02) | [M3-09](tasks/M3-reliability.md#m3-09) |
| [M3-02](tasks/M3-reliability.md#m3-02) | 适配 OpenAI 与 Azure OpenAI | [M0-03](tasks/M0-foundation.md#m0-03) | [M3-04](tasks/M3-reliability.md#m3-04)、[M5-03](tasks/M5-agent.md#m5-03) |
| [M3-03](tasks/M3-reliability.md#m3-03) | 适配 DeepSeek 与 Ollama | [M0-03](tasks/M0-foundation.md#m0-03) | [M3-05](tasks/M3-reliability.md#m3-05) |
| [M3-04](tasks/M3-reliability.md#m3-04) | 补齐 Embedding 和 Reranker 替换 | [M3-02](tasks/M3-reliability.md#m3-02)、[M2-04](tasks/M2-hybrid-mcp.md#m2-04) | [M3-05](tasks/M3-reliability.md#m3-05) |
| [M3-05](tasks/M3-reliability.md#m3-05) | 验证插件替换与真实连接 | [M3-03](tasks/M3-reliability.md#m3-03)、[M3-04](tasks/M3-reliability.md#m3-04)、[M2-05](tasks/M2-hybrid-mcp.md#m2-05) | [M5-01](tasks/M5-agent.md#m5-01)、[M6-09](tasks/M6-release.md#m6-09) |
| [M3-06](tasks/M3-reliability.md#m3-06) | 实现文件与向量缓存 | [M1-05](tasks/M1-first-rag.md#m1-05)、[M2-01](tasks/M2-hybrid-mcp.md#m2-01) | [M3-07](tasks/M3-reliability.md#m3-07) |
| [M3-07](tasks/M3-reliability.md#m3-07) | 实现代次发布与清理 | [M2-03](tasks/M2-hybrid-mcp.md#m2-03)、[M3-06](tasks/M3-reliability.md#m3-06) | [M3-08](tasks/M3-reliability.md#m3-08)、[M3-09](tasks/M3-reliability.md#m3-09) |
| [M3-08](tasks/M3-reliability.md#m3-08) | 实现目录同步与删除预览 | [M3-07](tasks/M3-reliability.md#m3-07) | [M6-01](tasks/M6-release.md#m6-01)、[M6-03](tasks/M6-release.md#m6-03) |
| [M3-09](tasks/M3-reliability.md#m3-09) | 恢复检查点与草稿操作 | [M3-07](tasks/M3-reliability.md#m3-07)、[M3-01](tasks/M3-reliability.md#m3-01) | [M4-02](tasks/M4-evaluation.md#m4-02)、[M6-01](tasks/M6-release.md#m6-01)、[M6-03](tasks/M6-release.md#m6-03) |
| [M4-01](tasks/M4-evaluation.md#m4-01) | 持久化 Trace 与 Schema | [M0-04](tasks/M0-foundation.md#m0-04)、[M1-04](tasks/M1-first-rag.md#m1-04) | [M4-02](tasks/M4-evaluation.md#m4-02)、[M6-02](tasks/M6-release.md#m6-02) |
| [M4-02](tasks/M4-evaluation.md#m4-02) | 采集完整候选轨迹 | [M4-01](tasks/M4-evaluation.md#m4-01)、[M2-05](tasks/M2-hybrid-mcp.md#m2-05)、[M3-09](tasks/M3-reliability.md#m3-09) | [M4-05](tasks/M4-evaluation.md#m4-05)、[M6-04](tasks/M6-release.md#m6-04) |
| [M4-03](tasks/M4-evaluation.md#m4-03) | 加载评估集并隔离标注 | [M0-03](tasks/M0-foundation.md#m0-03)、[M1-02](tasks/M1-first-rag.md#m1-02) | [M4-04](tasks/M4-evaluation.md#m4-04) |
| [M4-04](tasks/M4-evaluation.md#m4-04) | 实现标准 Evaluator 和工程指标 | [M4-03](tasks/M4-evaluation.md#m4-03) | [M4-05](tasks/M4-evaluation.md#m4-05)、[M5-03](tasks/M5-agent.md#m5-03) |
| [M4-05](tasks/M4-evaluation.md#m4-05) | 执行与比较评估结果 | [M4-02](tasks/M4-evaluation.md#m4-02)、[M4-04](tasks/M4-evaluation.md#m4-04) | [M5-04](tasks/M5-agent.md#m5-04)、[M6-01](tasks/M6-release.md#m6-01)、[M6-06](tasks/M6-release.md#m6-06) |
| [M5-01](tasks/M5-agent.md#m5-01) | 实现基础生成路径 | [M3-05](tasks/M3-reliability.md#m3-05) | [M5-04](tasks/M5-agent.md#m5-04) |
| [M5-02](tasks/M5-agent.md#m5-02) | 搭建可替换的工具循环 | [M0-03](tasks/M0-foundation.md#m0-03)、[M0-04](tasks/M0-foundation.md#m0-04)、[M2-06](tasks/M2-hybrid-mcp.md#m2-06) | [M5-04](tasks/M5-agent.md#m5-04) |
| [M5-03](tasks/M5-agent.md#m5-03) | 判断缺失证据和回答策略 | [M4-04](tasks/M4-evaluation.md#m4-04)、[M3-02](tasks/M3-reliability.md#m3-02) | [M5-04](tasks/M5-agent.md#m5-04) |
| [M5-04](tasks/M5-agent.md#m5-04) | 集成一次补检并验收可选安装 | [M5-01](tasks/M5-agent.md#m5-01)、[M5-02](tasks/M5-agent.md#m5-02)、[M5-03](tasks/M5-agent.md#m5-03)、[M4-05](tasks/M4-evaluation.md#m4-05) | [M6-01](tasks/M6-release.md#m6-01) |
| [M6-01](tasks/M6-release.md#m6-01) | 本地 API 与 HTTP MCP | [M2-06](tasks/M2-hybrid-mcp.md#m2-06)、[M3-08](tasks/M3-reliability.md#m3-08)、[M3-09](tasks/M3-reliability.md#m3-09)、[M4-05](tasks/M4-evaluation.md#m4-05)、[M5-04](tasks/M5-agent.md#m5-04) | [M6-05](tasks/M6-release.md#m6-05) |
| [M6-02](tasks/M6-release.md#m6-02) | 前端基础与动态组件 | [M4-01](tasks/M4-evaluation.md#m4-01)、[M0-03](tasks/M0-foundation.md#m0-03) | [M6-03](tasks/M6-release.md#m6-03)、[M6-04](tasks/M6-release.md#m6-04) |
| [M6-03](tasks/M6-release.md#m6-03) | 完成文档与导入页面 | [M6-02](tasks/M6-release.md#m6-02)、[M3-09](tasks/M3-reliability.md#m3-09)、[M3-08](tasks/M3-reliability.md#m3-08) | [M6-05](tasks/M6-release.md#m6-05) |
| [M6-04](tasks/M6-release.md#m6-04) | 完成 Playground 与 Traces | [M6-02](tasks/M6-release.md#m6-02)、[M4-02](tasks/M4-evaluation.md#m4-02) | [M6-05](tasks/M6-release.md#m6-05) |
| [M6-05](tasks/M6-release.md#m6-05) | 完成 Evaluation 与联调 | [M6-01](tasks/M6-release.md#m6-01)、[M6-03](tasks/M6-release.md#m6-03)、[M6-04](tasks/M6-release.md#m6-04) | [M6-07](tasks/M6-release.md#m6-07) |
| [M6-06](tasks/M6-release.md#m6-06) | 制作样例及本地诊断 | [M2-07](tasks/M2-hybrid-mcp.md#m2-07)、[M4-05](tasks/M4-evaluation.md#m4-05) | [M6-07](tasks/M6-release.md#m6-07) |
| [M6-07](tasks/M6-release.md#m6-07) | 打包与干净安装 | [M6-05](tasks/M6-release.md#m6-05)、[M6-06](tasks/M6-release.md#m6-06) | [M6-08](tasks/M6-release.md#m6-08) |
| [M6-08](tasks/M6-release.md#m6-08) | 独立导航指南与客户端矩阵 | [M6-07](tasks/M6-release.md#m6-07) | [M6-09](tasks/M6-release.md#m6-09) |
| [M6-09](tasks/M6-release.md#m6-09) | 发布候选回归与人工交付 | [M6-08](tasks/M6-release.md#m6-08)、[M3-05](tasks/M3-reliability.md#m3-05) | [M7-01](tasks/M7-onboarding-i18n.md#m7-01)、[M7-04](tasks/M7-onboarding-i18n.md#m7-04) |
| [M7-01](tasks/M7-onboarding-i18n.md#m7-01) | 切换并记住 Dashboard 语言 | [M6-09](tasks/M6-release.md#m6-09) | [M7-02](tasks/M7-onboarding-i18n.md#m7-02) |
| [M7-02](tasks/M7-onboarding-i18n.md#m7-02) | 完成七页与公共组件的三语适配 | [M7-01](tasks/M7-onboarding-i18n.md#m7-01) | [M7-03](tasks/M7-onboarding-i18n.md#m7-03) |
| [M7-03](tasks/M7-onboarding-i18n.md#m7-03) | 本地化诊断与数值并检查翻译完整性 | [M7-02](tasks/M7-onboarding-i18n.md#m7-02) | [M7-05](tasks/M7-onboarding-i18n.md#m7-05) |
| [M7-04](tasks/M7-onboarding-i18n.md#m7-04) | 编写三语 README 与可复现示例 | [M6-09](tasks/M6-release.md#m6-09) | [M7-05](tasks/M7-onboarding-i18n.md#m7-05) |
| [M7-05](tasks/M7-onboarding-i18n.md#m7-05) | 补齐实机截图并整理开发者入口 | [M7-03](tasks/M7-onboarding-i18n.md#m7-03)、[M7-04](tasks/M7-onboarding-i18n.md#m7-04) | [M7-06](tasks/M7-onboarding-i18n.md#m7-06) |
| [M7-06](tasks/M7-onboarding-i18n.md#m7-06) | 联验三语引导和离线安装包 | [M7-05](tasks/M7-onboarding-i18n.md#m7-05) | 无 |

[任务表](tasks.csv) · [里程碑](milestones.md) · [开发首页](../DEVELOPMENT.md)
