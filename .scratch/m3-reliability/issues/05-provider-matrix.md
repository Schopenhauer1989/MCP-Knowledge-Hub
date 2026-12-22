# 05: M3-05　用同一用例核验插件替换与真实连接

**What to build:** 维护者能从同一组输入和分级记录中判断哪些实现遵守契约、哪些已经连通真实服务、哪些尚缺证据。

**Blocked by:** M3-03、M3-04、M2-05

Status: ready-for-agent

Progress: completed

Commits: b0a5190

Verification: docs/verification/M3-05.md

[原任务与模块规格 03、13](../../../planning/tasks/M3-reliability.md#m3-05)　｜　**设计决策**　[R06](../../../planning/decision-record.md#r06)、[R08](../../../planning/decision-record.md#r08)、[R48](../../../planning/decision-record.md#r48)、[R49](../../../planning/decision-record.md#r49)　｜　**验收场景**　[AC09 Provider](../../../planning/acceptance-criteria.md)

**范围**　汇总 AC09，沿用 M3-02 的实现和已有证据。独立插件的界面展示与评估联调留在对应后续阶段。

## 测试边界

用户已确认（2026-12-22）

- 通过配置、公开管线、插件事件和验收记录核对后端切换、能力差异以及 Fake、Fixture、Live 的证据等级。排除后续 Dashboard 和评估界面。

## 验收条件

- [x] 固定语料、问题和上层调用，逐项只改配置并重新加载。轮换 OpenAI、Azure OpenAI、DeepSeek、Ollama，以及本地与远端 Embedding、Chroma 与内存存储、Dense 与 BM25、Cross-Encoder 与 LLM 重排。关闭开关和替身不计入真实实现数。
- [x] 每类实现运行同一套公共契约。核对实例能力和实际输出、生成 DTO、检索候选与可见证据，允许排序和文本有差异。空间不兼容时提示重建，缺少必需能力时在调用前失败，可选降级符合配置且原因可查。
- [x] 仅改受信任的本地配置即可注册并执行独立插件，核对版本化描述、展示 Schema、产出与 Trace。依赖方向检查通过，核心无需导入厂商 SDK、界面、Agent 或 MCP 包。
- [x] 分别归档契约结果、Fake、断网 HTTP Fixture 和真实运行证据。按[模型验收记录](../../../planning/acceptance-criteria.md#模型验收记录)逐项关联四个 LLM 的模型或部署、日期、能力、用例、实际结果和错误类别，另列其余四类组件的真实切换结果。
- [x] 仅对显式配置且有预算的服务执行 Live。缺凭据或未运行标为未验证，实测失败单列。缺少任一 LLM 的 Live 证据时明确列出完整首版缺口，不能用替身或 Fixture 补记通过。
- [x] 留存可复现的命令、版本、日期、环境、脱敏配置摘要、输入、实际结果、断言、失败原因与已知限制。

## Comments
