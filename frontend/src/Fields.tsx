import { useTranslation } from "react-i18next"
import { useState } from "react"
import { z } from "zod"

const record = z.record(z.string(), z.unknown())
const types = z.object({ number: z.number(), integer: z.int(), boolean: z.boolean() })
const hint = z.object({
  label: z.string().optional(),
  type: types.keyof().optional(),
  unit: z.string().optional(),
  display: z.literal("percentage").optional(),
})

export const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 2 })

export function Fields({ values, schema }: { values: unknown; schema?: unknown }) {
  const { t } = useTranslation()
  const fields = record.safeParse(values).data
  if (!fields) return <span>{t("common.unavailable")}</span>
  const description = record.safeParse(schema).data
  const hints = record.safeParse(description?.properties ?? description?.display).data
  return (
    <dl>
      {Object.entries(fields).map(([name, value]) => {
        const parsed = hint.safeParse(hints?.[name]).data
        const format = parsed?.type && !types.shape[parsed.type].safeParse(value).success ? undefined : parsed
        return (
          <div key={name}>
            <dt>{format?.label ?? name}</dt>
            <dd>
              <Value value={value} format={format} />
            </dd>
          </div>
        )
      })}
    </dl>
  )
}

function Value({ value, format }: { value: unknown; format?: z.infer<typeof hint> }) {
  const { t } = useTranslation()
  if (value == null || (typeof value === "number" && !Number.isFinite(value))) return <>{t("common.unavailable")}</>
  if (Array.isArray(value)) return <Sequence items={value} />
  if (typeof value === "object") return <ObjectDetails value={value} />
  if (typeof value === "number" && format?.display === "percentage") {
    return <>{percent.format(value)}</>
  }
  return (
    <>
      {String(value)}
      {format?.unit && " " + format.unit}
    </>
  )
}

function ObjectDetails({ value }: { value: object }) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{open ? t("fields.collapse") : t("fields.expand")}</summary>
      {open && <Fields values={value} />}
    </details>
  )
}

function Sequence({ items }: { items: unknown[] }) {
  const { t } = useTranslation()
  const [page, setPage] = useState(0)
  const pages = Math.ceil(items.length / 10)
  const start = Math.min(page, pages - 1) * 10
  if (!pages) return <>[]</>
  return (
    <>
      <ol start={start + 1}>
        {items.slice(start, start + 10).map((item, index) => (
          <li key={start + index}>
            <Value value={item} />
          </li>
        ))}
      </ol>
      {pages > 1 && (
        <div className="pager">
          <button disabled={start === 0} onClick={() => setPage(start / 10 - 1)}>
            {t("common.previous")}
          </button>
          <span>
            {start / 10 + 1} / {pages}
          </span>
          <button disabled={start + 10 >= items.length} onClick={() => setPage(start / 10 + 1)}>
            {t("common.next")}
          </button>
        </div>
      )}
    </>
  )
}
