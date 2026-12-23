import { useDisplay } from "./display"
import { Activity, ArrowUpRight } from "lucide-react"
import { Notice, useResource, type Schema } from "./resource"

export function Traces() {
  const { t } = useDisplay()
  const resource = useResource<Schema["TraceSummary"][]>("/traces?minutes=60", 3000)
  return (
    <>
      <header>
        <h1>{t("navigation.traces")}</h1>
        <span>
          <Activity /> {t("traces.interval")}
        </span>
      </header>
      <Notice resource={resource} />
      {resource.data && (
        <section className="card">
          {!resource.data.length && <p>{t("traces.empty")}</p>}
          {resource.data.map((item) => (
            <TraceLink key={item.trace_id} item={item} />
          ))}
        </section>
      )}
    </>
  )
}

export function TraceLink({ item, compact = false }: { item: Schema["TraceSummary"]; compact?: boolean }) {
  const { ms, date, describe } = useDisplay()
  return (
    <a className="failure" href={"#/traces/" + encodeURIComponent(item.trace_id)}>
      <strong>
        {describe("stage", item.stage)} {!compact && item.duration_ms != null && " · " + ms(item.duration_ms)}
      </strong>
      <span className={compact ? undefined : "badge"} data-enabled={item.status === "success"}>
        {describe("status", item.status)}
        {item.error_code && (
          <>
            {" "}
            · <span>{describe("error", item.error_code)}</span>
          </>
        )}
      </span>
      <time>{date(item.timestamp)}</time>
      <code>{item.trace_id}</code>
      <ArrowUpRight />
    </a>
  )
}
