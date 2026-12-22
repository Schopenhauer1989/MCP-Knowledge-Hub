import { percent } from "./Fields"
import { Components } from "./Components"
import { useState } from "react"
import { Activity, ArrowUpRight, CircleAlert, CircleCheck, Timer } from "lucide-react"
import { Notice, useResource, type Schema } from "./resource"

export function Overview() {
  const [minutes, select] = useState(60)
  return (
    <>
      <header>
        <h1>运行概览</h1>
        <div role="group" aria-label="时间窗口" className="switch">
          {Object.entries({ 60: "1 小时", 1440: "24 小时", 10080: "7 天" }).map(([value, label]) => (
            <button key={value} aria-pressed={minutes === +value} onClick={() => select(+value)}>
              {label}
            </button>
          ))}
        </div>
      </header>
      <div className="overview">
        <Report key={minutes} minutes={minutes} />
        <Components compact />
      </div>
    </>
  )
}

function Report({ minutes }: { minutes: number }) {
  const resource = useResource<Schema["Overview"]>("/overview?minutes=" + minutes, 10_000)
  const { data } = resource
  if (!data) return <Notice resource={resource} />
  const empty = data.count === 0
  return (
    <>
      <Notice resource={resource} />
      <section className="stats">
        <div className="card volume">
          <span>
            <Activity />
            请求量
          </span>
          <strong>{empty ? "不可用" : data.count.toLocaleString("en")}</strong>
          {data.incomplete > 0 && <small>未完成 {data.incomplete} 次，不计入成功率和耗时</small>}
        </div>
        <div className="card">
          <span>
            <CircleCheck />
            成功率
          </span>
          <strong>{empty || data.success_rate == null ? "不可用" : percent.format(data.success_rate)}</strong>
        </div>
        <div className="card latency">
          <span>
            <Timer /> 响应耗时
          </span>
          <dl>
            {(["p50_ms", "p95_ms", "p99_ms"] as const).map((key) => (
              <div key={key}>
                <dt>{key.slice(0, 3).toUpperCase()}</dt>
                <dd>
                  {empty || data[key] == null
                    ? "不可用"
                    : data[key].toLocaleString("en", { maximumFractionDigits: 3 }) + " ms"}
                </dd>
              </div>
            ))}
          </dl>
        </div>
      </section>
      <section className="card failures">
        <h2>
          <CircleAlert /> 近期失败
        </h2>
        {!data.failures.length && <p>{empty ? "暂无请求样本" : "未发现失败请求"}</p>}
        {data.failures.map((item) => (
          <a className="failure" key={item.trace_id} href={"#/traces/" + encodeURIComponent(item.trace_id)}>
            <strong>{item.stage}</strong>
            <span>{item.error_code ?? item.status}</span>
            <time>{new Date(item.timestamp).toLocaleString("zh-CN")}</time>
            <code>{item.trace_id}</code>
            <ArrowUpRight />
          </a>
        ))}
      </section>
    </>
  )
}
