import { useState } from "react"
import { useApi, type Schema } from "./resource"

export function useSubmit(section: "evaluation" | "ingestion", refresh?: () => void, conflict?: () => void) {
  const api = useApi()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  async function submit(
    path: string,
    prepare?: () => Promise<Schema["Import"] | Schema["Retry"] | Schema["Publish"] | Schema["EvaluationRequest"]>,
  ) {
    setBusy(true)
    setError("")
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
      if (reason instanceof Response && reason.status === 409) {
        setError("版本冲突，请重新核对影响范围")
        conflict?.()
        refresh?.()
      } else if (reason instanceof Response && reason.status === 413) {
        setError("请求过大，请缩小文件或分批上传")
      } else setError(reason instanceof Response ? "提交失败 " + reason.status : "读取或上传失败，请检查文件及连接")
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, submit }
}

export function finished(job: Schema["Job"]) {
  return job.status !== "queued" && job.status !== "running"
}
