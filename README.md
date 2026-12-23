# MCP Knowledge Hub

**可插拔、可追溯的本地 RAG 框架**　技术规格与开发计划 · v0.1 · 2026-12-18

用 [Codex](docs/15-external-skill.md) 在本地文档中找到依据，打开原文核实，再解释为什么检索到了它。项目内的 Agent 可单独关闭，项目外的导航 Skill 可单独安装。

[离线开发手册](#本地检查)汇集规格、任务进度和公开样例。各阶段的验收范围和实测结果见[验收矩阵](planning/acceptance-criteria.md)。

## 从这里开始

| 现在要做什么 | 建议入口 |
|---|---|
| 试用候选包 | [安装、支持范围与自愿反馈](docs/verification/M6-candidate.md) · [候选检查](docs/13-testing.md#持续集成) |
| 想先看开发边界 | [首批试用与完整首版](planning/mvp-scope.md) · [一致性审查](planning/consistency-review.md) |
| 开始开发 | [本地检查](#本地检查) · [M0 工单](.scratch/m0-foundation/issues/) · [04 · 数据模型与证据坐标](docs/04-data-models.md) |
| 尽快获得反馈 | [16 · 开发路线与首次试用](docs/16-development-roadmap.md) · [客户端验收记录](planning/acceptance-criteria.md#客户端验收记录) |
| 查看进度与依赖 | [里程碑](planning/milestones.md) · [并行与直接依赖](planning/dependency-map.md) · [任务表](planning/tasks.csv) |
| 从决策追到验证方法 | [决策记录](planning/decision-record.md) · [验收矩阵](planning/acceptance-criteria.md) · [对应关系表](planning/traceability.csv) |
| 核对评估算法 | [样例使用方法](examples/README.md) · [示例配置](examples/config/demo.yaml) |

## 模块规格

| 主题 | 规格文件 |
| --- | --- |
| 边界与结构 | [00 · 产品范围与首条使用路径](docs/00-overview.md) · [01 · 运行架构与依赖边界](docs/01-architecture.md) |
| 配置与契约 | [02 · 配置与运行模式](docs/02-configuration.md) · [03 · 插件接口与模型适配](docs/03-plugin-system.md) · [04 · 数据模型与证据坐标](docs/04-data-models.md) |
| 主流程 | [05 · 文档摄取与增量同步](docs/05-ingestion.md) · [06 · 多路召回与上下文构建](docs/06-retrieval.md) · [07 · 可选 Agent 与回答策略](docs/07-agent-runtime.md) · [08 · MCP 接口与外部调用](docs/08-mcp-server.md) |
| 质量与数据 | [09 · 检索评估与回归比较](docs/09-evaluation.md) · [10 · 双链路追踪与数据保护](docs/10-observability.md) · [11 · 本地 Dashboard 与动态展示](docs/11-dashboard.md) · [12 · 持久化、发布与故障恢复](docs/12-storage.md) |
| 交付与使用 | [13 · 测试矩阵与持续集成](docs/13-testing.md) · [14 · 本地部署、打包与诊断](docs/14-deployment.md) · [15 · 独立使用指南与客户端接入](docs/15-external-skill.md) · [16 · 开发路线与首次试用](docs/16-development-roadmap.md) |

## 本地检查

安装 uv 和 GNU Make 后，在仓库根目录运行 `make check`。uv 根据 [`.python-version`](.python-version) 选择解释器，按 `uv.lock` 准备项目环境。首次安装需要包索引或本地缓存，依赖就绪后可用 `UV_OFFLINE=1 make check` 复跑。单独运行测试可用 `uv run --locked pytest -q tests/test_evidence.py`。无需激活其他项目的 Python 环境。

用 `uv run --locked python -m tools.progress M2 summary` 查找正式工单、未完成依赖、测试边界确认状态、可启动工单、[里程碑验收](docs/agents/issue-tracker.md#milestone-acceptance)覆盖的提交和发行缺口。将 M2 替换为目标里程碑编号。

运行 `make docs` 在仓库根目录生成或更新 `MCP-Knowledge-Hub.html`，用浏览器打开即可离线阅读。Git 忽略这份本地手册。提交 Markdown、样例、CSV 和模板等源文件即可。`make check-docs` 在内存中验证构建，`tools.progress` 更新任务状态时同步刷新已有的本地手册。

离线手册复用与 Mermaid 源码匹配的 SVG。流程图变更后，手册会显示新源码，直到补上对应的 SVG。

## 样例评分

解压后在本文件所在目录使用 Python 3.13。只需要标准库。脚本会检查语料指纹和区间，复算预设预测的指标，并与预期值比较。

```bash
python examples/check_fixture.py
```

预期三个有答案的案例中完整命中、部分命中、未命中各一题。另有一题无答案，单独计数。样例不连接模型，没有测量真实系统的检索准确率。

## 使用约定

以模块说明查接口，以验收矩阵查结果。任务表可用于分配负责人和记录证据。修改契约时同步更新相关验收场景和决策映射。项目名称、包名、模型别名及工程默认数值是开发起点，待实测后确定。
