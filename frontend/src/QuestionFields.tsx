import { useDisplay } from "./display"
import type { Schema } from "./resource"

const filters = {
  source_key: "playground.sourceKey",
  source_id: "playground.sourceId",
  document_id: "playground.documentId",
  document_version_id: "playground.versionId",
  chunk_id: "common.chunkId",
} satisfies Record<keyof Schema["SearchFilters"], string>

export function readFilters(data: FormData): Schema["SearchFilters"] {
  return Object.fromEntries(
    Object.keys(filters)
      .filter((key) => data.get(key))
      .map((key) => [key, data.get(key)]),
  )
}

export function Filters({ values, disabled }: { disabled?: boolean; values?: Schema["SearchFilters"] | null }) {
  const { t } = useDisplay()
  return (
    <details>
      <summary>{t("playground.filters")}</summary>
      <div className="query-options">
        {Object.entries(filters).map(([key, label]) => (
          <label key={key}>
            {t(label)}
            <input disabled={disabled} name={key} defaultValue={values?.[key as keyof typeof filters] ?? ""} />
          </label>
        ))}
      </div>
    </details>
  )
}
