# Coding principles

1. 禁止在代码中添加注释。

`make check` 通过 [tokenize 测试](../../tests/test_coding_principles.py) 检查 Ruff 发现的 Python 源文件和类型存根。字符串中的 `#` 不计为注释。
