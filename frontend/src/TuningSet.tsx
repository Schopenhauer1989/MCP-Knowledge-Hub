import { Confirmation } from "./Confirmation"
import { StaleReview, useCandidateAction } from "./candidateAction"
import { Form } from "./Form"
import { ListChecks, Play } from "lucide-react"
import { useState } from "react"
import { useDisplay } from "./display"
import { useSubmit } from "./jobs"
import { Notice, RequestError, RequestMessage, useResource, type Schema } from "./resource"

export function TuningSet({ revision, onRefresh }: { revision: number; onRefresh: () => void }) {
  const { t } = useDisplay()
  const [open, toggle] = useState(false)
  const [stale, setStale] = useState<RequestError>()
  return (
    <section aria-label={t("tuning.title")}>
      <button aria-expanded={open} onClick={() => toggle(!open)}>
        <ListChecks />
        {t("tuning.title")}
      </button>
      {open && (
        <StaleReview
          value={(error) => {
            setStale(error)
            onRefresh()
          }}
        >
          <Collections revision={revision} />
        </StaleReview>
      )}
      {stale && (
        <Confirmation
          title={t("tuning.preview")}
          busy={false}
          cancel={() => setStale(undefined)}
          action={<button disabled>{t("tuning.download")}</button>}
        >
          <div role="alert">
            <RequestMessage error={stale} />
          </div>
        </Confirmation>
      )}
    </section>
  )
}

function Collections({ revision }: { revision: number }) {
  const { t } = useDisplay()
  const collections = useResource<Schema["Collection"][]>("/collections")
  const [choice, choose] = useState("")
  const collection = choice || collections.data?.[0]?.collection
  const [version, refresh] = useState(0)
  const [selected, select] = useState<Set<string>>()
  return (
    <fieldset>
      <Notice resource={collections} />
      {collections.data && !collection && <p>{t("playground.empty")}</p>}
      {collection && (
        <>
          <label>
            {t("playground.collection")}
            <select
              value={collection}
              onChange={(e) => {
                choose(e.target.value)
                select(undefined)
              }}
            >
              {collections.data?.map((item) => (
                <option key={item.collection}>{item.collection}</option>
              ))}
            </select>
          </label>
          <button onClick={() => refresh((n) => n + 1)}>{t("review.refresh")}</button>
          <Questions
            key={collection + ":" + revision + ":" + version}
            collection={collection}
            selected={selected}
            select={select}
          />
        </>
      )}
    </fieldset>
  )
}

function Questions({
  collection,
  selected,
  select,
}: {
  collection: string
  selected?: Set<string>
  select: (next?: Set<string>) => void
}) {
  const { t, number, describe } = useDisplay()
  const list = useResource<Schema["TuningSet"]>("/tuning-set?" + new URLSearchParams({ collection }))
  const { busy, error, submit } = useSubmit("evaluation")
  if (!list.data || list.error) return <Notice resource={list} />
  const { usable, excluded } = list.data
  const ids = usable.map((item) => item.candidate_id)
  const chosen = selected ? ids.filter((id) => selected.has(id)) : ids
  const selection: Schema["PersonalExport"] = { collection, case_ids: selected ? chosen : undefined }
  return (
    <>
      <div className="row">
        <strong>{t("tuning.available", { total: number(usable.length) })}</strong>
        <label>
          <input
            type="checkbox"
            disabled={busy || !ids.length}
            checked={!selected}
            onChange={(e) => select(e.target.checked ? undefined : new Set())}
          />{" "}
          {t("tuning.all")}
        </label>
      </div>
      <div className="tuning-list">
        {usable.map(({ candidate_id: id, query, revision, sources, answerable }) => (
          <div key={id}>
            <label>
              <input
                type="checkbox"
                disabled={busy}
                checked={!selected || selected.has(id)}
                onChange={(e) => {
                  const next = new Set(chosen)
                  if (e.target.checked) next.add(id)
                  else next.delete(id)
                  select(next.size === ids.length ? undefined : next)
                }}
              />
              <strong dir="auto">{query}</strong> {!answerable && t("feedback.no_answer")}{" "}
              <code>
                {id} · v{revision}
              </code>
            </label>
            {sources.map(
              (source) =>
                source.kind === "feedback" && (
                  <a key={source.feedback_id} href={"#/traces/" + encodeURIComponent(source.trace_id)}>
                    {t("tuning.origin")} · {source.trace_id}
                  </a>
                ),
            )}
          </div>
        ))}
      </div>
      {!!excluded.length && (
        <div>
          <strong>{t("evaluation.exclusions")}</strong>
          {excluded.map(({ candidate_id, reason }) => (
            <p key={candidate_id}>
              {candidate_id} · {describe("issue", reason)}
            </p>
          ))}
        </div>
      )}
      <Form
        className="query"
        onSubmit={(e) => {
          e.preventDefault()
          const data = new FormData(e.currentTarget)
          const request: Schema["PersonalEvaluation"] = {
            ...selection,
            variant_id: "default",
            top_k: data.get("k") ? Number(data.get("k")) : null,
          }
          void submit("/tuning-set/evaluate", async () => request)
        }}
      >
        <label>
          {t("evaluation.topK")}
          <input type="number" min="1" name="k" placeholder={t("evaluation.defaultLimit")} />
        </label>
        <p>{t("tuning.note")}</p>
        <div className="row">
          <strong>{t("tuning.selected", { count: chosen.length, total: number(ids.length) })}</strong>
          <button disabled={busy || !chosen.length}>
            <Play />
            {busy ? t("evaluation.submitting") : t("tuning.run")}
          </button>
        </div>
      </Form>
      {error && <div role="alert">{error}</div>}
      <Export key={JSON.stringify(selection)} selection={selection} disabled={busy || !chosen.length} />
    </>
  )
}

function Export({ selection, disabled }: { selection: Schema["PersonalExport"]; disabled: boolean }) {
  const { t, describe, number } = useDisplay()
  const { busy, error, post } = useCandidateAction()
  const [preview, show] = useState<Schema["ExportPreview"]>()
  function request() {
    const body: Schema["PersonalExport"] = { ...selection, confirm: preview?.confirmation }
    void post<Schema["ExportPreview"] | Schema["ExportFile"]>("/tuning-set/export", body, (result) => {
      if ("confirmation" in result) return show(result)
      if (!preview || preview.dataset_hash !== result.dataset_hash) return
      const file = new Blob([result.dataset], { type: "application/x-ndjson;charset=utf-8" })
      const url = URL.createObjectURL(file)
      const link = document.createElement("a")
      link.download = "tuning-" + result.dataset_hash.slice(0, 12) + "-" + Date.now() + ".jsonl"
      link.href = url
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      show(undefined)
    })
  }
  const alert = error && (
    <div role="alert">
      <RequestMessage error={error} />
    </div>
  )
  return (
    <>
      <button disabled={busy || disabled} onClick={request}>
        {t("tuning.preview")}
      </button>
      {!preview && alert}
      {preview && (
        <Confirmation
          title={t("tuning.preview")}
          busy={busy}
          cancel={() => show(undefined)}
          action={
            <button disabled={busy || !preview.questions.length} onClick={request}>
              {t("tuning.download")}
            </button>
          }
        >
          <p>{t("tuning.warning")}</p>
          {t("tuning.version")} <code>{preview.dataset_hash}</code>
          <p>{t("tuning.available", { total: number(preview.questions.length) })}</p>
          {preview.questions.map(({ id, revision, query, scope, ranges }) => (
            <article key={id}>
              <strong dir="auto">{query}</strong>
              <div>
                <code>
                  {id} · v{revision}
                </code>
              </div>
              <div>
                {t("playground.collection")} <code>{scope.collection}</code>
              </div>
              <div>
                {t("playground.filters")} <code>{JSON.stringify(scope.filters)}</code>
              </div>
              {!ranges.length && <strong>{t("feedback.no_answer")}</strong>}
              {Object.entries(scope.versions).map(([doc, version]) => (
                <div key={doc}>
                  <code>
                    {doc} · {version}
                  </code>
                  {ranges
                    .filter((r) => r.document_id === doc)
                    .map((r, i) => (
                      <code key={i}>
                        [{r.start}, {r.end})
                      </code>
                    ))}
                </div>
              ))}
            </article>
          ))}
          {!!preview.issues.length && <h3>{t("evaluation.exclusions")}</h3>}
          {preview.issues.map((issue, i) => (
            <p key={i}>
              {issue.case_id} · {describe("issue", issue.reason)}
            </p>
          ))}
          {alert}
        </Confirmation>
      )}
    </>
  )
}
