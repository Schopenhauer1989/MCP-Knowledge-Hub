import { useState } from "react"
import { Sparkles } from "lucide-react"
import { Confirmation } from "./Confirmation"
import { useCandidateAction } from "./candidateAction"
import { useDisplay } from "./display"
import { Form } from "./Form"
import languages from "./languages.json"
import { Notice, RequestError, RequestMessage, useApi, useResource, type Schema } from "./resource"
import { Document } from "./Selection"

type Task = Schema["QuestionRequest"]
type Preview = Schema["QuestionPreview"]
type Report = Schema["QuestionReport"]
const path = "/candidate-generations"

export function GenerateQuestions() {
  const { t } = useDisplay()
  const action = useCandidateAction()
  const [open, toggle] = useState(false)
  return (
    <section aria-label={t("generate.title")}>
      <button disabled={action.busy} aria-expanded={open} onClick={() => toggle(!open)}>
        <Sparkles /> {t("generate.title")}
      </button>
      {open && <Materials action={action} />}
    </section>
  )
}

type Action = ReturnType<typeof useCandidateAction>
function Materials({ action }: { action: Action }) {
  const { t } = useDisplay()
  const docs = useResource<Schema["DocumentSummary"][]>("/documents")
  const collections = Array.from(new Set(docs.data?.map((d) => d.collection)))
  const [chosen, select] = useState("")
  const collection = chosen || collections[0]
  return (
    <>
      <Notice resource={docs} />
      {!docs.error &&
        docs.data &&
        (collection ? (
          <fieldset>
            <label>
              {t("playground.collection")}
              <select disabled={action.busy} value={collection} onChange={(event) => select(event.target.value)}>
                {collections.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </label>
            <Generation action={action} key={collection} docs={docs.data.filter((d) => d.collection === collection)} />
          </fieldset>
        ) : (
          <p>{t("playground.empty")}</p>
        ))}
    </>
  )
}

function Generation({ action, docs }: { action: Action; docs: Schema["DocumentSummary"][] }) {
  const { t, language } = useDisplay()
  const { post, busy, error } = action
  const [id, select] = useState(docs[0].document_id)
  const doc = docs.find((d) => d.document_id === id)!
  const [selections, choose] = useState<Task["selections"]>([])
  const [preview, show] = useState<{ plan: Preview; task: Task }>()
  const [job, setJob] = useState<string>()
  const [report, finish] = useState<Report>()
  function add(span?: Schema["TextRange"]) {
    choose([...selections, { document_id: doc.document_id, document_version_id: doc.document_version_id, span }])
  }
  return (
    <>
      <Form
        className="query"
        onSubmit={(event) => {
          event.preventDefault()
          const fields = new FormData(event.currentTarget)
          const task: Task = {
            allow_remote: false,
            collection: doc.collection,
            selections,
            language: fields.get("language") as Task["language"],
            kind: fields.get("kind") as Task["kind"],
            count: Number(fields.get("count")) || null,
          }
          setJob(undefined)
          finish(undefined)
          void post<Preview>(path, task, (plan) => show({ plan, task }))
        }}
      >
        <fieldset disabled={busy}>
          <div className="query-options">
            <label>
              {t("generate.language")}
              <select name="language" defaultValue={language}>
                {Object.entries(languages).map(([code, label]) => (
                  <option key={code} value={code}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("generate.kind")}
              <select name="kind">
                {["keyword", "paraphrase", "distinguish", "multi_evidence"].map((kind) => (
                  <option key={kind} value={kind}>
                    {t("generate." + kind)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("generate.count")}
              <input type="number" name="count" min={1} placeholder={t("evaluation.defaultLimit")} />
            </label>
          </div>
          <label>
            {t("review.document")}
            <select value={id} onChange={(event) => select(event.target.value)}>
              {docs.map((d) => (
                <option value={d.document_id} key={d.document_id}>
                  {d.source_key} · {d.document_id}
                </option>
              ))}
            </select>
          </label>
          <button type="button" onClick={() => add()}>
            {t("generate.all")}
          </button>
          <Document key={id} doc={doc} add={({ start, end }) => add({ start, end })} />
          {selections.map(({ document_id, span }, i) => (
            <div key={i}>
              <code>
                {docs.find((d) => d.document_id === document_id)?.source_key} ·{" "}
                {span ? "[" + span.start + ", " + span.end + ")" : t("generate.whole")}
              </code>{" "}
              <button type="button" onClick={() => choose(selections.filter((_, j) => j !== i))}>
                {t("feedback.remove")}
              </button>
            </div>
          ))}
          <div className="row">
            <span>{t("generate.notice")}</span>
            <button disabled={!selections.length}>{t("generate.preview")}</button>
          </div>
        </fieldset>
      </Form>
      {error && (
        <div role="alert">
          <RequestMessage error={error} />
          {error.code === "MODEL_UNAVAILABLE" && <p>{t("generate.unavailable")}</p>}
        </div>
      )}
      {preview && (
        <Plan
          plan={preview.plan}
          cancel={() => show(undefined)}
          start={(allow_remote) => {
            setJob(preview.plan.job_id)
            show(undefined)
            const task: Task = { ...preview.task, confirm: preview.plan.confirmation, allow_remote }
            void post<Report>(path, task, finish)
          }}
        />
      )}
      {report ? <Progress report={report} /> : job && <Running id={job} active={busy} />}
    </>
  )
}

function Plan({ plan, cancel, start }: { plan: Preview; cancel: () => void; start: (allow: boolean) => void }) {
  const { t, ms } = useDisplay()
  const [allow, check] = useState(false)
  return (
    <Confirmation
      title={t("generate.preview")}
      busy={false}
      cancel={cancel}
      action={
        <button disabled={plan.remote && !allow} onClick={() => start(allow)}>
          {t("generate.start")}
        </button>
      }
    >
      <p>
        <strong>
          {t(plan.remote ? "generate.external" : "generate.local")} · {plan.provider} · {plan.model} · {plan.revision}{" "}
          {plan.deployment}
        </strong>
      </p>
      <code>{plan.endpoint}</code>
      <p>
        {t("generate.calls", { total: plan.calls })} · {ms(plan.timeout_ms)} ·{" "}
        {t("generate.limit", { input: plan.input_tokens, output: plan.output_tokens })}
      </p>
      {plan.ranges.map((range, i) => (
        <code key={i}>
          {range.document_id} · {range.document_version_id} [{range.start}, {range.end})
        </code>
      ))}
      {plan.batches.map((batch, i) => (
        <div key={i}>
          <h3>
            {t("review.batch")} {i + 1} · {t("generate.count")} {batch.count}
          </h3>
          {batch.messages.map((message, j) => (
            <p key={j}>
              <strong>{message.role}</strong>
              <code className="prompt">{message.content}</code>
            </p>
          ))}
        </div>
      ))}
      {plan.output_schema && <code>{plan.output_schema}</code>}
      {plan.remote && (
        <label>
          <input type="checkbox" checked={allow} onChange={(event) => check(event.target.checked)} />{" "}
          {t("generate.remote")}
        </label>
      )}
    </Confirmation>
  )
}

function Progress({ report }: { report: Report }) {
  const { t, describe } = useDisplay()
  return (
    <div role="status">
      <strong>{t("generate.progress", { completed: report.completed, accepted: report.accepted })}</strong>
      <code>{report.job_id}</code>
      {report.rejected.map(({ batch, item, code }) => (
        <p key={batch + "-" + item}>
          {t("review.batch")} {batch} · #{item} · {describe("error", code)}
        </p>
      ))}
    </div>
  )
}

function Running({ id, active }: { id: string; active: boolean }) {
  const { t } = useDisplay()
  const api = useApi()
  const resource = path + "/" + encodeURIComponent(id)
  const progress = useResource<Report>(resource, active ? 800 : 0)
  const [stopping, stop] = useState(false)
  const [error, fail] = useState<RequestError>()
  async function cancel() {
    stop(true)
    fail(undefined)
    try {
      await api(resource, { method: "DELETE" })
    } catch (reason) {
      fail(RequestError.from(reason))
      stop(false)
    }
  }
  return (
    <>
      <Notice resource={progress} />
      {progress.data && !progress.error && <Progress report={progress.data} />}
      {active && (
        <button disabled={stopping} onClick={cancel}>
          {t("generate.stop")}
        </button>
      )}
      {error && (
        <div role="alert">
          <RequestMessage error={error} />
        </div>
      )}
    </>
  )
}
