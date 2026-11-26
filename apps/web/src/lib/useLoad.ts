import { useEffect, useEffectEvent, useState } from 'react'

export interface Load<T> {
  data: T | undefined
  error: unknown
  loading: boolean
  reload: () => void
}

interface Settled<T> {
  key: string
  token: string
  data?: T
  error: unknown
}

/**
 * Run an async read whenever `key` changes or `reload` is called.
 * The last data of the same key stays visible while it reloads.
 */
export function useLoad<T>(read: () => Promise<T>, key: string): Load<T> {
  const [tick, setTick] = useState(0)
  const [settled, setSettled] = useState<Settled<T>>({ key: '', token: '', error: null })
  const token = `${key}#${tick}`
  const run = useEffectEvent(read)

  useEffect(() => {
    let live = true
    run().then(
      (data) => live && setSettled({ key, token, data, error: null }),
      (error: unknown) =>
        live && setSettled((last) => ({ key, token, data: last.key === key ? last.data : undefined, error })),
    )
    return () => {
      live = false
    }
  }, [key, token])

  const current = settled.token === token
  return {
    data: settled.key === key ? settled.data : undefined,
    error: current ? settled.error : null,
    loading: !current,
    reload: () => setTick((n) => n + 1),
  }
}
