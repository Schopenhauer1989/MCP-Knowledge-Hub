import { useState } from "react"
import { useCandidateAction } from "./candidateAction"
import { Confirmation } from "./Confirmation"
import { useDisplay } from "./display"
import { RequestMessage, type Schema } from "./resource"

type Candidate = Schema["ReviewCandidate"]

export function QuestionSources({ item, refresh }: { item: Candidate; refresh: () => void }) {
  const { t } = useDisplay()
  const [impact, show] = useState<Schema["WithdrawalImpact"]>()
  const { busy, error, post } = useCandidateAction()
  const parts = item.contributions.length ? item.contributions : [item]
  function withdraw(contribution_id: string, confirm?: string) {
    const body: Schema["Withdrawal"] = { contribution_id, confirm }
    void post<Schema["WithdrawalImpact"]>(
      "/candidates/" + encodeURIComponent(item.candidate_id) + "/withdraw",
      body,
      (result) => {
        if (result.confirmed || result.revision !== item.revision) refresh()
        else show(result)
      },
    )
  }
  const failure = error && (
    <div role="alert">
      <RequestMessage error={error} />
    </div>
  )
  return (
    <div>
      {parts.map((part) => (
        <article key={part.candidate_id}>
          {part.sources.map((source) =>
            source.kind === "feedback" ? (
              <div key={source.feedback_id}>
                <strong>{t("review." + source.entry)}</strong> · <code>{source.feedback_id}</code>{" "}
                <a href={"#/traces/" + encodeURIComponent(source.trace_id)}>
                  {t("common.trace")} · {source.trace_id}
                </a>
              </div>
            ) : (
              <div key={source.job_id}>
                <strong>
                  {t("review.model")} · {source.model_id}
                </strong>{" "}
                · {t("review.batch")} {source.batch} · <code>{source.job_id}</code>
              </div>
            ),
          )}
          {parts.length > 1 && (
            <p>
              {part.query} ·{" "}
              <code>
                {JSON.stringify(part.filters)}{" "}
                {part.ranges.map((r) => r.document_version_id + " [" + r.start + ", " + r.end + ")").join(" ")}
              </code>
            </p>
          )}
          <button disabled={busy} onClick={() => withdraw(part.candidate_id)}>
            {t("review.withdraw")}
          </button>
        </article>
      ))}
      {!impact && failure}
      {impact && (
        <Confirmation
          title={t("review.withdraw")}
          busy={busy}
          cancel={() => show(undefined)}
          action={
            <button
              className="danger"
              disabled={busy}
              onClick={() => withdraw(impact.contribution_id, impact.confirmation)}
            >
              {t("review.confirmWithdrawal")}
            </button>
          }
        >
          <p>
            {t(
              impact.removed_ids.length > 1 && impact.effect === "review" ? "review.joint" : "review." + impact.reason,
            )}
          </p>
          {impact.removed_ids.map((id) => (
            <code key={id}>{id}</code>
          ))}
          <p>{t("review.copies")}</p>
          {failure}
        </Confirmation>
      )}
    </div>
  )
}

export function MergeQuestions({
  detail,
  items,
  submit,
  busy,
}: {
  detail: Schema["CandidateDetail"]
  items: Candidate[]
  submit: (action: Schema["Merge"]) => void
  busy: boolean
}) {
  const { t } = useDisplay()
  const [id, select] = useState("")
  const [open, toggle] = useState(false)
  const item = detail.candidate
  const others = items.filter((c) => c.collection === item.collection && c.candidate_id !== item.candidate_id)
  const similar = others.filter((c) => detail.similar.includes(c.candidate_id))
  const other = others.find((c) => c.candidate_id === id) ?? similar[0] ?? others[0]
  if (!other) return null
  return (
    <>
      {similar.length > 0 && (
        <p>
          {t("review.similar")} · {similar.map((c) => c.query).join(t("common.separator"))}
        </p>
      )}
      <label>
        {t("review.other")}
        <select value={other.candidate_id} onChange={(event) => select(event.target.value)}>
          {others.map((c) => (
            <option key={c.candidate_id} value={c.candidate_id}>
              {c.query || t("review.incomplete")} · {c.candidate_id}
            </option>
          ))}
        </select>
      </label>
      <button disabled={busy} onClick={() => toggle(true)}>
        {t("review.merge")}
      </button>
      {open && (
        <Confirmation
          title={t("review.merge")}
          cancel={() => toggle(false)}
          busy={busy}
          action={
            <button
              disabled={busy}
              onClick={() => {
                toggle(false)
                submit({
                  action: "merge",
                  revision: item.revision,
                  other_id: other.candidate_id,
                  other_revision: other.revision,
                })
              }}
            >
              {t("review.confirmMerge")}
            </button>
          }
        >
          <p>{t("review.mergeImpact")}</p>
          {[item, other].map((c) => (
            <p key={c.candidate_id}>
              {c.query} ·{" "}
              <code>
                {c.candidate_id} · v{c.revision}
              </code>
            </p>
          ))}
        </Confirmation>
      )}
    </>
  )
}
