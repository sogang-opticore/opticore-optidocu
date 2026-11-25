import { useCallback, useEffect, useEffectEvent, useState, type ReactNode } from 'react'
import { applyCredentials, type Credentials } from './api/client'
import { getMe } from './api/endpoints'
import type { Me } from './api/types'
import { SessionContext } from './sessionContext'

// Demo-only storage: the keys live in this browser tab and disappear when it closes.
const STORAGE_KEY = 'optidocu.credentials'

function readStored(): Credentials | null {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    return raw ? (JSON.parse(raw) as Credentials) : null
  } catch {
    return null
  }
}

function writeStored(value: Credentials | null) {
  try {
    if (value) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(value))
    else sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    // Storage blocked: the session lasts until reload.
  }
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [stored] = useState(readStored)
  const [me, setMe] = useState<Me | null>(null)
  const [restoring, setRestoring] = useState(stored !== null)

  const login = useCallback(async (credentials: Credentials) => {
    applyCredentials(credentials)
    try {
      const who = await getMe()
      writeStored(credentials)
      setMe(who)
    } catch (error) {
      applyCredentials(null)
      throw error
    }
  }, [])

  const logout = useCallback(() => {
    applyCredentials(null)
    writeStored(null)
    setMe(null)
  }, [])

  // Restore a tab's earlier login once; a rejected key sends the user back to the login form.
  const restore = useEffectEvent((credentials: Credentials) => login(credentials).catch(() => writeStored(null)))

  useEffect(() => {
    // State changes only after the awaited /me call; the rule cannot follow the effect event.
    // oxlint-disable-next-line react/set-state-in-effect
    if (stored) restore(stored).then(() => setRestoring(false))
  }, [stored])

  return <SessionContext.Provider value={{ me, restoring, login, logout }}>{children}</SessionContext.Provider>
}
