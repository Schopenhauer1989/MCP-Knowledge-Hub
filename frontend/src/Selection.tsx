import { matchesDocument } from "./Documents"
import { useSource, type SourceAccess } from "./Evidence"
import { useState, useRef } from "react"
import { useDisplay } from "./display"
import { Notice, type Schema } from "./resource"

type Passage = Schema["SelectedRange"]

export function SnapshotBrowser({
  scope,
  add,
  onUnavailable,
}: SourceAccess & { scope: Schema["SearchDocuments"]; add: (part: Passage) => void }) {
  const { t } = useDisplay()
  const [id, select] = useState(scope.documents[0]?.document_id)
  const doc = scope.documents.find((d) => d.document_id === id)
  if (!doc) return <p>{t("traces.unavailable")}</p>
  return (
    <>
      <label>
        {t("feedback.document")}
        <select value={id} onChange={(e) => select(e.target.value)}>
          {scope.documents.map((d) => (
            <option key={d.document_id} value={d.document_id}>
              {d.title && d.title !== d.source_key && d.title + " · "}
              {d.source_key} · {d.document_id}
            </option>
          ))}
        </select>
      </label>
      <Document onUnavailable={onUnavailable} key={id} trace={scope.trace_id} doc={doc} add={add} />
    </>
  )
}

export function Document({
  trace,
  doc,
  add,
  onUnavailable,
}: Partial<SourceAccess> & {
  trace?: string
  doc: Schema["DocumentSummary"]
  add: (part: Passage) => void
}) {
  const { t } = useDisplay()
  const { document_id, document_version_id } = doc
  const resource = useSource<Schema["DocumentDetail"]>(
    (trace ? "/traces/" + encodeURIComponent(trace) : "") +
      "/documents/" +
      encodeURIComponent(document_id) +
      "?" +
      new URLSearchParams({ document_version_id }),
    onUnavailable,
  )
  if (resource.data && !matchesDocument(resource.data, doc)) {
    return (
      <div role="alert">
        {t("traces.unavailable")}{" "}
        <button type="button" onClick={resource.retry}>
          {t("common.retry")}
        </button>
      </div>
    )
  }
  return (
    <>
      <Notice resource={resource} />
      {resource.data && !resource.error && (
        <>
          <code>
            {t("common.version")} · {document_version_id}
          </code>
          <p>{t("feedback.select")}</p>
          <PassagePicker text={resource.data.text} add={(span) => add({ document_id, document_version_id, ...span })} />
        </>
      )}
    </>
  )
}

export type Excerpt = Schema["TextRange"] & { text: string }

export function ResultPicker({ item, add }: { item: Schema["ContextItem"]; add: (part: Excerpt) => void }) {
  const ranges: Schema["TextRange"][] = []
  for (const { start, end } of item.source_ranges) {
    const previous = ranges.at(-1)
    if (previous?.end === start) previous.end = end
    else ranges.push({ start, end })
  }
  const chars = Array.from(item.text)
  let cursor = 0
  return ranges.map(({ start, end }) => {
    const text = chars.slice(cursor, cursor + end - start).join("")
    cursor += end - start
    return <PassagePicker key={start} text={text} base={start} add={add} />
  })
}

function PassagePicker({ text, base = 0, add }: { text: string; base?: number; add: (span: Excerpt) => void }) {
  const { t } = useDisplay()
  const input = useRef<HTMLTextAreaElement>(null)
  const [invalid, setInvalid] = useState(false)
  function choose() {
    const { selectionStart: start, selectionEnd: end } = input.current!
    const selected = text.slice(start, end)
    if (!selected || /[\uD800-\uDFFF]/u.test(selected)) {
      setInvalid(true)
      return
    }
    const offset = base + Array.from(text.slice(0, start)).length
    add({ start: offset, end: offset + Array.from(selected).length, text: selected })
    setInvalid(false)
  }
  return (
    <>
      <textarea aria-label={t("feedback.original")} ref={input} rows={6} readOnly value={text} />
      <button type="button" onClick={choose}>
        {t("feedback.add")}
      </button>
      {invalid && <p role="alert">{t("feedback.invalid")}</p>}
    </>
  )
}
