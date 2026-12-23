# 里程碑与演示出口

每个阶段验收时须完成本阶段所有任务。最后一列列出终点任务，点开可逆向查找依赖。跨阶段并行仅代表可提前开发。

| 里程碑 | 任务数 | 现场要能演示的行为 | 终点 |
| --- | --- | --- | --- |
| [M0 · 工程骨架](../planning/tasks/M0-foundation.md) | 5 | 不加载任何模型即可启动 CLI，运行一个外部测试插件，看到成功和失败记录。 | [M0-05](tasks/M0-foundation.md#m0-05) |
| [M1 · 单文档检索](../planning/tasks/M1-first-rag.md) | 6 | 用本地模型导入 guide.md，搜索超时重试次数，凭引用回读原文，重启后可复查。 | [M1-06](tasks/M1-first-rag.md#m1-06) |
| [M2 · Stdio 首次试用](../planning/tasks/M2-hybrid-mcp.md) | 7 | 按 [AC07](acceptance-criteria.md#客户端验收记录) 完成双文档查证。 | [M2-07](tasks/M2-hybrid-mcp.md#m2-07) |
| [M3 · 可替换与可恢复](../planning/tasks/M3-reliability.md) | 9 | 替换实际组件并核验返回契约。中断导入不影响线上代次，修复后从检查点继续。 | [M3-05](tasks/M3-reliability.md#m3-05)、[M3-08](tasks/M3-reliability.md#m3-08)、[M3-09](tasks/M3-reliability.md#m3-09) |
| [M4 · 评估与排障](../planning/tasks/M4-evaluation.md) | 5 | 用固定数据集完成一次比较，解释某条正确证据首次在哪个阶段消失。 | [M4-05](tasks/M4-evaluation.md#m4-05) |
| [M5 · 有界问答](../planning/tasks/M5-agent.md) | 4 | 同一请求验证纯检索、单次生成和有限补查。卸载 Agent 后前两项保留。 | [M5-04](tasks/M5-agent.md#m5-04) |
| [M6 · 分发与发布验收](../planning/tasks/M6-release.md) | 9 | 干净安装后，通过七个页面和两种 MCP 传输完成试用，再由维护者审核发布。 | [M6-09](tasks/M6-release.md#m6-09) |
| [M7 · 用户引导与国际化](tasks/M7-onboarding-i18n.md) | 6 | 按任一语言指南建库，重启后回读原文，在离线 Dashboard 切换三语并核实同一条引用。 | [M7-06](tasks/M7-onboarding-i18n.md#m7-06) |

## 状态约定

任务按待开发、进行中、待验证、通过或受阻记录。标为通过时，附版本、环境、使用的真实实现或替身、操作记录和相应输出。在未验证的环境中保留待测状态。

- M2 是首轮邀请试用的出口。此时通过 CLI 准备数据和看日志，不承诺安装包、问答、图形界面或恢复能力。
- M3、M4 补齐稳定性与可量化比较。M5 对可选问答独立验收。
- M6 是完整首版交付点。没有真实接入证据的能力保留未验证状态，不能算作完整支持。

[范围](mvp-scope.md) · [依赖关系](dependency-map.md) · [验收矩阵](acceptance-criteria.md)
