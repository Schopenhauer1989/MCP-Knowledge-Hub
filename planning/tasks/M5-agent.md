# M5 · 有界问答

[里程碑目标](../milestones.md) · [开发首页](../../DEVELOPMENT.md) · [并行依赖](../dependency-map.md) · [验收矩阵](../acceptance-criteria.md)

## M5-01

**实现基础生成路径**　应用 · 完整首版 · 第 10 批 · [通过](../../docs/verification/M5-01.md)

**前置**　[M3-05](../tasks/M3-reliability.md#m3-05)

**输入**　契约、替身、真实记录分别归档。

**实现**　按最终 Context 生成回答，校验引用范围，Agent 关闭也可用。

- [x] 交付 Basic RAG 返回回答、证据、状态和用量。
- [x] 验收 伪造引用被拒绝，关闭生成后纯检索不初始化 LLM。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[03 · 插件接口与模型适配](../../docs/03-plugin-system.md) · [07 · 可选 Agent 与回答策略](../../docs/07-agent-runtime.md)

**决策**　[R21](../decision-record.md#r21)

**直接后续**　[M5-04](../tasks/M5-agent.md#m5-04)

## M5-02

**搭建可替换的工具循环**　Agent · 完整首版 · 第 10 批 · [通过](../../docs/verification/M5-02.md)

**前置**　[M0-03](../tasks/M0-foundation.md#m0-03)、[M0-04](../tasks/M0-foundation.md#m0-04)、[M2-06](../tasks/M2-hybrid-mcp.md#m2-06)

**输入**　外部 fixture 仅用配置加入并在阶段列表中执行。一次成功、一次失败均产生配对事件。客户端可检索并取回同版本证据。

**实现**　实现工具白名单、参数检查、执行钩子、事件与取消。

- [x] 交付 可注入工具和模型，执行无需调用自身 MCP。
- [x] 验收 超限或未知工具被拒绝，取消后不再发起调用，追踪数据不进入模型上下文。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[07 · 可选 Agent 与回答策略](../../docs/07-agent-runtime.md)

**决策**　[R24](../decision-record.md#r24)、[R25](../decision-record.md#r25)、[R42](../decision-record.md#r42)

**直接后续**　[M5-04](../tasks/M5-agent.md#m5-04)

## M5-03

**判断缺失证据和回答策略**　Agent · 完整首版 · 第 7 批 · [通过](../../docs/verification/M5-03.md)

**前置**　[M4-04](../tasks/M4-evaluation.md#m4-04)、[M3-02](../tasks/M3-reliability.md#m3-02)

**输入**　统一指标字典与扩展接口测试。两个配置别名可在同一上层调用间切换。

**实现**　组合规则与语义检查、支持 strict 和 partial。

- [x] 交付 产生证据 ID、状态和缺口，结果可验证。
- [x] 验收 空、冲突、无关高分证据、评估器坏 JSON 和越权 ID 各有测试。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[07 · 可选 Agent 与回答策略](../../docs/07-agent-runtime.md) · [09 · 检索评估与回归比较](../../docs/09-evaluation.md)

**决策**　[R20](../decision-record.md#r20)、[R21](../decision-record.md#r21)

**直接后续**　[M5-04](../tasks/M5-agent.md#m5-04)

## M5-04

**集成一次补检并验收可选安装**　Agent · 完整首版 · 第 12 批 · [通过](../../docs/verification/M5-04.md)

**前置**　[M5-01](../tasks/M5-agent.md#m5-01)、[M5-02](../tasks/M5-agent.md#m5-02)、[M5-03](../tasks/M5-agent.md#m5-03)、[M4-05](../tasks/M4-evaluation.md#m4-05)

**输入**　Basic RAG 返回回答、证据、状态和用量。可注入工具和模型，执行无需调用自身 MCP。产生证据 ID、状态和缺口，结果可验证。两份报告可比较，差异条件被标注。

**实现**　缺证据时有界改写，复用相同权限与版本，显式开放 ask 工具。

- [x] 交付 父请求关联首次与补检 Trace，单列补检前后覆盖。
- [x] 验收 最多两次检索，证据不足时依策略输出，卸载 Agent 后仍可 ingest 与 search。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[07 · 可选 Agent 与回答策略](../../docs/07-agent-runtime.md) · [08 · MCP 接口与外部调用](../../docs/08-mcp-server.md) · [10 · 双链路追踪与数据保护](../../docs/10-observability.md)

**决策**　[R03](../decision-record.md#r03)、[R24](../decision-record.md#r24)、[R28](../decision-record.md#r28)

**直接后续**　[M6-01](../tasks/M6-release.md#m6-01)
