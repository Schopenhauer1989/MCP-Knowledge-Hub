import type { InterfaceVersion } from "./api"
import { useEffect, useState } from "react"
import type { components } from "./api"

const version: InterfaceVersion = "1"
export type Schema = components["schemas"]

interface Sample<T> {
  path: string
  data?: T
  error?: number
  updated?: Date
}

export function useResource<T>(path: string, interval = 0, terminal?: (data: T) => boolean) {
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
        const response = await fetch("/api/v1" + path, {
          headers: { "X-Interface-Version": version, ...(path === "/session" ? { "X-Hub-Session": "1" } : {}) },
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
  }, [path, interval, attempt, terminal])
  const current = sample.path === path ? sample : { path }
  return { ...current, retry: () => refresh((n) => n + 1) }
}

export function Notice({ resource }: { resource: Sample<unknown> & { retry: () => void } }) {
  const { error, updated, retry } = resource
  if (error == null) return updated ? null : <p role="status">加载中…</p>
  return (
    <div role="alert">
      <span>
        请求失败 {error || "网络错误"} · 上次成功 {updated?.toLocaleString("zh-CN") ?? "暂无"}
      </span>
      <button onClick={retry}>重试</button>
    </div>
  )
}
