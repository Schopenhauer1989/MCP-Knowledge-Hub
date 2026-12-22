import { useState } from "react"
import { Context, Evidence } from "./Evidence"
import { ChartNoAxesColumn, ChartGantt, ListOrdered } from "lucide-react"
import { Fields } from "./Fields"
import { Notice, useResource, type Schema } from "./resource"

type Event = Schema["TraceEvent"]
const names = new Map([
  ["dense", "dense"],
  ["bm25", "BM25"],
  ["fusion", "融合"],
  ["rerank", "重排"],
  ["context", "上下文"],
])
const ms = (amount: number) => +amount.toFixed(3) + " ms"

function microseconds(timestamp: string) {
  const fraction = timestamp.match(/\.(\d+)/)?.[1] ?? ""
  return Date.parse(timestamp) * 1000 + Number(fraction.padEnd(6, "0").slice(3, 6))
}

function Waterfall({ events }: { events: Event[] }) {
  const spans = new Map<string, { start?: Event; end?: Event }>()
  for (const event of events) {
    const span = spans.get(event.span_id) ?? {}
    if (event.kind === "start") span.start = event
    else span.end = event
    spans.set(event.span_id, span)
  }
  const rows = Array.from(spans.values())
  const root = rows.find((span) => !span.start?.parent_span_id && !span.end?.parent_span_id)
  const duration = root?.end?.duration_ms
  return (
    <section className="card" aria-label="时间瀑布">
      <h2>
        <ChartGantt />
        时间瀑布
      </h2>
      {!rows.length && <p>暂无事件</p>}
      {rows.map(({ start, end }) => {
        const row = end ?? start!
        const offset =
          start && root?.start ? (microseconds(start.timestamp) - microseconds(root.start.timestamp)) / 1000 : null
        const elapsed = end?.duration_ms
        return (
          <div className="span-row" key={row.span_id}>
            <strong>
              {row.attempt != null && "第 " + row.attempt + " 轮 · "}
              {names.get(row.stage) ?? row.stage}
            </strong>
            <span>{offset != null && "+" + ms(offset)}</span>
            <div className="timeline">
              {duration != null && duration > 0 && offset != null && elapsed != null && (
                <i style={{ left: (offset / duration) * 100 + "%", width: (elapsed / duration) * 100 + "%" }} />
              )}
            </div>
            <span>{elapsed != null && ms(elapsed)}</span>
            <span className="badge" data-enabled={end?.kind === "success"}>
              {end?.error?.code ?? end?.kind ?? "未结束"}
            </span>
          </div>
        )
      })}
    </section>
  )
}

function Scores({ events }: { events: Event[] }) {
  return (
    <section className="card" aria-label="分数分布">
      <h2>
        <ChartNoAxesColumn />
        分数分布
      </h2>
      {events.map((event) => {
        const route = event.dense ?? event.bm25
        if (!route) return null
        return (
          <div className="distribution" key={event.event_id}>
            <strong>
              {names.get(event.stage)} · {route.candidate_count} 个候选
            </strong>
            <dl>
              <div>
                <dt>最小</dt>
                <dd>{route.minimum ?? "—"}</dd>
              </div>
              <div>
                <dt>P50</dt>
                <dd>{route.median ?? "—"}</dd>
              </div>
              <div>
                <dt>最大</dt>
                <dd>{route.maximum ?? "—"}</dd>
              </div>
            </dl>
          </div>
        )
      })}
    </section>
  )
}

function reason(position: Schema["Position"]) {
  if (position.reason === "top_k") return "Top-K " + (position.top_k ?? "")
  if (position.reason === "max_tokens") return "Token 预算 " + (position.max_tokens ?? "")
  return position.reason
}

function Ranking({ rows }: { rows: Schema["CandidateReplayRow"][] }) {
  const [selected, select] = useState<{ row: Schema["CandidateReplayRow"]; count: number }>()
  const stages = selected?.row.replay.stages
  const reference = stages?.dense?.reference ?? stages?.bm25?.reference
  const columns = Array.from(names.keys()).filter((key) => rows.some((row) => row.replay.stages[key]))
  return (
    <section className="card">
      <h2>
        <ListOrdered />
        候选排名
      </h2>
      <div className="rank-table">
        <table>
          <thead>
            <tr>
              <th>Chunk ID</th>
              {columns.map((stage) => (
                <th key={stage}>{names.get(stage)}</th>
              ))}
              <th>首次淘汰</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const {
                chunk_id,
                replay: { stages, first_drop },
              } = row
              return (
                <tr
                  key={chunk_id}
                  aria-selected={chunk_id === selected?.row.chunk_id}
                  onClick={() => select({ row, count: (selected?.count ?? 0) + 1 })}
                >
                  <th scope="row">
                    <button title={chunk_id}>{chunk_id.slice(0, 10)}</button>
                  </th>
                  {columns.map((stage) => {
                    const position = stages[stage]
                    return (
                      <td key={stage} data-drop={first_drop === stage}>
                        {position?.rank != null && <strong>#{position.rank}</strong>}
                        {position?.score != null && (
                          <>
                            {" "}
                            <small>{position.score}</small>
                          </>
                        )}
                      </td>
                    )
                  })}
                  <td>
                    {first_drop && (
                      <span className="drop">
                        {names.get(first_drop)} · {reason(stages[first_drop])}
                      </span>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {selected && (
        <>
          <h3>
            原块 <code>{selected.row.chunk_id}</code>
          </h3>
          {reference ? <Evidence key={selected.count} reference={reference} /> : <p>原文不可用</p>}
        </>
      )}
    </section>
  )
}

function Attempts({ trace }: { trace: Schema["TraceDetail"] }) {
  const ids = new Set(
    trace.events.filter((event) => names.has(event.stage)).map((event) => event.pipeline_trace_id ?? trace.trace_id),
  )
  for (const row of trace.candidates) ids.add(row.replay.trace_id)
  return Array.from(ids, (id) => {
    const events = trace.events.filter((event) => (event.pipeline_trace_id ?? trace.trace_id) === id)
    const rows = trace.candidates.filter((row) => row.replay.trace_id === id)
    const attempt = events.find((event) => event.attempt != null)?.attempt
    const label = attempt != null ? "第 " + attempt + " 轮检索" : "检索明细"
    return (
      <section className="trace-attempt" key={id} aria-label={label}>
        <h2>
          {label}
          {id !== trace.trace_id && <code>{id}</code>}
        </h2>
        {events.some((event) => event.dense || event.bm25) && <Scores events={events} />}
        {rows.length ? <Ranking rows={rows} /> : <p>暂无候选记录</p>}
        {events.map((event) => event.context && <Context key={event.event_id} context={event.context} />)}
      </section>
    )
  })
}

export function TraceDetail({ id }: { id: string }) {
  const resource = useResource<Schema["TraceDetail"]>("/traces/" + id)
  const { data } = resource
  if (!data) return <Notice resource={resource} />
  const samples = data.events.filter((event) => event.metrics)
  return (
    <>
      <header>
        <h1>Trace 详情</h1>
        <code>{data.trace_id}</code>
      </header>
      <div className="trace-detail">
        <Waterfall events={data.events} />
        <Attempts trace={data} />
        <h2>历史指标</h2>
        {!samples.length && <p>暂无指标</p>}
        {samples.map((event) => (
          <article key={event.event_id} className="card">
            <h2>
              {event.component_id ?? event.stage}
              <code>{event.component_version}</code>
            </h2>
            <Fields values={event.metrics} schema={event.display_schema} />
          </article>
        ))}
      </div>
    </>
  )
}
