import { type ReactNode, createContext, useCallback, useContext, useEffect, useState } from "react"
import { useDisplay } from "./display"
import type { components, InterfaceVersion } from "./api"

const version: InterfaceVersion = "1"
export type Schema = components["schemas"]

export class RequestError extends Error {
  constructor(
    readonly status: number,
    readonly code?: string,
  ) {
    super(code)
  }

  static from(reason: unknown) {
    return reason instanceof RequestError ? reason : new RequestError(0)
  }
}

export const Connection = createContext<{ workspace: string; disconnect: (code: string) => void } | null>(null)

const Denied = createContext<((error: RequestError) => void) | null>(null)

export function AccessBoundary({ children }: { children: ReactNode }) {
  const [error, deny] = useState<RequestError>()
  return error ? (
    <Notice resource={{ path: "", error, retry: () => deny(undefined) }} />
  ) : (
    <Denied value={deny}>{children}</Denied>
  )
}

export function useApi() {
  const deny = useContext(Denied)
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
      if (!response.ok) {
        const body = await response.json().catch(() => null)
        const code = typeof body?.code === "string" ? body.code : undefined
        if (response.status === 409 && (code === "WORKSPACE_MISMATCH" || code === "INTERFACE_MISMATCH"))
          connection?.disconnect(code)
        const error = new RequestError(response.status, code)
        if (response.status === 403) deny?.(error)
        throw error
      }
      return response
    },
    [connection, deny],
  )
}

interface Sample<T> {
  path: string
  data?: T
  error?: RequestError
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
        const data = await response.json()
        if (terminal?.(data)) {
          document.removeEventListener("visibilitychange", onVisibility)
          stopped = true
        }
        if (!controller.signal.aborted) setSample({ path, data, updated: new Date() })
      } catch (reason) {
        if (controller.signal.aborted) return
        const error = RequestError.from(reason)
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

export function RequestMessage({ error, updated }: { error: RequestError; updated?: Date }) {
  const { t, describe, date } = useDisplay()
  return (
    <span>
      {t("common.requestFailed", {
        error: error.status || t("common.networkError"),
        time: updated ? date(updated) : t("common.never"),
      })}
      {error.code && " · " + describe("error", error.code)}
    </span>
  )
}

export function Notice({ resource }: { resource: Sample<unknown> & { retry: () => void } }) {
  const { t } = useDisplay()
  const { error, updated, retry } = resource
  if (error == null) return updated ? null : <p role="status">{t("common.loading")}</p>
  return (
    <div role="alert">
      <RequestMessage error={error} updated={updated} />
      <button type="button" onClick={retry}>
        {t("common.retry")}
      </button>
    </div>
  )
}
