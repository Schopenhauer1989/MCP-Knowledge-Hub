import { useState } from "react"
import { useResource, type Schema } from "./resource"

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

export function Evidence({ reference }: { reference: Reference }) {
  const { data, error, retry } = useResource<Schema["ContextItem"]>(
    "/evidence/" + encodeURIComponent(reference.evidence_id),
  )
  return (
    <div className="trace-read">
      <p>
        文档版本 <code>{reference.document_version_id}</code>
      </p>
      {error != null || (data && !matches(data, reference)) ? (
        <div role="alert">
          原文不可用 <button onClick={retry}>重试</button>
        </div>
      ) : data ? (
        <>
          <strong>{data.title}</strong>
          {data.source_ranges.map((r) => (
            <code key={r.start}>
              [{r.start}, {r.end})
            </code>
          ))}
          <blockquote>{data.text}</blockquote>
        </>
      ) : (
        <p role="status">加载中…</p>
      )}
    </div>
  )
}

export function Context({ context }: { context: Schema["ContextProgress"] }) {
  return (
    <section className="card">
      <h2>
        上下文{" "}
        <span className="badge">
          Top-K {context.top_k} · {context.max_tokens} tokens
        </span>
      </h2>
      {!context.hits.length && <p>未装入证据</p>}
      {context.hits.map((hit) => (
        <Group key={hit.chunk_ids[0]} hit={hit} />
      ))}
    </section>
  )
}

function Group({ hit }: { hit: Schema["ContextHit"] }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="context-group">
      {hit.rank != null && hit.reference ? (
        <button aria-expanded={open} onClick={() => setOpen(!open)}>
          上下文引用 #{hit.rank}
        </button>
      ) : (
        <strong>未装入 · {hit.reason === "top_k" ? "Top-K 限制" : "Token 预算不足"}</strong>
      )}
      <p>
        {hit.chunk_ids.length > 1 && "重叠合并 " + hit.chunk_ids.length + " 块 · "}
        {hit.truncated && "预算截断 · "}
        {hit.tokens_used} tokens
      </p>
      {hit.chunk_ids.map((id) => (
        <code key={id} title={id}>
          {hit.omitted_chunk_ids?.includes(id) && "未装入 "}
          {id.slice(0, 10)}
        </code>
      ))}
      {open && hit.reference && <Evidence reference={hit.reference} />}
    </div>
  )
}
