import { useTranslation } from "react-i18next"
import { percent } from "./Fields"
import { Components } from "./Components"
import { useState } from "react"
import { Activity, ArrowUpRight, CircleAlert, CircleCheck, Timer } from "lucide-react"
import { Notice, useResource, type Schema } from "./resource"

export function Overview() {
  const { t } = useTranslation()
  const [minutes, select] = useState(60)
  return (
    <>
      <header>
        <h1>{t("navigation.overview")}</h1>
        <div role="group" aria-label={t("overview.window")} className="switch">
          {Object.entries({ 60: t("overview.hour"), 1440: t("overview.day"), 10080: t("overview.week") }).map(
            ([value, label]) => (
              <button key={value} aria-pressed={minutes === +value} onClick={() => select(+value)}>
                {label}
              </button>
            ),
          )}
        </div>
      </header>
      <div className="overview">
        <Report key={minutes} minutes={minutes} />
        <Components compact />
      </div>
    </>
  )
}

function Report({ minutes }: { minutes: number }) {
  const { t } = useTranslation()
  const resource = useResource<Schema["Overview"]>("/overview?minutes=" + minutes, 10_000)
  const { data } = resource
  if (!data) return <Notice resource={resource} />
  const empty = data.count === 0
  return (
    <>
      <Notice resource={resource} />
      <section className="stats">
        <div className="card volume">
          <span>
            <Activity />
            {t("overview.volume")}
          </span>
          <strong>{empty ? t("common.unavailable") : data.count.toLocaleString("en")}</strong>
          {data.incomplete > 0 && <small>{t("overview.incomplete", { total: data.incomplete })}</small>}
        </div>
        <div className="card">
          <span>
            <CircleCheck />
            {t("overview.success")}
          </span>
          <strong>
            {empty || data.success_rate == null ? t("common.unavailable") : percent.format(data.success_rate)}
          </strong>
        </div>
        <div className="card latency">
          <span>
            <Timer /> {t("overview.latency")}
          </span>
          <dl>
            {(["p50_ms", "p95_ms", "p99_ms"] as const).map((key) => (
              <div key={key}>
                <dt>{key.slice(0, 3).toUpperCase()}</dt>
                <dd>
                  {empty || data[key] == null
                    ? t("common.unavailable")
                    : data[key].toLocaleString("en", { maximumFractionDigits: 3 }) + " ms"}
                </dd>
              </div>
            ))}
          </dl>
        </div>
      </section>
      <section className="card failures">
        <h2>
          <CircleAlert /> {t("overview.failures")}
        </h2>
        {!data.failures.length && <p>{empty ? t("overview.empty") : t("overview.noFailures")}</p>}
        {data.failures.map((item) => (
          <a className="failure" key={item.trace_id} href={"#/traces/" + encodeURIComponent(item.trace_id)}>
            <strong>{item.stage}</strong>
            <span>{item.error_code ?? item.status}</span>
            <time>{new Date(item.timestamp).toLocaleString("zh-CN")}</time>
            <code>{item.trace_id}</code>
            <ArrowUpRight />
          </a>
        ))}
      </section>
    </>
  )
}
