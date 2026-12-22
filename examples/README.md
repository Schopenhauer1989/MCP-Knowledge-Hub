# 可复算的微型评估样例

两份简短虚构手册，三个有答案的问题和一个无答案问题。用于验证评估器的区间数学和输入隔离，不能用来判断真实模型优劣。所有区间按 NFC、LF、保留文件末尾换行的 Unicode 码点计算。

1. 对 `corpus/` 中的文件校验 `manifest.json`。使用按原文本保留 Markdown 的解析配置，把别名映射到实际文档版本。不要将标注和预设预测导入知识库。
2. `cases.jsonl` 是标注，`predictions.jsonl` 是刻意构造的截断后上下文。单独运行 `python examples/check_fixture.py` 可用标准库验证 `expected.json`，不需要模型或项目代码。
3. q01 的两个片段有一个字符重叠，第二段加入时首次完整覆盖。q02 只找到两条必要证据中的一条。q03 返回另一文档的内容。q04 没有答案，不列入前三题分母。
4. 应得到 Full、Partial、Miss 各 1/3，Hit 为 2/3，宏 Recall、Evidence Coverage 和 MRR 均为 0.5。真实检索结果不要求与手造预测相同。

## 四种 Profile 的静态样例

每份 YAML 可单独加载。[local 的向量模型](../docs/14-deployment.md#本地向量模型)使用固定修订，可准备后断网运行。test 使用确定性替身，demo 和 cloud 的模型与远端地址仍为配置测试占位值。

| 样例 | 启用的组件 | 所需凭据 |
| --- | --- | --- |
| [demo](config/demo.yaml) | 本地向量、Chroma、Dense、BM25 和 RRF，关闭生成与重排 | 无 |
| [local](config/local.yaml) | 本地 BGE 和嵌入式 Chroma | 无 |
| [cloud](config/cloud.yaml) | 本地索引和显式选中的远端 `chat`，备用 `azure`、`api` 和 `judge` 未启用 | 仅 `HUB_CHAT_KEY` |
| [test](config/test.yaml) | 固定向量与检索替身、隔离内存存储，关闭外网 | 无 |

`api_key_env` 只填写环境变量名。请勿在配置中写入密钥、鉴权头或带凭据的 URL。

[评估协议](../docs/09-evaluation.md) · [配置约定](../docs/02-configuration.md)
