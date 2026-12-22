import { ArrowUpRight, CloudUpload, Files } from "lucide-react"
import { useState } from "react"
import { Notice, type Schema, useResource } from "./resource"

type Job = Schema["Job"]
type Entry = Schema["JobDocument"]
const status = {
  queued: "排队中", running: "导入中", cancelled: "已取消", failed: "失败", succeeded: "成功",
  discarded: "已放弃", interrupted: "已中断", published: "已发布", partial: "部分发布",
  staged: "已暂存", pending: "待处理", loaded: "已加载", skipped: "跳过",
}

async function readFile(file: File): Promise<Schema["Upload"]> {
  const content = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(",")[1])
    reader.onerror = reject
    reader.readAsDataURL(file)
  })
  return { name: file.name, content_base64: content }
}

function useSubmit() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  async function submit(path: string, prepare: () => Promise<Schema["Import"]>) {
    setBusy(true)
    setError("")
    try {
      const body = await prepare()
      const response = await fetch("/api/v1" + path, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      })
      if (!response.ok) throw response
      const { job_id }: Schema["Submitted"] = await response.json()
      location.hash = "#/ingestion/" + encodeURIComponent(job_id)
    } catch (reason) {
      setError(reason instanceof Response ? "提交失败 " + reason.status : "读取或上传失败，请检查文件及连接")
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, submit }
}

export function Upload({ target, collections }: { target: string, collections?: Schema["Collection"][] }) {
  const { busy, error, submit } = useSubmit()
  return <form className="card upload" onSubmit={e => {
    e.preventDefault()
    const values = new FormData(e.currentTarget)
    void submit("/ingestions", async () => ({
      collection: String(values.get("target")).trim(),
      files: await Promise.all((values.getAll("files") as File[]).map(readFile)),
    }))
  }}>
    <label>目标集合<input required name="target" list="collections" defaultValue={target} placeholder="输入或选择集合" /></label>
    <datalist id="collections">{collections?.map(c => <option key={c.collection}>{c.collection}</option>)}</datalist>
    <label>选择文件<input required multiple name="files" type="file" /></label>
    <button className="primary" disabled={busy}><CloudUpload /> {busy ? "正在上传…" : "上传并导入"}</button>
    {error && <div role="alert">{error}</div>}
  </form>
}

function finished(job: Job) {
  return job.status !== "queued" && job.status !== "running"
}

export function Ingestion() {
  const id = location.hash.split("/")[2]
  return <>
    <header><h1>Ingestion</h1><a href="#/documents">返回知识库 <ArrowUpRight /></a></header>
    {id ? <Batch key={id} id={id} /> : <form className="card upload" onSubmit={e => {
      e.preventDefault()
      location.hash = "#/ingestion/" + encodeURIComponent(String(new FormData(e.currentTarget).get("id")).trim())
    }}>
      <label>任务标识<input name="id" required /></label>
      <button>查看任务</button>
    </form>}
  </>
}

function Batch({ id }: { id: string }) {
  const resource = useResource<Job>("/jobs/" + id, 2000, finished)
  const { data: job } = resource
  const batch = job?.ingestion
  const progress = job?.progress
  return <>
    <Notice resource={resource} />
    {job && !resource.error && <div className="ingestion">
      <section className="card">
        <div className="row">
          <h2><Files />{batch?.collection_id ?? "导入任务"}</h2>
          <span className="badge" data-enabled={job.status === "succeeded"}>{status[batch?.status ?? job.status]}</span>
        </div>
        <p>任务标识 <code>{job.job_id}</code></p>
        <div>生效代次 <code>{job.active_generation ?? "暂无"}</code></div>
        {batch && !["published", "partial"].includes(batch.status) && <div>草稿代次 <code>{batch.generation}</code></div>}
        {job.error_code && <p role="alert">{job.error_code} {batch?.error?.stage} {batch?.error?.safe_message}</p>}
        {progress && <>
          <h3>最近处理的文档</h3>
          <code>{progress.document_id}</code>
          <div className="ingest-stats">
            <span>Chunk {progress.chunks}</span><span>缓存命中 {progress.cache_hits}</span>
            <span>编码 {progress.encoded}</span><span>写入 {progress.written}</span>
            {progress.status && <span>{status[progress.status]} {progress.failure_stage}</span>}
          </div>
        </>}
      </section>
      {batch && <section className="card">
        <h2>文档 · {batch.documents.length}</h2>
        {batch.documents.map(doc => <FileRow key={doc.document_id} doc={doc} />)}
      </section>}
    </div>}
  </>
}

function FileRow({ doc }: { doc: Entry }) {
  return <article className="job-file">
    <div className="row">
      <strong>{doc.source_key}</strong>
      <span className="badge" data-enabled={doc.status === "published"}>{status[doc.status]}</span>
    </div>
    <div className="ingest-stats">
      <span>尝试 {doc.attempts ?? 1} 次</span>{doc.reason}
      <a href={"#/traces/" + encodeURIComponent(doc.trace_id)}>文档 Trace <ArrowUpRight /></a>
    </div>
    {doc.error && <p role="alert">{doc.error.stage} · {doc.error.code} · {doc.error.safe_message}</p>}
  </article>
}
