import { ChartNoAxesCombined, Play } from "lucide-react"
import { type Schema, Notice, useResource } from "./resource"
import { finished, useSubmit } from "./Ingestion"

const statuses = {queued:"排队中",running:"评估中",failed:"失败",cancelled:"已取消",succeeded:"成功"}

export function Evaluation(){
  const id = location.hash.split("/")[2]
  const {busy,error,submit}=useSubmit(undefined,undefined,"evaluation")
  return <>
    <header><h1>Evaluation</h1>
      <form onSubmit={event=>{
        event.preventDefault()
        location.hash="#/evaluation/"+encodeURIComponent(String(new FormData(event.currentTarget).get("id")).trim())
      }}>
        <input name="id" aria-label="任务标识" required placeholder="输入任务标识" />
        <button>查看任务</button>
      </form>
    </header>
    <form className="card query" onSubmit={event=>{
      event.preventDefault()
      const data=new FormData(event.currentTarget)
      void submit("/evaluations",async()=>{
        const manifest=data.get("manifest") as File
        return {
          collection:String(data.get("collection")).trim(),
          variant_id:String(data.get("variant")).trim(),
          dataset:await (data.get("dataset") as File).text(),
          manifest:manifest.size?await manifest.text():null,
          top_k:data.get("k")?Number(data.get("k")):null
        }
      })
    }}>
      <div className="query-options">
        <label>目标集合<input required name="collection" placeholder="集合名称"/></label>
        <label>变体标识<input required name="variant" pattern="[a-zA-Z0-9_\\-]{1,64}" defaultValue="default"/></label>
        <label>上下文 Top-K<input type="number" min="1" name="k" placeholder="使用配置上限"/></label>
      </div>
      <div className="query-options">
        <label>评估集 JSONL<input required name="dataset" type="file"/></label>
        <label>别名清单 JSON（可选）<input name="manifest" type="file"/></label>
      </div>
      <div className="row">
        <span>使用当前生效快照，启用 Agent 时会调用生成模型。</span>
        <button disabled={busy}><Play/> {busy?"提交中…":"发起评估"}</button>
      </div>
      {error&&<div role="alert">{error}</div>}
    </form>
    {id?<Run key={id} id={id}/>:<p>暂无评估结果。选择评估集发起批跑，或通过任务标识查看本次服务中的报告。</p>}
  </>
}

function Run({id}:{id:string}){
  const resource=useResource<Schema["Job"]>("/jobs/"+id,2000,finished)
  const {busy,error,submit}=useSubmit(resource.retry,undefined,"evaluation")
  const job=resource.data
  return <div className="ingestion">
    <Notice resource={resource}/>
    {job&&resource.error==null&&<>
      <section className="card">
        <div className="row"><h2><ChartNoAxesCombined/>已评估 {job.evaluated} 题</h2>
          <span className="badge" data-enabled={job.status==="succeeded"} data-status={job.status}>{statuses[job.status]}</span>
        </div>
        <p>任务标识 <code>{job.job_id}</code></p>
        {!finished(job)&&<button disabled={busy} onClick={()=>void submit("/jobs/"+id+"/cancel")}>取消评估</button>}
        {(job.error_code||error)&&<div role="alert">{job.error_code||error}</div>}
      </section>
      {job.evaluation_id&&<Result id={job.evaluation_id}/>}
    </>}
  </div>
}

function value(n:number|null,unit:string){
  if(n==null)return "—"
  return unit==="ratio"?+(n*100).toFixed(3)+"%":+n.toFixed(3)+" "+unit
}

function Result({id}:{id:string}){
  const resource=useResource<Schema["Report"]>("/evaluations/"+id)
  const report=resource.data
  if(!report)return <Notice resource={resource}/>
  return <>
    <section className="card">
      <h2>{report.variant_id} · 共 {report.total} 题</h2>
      <p>报告标识 <code>{report.run_id}</code> 快照 <code>{report.snapshot_id}</code></p>
      <p>Top-K {Object.entries(report.cutoffs).map(([name,k])=><code key={name}>{name} {k}</code>)} 预算 {report.max_tokens} tokens · 覆盖阈值 {report.evidence_threshold}</p>
    </section>
    <section className="card">
      <h2>原执行 · case_id</h2>
      {Object.entries(report.cases).map(([name,item])=><p key={name}>
        <a href={"#/traces/"+encodeURIComponent(item.trace_id)}>{name}</a>　{item.status} {item.reason} {report.quality_exclusions[name]} · {item.tokens_used} tokens {item.truncated&&"已截断"}
      </p>)}
    </section>
    <section className="card">
      <h2>指标</h2>
      <div className="rank-table"><table>
        <thead><tr><th>指标名</th><th>分值</th><th>有效题数</th><th>原因</th></tr></thead>
        <tbody>{Object.entries(report.metrics).map(([name,item])=><tr key={name}>
          <th scope="row">{name}</th><td>{value(item.value,item.unit)}</td><td>{item.n_valid}</td><td>{item.reason}</td>
        </tr>)}</tbody>
      </table></div>
    </section>
  </>
}
