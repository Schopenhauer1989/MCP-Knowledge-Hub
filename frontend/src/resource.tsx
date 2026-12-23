import { createContext, useCallback, useContext, useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import type { components, InterfaceVersion } from "./api"

const version: InterfaceVersion = "1"
export type Schema = components["schemas"]

export const Connection = createContext<{ workspace: string; disconnect: () => void } | null>(null)

export function useApi() {
  const connection = useContext(Connection)
  return useCallback(
    async (path: string, init: RequestInit) => {
      const headers = new Headers(init.headers)
      headers.set("X-Interface-Version", version)
      if (path === "/session") headers.set("X-Hub-Session", "1")
      else {
        if (!connection) throw Error("工作区未连接")
        headers.set("X-Workspace-Id", connection.workspace)
      }
      const response = await fetch("/api/v1" + path, { ...init, headers })
      if (response.status === 409) {
        const error = await response
          .clone()
          .json()
          .catch(() => null)
        if (["WORKSPACE_MISMATCH", "INTERFACE_MISMATCH"].includes(error?.code)) connection?.disconnect()
      }
      return response
    },
    [connection],
  )
}

interface Sample<T> {
  path: string
  data?: T
  error?: number
  updated?: Date
}

export function useResource<T>(path: string, interval = 0, terminal?: (data: T) => boolean) {
  const api = useApi()
  const [sample, setSample] = useState<Sample<T>>({ path })
  const [attempt, refresh] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    let pending = false
    let stopped = false
    async function load() {
      if (pending || (interval && document.visibilityState === "hidden")) return
      pending = true
      try {
        const response = await api(path, {
          signal: controller.signal,
        })
        if (!response.ok) throw response
        const data = await response.json()
        if (terminal?.(data)) {
          document.removeEventListener("visibilitychange", onVisibility)
          stopped = true
        }
        if (!controller.signal.aborted) setSample({ path, data, updated: new Date() })
      } catch (reason) {
        if (controller.signal.aborted) return
        const error = reason instanceof Response ? reason.status : 0
        setSample((last) => ({ ...(last.path === path ? last : { path }), error }))
      } finally {
        pending = false
        if (interval && !stopped && !controller.signal.aborted && document.visibilityState === "visible") {
          timer = window.setTimeout(load, interval)
        }
      }
    }
    function onVisibility() {
      window.clearTimeout(timer)
      void load()
    }
    if (interval) document.addEventListener("visibilitychange", onVisibility)
    void load()
    return () => {
      window.clearTimeout(timer)
      controller.abort()
      document.removeEventListener("visibilitychange", onVisibility)
    }
  }, [api, path, interval, attempt, terminal])
  const current = sample.path === path ? sample : { path }
  const retry = useCallback(() => refresh((n) => n + 1), [])
  return { ...current, retry }
}

export function Notice({ resource }: { resource: Sample<unknown> & { retry: () => void } }) {
  const { t, i18n } = useTranslation()
  const { error, updated, retry } = resource
  if (error == null) return updated ? null : <p role="status">{t("common.loading")}</p>
  return (
    <div role="alert">
      <span>
        {t("common.requestFailed", {
          error: error || t("common.networkError"),
          time: updated?.toLocaleString(i18n.language) ?? t("common.never"),
        })}
      </span>
      <button onClick={retry}>{t("common.retry")}</button>
    </div>
  )
}
