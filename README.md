# MCP Knowledge Hub

**可插拔、可追溯的本地 RAG 框架**　技术规格与开发计划 · v0.1 · 2026-12-18

先让使用 Codex 或 Claude Code 的人能在本地文档中找到依据，打开原文核实，再解释为什么检索到了它。项目内的 Agent 可单独关闭，项目外的导航 Skill 可单独安装。

**当前交付**　17 份规格、57 项设计决策、45 项开发任务与 19 个验收场景。[M0-01 核心契约](docs/verification/M0-01.md) 已通过验收。[最小 CLI](docs/14-deployment.md#m0-本地验证) 可在仓库外运行独立测试插件。服务 API 仍为拟定契约。

## 从这里开始

| 现在要做什么 | 建议入口 |
|---|---|
| 想先看开发边界 | [首批试用与完整首版](planning/mvp-scope.md) · [一致性审查](planning/consistency-review.md) |
| 开始开发 | [本地检查](#本地检查) · [M0 工单](.scratch/m0-foundation/issues/) · [04 · 数据模型与证据坐标](docs/04-data-models.md) |
| 尽快获得反馈 | [16 · 开发路线与首次试用](docs/16-development-roadmap.md) · [M2-07](planning/tasks/M2-hybrid-mcp.md#m2-07) 双客户端试用 |
| 查看进度与依赖 | [里程碑](planning/milestones.md) · [并行与直接依赖](planning/dependency-map.md) · [任务表](planning/tasks.csv) |
| 从决策追到验证方法 | [决策记录](planning/decision-record.md) · [验收矩阵](planning/acceptance-criteria.md) · [对应关系表](planning/traceability.csv) |
| 核对评估算法 | [样例使用方法](examples/README.md) · [示例配置](examples/config/demo.yaml) |

## 按阶段进入任务

| 阶段 | 任务 | 演示目标 |
| --- | --- | --- |
| [M0 · 工程骨架](planning/tasks/M0-foundation.md) | 5 | 不加载任何模型即可启动 CLI，运行一个外部测试插件，看到成功和失败记录。 |
| [M1 · 单文档检索](planning/tasks/M1-first-rag.md) | 6 | 用本地模型导入 guide.md，搜索超时重试次数，凭引用回读原文，重启后可复查。 |
| [M2 · 双客户端试用](planning/tasks/M2-hybrid-mcp.md) | 7 | 用 Codex 和 Claude Code 的 Stdio 各做一次双文档查证，项目端不使用生成模型。 |
| [M3 · 可替换与可恢复](planning/tasks/M3-reliability.md) | 9 | 替换实际组件并核验返回契约。中断导入不影响线上代次，修复后从检查点继续。 |
| [M4 · 评估与排障](planning/tasks/M4-evaluation.md) | 5 | 用固定数据集完成一次比较，解释某条正确证据首次在哪个阶段消失。 |
| [M5 · 有界问答](planning/tasks/M5-agent.md) | 4 | 同一请求验证纯检索、单次生成和有限补查。卸载 Agent 后前两项保留。 |
| [M6 · 分发与发布验收](planning/tasks/M6-release.md) | 9 | 干净安装后，通过七个页面和两种 MCP 传输完成试用，再由维护者审核发布。 |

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

## 样例评分

解压后在本文件所在目录使用 Python 3.13。只需要标准库。脚本会检查语料指纹和区间，复算预设预测的指标，并与预期值比较。

```bash
python examples/check_fixture.py
```

预期三个有答案的案例中完整命中、部分命中、未命中各一题。另有一题无答案，单独计数。样例不连接模型，没有测量真实系统的检索准确率。

## 使用约定

以模块说明查接口，以验收矩阵查结果。任务表可用于分配负责人和记录证据。修改契约时同步更新相关验收场景和决策映射。项目名称、包名、模型别名及工程默认数值是开发起点，待实测后确定。
