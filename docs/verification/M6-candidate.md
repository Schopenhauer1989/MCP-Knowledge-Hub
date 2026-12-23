# M6 · 0.1.0 候选审核说明

2026-12-23（日本时间）· [原任务](../../planning/tasks/M6-release.md#m6-09) · [AC19 验收矩阵](../../planning/acceptance-criteria.md#客户端验收记录) · [检查与复现](../13-testing.md#持续集成)

**仅供维护者审核，未授权发布。** 核对随附的 `CHECKS.md` 与[校验清单](../../tools/candidate.sha256)。通过只表示该提交的工程检查及证据审核通过。缺报告、校验不符或必过项不全时停止审核。完整首版的 Azure OpenAI 真实连接仍未完成。公开前另核对分发名称、模型许可与安装体积，由维护者决定是否缩小声明、补验或暂缓。

## 仓库外试用

实测 Linux x86_64、Python 3.13、Chromium。主包 `mcp-knowledge-hub` 已带七页 Dashboard，用户无需 Node。把 `dist` 中的主 wheel 复制到空目录，按[安装步骤](../14-deployment.md#安装发行包)创建环境。首次使用先运行 `knowledge-hub prepare-model` 查 BGE 缓存。需要下载时明确运行 `knowledge-hub prepare-model --download`，或按[离线准备](../14-deployment.md#本地向量模型)复制指定修订。权重不随包分发。

运行 `knowledge-hub prepare-model --check` 和 `knowledge-hub demo`。按[样例复查](../14-deployment.md#离线样例)核对两份手册、超时最多重试两次和连续三次探测失败触发告警。进入返回的工作区，`knowledge-hub start` 启动本地服务。使用 Stdio 或回环 HTTP 时参照[客户端配置](../15-external-skill.md)。Demo 不需要 Agent。要试用可选 Agent，另安装 `dist/optional` 中同版 wheel。Ragas 与 DeepEval 仅预留扩展。

卡住时可运行 `knowledge-hub doctor`。按需复制[自愿反馈模板](../16-development-roadmap.md#可复制到-github-的反馈模板)。仅在自己检查内容后决定是否附上[本地诊断](../14-deployment.md#doctor-与自愿反馈)，无自动收集或上传。

## 支持证据

- **客户端**　按 [R30](../../planning/decision-record.md#r30) 逐格核对[八轮 Codex 记录](M6-08-clients.md#审查修复后候选包复测)与[客户端矩阵](../../planning/acceptance-criteria.md#客户端验收记录)。仅限所列版本、配置和传输，安装和缺席指南均已查证原文与根 Trace。Claude Code 的历史连接不计入，未声明对其支持。
- **模型**　以[模型验收记录](../../planning/acceptance-criteria.md#模型验收记录)逐项区分 Fake、HTTP Fixture、真实本地与历史 Live。候选重跑断网契约、BGE、两种存储、两种召回与 Cross-Encoder。[M3 实测](M3-live.md)的 OpenAI、DeepSeek、Ollama 仅验证普通生成，保留 Ollama 首次预热超时。未验证 Live 流、工具与结构化输出。远端向量和 LLM 重排也仅有该历史版本实测。候选没有重发这些请求，缺配置、凭据或预算均记未验证。
- **安装**　[AC18 复核](M6-review.md)与[安装记录](M6-07.md)保留原始版本、限制和重现步骤。候选按清单比对两份 wheel、依赖锁、独立指南与手测记录，容器内主 wheel 另与宿主比对。清单外的旧构建不得代替本次检查。
