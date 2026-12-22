# AC09 · M3 真实服务补验

2026-12-22（日本时间），Ubuntu 22.04 / WSL2 x86_64，Python 3.13.14，uv 0.12.1，HTTPX 0.29.0。应用版本为 `0a4385f05c8173744a7928aed88089686abf7af6`。检索复测包括本次工作区的[共享契约](../../tests/test_provider_matrix.py)和[Live 入口](../../tests/test_retrieval_live.py)，Git 文件对象分别为 `9e0c94c91f780950bd0b0afa88001a7a70cd5ee3`、`118780075b6656b4f8a2aa1578d0757fcc023d93`。保留 [M3-05](M3-05.md) 原始记录，当前覆盖范围见[模型验收矩阵](../../planning/acceptance-criteria.md#模型验收记录)。

## 普通生成

[生成清单](../../tests/test_chat_live.py)固定发送 `Reply with OK.`，要求 30 秒内取得非空文本。三项复测均为 HTTP 200，实际文本均为 `OK`，结束原因为 `stop`。用量取自响应。

| 实例 | 模型 | 输出上限 | 输入 / 输出 tokens |
| --- | --- | ---: | ---: |
| OpenAI | gpt-5.4-mini-2026-03-17 | 256 | 10 / 4 |
| DeepSeek | deepseek-flash | 512 | 34 / 8 |
| Ollama 0.40.25 | qwen2.5:1.5b，摘要前缀 65ec06548149 | 32 | 33 / 2 |

Ollama 仅使用本机回环接口，云功能关闭。安装后首次 GPU 预热触发 TIMEOUT。独立生成约 61 秒后返回 OK。保留原超时，热启动测试 0.35 秒，卸载模型再加载测试 4.69 秒，随后与两家云端合测通过。Azure OpenAI 暂缓，未发送请求。未实测流式生成、工具调用或结构化输出。

## 检索和重排

用三个独立文件分别写入 Tokyo、Paris、Tokyo，查询 Tokyo。临时工作区使用内存存储、Dense 单路、Top 3，禁用回答生成和 Agent。OpenAI 的 text-embedding-3-small 编码 1536 维向量，gpt-5.4-mini-2026-03-17 做重排，超时 3000 毫秒，错误策略为 fail。

- 两轮均编码两条、写入三条。三条证据 ID 互异，按 ID 回读与可见文本及 Chunk 一致。重排成功事件中的三个候选均恰好出现一次，原排名依次为 1、2、3，无回退。首次重排 2243.85 毫秒，共用矩阵断言后复测 1578.48 毫秒。次序未变，未据此判断排序质量。
- 单独检查空间切换时关掉重排。用[本地配置](../../examples/config/local.yaml)的 BGE 建库，保持工作区和语料不变，切到远端编码器查询。发送请求前得到 DIMENSION_MISMATCH 和重建提示。调用 `embed_documents` 批量编码三段原文，`embed_query` 用相同空间编码 Tokyo。三个归一化向量与查询的欧氏距离约为 0.00092、1.10923、0.00092。重新 ingest 后快照改变，依次检索到 Tokyo、Tokyo、Paris，三项均可回读。切回 512 维 BGE 同样拒绝混用。
- 在断网环境用合成响应将检索预算设为 1，第二次发送前按预期报预算耗尽。未提供配置与预算时五个远端用例均跳过。单独缺少检索凭据时也跳过。异常排列、超时与可选回退另见[断网用例](../../tests/test_llm_rerank.py)。

## 复现与用量

从仓库根目录运行。按[配置规则](../02-configuration.md)在仓库外准备各实例的 Profile，将 `profiles` 设为配置目录路径，凭据只通过对应的 `api_key_env` 注入。OpenAI 基址为 `https://api.openai.com/v1`，DeepSeek 为 `https://api.deepseek.com`，Ollama 为 `http://127.0.0.1:11434/v1`。生成配置开启 generation 并选中表中实例。检索配置选择 [cloud 样例](../../examples/config/cloud.yaml)中的 api 和 judge，替换占位模型、修订、维度和端点。下列命令复跑普通生成和一次检索，会产生新的请求。仅在已获调用预算并设置相应变量时执行。

```sh
HUB_LIVE_OPENAI_PROFILE="$profiles/openai.yaml" HUB_LIVE_OPENAI_MAX_TOKENS=256 \
HUB_LIVE_DEEPSEEK_PROFILE="$profiles/deepseek.yaml" HUB_LIVE_DEEPSEEK_MAX_TOKENS=512 \
HUB_LIVE_OLLAMA_PROFILE="$profiles/ollama.yaml" HUB_LIVE_OLLAMA_MAX_TOKENS=32 \
uv run --locked pytest -q -rs -m remote tests/test_chat_live.py -k 'not azure_openai'

HUB_LIVE_RETRIEVAL_PROFILE="$profiles/retrieval.yaml" HUB_LIVE_RETRIEVAL_MAX_REQUESTS=10 \
uv run --locked pytest -q -rs -m remote tests/test_retrieval_live.py --junitxml="$profiles/retrieval.xml"
```

本次仅发送合成输入。对实际发出的云端 HTTP 请求逐次计数，含首轮、空间切换和复测。合计 15 次，均返回 200，其中 OpenAI 普通生成 1 次、重排 2 次、向量编码 11 次，DeepSeek 普通生成 1 次。OpenAI 生成与重排合计输入 371、输出 239 tokens，向量输入 22 tokens。按 [OpenAI 生成](https://developers.openai.com/api/docs/models/gpt-5.4-mini)、[向量](https://developers.openai.com/api/docs/models/text-embedding-3-small)和 [DeepSeek 峰时未命中缓存](https://api-docs.deepseek.com/quick_start/pricing/)的公开单价估算约 0.0014 美元，实际以供应商账单为准。未超出本轮 30 次、1 美元的授权。
