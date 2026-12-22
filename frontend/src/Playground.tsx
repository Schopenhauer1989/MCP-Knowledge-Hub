import "./traces.css"
import { useState, type SubmitEvent } from "react"
import { Search } from "lucide-react"
import { useApi, Notice, useResource, type Schema } from "./resource"

const filters = {
  source_key: "来源键",
  source_id: "来源 ID",
  document_id: "文档 ID",
  document_version_id: "文档版本 ID",
  chunk_id: "Chunk ID",
} satisfies Record<keyof Schema["SearchFilters"], string>

function Hits({ result }: { result: Schema["QueryResult"] }) {
  return (
    <>
      {result.status === "degraded" && (
        <p className="warning">
          降级检索 ·{" "}
          {[
            ...Object.entries(result.failed_routes ?? {}).map(([route, reason]) => route + " " + reason),
            ...(result.warnings ?? []),
          ].join(" · ")}
        </p>
      )}
      {!result.candidates.length ? (
        <p>未命中候选</p>
      ) : (
        <p>
          {result.candidates.length} 个候选 · {result.context.length} 条证据 · {result.tokens_used} tokens
        </p>
      )}
      {result.context.map((item) => (
        <article key={item.evidence_id}>
          <strong>{item.title}</strong> {item.truncated && <span className="badge">已截断</span>}
          <blockquote>{item.text}</blockquote>
        </article>
      ))}
      {!!result.candidates.length && (
        <details>
          <summary>候选排名</summary>
          {result.candidates.map((hit) => (
            <p key={hit.chunk_id}>
              #{hit.stage_rank} <code>{hit.chunk_id}</code>
            </p>
          ))}
        </details>
      )}
    </>
  )
}

function Answer({ result }: { result: Schema["Answer"] }) {
  return (
    <>
      <p>
        {result.degraded && "降级问答 · "}
        {result.status} {result.missing_aspects.join("、")}
      </p>
      <blockquote>{result.answer ?? "暂无回答"}</blockquote>
      {result.citations.map((citation) => (
        <code key={citation.evidence_id}>{citation.title}</code>
      ))}
    </>
  )
}

export function Playground() {
  const api = useApi()
  const collections = useResource<Schema["Collection"][]>("/collections")
  const features = useResource<Schema["Diagnostics"]>("/diagnostics")
  const [asking, setAsking] = useState(false)
  const action = asking ? "问答" : "检索"
  const [result, setResult] = useState<Schema["QueryResult"] | Schema["Answer"] | Schema["RequestFailure"]>()
  const [pending, setPending] = useState(false)
  const [updated, setUpdated] = useState<Date>()
  const [error, setError] = useState<number>()
  function clearResult() {
    setResult(undefined)
    setError(undefined)
  }
  function switchMode(ask: boolean) {
    if (ask === asking) return
    clearResult()
    setUpdated(undefined)
    setAsking(ask)
  }
  async function run(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const value = (name: string) => String(form.get(name) ?? "")
    const options = {
      collection: value("collection"),
      filters: Object.fromEntries(
        Object.keys(filters)
          .filter(value)
          .map((key) => [key, value(key)]),
      ),
    }
    const request: Schema["SearchRequest"] | Schema["Ask"] = asking
      ? { ...options, question: value("query"), policy: "partial" }
      : { ...options, query: value("query"), top_k: Number(value("top_k")), rerank: form.has("rerank") }
    clearResult()
    setPending(true)
    try {
      const response = await api(asking ? "/ask" : "/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(request),
      })
      if (!response.ok) throw response
      setResult(await response.json())
      setUpdated(new Date())
    } catch (reason) {
      setError(reason instanceof Response ? reason.status : 0)
    } finally {
      setPending(false)
    }
  }
  return (
    <>
      <header>
        <h1>Playground</h1>
        <div className="switch">
          <button aria-pressed={!asking} disabled={pending} onClick={() => switchMode(false)}>
            检索
          </button>
          <button aria-pressed={asking} disabled={pending || !features.data?.agent} onClick={() => switchMode(true)}>
            问答
          </button>
        </div>
      </header>
      <Notice resource={collections} />
      <Notice resource={features} />
      {collections.data?.length === 0 && <p>暂无集合</p>}
      {!!collections.data?.length && (
        <form className="card query" onSubmit={run} onChange={clearResult}>
          <fieldset disabled={pending}>
            <label>
              查询内容
              <textarea name="query" required maxLength={8192} rows={3} />
            </label>
            <div className="query-options">
              <label>
                集合
                <select name="collection">
                  {collections.data.map(({ collection }) => (
                    <option key={collection}>{collection}</option>
                  ))}
                </select>
              </label>
              {!asking && (
                <>
                  <label>
                    Top-K
                    <input type="number" name="top_k" min={1} defaultValue={5} required />
                  </label>
                  <label>
                    <input type="checkbox" name="rerank" disabled={!features.data?.rerank} /> 重排
                  </label>
                </>
              )}
            </div>
            <details>
              <summary>硬过滤</summary>
              <div className="query-options">
                {Object.entries(filters).map(([key, label]) => (
                  <label key={key}>
                    {label}
                    <input name={key} />
                  </label>
                ))}
              </div>
            </details>
          </fieldset>
          <div className="row">
            <span>{features.data && !features.data.agent && "当前工作区未启用问答"}</span>
            <button disabled={pending}>
              <Search /> {pending ? action + "中…" : "运行" + action}
            </button>
          </div>
          {error != null && (
            <div role="alert">
              请求失败 {error || "网络错误"} · 上次成功 {updated?.toLocaleString("zh-CN") ?? "暂无"}
              <button>重试</button>
            </div>
          )}
        </form>
      )}
      {result && (
        <section className="card">
          <h2>
            {action}结果<a href={"#/traces/" + encodeURIComponent(result.trace_id)}>Trace · {result.trace_id}</a>
          </h2>
          {"code" in result ? (
            <p role="alert">执行失败 · {result.code}</p>
          ) : "answer" in result ? (
            <Answer result={result} />
          ) : (
            <Hits result={result} />
          )}
        </section>
      )}
    </>
  )
}
