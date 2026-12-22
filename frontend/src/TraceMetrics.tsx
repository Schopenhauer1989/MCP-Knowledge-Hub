import { Fields } from "./Fields"
import { Notice, useResource, type Schema } from "./resource"

export function TraceMetrics({ id }: { id: string }) {
  const resource = useResource<Schema["TraceDetail"]>("/traces/" + id)
  const { data } = resource
  if (!data) return <Notice resource={resource} />
  const samples = data.events.filter(event => event.metrics)
  return <>
    <header><h1>历史指标</h1><code>{data.trace_id}</code></header>
    {!samples.length && <p>暂无指标</p>}
    {samples.map(event => <article key={event.event_id} className="card">
      <h2>{event.component_id ?? event.stage}<code>{event.component_version}</code></h2>
      <Fields values={event.metrics} schema={event.display_schema} />
    </article>)}
  </>
}
