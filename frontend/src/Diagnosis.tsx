import { useState } from "react"
import { useDisplay } from "./display"
import { useApi, useResource, RequestError, Notice, type Schema } from "./resource"

export function Diagnosis({ record }: { record: Schema["Feedback"] }) {
  const { t, describe } = useDisplay()
  const report = useResource<Schema["Diagnosis"]>("/feedback/" + encodeURIComponent(record.feedback_id) + "/diagnosis")
  const { data } = report
  return (
    <section aria-label={t("feedback.diagnosis")} className="diagnosis">
      <Notice resource={report} />
      {data && !report.error && (
        <>
          <h4>
            {t("feedback.diagnosis")} · {describe("status", data.status)}
          </h4>
          {!data.segments.length && (
            <>
              <p>{t("feedback.negative")}</p>
              <Stages stages={data.stages} threshold={data.threshold} />
            </>
          )}
          <Segments data={data} />
        </>
      )}
    </section>
  )
}

export function Segments({ data, originals }: { data: Schema["Diagnosis"]; originals?: string }) {
  const { t } = useDisplay()
  const path = originals ?? "/traces/" + encodeURIComponent(data.trace_id) + "/selection"
  const api = useApi()
  const [selected, setSelected] = useState<Schema["SelectedEvidence"]>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<RequestError>()
  async function read() {
    setBusy(true)
    setError(undefined)
    setSelected(undefined)
    try {
      const selection: Schema["Selection"] = { ranges: data.segments.map((segment) => segment.target) }
      const response = await api(
        path,
        originals
          ? {}
          : {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(selection),
            },
      )
      setSelected(await response.json())
    } catch (e) {
      setError(RequestError.from(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      {!data.source_readable && <p className="warning">{t("feedback.limited")}</p>}
      {data.source_readable && !!data.segments.length && (
        <button onClick={read} disabled={busy}>
          {t("feedback.read")}
        </button>
      )}
      {error && <Notice resource={{ path, error, retry: read }} />}
      {data.segments.map(({ target, stages }, i) => (
        <div key={i}>
          <h4>
            {t("traces.version")} ·{" "}
            <code>
              {target.document_version_id} [{target.start}, {target.end})
            </code>
          </h4>
          {selected && <blockquote>{selected.ranges[i].text}</blockquote>}
          <Stages stages={stages} threshold={data.threshold} />
        </div>
      ))}
    </>
  )
}

function Stages({ stages, threshold }: Pick<Schema["Diagnosis"], "stages" | "threshold">) {
  const { t, describe, label, percent, rawPercent, number } = useDisplay()
  function coverage(value: number) {
    const rounded = percent(value)
    return value > 0 && value < 1 && (rounded === percent(0) || rounded === percent(1)) ? rawPercent(value) : rounded
  }
  return (
    <div className="rank-table" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th>{t("feedback.stage")}</th>
            <th>{t("feedback.coverage")}</th>
            <th>{t("feedback.rank", { threshold: percent(threshold) })}</th>
            <th>{t("feedback.candidates")}</th>
            <th>{t("feedback.checks")}</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(stages).map(([name, stage]) => (
            <tr key={name}>
              <th scope="row">
                {describe("stage", name)}
                <small>{describe("status", stage.status)}</small>
                {stage.top_k != null && <small>Top-K {number(stage.top_k)}</small>}
                {stage.max_tokens != null && <small>{t("common.tokens", { total: number(stage.max_tokens) })}</small>}
              </th>
              <td>{stage.coverage == null ? "—" : coverage(stage.coverage)}</td>
              <td>{stage.first_rank == null ? "—" : "#" + number(stage.first_rank)}</td>
              <td>
                {stage.candidates.map((c, i) => (
                  <div key={i}>
                    {c.original_rank != null && "#" + number(c.original_rank) + " → "}
                    {c.rank != null && "#" + number(c.rank) + " "}
                    {!c.retained && <span className="drop">{t("traces.excluded")}</span>}
                    {c.truncated && <span className="drop">{t("common.truncated")}</span>}
                    {c.reason && (
                      <small>
                        {c.reason === "top_k"
                          ? t("traces.limit")
                          : c.reason === "max_tokens"
                            ? t("traces.insufficient")
                            : c.reason}
                      </small>
                    )}
                    {Object.entries(c.contributions ?? {}).map(([route, amount]) => (
                      <small key={route}>
                        {describe("stage", route)} · {number(amount)}
                      </small>
                    ))}
                    <details>
                      <summary>{c.chunk_ids.map((id) => id.slice(0, 10)).join(", ")}</summary>
                      {c.chunk_ids.map((id) => (
                        <small key={id}>
                          {c.omitted_chunk_ids.includes(id) && t("traces.excluded") + " "}
                          <code>{id}</code>
                        </small>
                      ))}
                      {c.reference?.source_ranges.map(({ start, end }) => (
                        <code key={start}>
                          [{start}, {end})
                        </code>
                      ))}
                    </details>
                  </div>
                ))}
              </td>
              <td>
                {stage.checks.map((check) => (
                  <div key={check}>{label("check", check) ?? check}</div>
                ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
