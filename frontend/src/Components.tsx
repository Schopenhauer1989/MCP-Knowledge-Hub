import { useDisplay } from "./display"
import { useTranslation } from "react-i18next"
import { Fields } from "./Fields"
import { ArrowUpRight, Boxes, LockKeyhole } from "lucide-react"
import { Notice, useResource, type Schema } from "./resource"

type Item = Schema["Component"]

function Status({ status }: { status: string }) {
  const { t } = useTranslation()
  const label = ["configured", "enabled", "disabled", "unavailable"].includes(status)
    ? t(`components.${status}`)
    : status
  return (
    <span className="badge" data-enabled={status === "enabled"}>
      {label}
    </span>
  )
}

export function Components({ compact = false }: { compact?: boolean }) {
  const { t, describe } = useDisplay()
  const resource = useResource<Item[]>("/components", compact ? 10_000 : 0)
  const { data } = resource
  const empty = data?.length === 0 && t("components.empty")
  if (compact)
    return (
      <section className="card">
        <h2>
          <Boxes /> {t("components.status")}{" "}
          <a href="#/components">
            {t("components.all")} <ArrowUpRight />
          </a>
        </h2>
        <Notice resource={resource} />
        {empty && <p>{empty}</p>}
        {data?.map((item) => (
          <div className="row" key={item.category + "/" + item.name}>
            <strong>{item.name}</strong>
            <Status status={item.status} />
          </div>
        ))}
      </section>
    )

  return (
    <>
      <header>
        <h1>{t("navigation.components")}</h1>
        <span>
          <LockKeyhole /> {t("components.readOnly")}
        </span>
      </header>
      <Notice resource={resource} />
      {empty && <p>{empty}</p>}
      <div className="cards">
        {data?.map((item) => (
          <article className="card" key={item.category + "/" + item.name}>
            <div className="row">
              <span>{item.status === "configured" ? describe("component", item.category) : item.category}</span>
              <Status status={item.status} />
            </div>
            <h2>
              {item.name}
              <code>{item.version ?? t("common.unknown")}</code>
            </h2>
            <h3>{t("components.capabilities")}</h3>
            {item.capabilities.map((name) => (
              <code key={name}>{item.status === "configured" ? describe("capability", name) : name}</code>
            ))}
            {!item.capabilities.length && t("components.undeclared")}
            <h3>{t("components.parameters")}</h3>
            {Object.keys(item.parameters ?? {}).length ? (
              <Fields values={item.parameters} label={(key) => describe("parameter", key)} />
            ) : (
              t("components.noParameters")
            )}
            {Object.keys(item.metrics ?? {}).length > 0 ? (
              <>
                <h3>{t("components.metrics")}</h3>
                <Fields values={item.metrics} schema={item.display_schema} />
              </>
            ) : (
              <p>{t("components.noMetrics")}</p>
            )}
          </article>
        ))}
      </div>
    </>
  )
}
