import { RunDiagnosis } from "./RunDiagnosis"
import { TuningSet } from "./TuningSet"
import { GenerateQuestions } from "./GenerateQuestions"
import { ReviewQuestions } from "./ReviewQuestions"
import { useDisplay, retrievalStages } from "./display"
import { useTranslation } from "react-i18next"
import "./evaluation.css"
import { Form, FileInput } from "./Form"
import { useRef, useState } from "react"
import { ChartNoAxesCombined, Play, ListFilter } from "lucide-react"
import { type Schema, AccessBoundary, Notice, useResource } from "./resource"
import { finished, jobStatuses, useSubmit } from "./jobs"

const statuses = {
  ...jobStatuses,
  running: "evaluation.running",
}

export default function Evaluation() {
  return (
    <AccessBoundary>
      <EvaluationPage />
    </AccessBoundary>
  )
}

function EvaluationPage() {
  const { t } = useTranslation()
  const id = location.hash.split("?")[0].split("/")[2]
  const { busy, error, submit } = useSubmit("evaluation")
  const [revision, refresh] = useState(0)
  return (
    <>
      <header>
        <h1>{t("navigation.evaluation")}</h1>
        <Form
          onSubmit={(event) => {
            event.preventDefault()
            location.hash =
              "#/evaluation/" + encodeURIComponent(String(new FormData(event.currentTarget).get("id")).trim())
          }}
        >
          <input name="id" aria-label={t("jobs.id")} required placeholder={t("evaluation.enterJob")} />
          <button>{t("jobs.view")}</button>
        </Form>
      </header>
      <section className="card feedback question-bank">
        <h2>{t("review.bank")}</h2>
        <ReviewQuestions revision={revision} onRefresh={() => refresh((n) => n + 1)} />
        <GenerateQuestions />
        <TuningSet revision={revision} onRefresh={() => refresh((n) => n + 1)} />
      </section>
      <Form
        className="card query"
        onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          void submit("/evaluations", async () => {
            const manifest = data.get("manifest") as File
            return {
              collection: String(data.get("collection")).trim(),
              variant_id: String(data.get("variant")).trim(),
              dataset: await (data.get("dataset") as File).text(),
              manifest: manifest.size ? await manifest.text() : null,
              top_k: data.get("k") ? Number(data.get("k")) : null,
            }
          })
        }}
      >
        <h2>{t("evaluation.file")}</h2>
        <div className="query-options">
          <label>
            {t("jobs.target")}
            <input required name="collection" placeholder={t("evaluation.collection")} />
          </label>
          <label>
            {t("evaluation.variant")}
            <input required name="variant" pattern="[a-zA-Z0-9_\-]{1,64}" defaultValue="default" />
          </label>
          <label>
            {t("evaluation.topK")}
            <input type="number" min="1" name="k" placeholder={t("evaluation.defaultLimit")} />
          </label>
        </div>
        <div className="query-options">
          <label>
            {t("evaluation.dataset")}
            <FileInput required name="dataset" />
          </label>
          <label>
            {t("evaluation.manifest")}
            <FileInput name="manifest" />
          </label>
        </div>
        <div className="row">
          <span>{t("evaluation.notice")}</span>
          <button disabled={busy}>
            <Play /> {busy ? t("evaluation.submitting") : t("evaluation.start")}
          </button>
        </div>
        {error && <div role="alert">{error}</div>}
      </Form>
      {id ? <Run key={id} id={id} /> : <p>{t("evaluation.empty")}</p>}
    </>
  )
}

function Run({ id }: { id: string }) {
  const { t, number, describe } = useDisplay()
  const resource = useResource<Schema["Job"]>("/jobs/" + id, 2000, finished)
  const { busy, error, submit } = useSubmit("evaluation", resource.retry)
  const job = resource.data
  return (
    <div className="ingestion">
      <Notice resource={resource} />
      {job && resource.error == null && (
        <>
          <section className="card">
            <div className="row">
              <h2>
                <ChartNoAxesCombined />
                {t("evaluation.evaluated", { total: number(job.evaluated) })}
              </h2>
              <span className="badge" data-enabled={job.status === "succeeded"} data-status={job.status}>
                {t(statuses[job.status])}
              </span>
            </div>
            <p>
              {t("jobs.id")} <code>{job.job_id}</code>
            </p>
            {!finished(job) && (
              <button disabled={busy} onClick={() => void submit("/jobs/" + id + "/cancel")}>
                {t("evaluation.cancel")}
              </button>
            )}
            {(job.error_code || error) && <div role="alert">{describe("error", job.error_code) || error}</div>}
          </section>
          {job.evaluation_id && <Result id={job.evaluation_id} />}
        </>
      )}
    </div>
  )
}

function Result({ id }: { id: string }) {
  const { t, number, percent, identify, describe } = useDisplay()
  const baseline = new URLSearchParams(location.hash.split("?")[1]).get("baseline") ?? ""
  const resource = useResource<Schema["Report"]>("/evaluations/" + id)
  const report = resource.data
  if (!report) return <Notice resource={resource} />
  const latency = report.metrics["custom.request.latency_p99_ms"]?.conditions
  return (
    <>
      <section className="card">
        <div className="row">
          <h2>
            {report.variant_id} · {t("evaluation.total", { total: number(report.total) })}
          </h2>
          <button
            disabled={baseline === id}
            onClick={() => {
              location.hash = location.hash.split("?")[0] + "?" + new URLSearchParams({ baseline: id })
              window.scrollTo(0, 0)
            }}
          >
            {baseline === id ? t("evaluation.used") : t("evaluation.set")}
          </button>
        </div>
        <p>
          {t("evaluation.report")} <code>{report.run_id}</code> {t("evaluation.snapshot")}{" "}
          <code>{report.snapshot_id}</code>
        </p>
        <p>
          {t("tuning.version")} <code>{report.dataset_hash}</code>
        </p>
        <p>
          Top-K{" "}
          {Object.entries(report.cutoffs).map(([name, k]) => (
            <code key={name}>
              {describe("stage", name)} {number(k)}
            </code>
          ))}{" "}
          {t("evaluation.budget", { tokens: number(report.max_tokens), threshold: percent(report.evidence_threshold) })}
        </p>
        {latency && (
          <p>
            {t("evaluation.latency", {
              cache: identify("cache", latency.cache),
              warmup: latency.warmup == null ? t("common.unknown") : number(latency.warmup),
              concurrency: latency.concurrency == null ? t("common.unknown") : number(latency.concurrency),
            })}
          </p>
        )}
      </section>
      <Form
        className="card upload"
        onSubmit={(event) => {
          event.preventDefault()
          location.hash =
            location.hash.split("?")[0] +
            "?" +
            new URLSearchParams({ baseline: String(new FormData(event.currentTarget).get("baseline")).trim() })
        }}
      >
        <label>
          {t("evaluation.baselineId")}
          <input
            key={baseline}
            name="baseline"
            required
            defaultValue={baseline}
            placeholder={t("evaluation.enterBaseline")}
          />
        </label>
        <button>{t("evaluation.compare")}</button>
        {baseline && <a href={location.hash.split("?")[0]}>{t("evaluation.clear")}</a>}
      </Form>
      <Exclusions label={t("evaluation.current")} issues={report.issues} reasons={report.quality_exclusions} />
      <RunDiagnosis id={id} />
      {baseline && baseline !== id ? <Compare report={report} baseline={baseline} /> : <Metrics report={report} />}
      <section className="card case-list">
        <h2>{t("evaluation.execution")} · case_id</h2>
        {Object.entries(report.cases).map(([name, item]) => (
          <p key={name}>
            {(item.status === "error" || item.status === "timeout") && (
              <strong>{t("common.executionFailed")} · </strong>
            )}
            <a href={"#/traces/" + encodeURIComponent(item.trace_id)}>{name}</a> {describe("status", item.status)}{" "}
            {describe("error", item.reason)}{" "}
            {Object.hasOwn(report.quality_exclusions, name) && describe("exclusion", report.quality_exclusions[name])} ·{" "}
            {t("common.tokens", { total: number(item.tokens_used) })} {item.truncated && t("common.truncated")}
          </p>
        ))}
      </section>
    </>
  )
}

type Report = Schema["Report"]
type Comparison = Schema["Comparison"]

function Exclusions({
  label,
  issues,
  reasons,
}: {
  label: string
  issues: Schema["DatasetIssue"][]
  reasons: Report["quality_exclusions"] | Comparison["baseline_quality_exclusions"]
}) {
  const { t, number, describe } = useDisplay()
  function issueReason(reason: string) {
    const field = reason.indexOf(": ")
    if (field === -1) return describe("issue", reason)
    return reason.slice(0, field + 2) + describe("cause", reason.slice(field + 2))
  }
  if (!issues.length && !Object.keys(reasons).length) return null
  return (
    <section className="card">
      <h2>
        {label} · {t("evaluation.exclusions")}
      </h2>
      {issues.map((issue) => (
        <p key={JSON.stringify(issue)}>
          {issue.line !== null && <>{t("evaluation.line", { index: number(issue.line) })} · </>}
          {issue.case_id} · {describe("status", issue.status)} · {issueReason(issue.reason)}
        </p>
      ))}
      {Object.entries(reasons).map(([id, reason]) => (
        <p key={id}>
          {id} · {describe("exclusion", reason)}
        </p>
      ))}
    </section>
  )
}

function Compare({ report, baseline }: { report: Report; baseline: string }) {
  const { t, number, identify } = useDisplay()
  const changes = (codes: string[]) => codes.map((code) => identify("comparison", code)).join(t("common.separator"))
  const resource = useResource<Comparison>(
    "/evaluations/" + report.run_id + "/compare?" + new URLSearchParams({ baseline }),
  )
  const previous = useResource<Report>("/evaluations/" + encodeURIComponent(baseline))
  const diff = resource.data
  if (!diff) return <Notice resource={resource} />
  return (
    <>
      <section className="card">
        <h2>
          {diff.baseline_variant_id} → {report.variant_id}
        </h2>
        <Notice resource={previous} />
        {previous.data && (
          <p>
            {t("evaluation.topK")} {number(previous.data.cutoffs.context)} → {number(report.cutoffs.context)}
          </p>
        )}
        {!!diff.incompatible.length && (
          <p role="alert">
            {t("evaluation.incompatible")} · {changes(diff.incompatible)}
          </p>
        )}
        <p>{t("evaluation.counts", { baseline: number(diff.baseline_total), current: number(diff.current_total) })}</p>
        {!!diff.baseline_only.length && (
          <p>
            {t("evaluation.onlyBaseline")} · {diff.baseline_only.join(t("common.separator"))}
          </p>
        )}
        {!!diff.current_only.length && (
          <p>
            {t("evaluation.onlyCurrent")} · {diff.current_only.join(t("common.separator"))}
          </p>
        )}
        {!!diff.new_failures.length && (
          <p role="alert">
            {t("evaluation.newFailures")} · {diff.new_failures.join(t("common.separator"))}
          </p>
        )}
        {Object.entries(diff.excluded).map(([id, reasons]) => (
          <p key={id}>
            {id} · {changes(reasons)}
          </p>
        ))}
        <p>
          {t("evaluation.variable")} <code>{diff.variable}</code> {t("evaluation.changed")}{" "}
          {changes(diff.changed) || t("common.none")}
        </p>
      </section>
      <Exclusions
        label={t("evaluation.baseline")}
        issues={diff.baseline_issues}
        reasons={diff.baseline_quality_exclusions}
      />
      <Metrics report={report} diff={diff} />
    </>
  )
}

function Metrics({ report, diff }: { report: Report; diff?: Comparison }) {
  const { t, number, ms, rounded, percent, language, label, describe } = useDisplay()
  function value(n: number | null, unit: string) {
    if (n == null) return "—"
    if (unit === "ratio") return percent(n)
    if (unit === "ms") return ms(n)
    if (unit === "pp") return rounded(n) + " pp"
    return number(n) + " " + (label("unit", unit) ?? unit)
  }
  function metric(name: string, lng = language) {
    const parts = name.split(".")
    const [prefix, stage, target, measure] = parts
    if (prefix !== "custom") return name
    if (parts.length === 3 && (stage === "request" || stage === "answer")) {
      const title = label(stage === "request" ? "requestMetric" : "answerMetric", target, lng)
      if (title) return title + " · " + name
    }
    if (parts.length !== 4 || !retrievalStages.includes(stage)) return name
    const kind = label("target", target, lng)
    const title =
      target === "candidate"
        ? label("candidateMetric", measure, lng)
        : (label("retrievalMetric", measure, lng) ?? (target === "evidence" && label("evidenceMetric", measure, lng)))
    return kind && title ? [label("stage", stage, lng), kind, title, name].join(" · ") : name
  }
  const [selected, select] = useState("")
  const current = diff?.metrics[selected]
  const [filter, setFilter] = useState({ text: "", language })
  const details = useRef<HTMLElement>(null)
  const matches = ([name]: [string, unknown]) =>
    !filter.text || metric(name, filter.language).toLowerCase().includes(filter.text.trim().toLowerCase())
  const unit = current?.unit === "pp" ? "ratio" : (current?.unit ?? "")
  return (
    <>
      {current && (
        <section ref={details} className="card metrics">
          <h2>{metric(selected)}</h2>
          <p>
            {t("evaluation.validity", {
              baseline: number(current.baseline_valid),
              current: number(current.current_valid),
              both: number(current.common),
            })}
          </p>
          {!!current.baseline_only.length && (
            <p>
              {t("evaluation.validBaseline")} · {current.baseline_only.join(t("common.separator"))}
            </p>
          )}
          {!!current.current_only.length && (
            <p>
              {t("evaluation.validCurrent")} · {current.current_only.join(t("common.separator"))}
            </p>
          )}
          {current.incompatible && (
            <p role="alert">
              {t("evaluation.incompatible")} · {describe("missing", current.incompatible)}
            </p>
          )}
          {current.baseline_reason && (
            <p>
              {t("evaluation.baseline")} · {describe("missing", current.baseline_reason)}
            </p>
          )}
          {current.current_reason && (
            <p>
              {t("evaluation.current")} · {describe("missing", current.current_reason)}
            </p>
          )}
          {!current.common && <p>{t("evaluation.noCommon")}</p>}
          <p>{t("evaluation.inspect")}</p>
          <div className="rank-table">
            <table>
              <thead>
                <tr>
                  <th>case_id</th>
                  <th>{t("evaluation.change")}</th>
                  <th>{t("evaluation.baseline")}</th>
                  <th>{t("evaluation.current")}</th>
                  <th>{t("evaluation.delta")}</th>
                </tr>
              </thead>
              <tbody>
                {current.cases.map((row) => (
                  <tr key={row.case_id}>
                    <th scope="row">
                      <a href={"#/traces/" + encodeURIComponent(row.trace_id)}>{row.case_id}</a>
                    </th>
                    <td data-change={row.change}>
                      {row.change === "regression"
                        ? t("evaluation.regression")
                        : row.change === "improvement"
                          ? t("evaluation.improvement")
                          : t("evaluation.unchanged")}
                    </td>
                    <td>
                      <a href={"#/traces/" + encodeURIComponent(row.baseline_trace_id)}>{value(row.baseline, unit)}</a>
                    </td>
                    <td>{value(row.current, unit)}</td>
                    <td>{value(row.delta, current.unit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <section className="card metrics">
        <div className="row">
          <h2>
            <ListFilter />
            {t("evaluation.metrics")}
          </h2>
          <input
            type="search"
            aria-label={t("evaluation.filter")}
            placeholder={t("evaluation.filterHint")}
            value={filter.text}
            onChange={(event) => setFilter({ text: event.target.value, language })}
          />
        </div>
        <p>{diff ? t("evaluation.compareHint") : t("evaluation.validHint")}</p>
        {!Object.entries(diff?.metrics ?? report.metrics).some(matches) && <p>{t("evaluation.noMatches")}</p>}
        <div className="rank-table">
          <table>
            <thead>
              <tr>
                <th>{t("evaluation.name")}</th>
                {diff ? (
                  <>
                    <th>{t("evaluation.baseline")}</th>
                    <th>{t("evaluation.current")}</th>
                    <th>{t("evaluation.delta")}</th>
                    <th>{t("evaluation.common")}</th>
                  </>
                ) : (
                  <>
                    <th>{t("evaluation.score")}</th>
                    <th>{t("evaluation.valid")}</th>
                    <th>{t("evaluation.reason")}</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {diff
                ? Object.entries(diff.metrics)
                    .filter(matches)
                    .map(([name, item]) => {
                      const unit = item.unit === "pp" ? "ratio" : item.unit
                      return (
                        <tr key={name}>
                          <th scope="row">
                            <button
                              aria-pressed={selected === name}
                              onClick={() => {
                                select(name)
                                requestAnimationFrame(() => details.current?.scrollIntoView({ block: "center" }))
                              }}
                            >
                              {metric(name)}
                            </button>
                          </th>
                          <td>{value(item.baseline, unit)}</td>
                          <td>{value(item.current, unit)}</td>
                          <td
                            data-change={
                              item.delta
                                ? item.delta > 0 === item.higher_is_better
                                  ? "improvement"
                                  : "regression"
                                : undefined
                            }
                          >
                            {value(item.delta, item.unit)}
                          </td>
                          <td>{number(item.common)}</td>
                        </tr>
                      )
                    })
                : Object.entries(report.metrics)
                    .filter(matches)
                    .map(([name, item]) => (
                      <tr key={name}>
                        <th scope="row">{metric(name)}</th>
                        <td>{value(item.value, item.unit)}</td>
                        <td>{number(item.n_valid)}</td>
                        <td>{describe("missing", item.reason)}</td>
                      </tr>
                    ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}
