import { useDisplay } from "./display"
import { useTranslation } from "react-i18next"
import { BookOpen, FileText } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { Confirmation } from "./Confirmation"
import { Fields } from "./Fields"
import { RequestError, useApi, Notice, type Schema, useResource } from "./resource"
import "./documents.css"
import { Upload } from "./Ingestion"

type Document = Schema["DocumentSummary"]
type Feedback =
  { kind: "deleted"; source: string; generation: string } | { kind: "conflict" | "failed" | "review"; code?: string }

export function matchesDocument(data: Schema["DocumentDetail"], item: Document) {
  return (
    data.document.document_id === item.document_id &&
    data.document.document_version_id === item.document_version_id &&
    data.document.generation === item.generation &&
    data.chunks.every((part) => part.document_version_id === item.document_version_id)
  )
}

export function Documents() {
  const { t, describe, number } = useDisplay()
  const collections = useResource<Schema["Collection"][]>("/collections")
  const [collection, filter] = useState("")
  const list = useResource<Document[]>(
    "/documents" + (collection ? "?collection=" + encodeURIComponent(collection) : ""),
  )
  const [selected, select] = useState<string>()
  const [feedback, notify] = useState<Feedback>()
  const item = list.data?.find((doc) => doc.document_id === selected)
  return (
    <>
      <header>
        <h1>{t("navigation.documents")}</h1>
        <select
          aria-label={t("documents.filter")}
          value={collection}
          onChange={(e) => {
            filter(e.target.value)
            select(undefined)
          }}
        >
          <option value="">{t("documents.all")}</option>
          {collections.data?.map(({ collection }) => (
            <option key={collection}>{collection}</option>
          ))}
        </select>
      </header>
      <Upload key={collection} target={collection} collections={collections.data} />
      <Notice resource={collections} />
      <Notice resource={list} />
      {feedback && (
        <p role={feedback.kind === "deleted" ? "status" : "alert"}>
          {feedback.kind === "deleted"
            ? t("documents.deleted", feedback)
            : t(`documents.${feedback.kind}`) +
              " " +
              (feedback.kind === "conflict" ? (feedback.code ?? "") : describe("error", feedback.code))}
        </p>
      )}
      {list.data && list.error == null && (
        <div className="library">
          <section className="card">
            <h2>
              <FileText />
              {t("common.documents")} · {number(list.data.length)}
            </h2>
            {!list.data.length && <p>{t("documents.empty")}</p>}
            {list.data.map((doc) => (
              <button
                key={doc.document_id}
                className="library-entry"
                aria-pressed={doc === item}
                onClick={() => select(doc.document_id)}
              >
                <strong>{doc.title || doc.source_key}</strong>
                <span>
                  {doc.collection} · {t("common.chunkCount", { total: number(doc.chunks) })}
                </span>
              </button>
            ))}
          </section>
          {item ? (
            <Reader
              key={item.document_version_id + ":" + item.generation}
              item={item}
              refresh={(result) => {
                notify(result)
                list.retry()
                collections.retry()
              }}
            />
          ) : (
            <p>{t("documents.select")}</p>
          )}
        </div>
      )}
    </>
  )
}

function Reader({ item, refresh }: { item: Document; refresh: (result: Feedback) => void }) {
  const { t, number } = useDisplay()
  const [confirm, show] = useState(false)
  const api = useApi()
  const [busy, setBusy] = useState(false)
  async function remove() {
    setBusy(true)
    try {
      const body: Schema["Delete"] = {
        confirm: true,
        generation: item.generation,
        document_version_id: item.document_version_id,
      }
      const response = await api("/documents/" + encodeURIComponent(item.document_id), {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
      const { generation }: Schema["Generation"] = await response.json()
      refresh({ kind: "deleted", source: item.source_key, generation })
    } catch (reason) {
      const { status, code } = RequestError.from(reason)
      refresh({ kind: status === 409 ? "conflict" : "failed", code })
    } finally {
      show(false)
      setBusy(false)
    }
  }
  const detail = useResource<Schema["DocumentDetail"]>(
    "/documents/" +
      encodeURIComponent(item.document_id) +
      "?document_version_id=" +
      encodeURIComponent(item.document_version_id),
  )
  const [index, select] = useState<number>()
  const data = detail.data
  const mismatch = data && !matchesDocument(data, item)
  const chunk = index === undefined ? undefined : data?.chunks[index]
  return (
    <article className="card">
      <div className="row">
        <h2>{item.title}</h2>
        <span className="badge" data-enabled={true}>
          {t("documents.indexed")}
        </span>
      </div>
      <Fields
        values={{
          [t("documents.source")]: item.source_key,
          [t("documents.sourceId")]: item.source_id,
          [t("common.version")]: item.document_version_id,
          [t("common.generation")]: item.generation,
        }}
      />
      <Notice resource={detail} />
      {mismatch && (
        <p role="alert">
          {t("documents.changed")}
          <button onClick={() => refresh({ kind: "review" })}>{t("documents.refresh")}</button>
        </p>
      )}
      {data && detail.error == null && !mismatch && (
        <>
          <h3>
            {t("common.chunks")} · {number(data.chunks.length)}
          </h3>
          <div className="chunk-picker">
            {data.chunks.map((part, i) => (
              <button key={part.id} aria-pressed={index === i} onClick={() => select(i)}>
                {t("common.chunk")} {number(i + 1)} · {part.original_text.slice(0, 36)}
              </button>
            ))}
          </div>
          {chunk && (
            <>
              <Fields values={{ [t("common.chunkId")]: chunk.id }} />
              {chunk.metadata && <Fields values={chunk.metadata} />}
            </>
          )}
          <h2>
            <BookOpen />
            {t("documents.normalized")}
          </h2>
          <Source text={data.text} ranges={chunk?.source_ranges ?? []} />
          <p>
            <a href="#/traces">{t("feedback.chooseSearch")}</a> {t("feedback.historical")}
          </p>
          <button className="danger" onClick={() => show(true)}>
            {t("documents.delete")}
          </button>
        </>
      )}
      {confirm && (
        <Confirmation
          title={t("documents.delete")}
          cancel={() => show(false)}
          busy={busy}
          action={
            <button className="danger" disabled={busy} onClick={remove}>
              {t("documents.confirm")}
            </button>
          }
        >
          <p>
            {t("documents.impact", {
              collection: item.collection,
              source: item.source_key,
              total: number(item.chunks),
            })}
          </p>
          <div>
            {t("common.version")} <code>{item.document_version_id}</code>
          </div>
          <div>
            {t("common.generation")} <code>{item.generation}</code>
          </div>
        </Confirmation>
      )}
    </article>
  )
}

function Source({ text, ranges }: { text: string; ranges: Schema["SourceRange"][] }) {
  const { t } = useTranslation()
  const first = useRef<HTMLElement>(null)
  useEffect(() => first.current?.scrollIntoView({ block: "center" }), [ranges])
  const chars = Array.from(text)
  let cursor = 0
  const parts = ranges.flatMap(({ start, end }, i) => {
    const gap = chars.slice(cursor, start).join("")
    cursor = end
    return [
      gap,
      <mark key={i} ref={i === 0 ? first : undefined}>
        {chars.slice(start, end).join("")}
      </mark>,
    ]
  })
  return (
    <pre className="normalized" aria-label={t("documents.normalized")}>
      {parts}
      {chars.slice(cursor).join("")}
    </pre>
  )
}
