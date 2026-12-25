import { SearchFeedback } from "./Feedback"
import { useDisplay } from "./display"
import "./traces.css"
import { Form } from "./Form"
import { useState, type SubmitEvent } from "react"
import { Search } from "lucide-react"
import { RequestError, RequestMessage, useApi, Notice, useResource, type Schema } from "./resource"

const filters = {
  source_key: "playground.sourceKey",
  source_id: "playground.sourceId",
  document_id: "playground.documentId",
  document_version_id: "playground.versionId",
  chunk_id: "common.chunkId",
} satisfies Record<keyof Schema["SearchFilters"], string>

function Hits({ result }: { result: Schema["QueryResult"] }) {
  const { t, label, describe, number } = useDisplay()
  return (
    <>
      {result.status === "degraded" && (
        <p className="warning">
          {t("playground.degraded")} ·{" "}
          {[
            ...Object.entries(result.failed_routes ?? {}).map(
              ([route, reason]) => describe("stage", route) + " · " + describe("error", reason),
            ),
            ...(result.warnings ?? []).map((warning) => {
              const code = /^rerank: ([A-Z_]+)$/.exec(warning)?.[1]
              const reason = code && label("error", code)
              return reason ? t("codes.stage.rerank") + " · " + reason + " (" + warning + ")" : warning
            }),
          ].join(" · ")}
        </p>
      )}
      {!result.candidates.length ? (
        <p>{t("playground.none")}</p>
      ) : (
        <p>
          {t("playground.summary", {
            candidates: number(result.candidates.length),
            items: number(result.context.length),
            tokens: number(result.tokens_used),
          })}
        </p>
      )}
      {result.context.map((item) => (
        <article key={item.evidence_id}>
          <strong>{item.title}</strong> {item.truncated && <span className="badge">{t("common.truncated")}</span>}
          <blockquote>{item.text}</blockquote>
        </article>
      ))}
      {!!result.candidates.length && (
        <details>
          <summary>{t("common.ranking")}</summary>
          {result.candidates.map((hit) => (
            <p key={hit.chunk_id}>
              #{number(hit.stage_rank)} <code>{hit.chunk_id}</code>
            </p>
          ))}
        </details>
      )}
    </>
  )
}

function Answer({ result }: { result: Schema["Answer"] }) {
  const { t, describe } = useDisplay()
  return (
    <>
      <p>
        {result.degraded && t("playground.degradedAnswer") + " · "}
        {describe("status", result.status)} {result.missing_aspects.join(t("common.separator"))}
      </p>
      <blockquote>{result.answer ?? t("playground.noAnswer")}</blockquote>
      {result.citations.map((citation) => (
        <code key={citation.evidence_id}>{citation.title}</code>
      ))}
    </>
  )
}

export function Playground() {
  const { t, describe } = useDisplay()
  const api = useApi()
  const collections = useResource<Schema["Collection"][]>("/collections")
  const features = useResource<Schema["Diagnostics"]>("/diagnostics")
  const [asking, setAsking] = useState(false)
  const [pending, setPending] = useState(false)
  const action = asking
    ? pending
      ? t("playground.answering")
      : t("playground.runAsk")
    : pending
      ? t("playground.searching")
      : t("playground.runSearch")
  const [result, setResult] = useState<Schema["QueryResult"] | Schema["Answer"] | Schema["RequestFailure"]>()

  const [updated, setUpdated] = useState<Date>()
  const [error, setError] = useState<RequestError>()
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
      setResult(await response.json())
      setUpdated(new Date())
    } catch (reason) {
      setError(RequestError.from(reason))
    } finally {
      setPending(false)
    }
  }
  return (
    <>
      <header>
        <h1>{t("navigation.playground")}</h1>
        <div className="switch">
          <button aria-pressed={!asking} disabled={pending} onClick={() => switchMode(false)}>
            {t("playground.search")}
          </button>
          <button aria-pressed={asking} disabled={pending || !features.data?.agent} onClick={() => switchMode(true)}>
            {t("playground.ask")}
          </button>
        </div>
      </header>
      <Notice resource={collections} />
      <Notice resource={features} />
      {collections.data?.length === 0 && <p>{t("playground.empty")}</p>}
      {!!collections.data?.length && (
        <Form className="card query" onSubmit={run} onChange={clearResult}>
          <fieldset disabled={pending}>
            <label>
              {asking ? t("playground.question") : t("playground.query")}
              <textarea name="query" required maxLength={8192} rows={3} />
            </label>
            <div className="query-options">
              <label>
                {t("playground.collection")}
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
                    <input type="checkbox" name="rerank" disabled={!features.data?.rerank} /> {t("codes.stage.rerank")}
                  </label>
                </>
              )}
            </div>
            <details>
              <summary>{t("playground.filters")}</summary>
              <div className="query-options">
                {Object.entries(filters).map(([key, label]) => (
                  <label key={key}>
                    {t(label)}
                    <input name={key} />
                  </label>
                ))}
              </div>
            </details>
          </fieldset>
          <div className="row">
            <span>{features.data && !features.data.agent && t("playground.disabled")}</span>
            <button disabled={pending}>
              <Search /> {action}
            </button>
          </div>
          {error != null && (
            <div role="alert">
              <RequestMessage error={error} updated={updated} />
              <button>{t("common.retry")}</button>
            </div>
          )}
        </Form>
      )}
      {result && (
        <section className="card">
          <h2>
            {asking ? t("playground.answer") : t("playground.results")}
            <a href={"#/traces/" + encodeURIComponent(result.trace_id)}>
              {t("common.trace")} · {result.trace_id}
            </a>
          </h2>
          {"code" in result ? (
            <p role="alert">
              {t("common.executionFailed")} · {describe("error", result.code)}
            </p>
          ) : "answer" in result ? (
            <Answer result={result} />
          ) : (
            <Hits result={result} />
          )}
        </section>
      )}
      {result && "context" in result && <SearchFeedback id={result.trace_id} results={result.context} />}
    </>
  )
}
