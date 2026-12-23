import { useTranslation } from "react-i18next"
import { Activity, ArrowUpRight } from "lucide-react"
import { Notice, useResource, type Schema } from "./resource"

export function Traces() {
  const { t } = useTranslation()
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
            <a className="failure" key={item.trace_id} href={"#/traces/" + encodeURIComponent(item.trace_id)}>
              <strong>
                {item.stage} {item.duration_ms != null && " · " + item.duration_ms + " ms"}
              </strong>
              <span className="badge" data-enabled={item.status === "success"}>
                {item.error_code ?? item.status}
              </span>
              <time>{new Date(item.timestamp).toLocaleString("zh-CN")}</time>
              <code>{item.trace_id}</code>
              <ArrowUpRight />
            </a>
          ))}
        </section>
      )}
    </>
  )
}
