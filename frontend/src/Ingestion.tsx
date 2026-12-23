import { finished, useSubmit } from "./jobs"
import { ArrowUpRight, CloudUpload, Files } from "lucide-react"
import { useEffect, useState } from "react"
import { Confirmation } from "./Confirmation"
import { Notice, type Schema, useResource } from "./resource"

type Job = Schema["Job"]
type Entry = Schema["JobDocument"]
const status = {
  queued: "排队中",
  running: "导入中",
  cancelled: "已取消",
  failed: "失败",
  succeeded: "成功",
  discarded: "已放弃",
  interrupted: "已中断",
  published: "已发布",
  partial: "部分发布",
  staged: "已暂存",
  pending: "待处理",
  loaded: "已加载",
  skipped: "跳过",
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

export function Upload({ target, collections }: { target: string; collections?: Schema["Collection"][] }) {
  const { busy, error, submit } = useSubmit("ingestion")
  return (
    <form
      className="card upload"
      onSubmit={(e) => {
        e.preventDefault()
        const values = new FormData(e.currentTarget)
        void submit("/ingestions", async () => ({
          collection: String(values.get("target")).trim(),
          files: await Promise.all((values.getAll("files") as File[]).map(readFile)),
        }))
      }}
    >
      <label>
        目标集合
        <input required name="target" list="collections" defaultValue={target} placeholder="输入或选择集合" />
      </label>
      <datalist id="collections">
        {collections?.map((c) => (
          <option key={c.collection}>{c.collection}</option>
        ))}
      </datalist>
      <label>
        选择文件
        <input required multiple name="files" type="file" />
      </label>
      <button className="primary" disabled={busy}>
        <CloudUpload /> {busy ? "正在上传…" : "上传并导入"}
      </button>
      {error && <div role="alert">{error}</div>}
    </form>
  )
}

export function Ingestion() {
  const id = location.hash.split("/")[2]
  return (
    <>
      <header>
        <h1>Ingestion</h1>
        <a href="#/documents">
          返回知识库 <ArrowUpRight />
        </a>
      </header>
      {id ? (
        <Batch key={id} id={id} />
      ) : (
        <form
          className="card upload"
          onSubmit={(e) => {
            e.preventDefault()
            location.hash = "#/ingestion/" + encodeURIComponent(String(new FormData(e.currentTarget).get("id")).trim())
          }}
        >
          <label>
            任务标识
            <input name="id" required />
          </label>
          <button>查看任务</button>
        </form>
      )}
    </>
  )
}

function Batch({ id }: { id: string }) {
  const resource = useResource<Job>("/jobs/" + id, 2000, finished)
  const { data: job } = resource
  const batch = job?.ingestion
  const unpublished = batch && (job.status === "failed" || job.status === "cancelled")
  const stale = unpublished && batch.parent !== (job.active_generation ?? null)
  const latest = job?.superseded_by || id
  const [requested, show] = useState<number>()
  const conflict = job?.error_code === "VERSION_CONFLICT" && latest !== id
  const preview = requested ?? (conflict ? 1 : 0)
  const { busy, error, submit } = useSubmit("ingestion", resource.retry, () => show(preview && preview + 1))
  const draft = unpublished && !stale && latest === id
  const progress = job?.progress
  return (
    <>
      <Notice resource={resource} />
      {job && !resource.error && (
        <div className="ingestion">
          <section className="card">
            <div className="row">
              <h2>
                <Files />
                {batch?.collection_id ?? "导入任务"}
              </h2>
              <span className="badge" data-status={job.status} data-enabled={job.status === "succeeded"}>
                {status[batch?.status ?? job.status]}
              </span>
            </div>
            <p>
              任务标识 <code>{job.job_id}</code>
            </p>
            <div>
              生效代次 <code>{job.active_generation ?? "暂无"}</code>
            </div>
            {batch && !["published", "partial"].includes(batch.status) && (
              <div>
                草稿代次 <code>{batch.generation}</code>
              </div>
            )}
            {job.superseded_by && (
              <p role="alert">
                此任务已被后续尝试取代。<a href={"#/ingestion/" + latest}>查看最新任务 {latest}</a>
              </p>
            )}
            {stale && !job.superseded_by && <p role="alert">代次冲突，草稿已失效。请从知识库重新导入。</p>}
            {job.error_code && (
              <p role="alert">
                {job.error_code} {batch?.error?.stage} {batch?.error?.safe_message}
              </p>
            )}
            {progress && (
              <>
                <h3>最近处理的文档</h3>
                <code>{progress.document_id}</code>
                <div className="ingest-stats">
                  <span>Chunk {progress.chunks}</span>
                  <span>缓存命中 {progress.cache_hits}</span>
                  <span>编码 {progress.encoded}</span>
                  <span>写入 {progress.written}</span>
                  {progress.status && (
                    <span>
                      {status[progress.status]} {progress.failure_stage}
                    </span>
                  )}
                </div>
              </>
            )}
            {!preview && error && <p role="alert">{error}</p>}
            <div className="job-actions">
              {!finished(job) && (
                <button disabled={busy} onClick={() => submit("/jobs/" + id + "/cancel")}>
                  取消任务
                </button>
              )}
              {draft && (
                <button
                  className="primary"
                  disabled={busy}
                  onClick={() => submit("/jobs/" + id + "/retry", async () => ({}))}
                >
                  继续导入
                </button>
              )}
              {draft &&
                batch.documents.some((doc) => doc.status === "failed") &&
                batch.documents.some((doc) => doc.status === "staged") &&
                batch.documents.every((doc) => ["failed", "staged", "skipped"].includes(doc.status)) && (
                  <button disabled={busy} onClick={() => show(1)}>
                    预览部分发布
                  </button>
                )}
            </div>
            {unpublished && !stale && preview > 0 && (
              <Publish
                key={preview}
                id={latest}
                refresh={resource.retry}
                busy={busy}
                error={error || (conflict ? "版本冲突，请核对修复后的影响范围" : "")}
                cancel={() => show(0)}
                publish={(confirmation) => submit("/ingestions/" + latest + "/publish", async () => ({ confirmation }))}
              />
            )}
          </section>
          {batch && (
            <section className="card">
              <h2>文档 · {batch.documents.length}</h2>
              {batch.documents.map((doc) => (
                <FileRow
                  key={doc.document_id}
                  doc={doc}
                  busy={busy}
                  repair={
                    draft && doc.status === "failed"
                      ? (file) =>
                          submit("/jobs/" + id + "/retry", async () => ({
                            document_id: doc.document_id,
                            file: file && (await readFile(file)),
                          }))
                      : undefined
                  }
                />
              ))}
            </section>
          )}
        </div>
      )}
    </>
  )
}

function FileRow({ doc, repair, busy }: { doc: Entry; repair?: (file?: File) => void; busy: boolean }) {
  const [file, select] = useState<File>()
  return (
    <article className="job-file">
      <div className="row">
        <strong>{doc.source_key}</strong>
        <span className="badge" data-status={doc.status} data-enabled={doc.status === "published"}>
          {status[doc.status]}
        </span>
      </div>
      <div className="ingest-stats">
        <span>本次尝试 {doc.attempts ?? 1} 次</span>
        {doc.reason}
        <a href={"#/traces/" + encodeURIComponent(doc.trace_id)}>
          文档 Trace <ArrowUpRight />
        </a>
      </div>
      {doc.error && (
        <p role="alert">
          {doc.error.stage} · {doc.error.code} · {doc.error.safe_message}
        </p>
      )}
      {repair && (
        <div className="repair">
          <label>
            修复文件（可选，需同名）
            <input type="file" onChange={(e) => select(e.target.files?.[0])} />
          </label>
          <button disabled={busy || (!!file && file.name !== doc.source_key)} onClick={() => repair(file)}>
            单独重试
          </button>
        </div>
      )}
    </article>
  )
}

interface Preview {
  id: string
  busy: boolean
  error: string
  cancel: () => void
  refresh: () => void
  publish: (confirmation: string) => void
}

function Publish({ id, busy, error, cancel, publish, refresh }: Preview) {
  const preview = useResource<Schema["PartialPublication"]>("/ingestions/" + id + "/preview")
  useEffect(() => {
    if (preview.error === 409) refresh()
  }, [preview.error, refresh])
  const impact = preview.error ? undefined : preview.data
  return (
    <Confirmation
      title="部分发布影响范围"
      busy={busy}
      cancel={cancel}
      action={
        impact && (
          <button className="primary" disabled={busy} onClick={() => publish(impact.confirmation)}>
            确认部分发布
          </button>
        )
      }
    >
      {error && <p role="alert">{error}</p>}
      <p>任务标识 {id}</p>
      {preview.error === 409 && <p role="alert">预览冲突，请检查最新任务和生效代次。</p>}
      <Notice resource={preview} />
      {impact && (
        <dl>
          <dt>将上线</dt>
          <dd>{impact.publish.join("、") || "无"}</dd>
          <dt>保留旧版</dt>
          <dd>{impact.retain.join("、") || "无"}</dd>
          <dt>排除首次失败</dt>
          <dd>{impact.exclude.join("、") || "无"}</dd>
        </dl>
      )}
    </Confirmation>
  )
}
