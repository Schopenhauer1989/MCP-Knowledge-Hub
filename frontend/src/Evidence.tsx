import { useDisplay } from "./display"
import { useState, useEffect, type ReactNode } from "react"
import { useResource, type Schema, type RequestError } from "./resource"

type Reference = Schema["EvidenceReference"]

function matches(item: Schema["ContextItem"], reference: Reference) {
  return (
    item.evidence_id === reference.evidence_id &&
    item.document_version_id === reference.document_version_id &&
    item.source_ranges.length === reference.source_ranges.length &&
    item.source_ranges.every(({ start, end, block_id, page }, i) => {
      const expected = reference.source_ranges[i]
      return (
        start === expected.start &&
        end === expected.end &&
        block_id === expected.block_id &&
        (page ?? null) === (expected.page ?? null)
      )
    }) &&
    Array.from(item.text).length === reference.source_ranges.reduce((sum, r) => sum + r.end - r.start, 0)
  )
}

export type SourceAccess = { onUnavailable: (reason: RequestError) => void }

export function useSource<T>(path: string, onUnavailable?: SourceAccess["onUnavailable"]) {
  const resource = useResource<T>(path)
  const { error } = resource
  useEffect(() => {
    if (error && (error.status === 403 || error.status === 404)) onUnavailable?.(error)
  }, [error, onUnavailable])
  return resource
}

export function Evidence({
  reference,
  children,
  onUnavailable,
}: Partial<SourceAccess> & {
  reference: Reference
  children?: (item: Schema["ContextItem"]) => ReactNode
}) {
  const { t, describe } = useDisplay()
  const { data, error, retry } = useSource<Schema["ContextItem"]>(
    "/evidence/" + encodeURIComponent(reference.evidence_id),
    onUnavailable,
  )
  return (
    <div className="trace-read">
      <p>
        {t("traces.version")} <code>{reference.document_version_id}</code>
      </p>
      {error != null || (data && !matches(data, reference)) ? (
        <div role="alert">
          {t("traces.unavailable")} {describe("error", error?.code)}{" "}
          <button onClick={retry}>{t("common.retry")}</button>
        </div>
      ) : data ? (
        <>
          <strong>{data.title}</strong>
          {data.source_ranges.map((r) => (
            <code key={r.start}>
              [{r.start}, {r.end})
            </code>
          ))}
          {children ? children(data) : <blockquote>{data.text}</blockquote>}
        </>
      ) : (
        <p role="status">{t("common.loading")}</p>
      )}
    </div>
  )
}

export function Context({ context }: { context: Schema["ContextProgress"] }) {
  const { t, number } = useDisplay()
  return (
    <section className="card">
      <h2>
        {t("codes.stage.context")}{" "}
        <span className="badge">
          Top-K {number(context.top_k)} · {t("common.tokens", { total: number(context.max_tokens) })}
        </span>
      </h2>
      {!context.hits.length && <p>{t("traces.noEvidence")}</p>}
      {context.hits.map((hit) => (
        <Group key={hit.chunk_ids[0]} hit={hit} />
      ))}
    </section>
  )
}

function Group({ hit }: { hit: Schema["ContextHit"] }) {
  const { t, number } = useDisplay()
  const [open, setOpen] = useState(false)
  return (
    <div className="context-group">
      {hit.rank != null && hit.reference ? (
        <button aria-expanded={open} onClick={() => setOpen(!open)}>
          {t("traces.citation")} #{number(hit.rank)}
        </button>
      ) : (
        <strong>
          {t("traces.excluded")} ·{" "}
          {hit.reason === "top_k"
            ? t("traces.limit")
            : hit.reason === "max_tokens"
              ? t("traces.insufficient")
              : hit.reason}
        </strong>
      )}
      <p>
        {hit.chunk_ids.length > 1 && t("traces.merged", { total: number(hit.chunk_ids.length) }) + " · "}
        {hit.truncated && t("traces.truncated") + " · "}
        {t("common.tokens", { total: number(hit.tokens_used) })}
      </p>
      {hit.chunk_ids.map((id) => (
        <code key={id} title={id}>
          {hit.omitted_chunk_ids?.includes(id) && t("traces.excluded") + " "}
          {id.slice(0, 10)}
        </code>
      ))}
      {open && hit.reference && <Evidence reference={hit.reference} />}
    </div>
  )
}
