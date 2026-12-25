import { useState } from "react"
import { useCandidateAction } from "./candidateAction"
import { Confirmation } from "./Confirmation"
import { useDisplay } from "./display"
import { Form } from "./Form"
import { Filters, readFilters } from "./QuestionFields"
import { RequestMessage, type Schema } from "./resource"

export function Consent({ record, input }: { input?: Schema["SearchRequest"]; record: Schema["Feedback"] }) {
  const { t } = useDisplay()
  const { post, busy, error } = useCandidateAction()
  const [preview, setPreview] = useState<Schema["CandidatePreview"]>()
  const [unknown, setUnknown] = useState(false)
  const [saved, save] = useState(false)
  const path = "/feedback/" + encodeURIComponent(record.feedback_id) + "/candidate"
  const entry = input ? "playground" : "manual"
  const failure = error && (
    <div role="alert">
      <RequestMessage error={error} />
    </div>
  )
  if (saved)
    return (
      <p role="status">
        <a href="#/evaluation">{t("review.title")}</a>
      </p>
    )
  return (
    <>
      <Form
        className="query"
        onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          const body: Schema["EvaluationConsent"] = {
            entry,
            query: input?.query ?? (String(data.get("query") ?? "") || null),
            filters: unknown ? null : (input?.filters ?? readFilters(data)),
          }
          void post<Schema["CandidatePreview"]>(path, body, setPreview)
        }}
      >
        <fieldset disabled={busy}>
          <legend>{t("review." + entry)}</legend>
          {!input && (
            <>
              <label>
                {t("review.query")}
                <textarea name="query" rows={2} maxLength={8192} />
              </label>
              <label>
                <input type="checkbox" checked={unknown} onChange={(event) => setUnknown(event.target.checked)} />{" "}
                {t("review.unknown")}
              </label>
              <Filters disabled={unknown} />
            </>
          )}
          <button>{t("review.preview")}</button>
        </fieldset>
        {!preview && failure}
      </Form>
      {preview && (
        <Confirmation
          title={t("review.preview")}
          cancel={() => setPreview(undefined)}
          busy={busy}
          action={
            <button
              disabled={busy}
              onClick={() => {
                const body: Schema["EvaluationConsent"] = {
                  entry,
                  query: preview.draft.query,
                  filters: preview.draft.filters,
                  confirm: preview.confirmation,
                }
                void post(path, body, () => save(true))
              }}
            >
              {t("review.consent")}
            </button>
          }
        >
          <p>{t("review.privacy")}</p>
          <strong>
            {t("review." + entry)} · {preview.draft.collection}
          </strong>
          <blockquote>{preview.draft.query || t("review.incomplete")}</blockquote>
          <p>
            {t("playground.filters")} ·{" "}
            <code>{preview.draft.filters ? JSON.stringify(preview.draft.filters) : t("review.unknown")}</code>
          </p>
          <code>
            {record.feedback_id} · {record.trace_id}
          </code>
          {record.evidence_id && <code>{record.evidence_id}</code>}
          {preview.draft.ranges.map((range, i) => (
            <code key={i}>
              {range.document_id} · {range.document_version_id} [{range.start}, {range.end})
            </code>
          ))}
          {failure}
        </Confirmation>
      )}
    </>
  )
}
