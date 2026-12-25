import { useState } from "react"
import { Segments } from "./Diagnosis"
import { useDisplay } from "./display"
import { Notice, useResource, type Schema } from "./resource"

type Case = Schema["CaseDiagnosis"]
const stages = ["recall", "fusion", "rerank", "context", "insufficient"] satisfies Case["failure"][]

export function RunDiagnosis({ id }: { id: string }) {
  const { t, number, label, describe } = useDisplay()
  const resource = useResource<Schema["RunDiagnosis"]>("/evaluations/" + encodeURIComponent(id) + "/diagnosis")
  const [stage, filter] = useState<Case["failure"]>(null)
  const [selected, select] = useState<string>()
  const { data } = resource
  if (!data || resource.error) return <Notice resource={resource} />
  const cases = Object.entries(data.cases)
  const matches = cases.filter(([, item]) => !stage || item.failure === stage)
  const current = matches.find(([key]) => key === selected)
  return (
    <section className="card diagnosis feedback" aria-label={t("run.title")}>
      <div className="row">
        <h2>{t("run.title")}</h2>
        <strong>{t("run.incomplete", { missed: number(data.incomplete), valid: number(data.n_valid) })}</strong>
      </div>
      <p>{t("run.basis")}</p>
      <div className="job-actions">
        <button aria-pressed={!stage} onClick={() => filter(null)}>
          {t("run.all")} · {number(cases.length)}
        </button>
        {stages.map((name) => (
          <button key={name} disabled={!data.counts[name]} aria-pressed={stage === name} onClick={() => filter(name)}>
            {label("stage", name)} · {number(data.counts[name] ?? 0)}
          </button>
        ))}
      </div>
      {!!Object.keys(data.exclusions).length && (
        <p>
          {t("evaluation.exclusions")} ·{" "}
          {Object.entries(data.exclusions)
            .map(
              ([reason, total]) =>
                (label("exclusion", reason) ?? label("status", reason) ?? reason) + " " + number(total),
            )
            .join(t("common.separator"))}
        </p>
      )}
      <div className="case-picker">
        {matches.map(([key, item]) => (
          <button key={key} aria-expanded={key === selected} onClick={() => select(key === selected ? undefined : key)}>
            {key} ·{" "}
            {item.failure
              ? label("stage", item.failure)
              : item.exclusion
                ? describe("exclusion", item.exclusion)
                : t("run.hit")}
          </button>
        ))}
      </div>
      {current && <Detail id={id} key={current[0]} item={current[1]} name={current[0]} />}
    </section>
  )
}

function Detail({ id, name, item }: { id: string; name: string; item: Case }) {
  const { t, describe, label, number } = useDisplay()
  const { diagnosis } = item
  return (
    <article>
      <h3>
        {name} · {describe("status", item.status)}
      </h3>
      {item.attempts.map((attempt) => (
        <p key={attempt.attempt}>
          <a href={"#/traces/" + encodeURIComponent(attempt.trace_id)}>
            {t("run.attempt", { index: number(attempt.attempt) })} · {attempt.trace_id}
          </a>{" "}
          {describe("error", attempt.reason)}
        </p>
      ))}
      {item.checks.length > 0 && (
        <p>{item.checks.map((check) => label("check", check) ?? check).join(t("common.separator"))}</p>
      )}
      {(item.target_status === "missing" || item.target_status === "mismatch") && (
        <p className="warning">
          {t("run.missing")} · {item.target_status}
        </p>
      )}
      {item.documents.map((version) => (
        <p key={version}>
          {t("traces.version")} <code>{version}</code>
        </p>
      ))}
      {item.chunks.map((chunk) => (
        <p key={chunk.chunk_id}>
          {t("common.chunkId")}{" "}
          <code>
            {chunk.chunk_id} · {chunk.chunk_set_id}
          </code>
        </p>
      ))}
      {diagnosis && (
        <>
          <p>
            {t("common.trace")} · {describe("status", diagnosis.status)}
          </p>
          <Segments
            data={diagnosis}
            originals={
              "/evaluations/" + encodeURIComponent(id) + "/originals?" + new URLSearchParams({ case_id: name })
            }
          />
        </>
      )}
    </article>
  )
}
