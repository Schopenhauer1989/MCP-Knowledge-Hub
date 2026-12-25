import { QuestionSources, MergeQuestions } from "./QuestionSources"
import { useState } from "react"
import { ClipboardCheck } from "lucide-react"
import { StaleReview, useCandidateAction } from "./candidateAction"
import { useDisplay } from "./display"
import { Form } from "./Form"
import { Filters, readFilters } from "./QuestionFields"
import { Notice, RequestError, RequestMessage, useResource, type Schema } from "./resource"
import { Document } from "./Selection"

type Candidate = Schema["ReviewCandidate"]
type Review = Schema["Merge"] | Schema["Decision"] | Schema["Approval"] | Schema["Correction"]

export function ReviewQuestions({ onRefresh }: { onRefresh: () => void }) {
  const { t } = useDisplay()
  const [open, toggle] = useState(false)
  const [stale, setStale] = useState<RequestError>()
  const [version, refresh] = useState(0)
  const [id, select] = useState("")
  return (
    <section aria-label={t("review.title")}>
      <button aria-expanded={open} onClick={() => toggle(!open)}>
        <ClipboardCheck /> {t("review.title")}
      </button>
      {open &&
        (stale ? (
          <div role="alert">
            <RequestMessage error={stale} />
            <button onClick={() => setStale(undefined)}>{t("review.refresh")}</button>
          </div>
        ) : (
          <StaleReview value={setStale}>
            <Queue
              key={version}
              id={id}
              select={select}
              refresh={() => {
                refresh((n) => n + 1)
                onRefresh()
              }}
            />
          </StaleReview>
        ))}
    </section>
  )
}

function Queue({ id, select, refresh }: { id: string; select: (id: string) => void; refresh: () => void }) {
  const { t } = useDisplay()
  const list = useResource<Candidate[]>("/candidates")
  const items = list.data ?? []
  const current = items.find((item) => item.candidate_id === id) ?? items[0]
  return (
    <>
      <Notice resource={list} />
      <div className="job-actions">
        <button onClick={refresh}>{t("review.refresh")}</button>
      </div>
      {list.data && !current && <p>{t("review.empty")}</p>}
      {current && (
        <fieldset>
          <label>
            {t("review.choose")}
            <select value={current.candidate_id} onChange={(event) => select(event.target.value)}>
              {items.map((item) => (
                <option key={item.candidate_id} value={item.candidate_id}>
                  {t("review." + item.status)} · {item.collection} · {item.query || t("review.incomplete")} ·{" "}
                  {item.candidate_id}
                </option>
              ))}
            </select>
          </label>
          <Detail items={items} key={current.candidate_id} id={current.candidate_id} refresh={refresh} />
        </fieldset>
      )}
    </>
  )
}

function Detail({ id, items, refresh }: { items: Candidate[]; id: string; refresh: () => void }) {
  const path = "/candidates/" + encodeURIComponent(id)
  const detail = useResource<Schema["CandidateDetail"]>(path)
  if (!detail.data || detail.error) return <Notice resource={detail} />
  return <Decision items={items} path={path} detail={detail.data} refresh={refresh} />
}

function Decision({
  path,
  items,
  detail,
  refresh,
}: {
  items: Candidate[]
  path: string
  detail: Schema["CandidateDetail"]
  refresh: () => void
}) {
  const { t } = useDisplay()
  const { candidate: item, scope, originals } = detail
  const { revision } = item
  const { post, busy, error } = useCandidateAction()
  const [edit, setEdit] = useState(false)
  const [absent, confirm] = useState(false)
  const versions = item.verified_scope?.versions
  const changed =
    versions &&
    scope &&
    (Object.keys(versions).length !== Object.keys(scope.versions).length ||
      Object.entries(versions).some(([key, version]) => scope.versions[key] !== version))
  const [verified, check] = useState<number[]>([])
  function submit(body: Review) {
    void post(path + "/review", body, refresh)
  }
  return (
    <>
      <div className="row">
        <strong dir="auto">{item.query || t("review.incomplete")}</strong>
        <span className="badge" role="status" data-enabled={item.status === "approved" && !!scope && !changed}>
          {item.status === "approved" && (!scope || changed) ? t("review.invalid") : t("review." + item.status)}
        </span>
      </div>
      <code>
        {item.collection} · {item.candidate_id} · v{revision}
      </code>
      <div>
        {t("playground.filters")} ·{" "}
        <code>
          {item.filters
            ? Object.keys(item.filters).length
              ? JSON.stringify(item.filters)
              : t("common.none")
            : t("common.unknown")}
        </code>
      </div>
      {error && (
        <div role="alert">
          <RequestMessage error={error} />
        </div>
      )}
      {edit ? (
        <Correction item={item} cancel={() => setEdit(false)} submit={submit} busy={busy} />
      ) : (
        <>
          {item.conflicts.length > 0 && (
            <p role="alert">
              {t("review.conflicts")} · {item.conflicts.join(t("common.separator"))}
            </p>
          )}
          {changed && <p role="alert">{t("review.changed")}</p>}
          {item.answerable === false && scope && (
            <>
              <strong>{t("feedback.no_answer")}</strong>
              {Object.entries(scope.versions).map(([id, version]) => (
                <code key={id}>
                  {id} · {version}
                </code>
              ))}
              {item.status === "pending" && (
                <label>
                  <input type="checkbox" checked={absent} onChange={(event) => confirm(event.target.checked)} />{" "}
                  {t("review.absent")}
                </label>
              )}
            </>
          )}
          {item.ranges.map((range, i) => (
            <div key={i}>
              <Range value={range} />
              {originals[i] && (
                <>
                  <blockquote>{originals[i]}</blockquote>
                  {item.status === "pending" && (
                    <label>
                      <input
                        type="checkbox"
                        checked={verified.includes(i)}
                        onChange={(event) =>
                          check(event.target.checked ? [...verified, i] : verified.filter((n) => n !== i))
                        }
                      />{" "}
                      {t("review.verify")}
                    </label>
                  )}
                </>
              )}
            </div>
          ))}
          {!scope && item.status !== "needs_info" && <p role="alert">{t("review.unavailable")}</p>}
          <div className="job-actions">
            {item.status === "pending" && (
              <button
                className="approve"
                disabled={busy || !scope || (item.answerable ? verified.length !== item.ranges.length : !absent)}
                onClick={() =>
                  submit({ action: "approve", revision, originals, no_answer: item.answerable ? null : scope })
                }
              >
                {t("review.approve")}
              </button>
            )}
            <button disabled={busy} onClick={() => setEdit(true)}>
              {t("review.edit")}
            </button>
            {item.status !== "needs_info" && (
              <button disabled={busy} onClick={() => submit({ action: "request_info", revision })}>
                {t("review.request")}
              </button>
            )}
            {item.status !== "rejected" && (
              <button disabled={busy} onClick={() => submit({ action: "reject", revision })}>
                {t("review.reject")}
              </button>
            )}
          </div>
          <QuestionSources item={item} refresh={refresh} />
          <MergeQuestions detail={detail} items={items} submit={submit} busy={busy} />
        </>
      )}
    </>
  )
}

function Range({ value }: { value: Schema["Read"] }) {
  return (
    <code>
      {value.document_id} · {value.document_version_id} [{value.start}, {value.end})
    </code>
  )
}

function Correction({
  item,
  submit,
  cancel,
  busy,
}: {
  item: Candidate
  submit: (body: Review) => void
  cancel: () => void
  busy: boolean
}) {
  const { t } = useDisplay()
  const [noAnswer, toggle] = useState(item.answerable === false)
  const [ranges, change] = useState(item.ranges)
  const docs = useResource<Schema["DocumentSummary"][]>("/documents?collection=" + encodeURIComponent(item.collection))
  const [id, select] = useState("")
  const doc = docs.data?.find((d) => d.document_id === id) ?? docs.data?.[0]
  return (
    <Form
      className="query"
      onSubmit={(event) => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        submit({
          action: "edit",
          revision: item.revision,
          query: String(data.get("query")),
          filters: readFilters(data),
          ranges: noAnswer ? [] : ranges,
          answerable: !noAnswer,
        })
      }}
    >
      <label>
        {t("review.query")}
        <textarea required name="query" rows={2} maxLength={8192} defaultValue={item.query ?? ""} />
      </label>
      <Filters values={item.filters} />
      <label>
        <input type="checkbox" checked={noAnswer} onChange={(event) => toggle(event.target.checked)} />{" "}
        {t("feedback.no_answer")}
      </label>
      {!noAnswer && (
        <>
          <Notice resource={docs} />
          {doc && (
            <>
              <label>
                {t("review.document")}
                <select value={doc.document_id} onChange={(event) => select(event.target.value)}>
                  {docs.data?.map((d) => (
                    <option value={d.document_id} key={d.document_id}>
                      {d.source_key} · {d.document_id}
                    </option>
                  ))}
                </select>
              </label>
              <Document
                key={doc.document_id}
                doc={doc}
                add={({ document_id, document_version_id, start, end }) =>
                  change([...ranges, { document_id, document_version_id, start, end }])
                }
              />
            </>
          )}
          {ranges.map((range, i) => (
            <div key={i}>
              <Range value={range} />
              <button type="button" onClick={() => change(ranges.filter((_, j) => i !== j))}>
                {t("feedback.remove")}
              </button>
            </div>
          ))}
        </>
      )}
      <div className="row">
        <button type="button" onClick={cancel} disabled={busy}>
          {t("common.cancel")}
        </button>
        <button disabled={busy || (!noAnswer && !ranges.length)}>{t("review.submit")}</button>
      </div>
    </Form>
  )
}
