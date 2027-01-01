// Talking to our own backend. The session is an HttpOnly cookie, so there is no token here.
import { useCallback, useEffect, useRef, useState } from 'react'

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

export async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { 'content-type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, 'The service cannot be reached. Trying again.')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : 'The service is restarting. Trying again.'
    throw new ApiError(response.status, detail)
  }
  return data as T
}

/** Load now and then every two seconds. Old data stays visible while the service restarts. */
export function usePoll<T>(path: string, every = 2000) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const current = useRef(path)

  const load = useCallback(async () => {
    try {
      const fresh = await api<T>(path)
      if (current.current !== path) return
      setData(fresh)
      setError(null)
    } catch (problem) {
      if (current.current === path) setError(problem as ApiError)
    }
  }, [path])

  useEffect(() => {
    current.current = path
    setData(null)
    load()
    const timer = setInterval(() => document.visibilityState === 'visible' && load(), every)
    return () => clearInterval(timer)
  }, [path, every, load])

  return { data, error, reload: load }
}
