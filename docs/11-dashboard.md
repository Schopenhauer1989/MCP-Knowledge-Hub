# 11 · 本地 Dashboard 与动态展示

**实现**　React、TypeScript、Vite，构建产物打入 Python 发行包。FastAPI 提供同源 REST 与静态资源。固定数据由 OpenAPI 生成客户端类型，扩展字段用运行时 Schema 校验。发布后无需 Node、CDN 或单独的前端服务。

| 页面 | 必要交互 | 验收行为 |
|---|---|---|
| Overview | 请求量、成功率、P50/P95/P99、组件状态、近期失败 | 选时间窗口后可下钻到相应 Trace，空样本不显示假零值 |
| Knowledge Base | 列表、过滤、上传、原文、Chunk、Metadata、索引状态、删除确认 | 由 Chunk 跳转精确原文，删除前列出影响 |
| Ingestion | 进度、缓存、草稿、重试、忽略失败项后显式发布 | 扫描失败无删除操作，能看失败阶段和当前有效代次 |
| Playground | 查询、集合、Top-K、硬过滤、重排、可选回答 | 搜索与问答显式区分，可以跳转请求 Trace |
| Traces | 时间瀑布、排名差异、证据查看、分数分布 | 点击被淘汰行定位原文和具体淘汰原因 |
| Components | 组件名、能力、当前状态、参数摘要与版本 | 只读、按 Registry 发现，未安装可选组件不阻塞页面 |
| Evaluation | 基础运行、指标、对照、失败或退化题 | 以 case_id 回查原执行，缺失项标原因 |

## 无前端改动的插件接入

组件可提供展示描述。Trace 固化相应描述版本和必要快照，优先使用生成该次记录时的描述。前端把白名单类型映射到内置渲染器，忽略不认识的提示并回退到安全通用值。不得执行插件提供的脚本、HTML 或动态模块。

```json
{
  "schema_version":"1",
  "component":"example_retriever",
  "metrics":{"visited_nodes":128,"cache_hit_rate":0.87},
  "display":{
    "cache_hit_rate":{"label":"缓存命中率","type":"number","unit":"ratio","display":"percentage"}
  }
}
```

验收时应看到 87% 和自动推断的整数 128。去掉 display 后仍能看到两个原始值。卸载插件再看历史记录，已有值和单位仍可读。长数组分页，未知对象折叠显示，不阻断同页其他卡片。

## 本地 API 约定

在[管理入口](08-mcp-server.md#本机-http)同源请求 `GET /api/v1/session` 并带 `X-Hub-Session: 1`，使用返回的 HttpOnly Cookie。写操作必须携带同源 Origin。不要传递 MCP 令牌或 Provider 凭据。当前用户下可信的本地程序也能建立管理会话。

契约见 `GET /api/v1/openapi.json`，亦可在仓库中运行 `uv run --locked python -m mcp_knowledge_hub.interfaces.http` 离线生成。任务标识和评估报告的查询期限为本次核心运行期间。重试时使用原任务标识，修复文件必须与该失败文档同名。上传按集合和文件名识别文档，重传同名文件更新版本，缺少的文件仍保留。删除需确认、文档版本及预览时的活动代次。

轮询建议为任务 2 秒、Trace 列表 3 秒、概览 10 秒。任务完成、历史详情页或浏览器隐藏时停止相应轮询。接口失败展示上次成功时间与重试入口。长任务具备取消信号。高级排名动画、图编辑器、实时推送均推迟。

---

[开发总览](../DEVELOPMENT.md) · [决策记录](../planning/decision-record.md) · [验收矩阵](../planning/acceptance-criteria.md)
