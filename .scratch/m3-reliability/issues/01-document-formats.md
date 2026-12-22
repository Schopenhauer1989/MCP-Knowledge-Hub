# 01: M3-01　导入文本 PDF 与静态 HTML 并回读出处

**What to build:** 操作者可将文本 PDF、静态 HTML 与 Markdown、TXT 一起导入，检索后能核对页码或章节。扫描件会得到明确的失败原因。

**Blocked by:** M1-02

Status: ready-for-agent

Progress: completed

Commits: 3e4cf6e

Verification: docs/verification/M3-01.md

[原任务与模块规格 04、05](../../../planning/tasks/M3-reliability.md#m3-01)　｜　**设计决策**　[R02](../../../planning/decision-record.md#r02)　｜　**验收场景**　[AC08 格式与复用](../../../planning/acceptance-criteria.md)

**范围**　负责 AC08 的格式与定位。复用与失效由 M3-06 验收。两单中后就绪的一单记录混合语料联验结果，包括扫描件失败、有效文件重跑与仅改分词器的结果。

## 测试边界

用户已确认（2026-12-22）

- 通过 `ingest`、`search` 和 `read` 检查页码、标题、原文区间、扫描件错误及脚本与外部资源隔离。排除 OCR 和缓存策略。

## 验收条件

- [x] 同一目录中的 Markdown、TXT、文本 PDF、静态 HTML 走同一导入流程。四类有效文件可发布、检索并按引用回读各自的版本。
- [x] 用含多页文本的 PDF 核对页码映射，按版本和 Unicode 码点区间回读的正文与规范化文本逐字相符，标题增强不进入引用。
- [x] 嵌套标题的 HTML 保留章节路径。放入有可观察副作用的脚本和外部资源地址，导入时脚本未执行，也未请求外部资源。
- [x] 另将无文本层的扫描 PDF 加入批次，文档结果明确返回 `no_text_layer`，不记作空文档成功，不自动替换已发布快照。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。

## Comments
