# 01: M0-01　建立项目目录并在最小环境验证核心契约

**What to build:** 开发者从全新检出的项目安装 Python 主包后，可以独立导入公共契约，运行测试并核对查询结果中的引用与原文。

**Blocked by:** None (can start immediately)

Status: ready-for-agent

Progress: completed

Commits: c71e66c, c9780f2

Verification: docs/verification/M0-01.md

**原任务**　M0-01 · 设计核心契约与隔离边界　｜　**模块规格**　01、04  
**设计决策**　R14、R42、R44、R54　｜　**验收场景**　AC01 核心隔离

**范围**　测试直接提供规范化文本与区间。实际加载与切分留给 M1。

## 验收条件

- [x] 按规格 01 的依赖边界和规格 16 的首次提交建议建立项目目录。Python 主包内建立 contracts 与 core，仓库根目录建立独立的 tests。全新检出并安装后可导入两个子包，pytest 能发现并运行契约与依赖边界测试。
- [x] 在全新环境中使用随仓库提交的锁文件安装 Python 主包。未安装 Agent、厂商 SDK、Ragas、DeepEval 时，仍可独立导入 contracts 并运行契约测试。
- [x] 用含中文、日文、emoji、组合字符与 CRLF 的固定样本及其规范化文本，构造 Document、DocumentVersion、DocumentBlock、Chunk、Candidate、Query 和带 ContextItem 的 QueryResult。往返后文档、版本、块、快照、各路分数与引用身份保持一致。
- [x] 按换行规范化及 NFC 后的 Unicode 码点解释左闭右开区间。多段引用逐段匹配可见原文，不含间隔文字和检索增强标题。越界、反向区间、重复字段及插件扩展覆盖保留字段均被拒绝。
- [x] Trace、事件、执行上下文的可传输字段及统一错误可往返。错误保留 code、stage、retryable、safe_message、trace_id，执行上下文可传递取消信号。
- [x] 依赖检查能检出反向导入。contracts 不依赖业务实现或厂商，core 不引入 Agent、Web、MCP 或厂商 SDK。
- [x] 留存可复现命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因及已知限制。标明所用替身和未验证项。

## Comments

2026-12-20 · 审查修复后已在干净检出环境复验。详见[验收记录](../../../docs/verification/M0-01.md)。
