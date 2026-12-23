# 13 · 测试矩阵与持续集成

**测试目标**　证明可替换性、数据一致性、追踪与客户端行为。第一版不按全局覆盖率数字判定质量。[GitHub Actions](../.github/workflows/check.yml) 在 PR 以及向 `main`、`integration/**` 推送时运行 [`make check`](../Makefile) 和专项检查。后续阶段的验收目标见 [验收矩阵](../planning/acceptance-criteria.md)。

| 层次 | 关键测试 | 可重复条件 |
|---|---|---|
| Unit / Property | RRF 去重与稳定并列，覆盖率单调性，分块无死循环，令牌预算 | 固定输入与种子 |
| Contract | 同一套契约套入多个 Provider，能力差异与不支持操作显式处理 | 替身、真实本地实现和远程冒烟分别记录 |
| Integration | 导入、跳过、更新、删除、同步失败、发布、断点、降级 | 临时工作区与可控故障 |
| E2E | Stdio 与 HTTP 检索和回读，Playwright 追溯到原文，Agent 关闭和补检 | 模拟协议客户端加[真实客户端矩阵](../planning/acceptance-criteria.md#客户端验收记录) |
| Smoke | 干净环境安装 wheel、启动 UI、跑样例、检查 CLI、容器和退出 | 使用构建产物，禁止源码路径掩盖缺失资源 |

## 里程碑环境预检

在已按锁文件准备的开发环境中运行 `.venv/bin/python -m tools.preflight`。按需选择资源，例如 `.venv/bin/python -m tools.preflight models frontend`。只有显式选择 `github` 才通过本机 gh 对仓库和工作流发起只读查询。检查结果仅说明当前可观察条件，登录状态不能证明订阅额度，构建器探测不能代替实际构建，仓库可读也不授予推送权限。

工具对未就绪项打印 CHECK，检查完其他资源后返回 1。不安装依赖、启动浏览器、拉取镜像、下载模型或触发真实模型调用。按对应工单判断缺口是否阻塞，环境变化后复查受影响项。

## 公共契约回归

新增支持某项能力的实现时，把它加入该能力的参数化契约测试。用相同输入检查实例的能力声明和实际输出，预期值独立于插件实现。参见 [`test_uppercase_capability_contract`](../tests/test_stages.py)。

用 `uv run --locked python -m tools.progress M6 scope --all` 预览本地验收范围及还需单独核对的[候选 CI](#持续集成) 步骤。预览不运行检查。

CI 和本地 `tools.progress … --all` 在准备依赖后通过 [ci-offline.sh](../tools/ci-offline.sh) 运行常规、可选安装和分词器检查。Linux 网络命名空间仅启用回环接口，保留本地 HTTP 和进程间通信。隔离启动失败时检查失败。常规检查允许跳过未安装的可选分词器。CI 另跑 `make check-tokenizers`，按锁文件安装 `zh`、`ja` 扩展并执行[稀疏检索测试](../tests/test_sparse.py)。分词器契约未收集、漏选或跳过都会使专项检查失败。

开发环境默认装有 Agent，关闭开关无法验证卸载后的行为。`make check-optional-install` 在临时环境安装并移除 Agent，确认模块不可用后复测 [CLI 导入、检索、Stdio 和 Basic RAG](../tests/test_bounded_ask.py)。只需检查基础 wheel 的安装隔离时，运行 `make check-base-install`。

在 `contracts.__all__` 导出新 DTO 时，向[往返样本](../tests/test_roundtrip.py)添加一条固定 JSON 输入。检查会核对样本覆盖范围，并用严格模式读写每个 DTO。字典和数组字段应覆盖嵌套写入失败，JSON 输出保持对象和数组格式。跨对象约束用成对样本验证，例如[同一引用 ID 不能指向两个集合或版本](../tests/test_evidence.py)。

## 脱敏回归

使用[公共测试工具](../tests/redaction.py)注入合成哨兵。只使用测试值，避免将真实凭据写入用例或失败日志。

- `assert_redacted(event, error, output)` 检查字符串、对象表示和 Pydantic 的 JSON 输出。传入 `sentinels=(key, token)` 可同时检查多个值。事件文件和 CLI 输出传入实际内容。
- `GuardedEnvironment(values, inactive={...})` 允许枚举变量名，读取未启用凭据时立即失败。
- `assert_credential_rotation(resolve)` 用两个不同的哨兵调用配置解析函数，检查两次生效配置和摘要均脱敏、指纹相同。参见[生成与重排用例](../tests/test_config.py)。

## Provider 证据

- [test Profile](../examples/config/test.yaml) 提供确定性向量。设置 `features.generation: true`、`active.llm: fake` 可用纯文本生成替身，固定返回 OK。HTTP Fixture 阶段覆盖格式、分块流、429、超时、取消和错误脱敏。所有普通测试装好依赖后可断网运行。
- 需要缓存权重时使用[共享 fixture](../tests/conftest.py) `local_model` 获取配置路径。替身和本地模型共用的契约测试使用 `embedding_profile`，只有真实模型参数会归入 `local_model`。远程 Provider 标记 `remote`。两类测试都自动归入 `live`。
- AC04 持久化场景标记为 `ac04`。CI 先校验或补齐固定版本的模型缓存，再运行[断网验收入口](14-deployment.md#本地向量模型)。漏选、跳过本地模型用例或未收集到用例都会使检查失败。使用 `tools.progress` 的 `--offline` 选项时，验收记录会从 JUnit 读取重排模型、修订、批量大小、耗时和输出 ID。
- Live 通过显式标记运行，逐一验证 Azure OpenAI、OpenAI、DeepSeek、本地 Ollama。记录模型或部署、日期、结果与错误种类，密钥缺失记录未验证。每个模型只对声明的能力验收。两种向量编码器、存储、召回、重排也分别验证真实切换。
- `uv run --locked pytest -q -rs -m remote tests/test_chat_live.py` 独立检查四个生成服务。按服务显式设置前缀 `HUB_LIVE_OPENAI`、`HUB_LIVE_AZURE_OPENAI`、`HUB_LIVE_DEEPSEEK` 或 `HUB_LIVE_OLLAMA` 的 `_PROFILE`（本地配置路径）和 `_MAX_TOKENS`（单次输出预算）。每个已配置服务发送一次固定短提示，另计输入费用。
- `uv run --locked pytest -q -rs -m remote tests/test_retrieval_live.py` 联验远端 Embedding 与 LLM 重排。`HUB_LIVE_RETRIEVAL_PROFILE` 指向选中这两个实例的本地配置，`HUB_LIVE_RETRIEVAL_MAX_REQUESTS` 限制本次测试的 HTTP 请求总数，含重试。缺配置、预算或必要凭据时跳过，耗尽预算时在发出下一请求前失败。测试使用临时工作区、内存存储和合成语料，要求重排成功，禁用回答生成和回退。用 `--junitxml` 留存维度、编码数、原排名和耗时。见[实测记录](verification/M3-live.md)。
- 测试用独立插件放在内置组件目录之外，仅改本地配置完成注册、执行、Trace、Dashboard 展示与评估。通过依赖图检查阻止 core 引入供应商、网页、Agent 和 MCP 包。最小环境不安装 Agent、Ragas 或 DeepEval。

## 持续集成

| 触发 | 必须通过 | 仅报告 |
|---|---|---|
| PR | Ruff、Pyright、ESLint、TS strict、格式检查、API 生成无漂移、架构约束、单元、契约与集成 | 覆盖率趋势 |
| 主分支 | PR 检查、确定性回归样例、浏览器 E2E、MCP 协议测试、wheel 与镜像构建 | 真实模型检索指标差异 |
| 发布候选 | 干净安装、可选依赖隔离、[R30](../planning/decision-record.md#r30) 四组手测记录、真实 Provider 状态、静态资产与 Docker 冒烟 | 未验证项明确披露，不能标为通过 |

`integration/**` 推送执行主分支检查，`integration/m6-release` 再追加候选检查。覆盖率仅比较 Provider 专项测试触达的主包行覆盖率。[本地 BGE 对照](../tools/model-quality.sh)只改变上下文预算，按共同有效题比较证据命中率。两者均单列到 Actions 摘要，无质量阈值。无法测量时查看相应步骤日志。

候选按[审核说明](verification/M6-candidate.md)复核支持范围。[清单](../tools/candidate.sha256)固定已审核的产物与证据。变更后需复核受影响的记录，再更新相应摘要。检查只读当前构建和同一轮次的结果。失败后须完整重跑，不能拼接不同轮次的成功项。

在 Actions 通过的提交上，从干净目录构建并核对。将 `run`、`attempt` 设为该次 Actions 运行编号和尝试序号。仅在成功后将两份 wheel、审核说明、校验清单和报告交给维护者。正式发布另行决定。

```bash
set -euo pipefail
make wheel
uv build --wheel agent --out-dir "$PWD/dist/optional"
sha256sum --strict --check tools/candidate.sha256
gh api "repos/{owner}/{repo}/actions/runs/$run/attempts/$attempt/jobs" |
  python3 tools/candidate.py "$(git rev-parse HEAD)" "$run" "$attempt" > dist/CHECKS.md
```

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
