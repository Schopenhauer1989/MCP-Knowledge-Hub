import { createContext, useContext, useState } from "react"
import { RequestError, useApi } from "./resource"

export const StaleReview = createContext<((error: RequestError) => void) | null>(null)

export function useStaleReview(refresh: () => void) {
  const [stale, setStale] = useState<RequestError>()
  function invalidate(error: RequestError) {
    setStale(error)
    refresh()
  }
  return { stale, invalidate, clear: () => setStale(undefined) }
}

export function useCandidateAction() {
  const api = useApi()
  const stale = useContext(StaleReview)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<RequestError>()
  async function post<T>(path: string, body: unknown, done: (result: T) => void) {
    setBusy(true)
    setError(undefined)
    try {
      const response = await api(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      })
      done(await response.json())
    } catch (reason) {
      const failure = RequestError.from(reason)
      if (stale && (failure.status === 404 || failure.status === 409)) stale(failure)
      else setError(failure)
    } finally {
      setBusy(false)
    }
  }
  return { post, busy, error }
}
