# M3-09 验收记录

Verified-HEAD: db108f53497e2e314b98afff1e5f1b35c8a478a1

验证开始于 2026-12-22T08:44:59+00:00。Linux 6.6.87.2-microsoft-standard-WSL2 x86_64，Python 3.13.14，uv 0.12.1 (x86_64-unknown-linux-gnu)。

anyio 4.16.0，chromadb 1.5.9，httpx 0.29.0，httpx-sse 0.4.3，markdown-it-py 4.2.0，mcp 1.30.0，numpy 2.5.5，onnxruntime 1.32.0，portalocker 3.2.0，pydantic 2.14.4，pypdf 6.21.4，pyyaml 6.0.5，tokenizers 0.23.3，hub-stage-fixture 1.0.0，pyright 1.1.414，pytest 9.2.0，ruff 0.17.8，types-pyyaml 6.0.12.20261220。

## 自动检查

- `make check` 通过。653 passed, 2 skipped。
- `make check-tokenizers` 通过。15 passed, 0 skipped。jieba 0.42.1，sudachipy 0.7.0，sudachidict-core 20261015。
- `make check-embedding-offline` 通过。70 passed, 0 skipped。重排 `cross-encoder/ms-marco-MiniLM-L6-v2@233902d25c440f23af6f7d6e94d2946bac0bee0a batch_size=2 duration_ms=317.25 output=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc,bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb,aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`。

## M3 复审补充验证

2026-12-22（日本时间）。本记录补充 [M3-09](M3-09.md) 及相关历史验收，不改动原记录。以 e7f5a75 为基线，修复范围见 `git log --oneline e7f5a75..db108f5`。

### 复现环境和命令

使用临时工作区、持久化 Chroma 或内存存储，向量来源为 fixed-vector 替身、缓存的本地 BGE 或 HTTPX MockTransport。云端模型均使用合成凭据和断网 HTTP Fixture。以下命令可从仓库根目录复查相关场景。

```sh
unshare -Urn env UV_OFFLINE=1 uv run --locked pytest -q -m 'not remote' tests/test_sync.py tests/test_ingest_cache.py tests/test_recovery.py tests/test_jobs.py
unshare -Urn env UV_OFFLINE=1 uv run --locked pytest -q -m 'not remote' tests/test_provider_matrix.py tests/test_chat.py tests/test_remote_retrieval.py tests/test_llm_rerank.py
```

### 观察和结论

- M3-04、M3-07、M3-08 · [检索撤权](../../tests/test_sync.py)。原先删除后模拟 LLM 仍收到 atlas，根事件为成功。修复后在搜索或重排开始时同步删除，发送的提示为零，根事件为失败。四个请求占满重排资源时，第五个请求排队后撤权，释放资源后仅前四个请求发出，允许降级也返回 EVIDENCE_UNAVAILABLE。上下文完成时撤权，根事件同样为失败。根事件已发出后撤权，交付检查拦截响应并追加失败事件。四个时点回读 Trace 均以失败结束。
- M3-06 · [缓存与向量空间](../../tests/test_ingest_cache.py)。未知修订的两次嵌套导入原先会共享临时向量。修复后每次导入两份相同文本，各编码一次、命中一次。已发布文档的 Trace 可核对各自命中数。另以两个目录各 120 次重复的 hello 加空格建库，BGE 各写一条。删除未选目录中的原文件后切至远端 Fixture，旧行为超出 512 码点上限。修复后按存储的版本重切两份文档，共写四条，Dense 与 BM25 均命中，两个版本可按引用回读。
- M3-07、M3-08 · [同步清理](../../tests/test_sync.py)与[崩溃恢复](../../tests/test_recovery.py)。无效 UTF-8 导致同步失败，原引用仍可读。重开工作区并成功更新两次后，原引用按保留窗口失效。普通导入在四处中断后仍按提交状态恢复。两组崩溃用例复用同一启动器。
- M3-09 · [任务恢复](../../tests/test_jobs.py)。仅更新分词器后暂存首个文件并取消。另一个待处理文件变更时拒绝恢复，任务和检查点不变，恢复原内容后可发布。确认部分发布后，已暂存文档的原 Trace 追加 published，仍能看到早先失败。选中文档和保留文档共享两次额外尝试。保留项一次 429 后可发布，选中项一次 429 加保留项两次 429 则以 RATE_LIMITED 失败。
- M3-02、M3-03、M3-04、M3-05 · [生成契约](../../tests/test_chat.py)与[替换矩阵](../../tests/test_provider_matrix.py)。非法端口此前可绕过配置检查，现按 endpoint 字段拒绝。四类适配器将残余 InvalidURL 映射为不可重试的 REQUEST_REJECTED。鉴权、部署与输出预算字段由适配器映射。向量与重排错误使用共享哨兵检查字符串、对象表示、JSON 和相关终态事件。矩阵的四个本地用例使用共享 local_model 配置，全部 13 个矩阵用例通过。

### 限制

本地模型仅验证已缓存修订。未调用付费服务或外部端点，四个生成后端、远端 Embedding 与 LLM 重排的 Live 状态仍按 [M3-05](M3-05.md) 单列。撤权不能收回已发出的请求。恢复测试覆盖进程中断，未模拟断电。
