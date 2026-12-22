import { BookOpen, FileText } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { Fields } from "./Fields"
import { Notice, type Schema, useResource } from "./resource"
import "./documents.css"
import { Upload } from "./Ingestion"

type Document = Schema["DocumentSummary"]

export function Documents() {
  const collections = useResource<Schema["Collection"][]>("/collections")
  const [collection, filter] = useState("")
  const list = useResource<Document[]>("/documents" + (collection ? "?collection=" + encodeURIComponent(collection) : ""))
  const [selected, select] = useState<string>()
  const item = list.data?.find(doc => doc.document_id === selected)
  return <>
    <header>
      <h1>Knowledge Base</h1>
      <select aria-label="筛选集合" value={collection} onChange={e => { filter(e.target.value); select(undefined) }}>
        <option value="">全部集合</option>
        {collections.data?.map(({ collection }) => <option key={collection}>{collection}</option>)}
      </select>
    </header>
    <Upload key={collection} target={collection} collections={collections.data} />
    <Notice resource={collections} />
    <Notice resource={list} />
    {list.data && !list.error && <div className="library">
      <section className="card">
        <h2><FileText />文档 · {list.data.length}</h2>
        {!list.data.length && <p>此处还没有文档</p>}
        {list.data.map(doc => <button key={doc.document_id} className="library-entry"
          aria-pressed={doc === item} onClick={() => select(doc.document_id)}>
          <strong>{doc.title || doc.source_key}</strong>
          <span>{doc.collection} · {doc.chunks} Chunks</span>
        </button>)}
      </section>
      {item ? <Reader key={item.document_version_id} item={item} /> :
        <p>选择文档，查看索引和原文。</p>}
    </div>}
  </>
}

function Reader({ item }: { item: Document }) {
  const detail = useResource<Schema["DocumentDetail"]>(
    "/documents/" + encodeURIComponent(item.document_id) + "?document_version_id=" + encodeURIComponent(item.document_version_id),
  )
  const [index, select] = useState<number>()
  const data = detail.data
  const chunk = index === undefined ? undefined : data?.chunks[index]
  return <article className="card">
    <div className="row">
      <h2>{item.title}</h2>
      <span className="badge" data-enabled={true}>已索引</span>
    </div>
    <Fields values={{ 来源: item.source_key, 来源标识: item.source_id, 版本: item.document_version_id, 生效代次: item.generation }} />
    <Notice resource={detail} />
    {data && !detail.error && data.document.document_version_id === item.document_version_id && <>
      <h3>Chunks · {data.chunks.length}</h3>
      <div className="chunk-picker">
        {data.chunks.map((part, i) => <button key={part.id} aria-pressed={index === i}
          onClick={() => select(i)}>Chunk {i + 1} · {part.original_text.slice(0, 36)}</button>)}
      </div>
      {chunk && <Fields values={{ Chunk: chunk.id, ...chunk.metadata }} />}
      <h2><BookOpen />规范化原文</h2>
      <Source text={data.text} ranges={chunk?.document_version_id === item.document_version_id ? chunk.source_ranges : []} />
    </>}
  </article>
}

function Source({ text, ranges }: { text: string, ranges: Schema["SourceRange"][] }) {
  const first = useRef<HTMLElement>(null)
  useEffect(() => first.current?.scrollIntoView({ block: "center" }), [ranges])
  const chars = Array.from(text)
  let cursor = 0
  const parts = ranges.flatMap(({ start, end }, i) => {
    const gap = chars.slice(cursor, start).join("")
    cursor = end
    return [gap, <mark key={i} ref={i === 0 ? first : undefined}>{chars.slice(start, end).join("")}</mark>]
  })
  return <pre className="normalized" aria-label="规范化原文">{parts}{chars.slice(cursor).join("")}</pre>
}
