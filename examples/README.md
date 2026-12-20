# 可复算的微型评估样例

两份简短虚构手册，三个有答案的问题和一个无答案问题。用于验证评估器的区间数学和输入隔离，不能用来判断真实模型优劣。所有区间按 NFC、LF、保留文件末尾换行的 Unicode 码点计算。

1. 对 `corpus/` 中的文件校验 `manifest.json`。使用按原文本保留 Markdown 的解析配置，把别名映射到实际文档版本。不要将标注和预设预测导入知识库。
2. `cases.jsonl` 是标注，`predictions.jsonl` 是刻意构造的截断后上下文。单独运行 `python examples/check_fixture.py` 可用标准库验证 `expected.json`，不需要模型或项目代码。
3. q01 的两个片段有一个字符重叠，第二段加入时首次完整覆盖。q02 只找到两条必要证据中的一条。q03 返回另一文档的内容。q04 没有答案，不列入前三题分母。
4. 应得到 Full、Partial、Miss 各 1/3，Hit 为 2/3，宏 Recall、Evidence Coverage 和 MRR 均为 0.5。真实检索结果不要求与手造预测相同。
5. `config/demo.yaml` 演示配置结构。`demo_multilingual` 是等待发布者锁定模型名、修订和校验值的别名。该文件不包含 API Key。

[评估协议](../docs/09-evaluation.md) · [配置约定](../docs/02-configuration.md)
