import { useDisplay } from "./display"
import { useTranslation } from "react-i18next"
import { Form, FileInput } from "./Form"
import { finished, useSubmit } from "./jobs"
import { ArrowUpRight, CloudUpload, Files } from "lucide-react"
import { useEffect, useState } from "react"
import { Confirmation } from "./Confirmation"
import { Notice, type Schema, useResource } from "./resource"

type Job = Schema["Job"]
type Entry = Schema["JobDocument"]
const status = {
  queued: "jobs.queued",
  running: "ingestion.running",
  cancelled: "jobs.cancelled",
  failed: "jobs.failedStatus",
  succeeded: "jobs.succeeded",
  discarded: "ingestion.discarded",
  interrupted: "ingestion.interrupted",
  published: "ingestion.published",
  partial: "ingestion.partial",
  staged: "ingestion.staged",
  pending: "ingestion.pending",
  loaded: "ingestion.loaded",
  skipped: "ingestion.skipped",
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
  const { t } = useTranslation()
  const { busy, error, submit } = useSubmit("ingestion")
  return (
    <Form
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
        {t("jobs.target")}
        <input
          required
          name="target"
          list="collections"
          defaultValue={target}
          placeholder={t("ingestion.placeholder")}
        />
      </label>
      <datalist id="collections">
        {collections?.map((c) => (
          <option key={c.collection}>{c.collection}</option>
        ))}
      </datalist>
      <label>
        {t("ingestion.files")}
        <FileInput required multiple name="files" />
      </label>
      <button className="primary" disabled={busy}>
        <CloudUpload /> {busy ? t("ingestion.uploading") : t("ingestion.upload")}
      </button>
      {error && <div role="alert">{error}</div>}
    </Form>
  )
}

export function Ingestion() {
  const { t } = useTranslation()
  const id = location.hash.split("/")[2]
  return (
    <>
      <header>
        <h1>{t("navigation.ingestion")}</h1>
        <a href="#/documents">
          {t("ingestion.back")} <ArrowUpRight />
        </a>
      </header>
      {id ? (
        <Batch key={id} id={id} />
      ) : (
        <Form
          className="card upload"
          onSubmit={(e) => {
            e.preventDefault()
            location.hash = "#/ingestion/" + encodeURIComponent(String(new FormData(e.currentTarget).get("id")).trim())
          }}
        >
          <label>
            {t("jobs.id")}
            <input name="id" required />
          </label>
          <button>{t("jobs.view")}</button>
        </Form>
      )}
    </>
  )
}

function Batch({ id }: { id: string }) {
  const { t, describe, failure, number } = useDisplay()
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
      {job && resource.error == null && (
        <div className="ingestion">
          <section className="card">
            <div className="row">
              <h2>
                <Files />
                {batch?.collection_id ?? t("ingestion.job")}
              </h2>
              <span className="badge" data-status={job.status} data-enabled={job.status === "succeeded"}>
                {t(status[batch?.status ?? job.status])}
              </span>
            </div>
            <p>
              {t("jobs.id")} <code>{job.job_id}</code>
            </p>
            <div>
              {t("common.generation")} <code>{job.active_generation ?? t("common.none")}</code>
            </div>
            {batch && !["published", "partial"].includes(batch.status) && (
              <div>
                {t("ingestion.draft")} <code>{batch.generation}</code>
              </div>
            )}
            {job.superseded_by && (
              <p role="alert">
                {t("ingestion.superseded")}{" "}
                <a href={"#/ingestion/" + latest}>
                  {t("ingestion.latest")} {latest}
                </a>
              </p>
            )}
            {stale && !job.superseded_by && <p role="alert">{t("ingestion.stale")}</p>}
            {(job.error_code || batch?.error) && (
              <p role="alert">
                {job.error_code !== batch?.error?.code && describe("error", job.error_code)}{" "}
                {batch?.error && failure(batch.error)}
              </p>
            )}
            {progress && (
              <>
                <h3>{t("ingestion.recent")}</h3>
                <code>{progress.document_id}</code>
                <div className="ingest-stats">
                  <span>{t("common.chunkCount", { total: number(progress.chunks) })}</span>
                  <span>
                    {t("ingestion.hits")} {number(progress.cache_hits)}
                  </span>
                  <span>
                    {t("ingestion.encoded")} {number(progress.encoded)}
                  </span>
                  <span>
                    {t("ingestion.written")} {number(progress.written)}
                  </span>
                  {progress.status && (
                    <span>
                      {t(status[progress.status])} {describe("stage", progress.failure_stage)}{" "}
                      {describe("skip", progress.reason)}
                    </span>
                  )}
                </div>
              </>
            )}
            {!preview && error && <p role="alert">{error}</p>}
            <div className="job-actions">
              {!finished(job) && (
                <button disabled={busy} onClick={() => submit("/jobs/" + id + "/cancel")}>
                  {t("ingestion.cancel")}
                </button>
              )}
              {draft && (
                <button
                  className="primary"
                  disabled={busy}
                  onClick={() => submit("/jobs/" + id + "/retry", async () => ({}))}
                >
                  {t("ingestion.resume")}
                </button>
              )}
              {draft &&
                batch.documents.some((doc) => doc.status === "failed") &&
                batch.documents.some((doc) => doc.status === "staged") &&
                batch.documents.every((doc) => ["failed", "staged", "skipped"].includes(doc.status)) && (
                  <button disabled={busy} onClick={() => show(1)}>
                    {t("ingestion.preview")}
                  </button>
                )}
            </div>
            {unpublished && !stale && preview > 0 && (
              <Publish
                key={preview}
                id={latest}
                refresh={resource.retry}
                busy={busy}
                error={error || (conflict ? t("ingestion.conflict") : "")}
                cancel={() => show(0)}
                publish={(confirmation) => submit("/ingestions/" + latest + "/publish", async () => ({ confirmation }))}
              />
            )}
          </section>
          {batch && (
            <section className="card">
              <h2>
                {t("common.documents")} · {number(batch.documents.length)}
              </h2>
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
  const { t, describe, failure, number } = useDisplay()
  const [file, select] = useState<File>()
  return (
    <article className="job-file">
      <div className="row">
        <strong>{doc.source_key}</strong>
        <span className="badge" data-status={doc.status} data-enabled={doc.status === "published"}>
          {t(status[doc.status])}
        </span>
      </div>
      <div className="ingest-stats">
        <span>{t("ingestion.attempts", { total: number(doc.attempts ?? 1) })}</span>
        {describe("skip", doc.reason)}
        <a href={"#/traces/" + encodeURIComponent(doc.trace_id)}>
          {t("ingestion.trace")} <ArrowUpRight />
        </a>
      </div>
      {doc.error && <p role="alert">{failure(doc.error)}</p>}
      {repair && (
        <div className="repair">
          <label>
            {t("ingestion.repair")}
            <FileInput onChange={(e) => select(e.target.files?.[0])} />
          </label>
          <button disabled={busy || (!!file && file.name !== doc.source_key)} onClick={() => repair(file)}>
            {t("ingestion.retry")}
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
  const { t } = useTranslation()
  const preview = useResource<Schema["PartialPublication"]>("/ingestions/" + id + "/preview")
  useEffect(() => {
    if (preview.error?.status === 409) refresh()
  }, [preview.error?.status, refresh])
  const impact = preview.error != null ? undefined : preview.data
  return (
    <Confirmation
      title={t("ingestion.impact")}
      busy={busy}
      cancel={cancel}
      action={
        impact && (
          <button className="primary" disabled={busy} onClick={() => publish(impact.confirmation)}>
            {t("ingestion.confirm")}
          </button>
        )
      }
    >
      {error && <p role="alert">{error}</p>}
      <p>
        {t("jobs.id")} {id}
      </p>
      {preview.error?.status === 409 && <p role="alert">{t("ingestion.previewConflict")}</p>}
      <Notice resource={preview} />
      {impact && (
        <dl>
          <dt>{t("ingestion.publish")}</dt>
          <dd>{impact.publish.join(t("common.separator")) || t("common.none")}</dd>
          <dt>{t("ingestion.retain")}</dt>
          <dd>{impact.retain.join(t("common.separator")) || t("common.none")}</dd>
          <dt>{t("ingestion.exclude")}</dt>
          <dd>{impact.exclude.join(t("common.separator")) || t("common.none")}</dd>
        </dl>
      )}
    </Confirmation>
  )
}
