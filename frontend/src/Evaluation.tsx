import "./evaluation.css"
import { useRef, useState } from "react"
import { ChartNoAxesCombined, Play, ListFilter } from "lucide-react"
import { type Schema, Notice, useResource } from "./resource"
import { finished, useSubmit } from "./jobs"

const statuses = { queued: "排队中", running: "评估中", failed: "失败", cancelled: "已取消", succeeded: "成功" }

export function Evaluation() {
  const id = location.hash.split("?")[0].split("/")[2]
  const { busy, error, submit } = useSubmit("evaluation")
  return (
    <>
      <header>
        <h1>Evaluation</h1>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            location.hash =
              "#/evaluation/" + encodeURIComponent(String(new FormData(event.currentTarget).get("id")).trim())
          }}
        >
          <input name="id" aria-label="任务标识" required placeholder="输入任务标识" />
          <button>查看任务</button>
        </form>
      </header>
      <form
        className="card query"
        onSubmit={(event) => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          void submit("/evaluations", async () => {
            const manifest = data.get("manifest") as File
            return {
              collection: String(data.get("collection")).trim(),
              variant_id: String(data.get("variant")).trim(),
              dataset: await (data.get("dataset") as File).text(),
              manifest: manifest.size ? await manifest.text() : null,
              top_k: data.get("k") ? Number(data.get("k")) : null,
            }
          })
        }}
      >
        <div className="query-options">
          <label>
            目标集合
            <input required name="collection" placeholder="集合名称" />
          </label>
          <label>
            变体标识
            <input required name="variant" pattern="[a-zA-Z0-9_\-]{1,64}" defaultValue="default" />
          </label>
          <label>
            上下文 Top-K
            <input type="number" min="1" name="k" placeholder="使用配置上限" />
          </label>
        </div>
        <div className="query-options">
          <label>
            评估集 JSONL
            <input required name="dataset" type="file" />
          </label>
          <label>
            别名清单 JSON（可选）
            <input name="manifest" type="file" />
          </label>
        </div>
        <div className="row">
          <span>使用当前生效快照，启用 Agent 时会调用生成模型。</span>
          <button disabled={busy}>
            <Play /> {busy ? "提交中…" : "发起评估"}
          </button>
        </div>
        {error && <div role="alert">{error}</div>}
      </form>
      {id ? <Run key={id} id={id} /> : <p>暂无评估结果。选择评估集发起批跑，或通过任务标识查看本次服务中的报告。</p>}
    </>
  )
}

function Run({ id }: { id: string }) {
  const resource = useResource<Schema["Job"]>("/jobs/" + id, 2000, finished)
  const { busy, error, submit } = useSubmit("evaluation", resource.retry)
  const job = resource.data
  return (
    <div className="ingestion">
      <Notice resource={resource} />
      {job && resource.error == null && (
        <>
          <section className="card">
            <div className="row">
              <h2>
                <ChartNoAxesCombined />
                已评估 {job.evaluated} 题
              </h2>
              <span className="badge" data-enabled={job.status === "succeeded"} data-status={job.status}>
                {statuses[job.status]}
              </span>
            </div>
            <p>
              任务标识 <code>{job.job_id}</code>
            </p>
            {!finished(job) && (
              <button disabled={busy} onClick={() => void submit("/jobs/" + id + "/cancel")}>
                取消评估
              </button>
            )}
            {(job.error_code || error) && <div role="alert">{job.error_code || error}</div>}
          </section>
          {job.evaluation_id && <Result id={job.evaluation_id} />}
        </>
      )}
    </div>
  )
}

function value(n: number | null, unit: string) {
  if (n == null) return "—"
  return unit === "ratio" ? +(n * 100).toFixed(3) + "%" : +n.toFixed(3) + " " + unit
}

function Result({ id }: { id: string }) {
  const baseline = new URLSearchParams(location.hash.split("?")[1]).get("baseline") ?? ""
  const resource = useResource<Schema["Report"]>("/evaluations/" + id)
  const report = resource.data
  if (!report) return <Notice resource={resource} />
  const latency = report.metrics["custom.request.latency_p99_ms"]?.conditions
  return (
    <>
      <section className="card">
        <div className="row">
          <h2>
            {report.variant_id} · 共 {report.total} 题
          </h2>
          <button
            disabled={baseline === id}
            onClick={() => {
              location.hash = location.hash.split("?")[0] + "?" + new URLSearchParams({ baseline: id })
              window.scrollTo(0, 0)
            }}
          >
            {baseline === id ? "已设为 Baseline" : "设为下一次 Baseline"}
          </button>
        </div>
        <p>
          报告标识 <code>{report.run_id}</code> 快照 <code>{report.snapshot_id}</code>
        </p>
        <p>
          Top-K{" "}
          {Object.entries(report.cutoffs).map(([name, k]) => (
            <code key={name}>
              {name} {k}
            </code>
          ))}{" "}
          预算 {report.max_tokens} tokens · 覆盖阈值 {report.evidence_threshold}
        </p>
        {latency && (
          <p>
            延迟 · 缓存 {latency.cache} · 预热 {latency.warmup ?? "未知"} · 并发 {latency.concurrency ?? "未知"}
          </p>
        )}
      </section>
      <form
        className="card upload"
        onSubmit={(event) => {
          event.preventDefault()
          location.hash =
            location.hash.split("?")[0] +
            "?" +
            new URLSearchParams({ baseline: String(new FormData(event.currentTarget).get("baseline")).trim() })
        }}
      >
        <label>
          Baseline 报告标识
          <input key={baseline} name="baseline" required defaultValue={baseline} placeholder="输入对照报告的标识" />
        </label>
        <button>对照</button>
        {baseline && <a href={location.hash.split("?")[0]}>清除对照</a>}
      </form>
      <Exclusions label="当前" issues={report.issues} reasons={report.quality_exclusions} />
      {baseline && baseline !== id ? <Compare report={report} baseline={baseline} /> : <Metrics report={report} />}
      <section className="card case-list">
        <h2>原执行 · case_id</h2>
        {Object.entries(report.cases).map(([name, item]) => (
          <p key={name}>
            {(item.status === "error" || item.status === "timeout") && <strong>执行失败 · </strong>}
            <a href={"#/traces/" + encodeURIComponent(item.trace_id)}>{name}</a> {item.status} {item.reason}{" "}
            {Object.hasOwn(report.quality_exclusions, name) && report.quality_exclusions[name]} · {item.tokens_used}{" "}
            tokens {item.truncated && "已截断"}
          </p>
        ))}
      </section>
    </>
  )
}

type Report = Schema["Report"]
type Comparison = Schema["Comparison"]

function Exclusions({
  label,
  issues,
  reasons,
}: {
  label: string
  issues: Schema["DatasetIssue"][]
  reasons: Report["quality_exclusions"] | Comparison["baseline_quality_exclusions"]
}) {
  if (!issues.length && !Object.keys(reasons).length) return null
  return (
    <section className="card">
      <h2>{label} · 排除原因</h2>
      {issues.map((issue) => (
        <p key={JSON.stringify(issue)}>
          第 {issue.line} 行 · {issue.case_id} · {issue.status} · {issue.reason}
        </p>
      ))}
      {Object.entries(reasons).map(([id, reason]) => (
        <p key={id}>
          {id} · {reason}
        </p>
      ))}
    </section>
  )
}

function Compare({ report, baseline }: { report: Report; baseline: string }) {
  const resource = useResource<Comparison>(
    "/evaluations/" + report.run_id + "/compare?" + new URLSearchParams({ baseline }),
  )
  const previous = useResource<Report>("/evaluations/" + encodeURIComponent(baseline))
  const diff = resource.data
  if (!diff) return <Notice resource={resource} />
  return (
    <>
      <section className="card">
        <h2>
          {diff.baseline_variant_id} → {report.variant_id}
        </h2>
        <Notice resource={previous} />
        {previous.data && (
          <p>
            上下文 Top-K {previous.data.cutoffs.context} → {report.cutoffs.context}
          </p>
        )}
        {!!diff.incompatible.length && <p role="alert">不兼容 · {diff.incompatible.join("、")}</p>}
        <p>
          Baseline {diff.baseline_total} 题 · 当前 {diff.current_total} 题
        </p>
        {!!diff.baseline_only.length && <p>仅 Baseline · {diff.baseline_only.join("、")}</p>}
        {!!diff.current_only.length && <p>仅当前 · {diff.current_only.join("、")}</p>}
        {!!diff.new_failures.length && <p role="alert">新增执行失败 · {diff.new_failures.join("、")}</p>}
        {Object.entries(diff.excluded).map(([id, reasons]) => (
          <p key={id}>
            {id} · {reasons.join("、")}
          </p>
        ))}
        <p>
          比较变量 <code>{diff.variable}</code> 更改项 {diff.changed.join("、") || "无"}
        </p>
      </section>
      <Exclusions label="Baseline" issues={diff.baseline_issues} reasons={diff.baseline_quality_exclusions} />
      <Metrics report={report} diff={diff} />
    </>
  )
}

function Metrics({ report, diff }: { report: Report; diff?: Comparison }) {
  const [selected, select] = useState("")
  const current = diff?.metrics[selected]
  const [filter, setFilter] = useState("")
  const details = useRef<HTMLElement>(null)
  const matches = ([name]: [string, unknown]) => name.toLowerCase().includes(filter.trim().toLowerCase())
  const unit = current?.unit === "pp" ? "ratio" : (current?.unit ?? "")
  return (
    <>
      {current && (
        <section ref={details} className="card metrics">
          <h2>{selected}</h2>
          <p>
            Baseline 有效 {current.baseline_valid} · 当前有效 {current.current_valid} · 共同有效 {current.common}
          </p>
          {!!current.baseline_only.length && <p>仅 Baseline 有效 · {current.baseline_only.join("、")}</p>}
          {!!current.current_only.length && <p>仅当前有效 · {current.current_only.join("、")}</p>}
          {current.incompatible && <p role="alert">不兼容 · {current.incompatible}</p>}
          {current.baseline_reason && <p>Baseline · {current.baseline_reason}</p>}
          {current.current_reason && <p>当前 · {current.current_reason}</p>}
          {!current.common && <p>无共同有效样本</p>}
          <p>点击 case_id 查看原执行，点击 Baseline 分值查看基线执行。</p>
          <div className="rank-table">
            <table>
              <thead>
                <tr>
                  <th>case_id</th>
                  <th>变化</th>
                  <th>Baseline</th>
                  <th>当前</th>
                  <th>差值</th>
                </tr>
              </thead>
              <tbody>
                {current.cases.map((row) => (
                  <tr key={row.case_id}>
                    <th scope="row">
                      <a href={"#/traces/" + encodeURIComponent(row.trace_id)}>{row.case_id}</a>
                    </th>
                    <td data-change={row.change}>
                      {row.change === "regression" ? "退化" : row.change === "improvement" ? "改善" : "不变"}
                    </td>
                    <td>
                      <a href={"#/traces/" + encodeURIComponent(row.baseline_trace_id)}>{value(row.baseline, unit)}</a>
                    </td>
                    <td>{value(row.current, unit)}</td>
                    <td>{value(row.delta, current.unit)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <section className="card metrics">
        <div className="row">
          <h2>
            <ListFilter />
            指标
          </h2>
          <input
            type="search"
            aria-label="筛选指标"
            placeholder="按阶段或名称筛选"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
        </div>
        <p>
          {diff
            ? "选择指标查看逐题变化。差值为当前减去 Baseline，比例变化以百分点（pp）计。"
            : "仅统计有效样本。缺少分数时显示原因。"}
        </p>
        {!Object.entries(diff?.metrics ?? report.metrics).some(matches) && <p>暂无匹配指标</p>}
        <div className="rank-table">
          <table>
            <thead>
              <tr>
                <th>指标名</th>
                {diff ? (
                  <>
                    <th>Baseline</th>
                    <th>当前</th>
                    <th>差值</th>
                    <th>共同有效题数</th>
                  </>
                ) : (
                  <>
                    <th>分值</th>
                    <th>有效题数</th>
                    <th>原因</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {diff
                ? Object.entries(diff.metrics)
                    .filter(matches)
                    .map(([name, item]) => {
                      const unit = item.unit === "pp" ? "ratio" : item.unit
                      return (
                        <tr key={name}>
                          <th scope="row">
                            <button
                              aria-pressed={selected === name}
                              onClick={() => {
                                select(name)
                                requestAnimationFrame(() => details.current?.scrollIntoView({ block: "center" }))
                              }}
                            >
                              {name}
                            </button>
                          </th>
                          <td>{value(item.baseline, unit)}</td>
                          <td>{value(item.current, unit)}</td>
                          <td
                            data-change={
                              item.delta
                                ? item.delta > 0 === item.higher_is_better
                                  ? "improvement"
                                  : "regression"
                                : undefined
                            }
                          >
                            {value(item.delta, item.unit)}
                          </td>
                          <td>{item.common}</td>
                        </tr>
                      )
                    })
                : Object.entries(report.metrics)
                    .filter(matches)
                    .map(([name, item]) => (
                      <tr key={name}>
                        <th scope="row">{name}</th>
                        <td>{value(item.value, item.unit)}</td>
                        <td>{item.n_valid}</td>
                        <td>{item.reason}</td>
                      </tr>
                    ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}
