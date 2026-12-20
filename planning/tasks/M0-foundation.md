# M0 · 工程骨架

不加载任何模型即可启动 CLI，运行一个外部测试插件，看到成功和失败记录。

**5 项任务**　[开发首页](../../README.md) · [并行依赖](../dependency-map.md) · [验收矩阵](../acceptance-criteria.md)

## M0-01

**设计核心契约与隔离边界**　契约 · 首批试用 · 第 1 批 · [通过](../../docs/verification/M0-01.md)

**前置**　可以直接开始

**输入**　以规格 01 的依赖边界和规格 04 的数据模型作为起点。

**实现**　初始化 Python 主包与锁文件，在主包内建立 contracts 和 core，在仓库根目录建立 tests。定义 Document、Candidate、Query、Trace、错误和执行上下文。

- [x] 目录验收 全新检出并安装后，可导入 contracts 和 core，pytest 能从 tests 发现并运行契约与依赖边界测试。
- [x] 交付 contracts 可独立导入，公共对象往返序列化。
- [x] 验收 在未安装 Agent 和厂商 SDK 时导入 contracts，越界区间与重复字段被拒绝。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[01 · 运行架构与依赖边界](../../docs/01-architecture.md) · [04 · 数据模型与证据坐标](../../docs/04-data-models.md)

**决策**　[R14](../decision-record.md#r14)、[R42](../decision-record.md#r42)、[R44](../decision-record.md#r44)、[R54](../decision-record.md#r54)

**直接后续**　[M0-02](../tasks/M0-foundation.md#m0-02)、[M0-04](../tasks/M0-foundation.md#m0-04)、[M1-01](../tasks/M1-first-rag.md#m1-01)

## M0-02

**解析多层配置与 Profile**　配置 · 首批试用 · 第 2 批 · [通过](../../docs/verification/M0-02.md)

**前置**　[M0-01](../tasks/M0-foundation.md#m0-01)

**输入**　contracts 可独立导入，公共对象往返序列化。

**实现**　实现合并、别名、类型校验、密钥引用和配置摘要。

- [x] 交付 demo、local、cloud、test 各有解析样例。
- [x] 验收 覆盖顺序测试通过，关闭云端后删除密钥仍可启动，输出不泄漏原值。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[02 · 配置与运行模式](../../docs/02-configuration.md)

**决策**　[R07](../decision-record.md#r07)、[R55](../decision-record.md#r55)

**直接后续**　[M0-03](../tasks/M0-foundation.md#m0-03)

## M0-03

**注册并组装外部组件**　插件 · 首批试用 · 第 3 批 · [通过](../../docs/verification/M0-03.md)

**前置**　[M0-02](../tasks/M0-foundation.md#m0-02)

**输入**　demo、local、cloud、test 各有解析样例。

**实现**　实现 Registry、能力描述、依赖校验、资源管理与最小 Stage Runner。

- [x] 交付 外部 fixture 仅用配置加入并在阶段列表中执行。
- [x] 验收 测试重名、缺字段、取消、序列化和复用，不兼容配置在模型调用前拦截。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[03 · 插件接口与模型适配](../../docs/03-plugin-system.md)

**决策**　[R06](../decision-record.md#r06)、[R08](../decision-record.md#r08)、[R49](../decision-record.md#r49)

**直接后续**　[M0-05](../tasks/M0-foundation.md#m0-05)、[M1-02](../tasks/M1-first-rag.md#m1-02)、[M1-03](../tasks/M1-first-rag.md#m1-03)、[M1-04](../tasks/M1-first-rag.md#m1-04)、[M2-02](../tasks/M2-hybrid-mcp.md#m2-02)、[M3-02](../tasks/M3-reliability.md#m3-02)、[M3-03](../tasks/M3-reliability.md#m3-03)、[M4-03](../tasks/M4-evaluation.md#m4-03)、[M5-02](../tasks/M5-agent.md#m5-02)、[M6-02](../tasks/M6-release.md#m6-02)

## M0-04

**注入追踪与结构化事件**　观测 · 首批试用 · 第 2 批 · [通过](../../docs/verification/M0-04.md)

**前置**　[M0-01](../tasks/M0-foundation.md#m0-01)

**输入**　contracts 可独立导入，公共对象往返序列化。

**实现**　建立 Event Dispatcher、根 Trace、Span、NoOp 与脱敏写入。

- [x] 交付 一次成功、一次失败均产生配对事件。
- [x] 验收 注入坏订阅者仍返回相同业务结果，检查错误、取消终态以及敏感哨兵值。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[10 · 双链路追踪与数据保护](../../docs/10-observability.md)

**决策**　[R25](../decision-record.md#r25)、[R36](../decision-record.md#r36)、[R38](../decision-record.md#r38)

**直接后续**　[M0-05](../tasks/M0-foundation.md#m0-05)、[M4-01](../tasks/M4-evaluation.md#m4-01)、[M5-02](../tasks/M5-agent.md#m5-02)

## M0-05

**最小 CLI 与持续集成**　工程 · 首批试用 · 第 4 批 · [通过](../../docs/verification/M0-05.md)

**前置**　[M0-03](../tasks/M0-foundation.md#m0-03)、[M0-04](../tasks/M0-foundation.md#m0-04)

**输入**　外部 fixture 仅用配置加入并在阶段列表中执行。一次成功、一次失败均产生配对事件。

**实现**　提供 init、doctor 基础检查和测试插件执行入口，配置静态检查与单元测试。

- [x] 交付 在仓库外可运行命令，对测试插件输出 trace_id。
- [x] 验收 全新临时环境运行示例并关闭追踪再跑一次，返回值一致。
- [x] 留存可复现的命令、环境、结果与已知限制。

**规格**　[13 · 测试矩阵与持续集成](../../docs/13-testing.md) · [14 · 本地部署、打包与诊断](../../docs/14-deployment.md)

**决策**　[R47](../decision-record.md#r47)、[R51](../decision-record.md#r51)、[R52](../decision-record.md#r52)

**直接后续**　[M1-05](../tasks/M1-first-rag.md#m1-05)
