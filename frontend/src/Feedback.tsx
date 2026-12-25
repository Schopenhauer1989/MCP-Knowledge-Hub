import { Consent } from "./Consent"
import { Confirmation } from "./Confirmation"
import "./feedback.css"
import { Diagnosis } from "./Diagnosis"
import { Evidence, type SourceAccess } from "./Evidence"
import { SnapshotBrowser, ResultPicker, type Excerpt } from "./Selection"
import { useState } from "react"
import { MessageSquareText } from "lucide-react"
import { useDisplay } from "./display"
import { AccessBoundary, useApi, useResource, Notice, RequestError, RequestMessage, type Schema } from "./resource"

type Search = { input?: Schema["SearchRequest"]; id: string; results: Schema["EvidenceReference"][] }

export function SearchFeedback(props: Search | { id?: undefined }) {
  const { t } = useDisplay()
  const [open, toggle] = useState(false)
  const [unavailable, setUnavailable] = useState<RequestError>()
  return (
    <section className="card feedback">
      <button aria-expanded={open} onClick={() => toggle(!open)}>
        <MessageSquareText /> {t(props.id ? "feedback.title" : "feedback.history")}
      </button>
      {open &&
        (unavailable ? (
          <Notice resource={{ path: "/feedback", error: unavailable, retry: () => setUnavailable(undefined) }} />
        ) : (
          <Records search={props.id ? props : undefined} onUnavailable={setUnavailable} />
        ))}
    </section>
  )
}

function Records({ search, onUnavailable }: { search?: Search } & SourceAccess) {
  const { t } = useDisplay()
  const records = useResource<Schema["Feedback"][]>(
    "/feedback" + (search ? "?trace_id=" + encodeURIComponent(search.id) : ""),
  )
  return (
    <>
      <p>
        {search && t("feedback.privacy") + " "}
        {t("feedback.scope")}
      </p>
      {search && <Editor {...search} refresh={records.retry} onUnavailable={onUnavailable} />}
      <Notice resource={records} />
      {!records.error && records.data?.length === 0 && <p>{t("feedback.empty")}</p>}
      {!records.error &&
        records.data?.map((record) => (
          <RecordView
            input={search?.input}
            key={record.feedback_id}
            record={record}
            refresh={records.retry}
            history={!search}
          />
        ))}
    </>
  )
}

function RecordView({
  input,
  record,
  refresh,
  history,
}: {
  record: Schema["Feedback"]
  refresh: () => void
  input?: Schema["SearchRequest"]
  history: boolean
}) {
  const { t } = useDisplay()
  const api = useApi()
  const [consent, openConsent] = useState(false)
  const [active, setActive] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<RequestError>()
  async function remove() {
    setBusy(true)
    setError(undefined)
    try {
      await api("/feedback/" + encodeURIComponent(record.feedback_id), { method: "DELETE" })
      setConfirm(false)
      refresh()
    } catch (e) {
      setError(RequestError.from(e))
      setActive(false)
    } finally {
      setBusy(false)
    }
  }
  return (
    <article>
      <div className="row">
        <h3>{t("feedback." + record.kind)}</h3>
        {history && (
          <a href={"#/traces/" + encodeURIComponent(record.trace_id)}>
            {t("common.trace")} · {record.trace_id}
          </a>
        )}
      </div>
      <p>
        {record.collection} · <code>{record.feedback_id}</code>
      </p>
      {record.evidence_id && <code>{record.evidence_id}</code>}
      {record.ranges.map((span, i) => (
        <code key={i}>
          {span.document_version_id} [{span.start}, {span.end})
        </code>
      ))}
      <div className="job-actions">
        <button aria-expanded={active} onClick={() => setActive(!active)}>
          {t("feedback.diagnose")}
        </button>
        <button aria-expanded={consent} onClick={() => openConsent(!consent)}>
          {t("review.use")}
        </button>
        <button
          onClick={() => {
            setError(undefined)
            setConfirm(true)
          }}
        >
          {t("feedback.delete")}
        </button>
      </div>
      {consent && (
        <AccessBoundary>
          <Consent input={input} record={record} />
        </AccessBoundary>
      )}
      {active && <Diagnosis record={record} />}
      {confirm && (
        <Confirmation
          title={t("feedback.delete")}
          cancel={() => setConfirm(false)}
          busy={busy}
          action={
            <button className="danger" onClick={remove} disabled={busy}>
              {t("feedback.delete")}
            </button>
          }
        >
          <p>{t("feedback.confirm")}</p>
          <code>{record.feedback_id}</code>
          {error && (
            <div role="alert">
              <RequestMessage error={error} />
            </div>
          )}
        </Confirmation>
      )}
    </article>
  )
}

function Editor({ id, results, refresh, onUnavailable }: Search & { refresh: () => void } & SourceAccess) {
  const { t } = useDisplay()
  const api = useApi()
  const path = "/traces/" + encodeURIComponent(id)
  const scope = useResource<Schema["SearchDocuments"]>(path + "/documents")
  const [kind, setKind] = useState("")
  const [excerpt, setExcerpt] = useState<Excerpt>()
  const [ranges, setRanges] = useState<Schema["SelectedRange"][]>([])
  const [index, choose] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<RequestError>()
  const [saved, setSaved] = useState(false)
  async function save() {
    let mark: Schema["Correct"] | Schema["Missing"] | Schema["NoAnswer"] | Schema["Irrelevant"]
    switch (kind) {
      case "no_answer":
        mark = { kind }
        break
      case "missing":
        mark = {
          kind,
          ranges: ranges.map(({ document_id, document_version_id, start, end }) => ({
            document_id,
            document_version_id,
            start,
            end,
          })),
        }
        break
      case "irrelevant":
        mark = { kind, evidence_id: results[index].evidence_id }
        break
      case "correct":
        mark = {
          kind,
          evidence_id: results[index].evidence_id,
          span: excerpt && { start: excerpt.start, end: excerpt.end },
        }
        break
      default:
        return
    }
    setBusy(true)
    setError(undefined)
    try {
      await api(path + "/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(mark),
      })
      setSaved(true)
      setKind("")
      setRanges([])
      setExcerpt(undefined)
      refresh()
    } catch (e) {
      const failure = RequestError.from(e)
      if (failure.status === 403 || failure.status === 404) onUnavailable(failure)
      else setError(failure)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Notice resource={scope} />
      {scope.data && !scope.error && (
        <fieldset disabled={busy}>
          <legend>
            {t("feedback.snapshot")} · {scope.data.collection} · <code>{scope.data.snapshot_id}</code>
          </legend>
          <label>
            {t("feedback.type")}
            <select
              value={kind}
              onChange={(e) => {
                setKind(e.target.value)
                setSaved(false)
                setError(undefined)
              }}
            >
              <option value="">{t("feedback.choose")}</option>
              <option value="correct" disabled={!results.length}>
                {t("feedback.correct")}
              </option>
              <option value="irrelevant" disabled={!results.length}>
                {t("feedback.irrelevant")}
              </option>
              <option value="missing">{t("feedback.missing")}</option>
              <option value="no_answer">{t("feedback.no_answer")}</option>
            </select>
          </label>
          {kind === "missing" && (
            <>
              <SnapshotBrowser
                onUnavailable={onUnavailable}
                scope={scope.data}
                add={(span) => setRanges([...ranges, span])}
              />
              {ranges.map((span, i) => (
                <div key={i}>
                  <code>
                    {scope.data?.documents.find((d) => d.document_id === span.document_id)?.title} [{span.start},{" "}
                    {span.end})
                  </code>
                  <blockquote>{span.text}</blockquote>
                  <button onClick={() => setRanges(ranges.filter((_, j) => j !== i))}>{t("feedback.remove")}</button>
                </div>
              ))}
            </>
          )}
          {(kind === "correct" || kind === "irrelevant") && (
            <>
              <label>
                {t("traces.citation")}
                <select
                  value={index}
                  onChange={(e) => {
                    choose(Number(e.target.value))
                    setExcerpt(undefined)
                    setError(undefined)
                  }}
                >
                  {results.map((hit, i) => (
                    <option key={hit.evidence_id} value={i}>
                      #{i + 1} ·{" "}
                      {scope.data?.documents.find((d) => d.document_version_id === hit.document_version_id)?.title}
                    </option>
                  ))}
                </select>
              </label>
              {kind === "correct" ? (
                <>
                  {!excerpt && <p>{t("feedback.whole")}</p>}
                  <Evidence onUnavailable={onUnavailable} key={index} reference={results[index]}>
                    {(item) => <ResultPicker item={item} add={setExcerpt} />}
                  </Evidence>
                  {excerpt && (
                    <div>
                      <code>
                        [{excerpt.start}, {excerpt.end})
                      </code>
                      <blockquote>{excerpt.text}</blockquote>
                      <button onClick={() => setExcerpt(undefined)}>{t("feedback.remove")}</button>
                    </div>
                  )}
                </>
              ) : (
                <>
                  <p>{t("feedback.entire")}</p>
                  <Evidence onUnavailable={onUnavailable} key={index} reference={results[index]} />
                </>
              )}
            </>
          )}
          {kind && (
            <button className="primary" disabled={kind === "missing" && !ranges.length} onClick={save}>
              {t("feedback.save")}
            </button>
          )}
          {error && (
            <div role="alert">
              <RequestMessage error={error} />
            </div>
          )}
          {saved && <p role="status">{t("feedback.saved")}</p>}
        </fieldset>
      )}
    </>
  )
}
