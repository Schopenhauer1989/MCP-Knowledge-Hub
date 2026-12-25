import { useDisplay } from "./display"
import { useState } from "react"
import { RequestError, useApi, type Schema } from "./resource"

export const jobStatuses = {
  queued: "jobs.queued",
  failed: "jobs.failedStatus",
  cancelled: "jobs.cancelled",
  succeeded: "jobs.succeeded",
}

export function useSubmit(section: "evaluation" | "ingestion", refresh?: () => void, conflict?: () => void) {
  const api = useApi()
  const { t, describe } = useDisplay()
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<RequestError | "file">()
  function message({ status, code }: RequestError) {
    if (!status) return t("common.networkError")
    if (status === 409) return t("jobs.conflict") + " " + (code ?? "")
    if (status === 413) return t("codes.error.UPLOAD_TOO_LARGE") + " " + (code ?? "")
    return t("jobs.failed", { status }) + " " + describe("error", code)
  }
  const error = failure === "file" ? t("jobs.fileError") : failure ? message(failure) : ""
  async function submit(
    path: string,
    prepare?: () => Promise<
      | Schema["Import"]
      | Schema["Retry"]
      | Schema["Publish"]
      | Schema["EvaluationRequest"]
      | Schema["PersonalEvaluation"]
    >,
  ) {
    setBusy(true)
    setFailure(undefined)
    try {
      const body = await prepare?.().catch(() => null)
      if (body === null) {
        setFailure("file")
        return
      }
      const response = await api(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
      const { job_id }: Schema["Submitted"] = await response.json()
      const query = section === "evaluation" ? location.hash.split("?")[1] : ""
      const next = "#/" + section + "/" + encodeURIComponent(job_id) + (query ? "?" + query : "")
      if (next === location.hash) refresh?.()
      else location.hash = next
    } catch (reason) {
      const error = RequestError.from(reason)
      setFailure(error)
      if (error.status === 409) {
        conflict?.()
        refresh?.()
      }
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, submit }
}

export function finished(job: Schema["Job"]) {
  return job.status !== "queued" && job.status !== "running"
}
