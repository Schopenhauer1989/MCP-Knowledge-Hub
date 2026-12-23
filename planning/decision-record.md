# 决策记录

以下是按最终意图整理的实施摘要。看同一主题时优先采用后续明确修订。每项链接到负责验证该决定的任务，任务状态与设计确认状态分别维护。

## 检索框架与插拔

### R01

**召回架构**　Dense 与 BM25 可组合，默认 RRF，重排可关。自适应路由保留扩展点。

[06 · 多路召回与上下文构建](../docs/06-retrieval.md) · [M1-06](tasks/M1-first-rag.md#m1-06)、[M2-01](tasks/M2-hybrid-mcp.md#m2-01)、[M2-02](tasks/M2-hybrid-mcp.md#m2-02)、[M2-03](tasks/M2-hybrid-mcp.md#m2-03)、[M2-04](tasks/M2-hybrid-mcp.md#m2-04)

### R02

**文档类型**　Markdown、TXT、文本 PDF、静态 HTML，扫描件报告无文本层。

[05 · 文档摄取与增量同步](../docs/05-ingestion.md) · [M1-01](tasks/M1-first-rag.md#m1-01)、[M1-05](tasks/M1-first-rag.md#m1-05)、[M3-01](tasks/M3-reliability.md#m3-01)

### R03

**Agent 目标**　按证据缺口最多补检一次，保留停止原因和引用。

[07 · 可选 Agent 与回答策略](../docs/07-agent-runtime.md) · [M5-04](tasks/M5-agent.md#m5-04)

### R04

**Skill 定位**　按 R30 收敛为独立导航指南，移除服务内 Skill 子系统。

[15 · 独立使用指南与客户端接入](../docs/15-external-skill.md) · [M6-08](tasks/M6-release.md#m6-08)

### R05

**模型适配**　四个 LLM 后端共用请求和响应，业务层无需判断厂商。

[03 · 插件接口与模型适配](../docs/03-plugin-system.md) · [M3-02](tasks/M3-reliability.md#m3-02)、[M3-03](tasks/M3-reliability.md#m3-03)

### R06

**能力边界**　按实际模型声明能力，缺少必需能力则报错，允许的降级必须可见。

[03 · 插件接口与模型适配](../docs/03-plugin-system.md) · [M0-03](tasks/M0-foundation.md#m0-03)、[M3-05](tasks/M3-reliability.md#m3-05)

### R07

**配置**　分模块 YAML、Profile 与显式覆盖，导出脱敏的有效配置。

[02 · 配置与运行模式](../docs/02-configuration.md) · [M0-02](tasks/M0-foundation.md#m0-02)

### R08

**可替换性**　四个 LLM，Embedding、VectorStore、Retriever、Reranker 各两种有效实现。关闭开关不计入。

[03 · 插件接口与模型适配](../docs/03-plugin-system.md) · [M0-03](tasks/M0-foundation.md#m0-03)、[M1-03](tasks/M1-first-rag.md#m1-03)、[M1-04](tasks/M1-first-rag.md#m1-04)、[M3-04](tasks/M3-reliability.md#m3-04)、[M3-05](tasks/M3-reliability.md#m3-05)

## 召回、切分与索引更新

### R09

**调度**　并发召回，支持串行和独立超时。在线按策略降级，评估默认严格。

[06 · 多路召回与上下文构建](../docs/06-retrieval.md) · [M2-03](tasks/M2-hybrid-mcp.md#m2-03)

### R10

**语言**　中日文双字切分与标识符保留，专用分词器可插拔。

[06 · 多路召回与上下文构建](../docs/06-retrieval.md) · [M2-01](tasks/M2-hybrid-mcp.md#m2-01)

### R11

**过滤**　硬过滤在召回前执行，不能满足时明确失败，软偏好后置扩展。

[06 · 多路召回与上下文构建](../docs/06-retrieval.md) · [M2-03](tasks/M2-hybrid-mcp.md#m2-03)

### R12

**候选预算**　初始每路 30，融合留 20，RRF 常数 60，重排留 10，最终至多 5 条与 4096 tokens。

[06 · 多路召回与上下文构建](../docs/06-retrieval.md) · [M2-02](tasks/M2-hybrid-mcp.md#m2-02)、[M2-04](tasks/M2-hybrid-mcp.md#m2-04)、[M2-05](tasks/M2-hybrid-mcp.md#m2-05)

### R13

**上下文**　仅合并同版重叠原文，截断后重新确定可见引用范围。

[06 · 多路召回与上下文构建](../docs/06-retrieval.md) · [M2-05](tasks/M2-hybrid-mcp.md#m2-05)

### R14

**解析坐标**　规范化文本、版本、块与字符区间共同定位证据。

[04 · 数据模型与证据坐标](../docs/04-data-models.md) · [M0-01](tasks/M0-foundation.md#m0-01)、[M1-01](tasks/M1-first-rag.md#m1-01)

### R15

**切分**　递归切分和结构感知切分，初始长度 512、重叠 64 tokens。

[05 · 文档摄取与增量同步](../docs/05-ingestion.md) · [M1-02](tasks/M1-first-rag.md#m1-02)

### R16

**增强**　用确定性标题上下文构造检索文本，原文保留。推迟模型增强。

[05 · 文档摄取与增量同步](../docs/05-ingestion.md) · [M1-02](tasks/M1-first-rag.md#m1-02)

### R17

**缓存**　文件处理与 Chunk 向量分别复用，模型空间和处理指纹控制失效。

[05 · 文档摄取与增量同步](../docs/05-ingestion.md) · [M3-06](tasks/M3-reliability.md#m3-06)

### R18

**同步**　ingest 不删源，sync 提供预览，不完整扫描禁止推导删除。

[05 · 文档摄取与增量同步](../docs/05-ingestion.md) · [M3-08](tasks/M3-reliability.md#m3-08)

### R19

**恢复与发布**　按文档检查点恢复，全部成功自动发布，部分失败保留草稿。

[12 · 持久化、发布与故障恢复](../docs/12-storage.md) · [M1-05](tasks/M1-first-rag.md#m1-05)、[M3-07](tasks/M3-reliability.md#m3-07)、[M3-09](tasks/M3-reliability.md#m3-09)

## 回答策略与外部工具

### R20

**证据判断**　规则优先，按需模型检查，校验结构与证据 ID。

[07 · 可选 Agent 与回答策略](../docs/07-agent-runtime.md) · [M5-03](tasks/M5-agent.md#m5-03)

### R21

**回复策略**　默认有据部分作答并列缺口，支持严格模式，区分不足、冲突与故障。

[07 · 可选 Agent 与回答策略](../docs/07-agent-runtime.md) · [M5-01](tasks/M5-agent.md#m5-01)、[M5-03](tasks/M5-agent.md#m5-03)

### R22

**指南交付**　独立 SKILL.md，面向安装后使用项目的用户。

[15 · 独立使用指南与客户端接入](../docs/15-external-skill.md) · [M6-08](tasks/M6-release.md#m6-08)

### R23

**指南选择**　由外部客户端选择指南，服务内无注册、路由与执行。

[15 · 独立使用指南与客户端接入](../docs/15-external-skill.md) · [M6-08](tasks/M6-release.md#m6-08)

### R24

**Agent 运行时**　可卸载的 Python 工具循环，有明确预算。Pi 仅作设计参考。

[07 · 可选 Agent 与回答策略](../docs/07-agent-runtime.md) · [M5-02](tasks/M5-agent.md#m5-02)、[M5-04](tasks/M5-agent.md#m5-04)

### R25

**事件分发**　进程内分发结构化事件，Agent 直接调用应用服务。

[01 · 运行架构与依赖边界](../docs/01-architecture.md) · [M0-04](tasks/M0-foundation.md#m0-04)、[M5-02](tasks/M5-agent.md#m5-02)

### R26

**MCP 传输**　默认 Stdio，补充仅本机使用的 Streamable HTTP。

[08 · MCP 接口与外部调用](../docs/08-mcp-server.md) · [M2-06](tasks/M2-hybrid-mcp.md#m2-06)、[M6-01](tasks/M6-release.md#m6-01)

### R27

**工具范围**　默认七个只读工具，写入管理走 CLI 或受控管理入口。

[08 · MCP 接口与外部调用](../docs/08-mcp-server.md) · [M2-06](tasks/M2-hybrid-mcp.md#m2-06)

### R28

**问答开关**　search 直达检索。ask 同时要求开启 Agent 和显式允许该工具。

[08 · MCP 接口与外部调用](../docs/08-mcp-server.md) · [M2-06](tasks/M2-hybrid-mcp.md#m2-06)、[M5-04](tasks/M5-agent.md#m5-04)

### R29

**响应**　标准与紧凑两种视图，共用结构化结果与截断、降级指示。

[08 · MCP 接口与外部调用](../docs/08-mcp-server.md) · [M2-06](tasks/M2-hybrid-mcp.md#m2-06)

### R30

**外部客户端**　指南缺席不影响使用。首版不验收 Pi。

2026-12-23 因订阅受限，用户决定暂用 Codex 代替 Claude Code。为保留原有的验证轮次，M6-08 与 [M6-09](tasks/M6-release.md#m6-09) 的 [AC19](acceptance-criteria.md#客户端验收记录) 使用 Codex 两套独立项目配置（A、B），各测两种传输及有无指南，共八轮。仅对实测 Codex 版本声明结果。Claude Code 的历史尝试不计入验收，恢复计划时需另行实测。

[15 · 独立使用指南与客户端接入](../docs/15-external-skill.md) · [M2-07](tasks/M2-hybrid-mcp.md#m2-07)、[M6-08](tasks/M6-release.md#m6-08)

## 评估与可观测性

### R31

**数据集**　版本化 JSONL，真实问题经授权和人工核对后加入。

[09 · 检索评估与回归比较](../docs/09-evaluation.md) · [M4-03](tasks/M4-evaluation.md#m4-03)

### R32

**评估接口**　统一 BaseEvaluator 和带命名空间的指标字典。首版实现 Custom，预留 Ragas 与 DeepEval。

[09 · 检索评估与回归比较](../docs/09-evaluation.md) · [M4-04](tasks/M4-evaluation.md#m4-04)

### R33

**证据粒度**　按同一文档版本合并多个可见区间后计算覆盖，重叠不重复计分。

[09 · 检索评估与回归比较](../docs/09-evaluation.md) · [M4-04](tasks/M4-evaluation.md#m4-04)

### R34

**分母**　有答案与无答案分开评估，过期标注和执行失败单列。

[09 · 检索评估与回归比较](../docs/09-evaluation.md) · [M4-03](tasks/M4-evaluation.md#m4-03)、[M4-04](tasks/M4-evaluation.md#m4-04)

### R35

**回归**　支持 Baseline 逐题比较。真实模型的 CI 质量门槛暂缓。

[09 · 检索评估与回归比较](../docs/09-evaluation.md) · [M4-05](tasks/M4-evaluation.md#m4-05)

### R36

**低侵入**　Runner 显式注入 Tracer，可切换 NoOp，观测失败不改变业务结果。

[10 · 双链路追踪与数据保护](../docs/10-observability.md) · [M0-04](tasks/M0-foundation.md#m0-04)、[M1-06](tasks/M1-first-rag.md#m1-06)

### R37

**存储**　SQLite 为本地查询主记录，可选导出结构化 JSONL。

[10 · 双链路追踪与数据保护](../docs/10-observability.md) · [M4-01](tasks/M4-evaluation.md#m4-01)

### R38

**采集深度**　Standard 与 Debug 分层，默认脱敏，敏感正文需另外授权。

[10 · 双链路追踪与数据保护](../docs/10-observability.md) · [M0-04](tasks/M0-foundation.md#m0-04)、[M4-02](tasks/M4-evaluation.md#m4-02)

### R39

**管理界面**　七个基础页面覆盖组件、数据、任务、检索、追踪和评估。

[11 · 本地 Dashboard 与动态展示](../docs/11-dashboard.md) · [M6-02](tasks/M6-release.md#m6-02)、[M6-03](tasks/M6-release.md#m6-03)、[M6-04](tasks/M6-release.md#m6-04)、[M6-05](tasks/M6-release.md#m6-05)

### R40

**复盘**　瀑布、排名变化、各阶段的证据检查与原文定位。

[11 · 本地 Dashboard 与动态展示](../docs/11-dashboard.md) · [M4-02](tasks/M4-evaluation.md#m4-02)、[M6-04](tasks/M6-release.md#m6-04)

### R41

**刷新**　使用本地轮询，终态停止，实时推送推迟。

[11 · 本地 Dashboard 与动态展示](../docs/11-dashboard.md) · [M6-02](tasks/M6-release.md#m6-02)、[M6-04](tasks/M6-release.md#m6-04)

## 实现栈、测试与规范

### R42

**语言栈**　后端与 Agent 使用 Python，FastAPI 接口，React、TypeScript、Vite 前端。

[01 · 运行架构与依赖边界](../docs/01-architecture.md) · [M0-01](tasks/M0-foundation.md#m0-01)、[M5-02](tasks/M5-agent.md#m5-02)、[M6-01](tasks/M6-release.md#m6-01)、[M6-02](tasks/M6-release.md#m6-02)

### R43

**动态展示**　按展示 Schema 和历史快照渲染，未知字段安全回退。

[11 · 本地 Dashboard 与动态展示](../docs/11-dashboard.md) · [M4-01](tasks/M4-evaluation.md#m4-01)、[M6-02](tasks/M6-release.md#m6-02)

### R44

**代码组织**　模块化单体，Python 主包加前端，契约与实现单向依赖。

[01 · 运行架构与依赖边界](../docs/01-architecture.md) · [M0-01](tasks/M0-foundation.md#m0-01)

### R45

**进程**　同一工作区单个核心实例持有写入权，多个入口复用。

[01 · 运行架构与依赖边界](../docs/01-architecture.md) · [M1-04](tasks/M1-first-rag.md#m1-04)、[M2-06](tasks/M2-hybrid-mcp.md#m2-06)、[M6-01](tasks/M6-release.md#m6-01)

### R46

**交付**　源码、附带静态资源的 Python 包及可选 Dockerfile。

[14 · 本地部署、打包与诊断](../docs/14-deployment.md) · [M6-07](tasks/M6-release.md#m6-07)

### R47

**测试**　单元、性质、契约、集成、端到端与安装冒烟分层验证。

[13 · 测试矩阵与持续集成](../docs/13-testing.md) · [M0-05](tasks/M0-foundation.md#m0-05)、[M6-09](tasks/M6-release.md#m6-09)

### R48

**真实程度**　分别报告 Fake、Fixture、Live。没有凭据时标为未验证。

[13 · 测试矩阵与持续集成](../docs/13-testing.md) · [M3-05](tasks/M3-reliability.md#m3-05)

### R49

**边界测试**　自动检查依赖方向，外部插件通过完整契约与展示测试。

[13 · 测试矩阵与持续集成](../docs/13-testing.md) · [M0-03](tasks/M0-foundation.md#m0-03)、[M3-05](tasks/M3-reliability.md#m3-05)、[M6-02](tasks/M6-release.md#m6-02)

### R50

**端到端类型**　Pydantic 与 OpenAPI 生成前端类型，运行时校验动态数据。

[11 · 本地 Dashboard 与动态展示](../docs/11-dashboard.md) · [M6-01](tasks/M6-release.md#m6-01)、[M6-02](tasks/M6-release.md#m6-02)、[M6-05](tasks/M6-release.md#m6-05)

### R51

**持续集成**　GitHub Actions 区分 PR、主分支和发布候选，正式发布人工触发。

[13 · 测试矩阵与持续集成](../docs/13-testing.md) · [M0-05](tasks/M0-foundation.md#m0-05)、[M6-09](tasks/M6-release.md#m6-09)

### R52

**工程规范**　Ruff、Pyright、TS strict、格式与锁文件。开发代理规范由项目所有者维护。

[13 · 测试矩阵与持续集成](../docs/13-testing.md) · [M0-05](tasks/M0-foundation.md#m0-05)、[M6-05](tasks/M6-release.md#m6-05)

## 交付与反馈

### R53

**交付边界**　首版完成端到端工程框架，接口预留和已实现能力分别列出。

[00 · 产品范围与首条使用路径](../docs/00-overview.md) · [M6-09](tasks/M6-release.md#m6-09)

### R54

**开发节奏**　M0 至 M6 分阶段交付，任务可按直接依赖并行。

[16 · 开发路线与首次试用](../docs/16-development-roadmap.md) · [M0-01](tasks/M0-foundation.md#m0-01)、[M2-07](tasks/M2-hybrid-mcp.md#m2-07)、[M6-09](tasks/M6-release.md#m6-09)

### R55

**体验模式**　Demo、Local、Cloud 三种入口，测试替身独立隔离。

[02 · 配置与运行模式](../docs/02-configuration.md) · [M0-02](tasks/M0-foundation.md#m0-02)、[M6-06](tasks/M6-release.md#m6-06)

### R56

**用户反馈**　GitHub 上提供可复现样例与自愿反馈模板，脱敏诊断由用户决定分享。

[14 · 本地部署、打包与诊断](../docs/14-deployment.md) · [M2-07](tasks/M2-hybrid-mcp.md#m2-07)、[M6-06](tasks/M6-release.md#m6-06)、[M6-09](tasks/M6-release.md#m6-09)

### R57

**规格交付**　模块规格、里程碑、任务依赖、验收与决策索引可以相互查找。

[16 · 开发路线与首次试用](../docs/16-development-roadmap.md) · [M6-09](tasks/M6-release.md#m6-09)

## 用户引导与国际化

### R58

**首次使用**　三语 README 面向个人知识库用户，分别引导命令行检索和完整界面体验。

[阶段规格](../.scratch/m7-onboarding-i18n/spec.md) · [M7-04](tasks/M7-onboarding-i18n.md#m7-04)、[M7-05](tasks/M7-onboarding-i18n.md#m7-05)、[M7-06](tasks/M7-onboarding-i18n.md#m7-06)

### R59

**界面语言**　Dashboard 默认英文，支持即时切换简体中文与日文，离线保留语言选择。

[阶段规格](../.scratch/m7-onboarding-i18n/spec.md) · [M7-01](tasks/M7-onboarding-i18n.md#m7-01)、[M7-02](tasks/M7-onboarding-i18n.md#m7-02)、[M7-03](tasks/M7-onboarding-i18n.md#m7-03)、[M7-06](tasks/M7-onboarding-i18n.md#m7-06)

### R60

**证据与本地化**　内置提示按稳定代码翻译，保留原始证据、诊断标识和插件历史语义。

[阶段规格](../.scratch/m7-onboarding-i18n/spec.md) · [M7-03](tasks/M7-onboarding-i18n.md#m7-03)、[M7-05](tasks/M7-onboarding-i18n.md#m7-05)、[M7-06](tasks/M7-onboarding-i18n.md#m7-06)
