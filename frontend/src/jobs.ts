import { useTranslation } from "react-i18next"
import { useState } from "react"
import { useApi, type Schema } from "./resource"

export function useSubmit(section: "evaluation" | "ingestion", refresh?: () => void, conflict?: () => void) {
  const api = useApi()
  const { t } = useTranslation()
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<number>()
  const error =
    status == null
      ? ""
      : status === 409
        ? t("jobs.conflict")
        : status === 413
          ? t("jobs.tooLarge")
          : status
            ? t("jobs.failed", { status })
            : t("jobs.fileError")
  async function submit(
    path: string,
    prepare?: () => Promise<Schema["Import"] | Schema["Retry"] | Schema["Publish"] | Schema["EvaluationRequest"]>,
  ) {
    setBusy(true)
    setStatus(undefined)
    try {
      const body = await prepare?.()
      const response = await api(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
      if (!response.ok) throw response
      const { job_id }: Schema["Submitted"] = await response.json()
      const query = section === "evaluation" ? location.hash.split("?")[1] : ""
      const next = "#/" + section + "/" + encodeURIComponent(job_id) + (query ? "?" + query : "")
      if (next === location.hash) refresh?.()
      else location.hash = next
    } catch (reason) {
      const status = reason instanceof Response ? reason.status : 0
      setStatus(status)
      if (status === 409) {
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
