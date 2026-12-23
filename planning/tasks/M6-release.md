# M6 · 分发与发布验收

[里程碑目标](../milestones.md) · [开发首页](../../DEVELOPMENT.md) · [并行依赖](../dependency-map.md) · [验收矩阵](../acceptance-criteria.md)

## M6-01

**本地 API 与 HTTP MCP**　接口 · 完整首版 · 第 13 批 · [通过](../../docs/verification/M6-01.md)

**前置**　[M2-06](../tasks/M2-hybrid-mcp.md#m2-06)、[M3-08](../tasks/M3-reliability.md#m3-08)、[M3-09](../tasks/M3-reliability.md#m3-09)、[M4-05](../tasks/M4-evaluation.md#m4-05)、[M5-04](../tasks/M5-agent.md#m5-04)

**输入**　客户端可检索并取回同版本证据。仅同步来源内明确失效的内容。恢复命令与任务状态可查询。两份报告可比较，差异条件被标注。父请求关联首次与补检 Trace，单列补检前后覆盖。

**实现**　同一核心服务开放回环 API 与 HTTP MCP，权限边界分离。

- [x] 交付 生成 OpenAPI，任务、检索、诊断与只读工具就绪。
- [x] 验收 验证来源、版本冲突、未授权访问、HTTP 与 Stdio 同输入同语义。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[08 · MCP 接口与外部调用](../../docs/08-mcp-server.md) · [11 · 本地 Dashboard 与动态展示](../../docs/11-dashboard.md) · [14 · 本地部署、打包与诊断](../../docs/14-deployment.md)

**决策**　[R26](../decision-record.md#r26)、[R42](../decision-record.md#r42)、[R45](../decision-record.md#r45)、[R50](../decision-record.md#r50)

**直接后续**　[M6-05](../tasks/M6-release.md#m6-05)

## M6-02

**前端基础与动态组件**　前端 · 完整首版 · 第 6 批 · [通过](../../docs/verification/M6-02.md)

**前置**　[M4-01](../tasks/M4-evaluation.md#m4-01)、[M0-03](../tasks/M0-foundation.md#m0-03)

**输入**　按 run、trace、状态和组件稳定查询。外部 fixture 仅用配置加入并在阶段列表中执行。

**实现**　搭建 React、TS、Vite，按 API 契约样本生成类型，建立回退渲染器。

- [x] 交付 组件页与概览页支持缺失值、版本感知。
- [x] 验收 外部插件新字段自动展示，卸载后历史指标可读，未知字段无法执行脚本。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[10 · 双链路追踪与数据保护](../../docs/10-observability.md) · [11 · 本地 Dashboard 与动态展示](../../docs/11-dashboard.md)

**决策**　[R39](../decision-record.md#r39)、[R41](../decision-record.md#r41)、[R42](../decision-record.md#r42)、[R43](../decision-record.md#r43)、[R49](../decision-record.md#r49)、[R50](../decision-record.md#r50)

**直接后续**　[M6-03](../tasks/M6-release.md#m6-03)、[M6-04](../tasks/M6-release.md#m6-04)

## M6-03

**完成文档与导入页面**　前端 · 完整首版 · 第 10 批 · [通过](../../docs/verification/M6-03.md)

**前置**　[M6-02](../tasks/M6-release.md#m6-02)、[M3-09](../tasks/M3-reliability.md#m3-09)、[M3-08](../tasks/M3-reliability.md#m3-08)

**输入**　组件页与概览页支持缺失值、版本感知。恢复命令与任务状态可查询。仅同步来源内明确失效的内容。

**实现**　实现 Knowledge Base、Ingestion、定位高亮、重试和发布确认。

- [x] 交付 用户可以浏览、恢复并验证新代次。
- [x] 验收 页面刷新不重复提交，权限错误不会显示删除建议，emoji 的高亮区间正确。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[05 · 文档摄取与增量同步](../../docs/05-ingestion.md) · [11 · 本地 Dashboard 与动态展示](../../docs/11-dashboard.md)

**决策**　[R39](../decision-record.md#r39)

**直接后续**　[M6-05](../tasks/M6-release.md#m6-05)

## M6-04

**完成 Playground 与 Traces**　前端 · 完整首版 · 第 11 批 · [通过](../../docs/verification/M6-04.md)

**前置**　[M6-02](../tasks/M6-release.md#m6-02)、[M4-02](../tasks/M4-evaluation.md#m4-02)

**输入**　组件页与概览页支持缺失值、版本感知。从单请求能追到候选从何而来及首次消失位置。

**实现**　运行查询、下钻 Trace、瀑布、排名表、证据原文和分布。

- [x] 交付 两个页面联动，历史详细页停止轮询。
- [x] 验收 演示从失败结果定位首个淘汰阶段，并解释原文已清理状态。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[06 · 多路召回与上下文构建](../../docs/06-retrieval.md) · [10 · 双链路追踪与数据保护](../../docs/10-observability.md) · [11 · 本地 Dashboard 与动态展示](../../docs/11-dashboard.md)

**决策**　[R39](../decision-record.md#r39)、[R40](../decision-record.md#r40)、[R41](../decision-record.md#r41)

**直接后续**　[M6-05](../tasks/M6-release.md#m6-05)

## M6-05

**完成 Evaluation 与联调**　前端 · 完整首版 · 第 14 批 · [通过](../../docs/verification/M6-05.md)

**前置**　[M6-01](../tasks/M6-release.md#m6-01)、[M6-03](../tasks/M6-release.md#m6-03)、[M6-04](../tasks/M6-release.md#m6-04)

**输入**　生成 OpenAPI，任务、检索、诊断与只读工具就绪。用户可以浏览、恢复并验证新代次。两个页面联动，历史详细页停止轮询。

**实现**　第七页提供批跑与退化项，替换 API fixture，校验生成类型无漂移。

- [x] 交付 七页接入真实服务，具备空、加载与失败状态。
- [x] 验收 Playwright 从退化题到 Trace 到原文，API 版本变化触发类型检查。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[09 · 检索评估与回归比较](../../docs/09-evaluation.md) · [11 · 本地 Dashboard 与动态展示](../../docs/11-dashboard.md)

**决策**　[R39](../decision-record.md#r39)、[R50](../decision-record.md#r50)、[R52](../decision-record.md#r52)

**直接后续**　[M6-07](../tasks/M6-release.md#m6-07)

## M6-06

**制作样例及本地诊断**　发布 · 完整首版 · 第 12 批 · [通过](../../docs/verification/M6-06.md)

**前置**　[M2-07](../tasks/M2-hybrid-mcp.md#m2-07)、[M4-05](../tasks/M4-evaluation.md#m4-05)

**输入**　Codex 实测记录和可复现的失败清单。两份报告可比较，差异条件被标注。

**实现**　发布隔离样例、模型准备流程与凭据脱敏的本地诊断工具。

- [x] 交付 demo、doctor 和自愿诊断导出可独立使用。
- [x] 验收 断网且模型已缓存可运行，未缓存显示准备方法，导出不含秘密或原文。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[00 · 产品范围与首条使用路径](../../docs/00-overview.md) · [14 · 本地部署、打包与诊断](../../docs/14-deployment.md)

**决策**　[R55](../decision-record.md#r55)、[R56](../decision-record.md#r56)

**直接后续**　[M6-07](../tasks/M6-release.md#m6-07)

## M6-07

**打包与干净安装**　发布 · 完整首版 · 第 15 批 · [通过](../../docs/verification/M6-07.md)

**前置**　[M6-05](../tasks/M6-release.md#m6-05)、[M6-06](../tasks/M6-release.md#m6-06)

**输入**　七页接入真实服务，具备空、加载与失败状态。demo、doctor 和自愿诊断导出可独立使用。

**实现**　生成含静态资源的 wheel、可选依赖组、Dockerfile 和持久卷示例。

- [x] 交付 仓库外安装包可启动 Dashboard 与两个传输。
- [x] 验收 无 Node 环境可浏览七页，重建容器数据保留，移除可选依赖基础功能仍通过。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[13 · 测试矩阵与持续集成](../../docs/13-testing.md) · [14 · 本地部署、打包与诊断](../../docs/14-deployment.md)

**决策**　[R46](../decision-record.md#r46)

**直接后续**　[M6-08](../tasks/M6-release.md#m6-08)

## M6-08

**独立导航指南与客户端矩阵**　集成 · 完整首版 · 第 16 批 · [通过](../../docs/verification/M6-08.md)

**前置**　[M6-07](../tasks/M6-release.md#m6-07)

**输入**　仓库外安装包可启动 Dashboard 与两个传输。

**实现**　编写可选使用指南与两套 Codex 配置示例，按 R30 验证两种传输。

- [x] 交付 四组真实记录，每组分别验证有无外部指南。
- [x] 验收 MCP 读工具不依赖 Skill 或内置 Agent，示例能回读两份原文。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[08 · MCP 接口与外部调用](../../docs/08-mcp-server.md) · [15 · 独立使用指南与客户端接入](../../docs/15-external-skill.md)

**决策**　[R04](../decision-record.md#r04)、[R22](../decision-record.md#r22)、[R23](../decision-record.md#r23)、[R30](../decision-record.md#r30)

**直接后续**　[M6-09](../tasks/M6-release.md#m6-09)

## M6-09

**发布候选回归与人工交付**　发布 · 完整首版 · 第 17 批 · [通过](../../docs/verification/M6-09.md)

**前置**　[M6-08](../tasks/M6-release.md#m6-08)、[M3-05](../tasks/M3-reliability.md#m3-05)

**输入**　四组真实记录，每组分别验证有无外部指南。契约、替身、真实记录分别归档。

**实现**　汇总版本证据、CI 结果、安装指南、限制和反馈模板。

- [x] 交付 生成候选包及报告，由维护者决定发布。
- [x] 验收 阻断项无失败，未做真实验证的功能不能宣称已支持，不自动发布或上传诊断。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[13 · 测试矩阵与持续集成](../../docs/13-testing.md) · [14 · 本地部署、打包与诊断](../../docs/14-deployment.md) · [16 · 开发路线与首次试用](../../docs/16-development-roadmap.md)

**决策**　[R47](../decision-record.md#r47)、[R51](../decision-record.md#r51)、[R53](../decision-record.md#r53)、[R54](../decision-record.md#r54)、[R56](../decision-record.md#r56)、[R57](../decision-record.md#r57)

**直接后续**　[M7-01](M7-onboarding-i18n.md#m7-01)、[M7-04](M7-onboarding-i18n.md#m7-04)
