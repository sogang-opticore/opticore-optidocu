import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { applyCredentials, SSH_SESSION_EXPIRED, type Credentials, type TabCredentials } from './api/client'
import { getMe } from './api/endpoints'
import type { Me } from './api/types'
import { SessionContext } from './sessionContext'
import { revokeSsh, SSH_EXPIRED_NOTICE, writeStored, type InitialSession } from './tabSession'

export function SessionProvider({ children, initialSession }: { children: ReactNode; initialSession: InitialSession }) {
  const [me, setMe] = useState<Me | null>(null)
  const [active, setActive] = useState<TabCredentials | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [restoring, setRestoring] = useState(initialSession !== null)

  const clear = useCallback(() => {
    applyCredentials(null)
    writeStored(null)
    setActive(null)
    setMe(null)
  }, [])

  const login = useCallback(async (credentials: Credentials) => {
    setNotice(null)
    applyCredentials(credentials)
    try {
      const who = await getMe()
      writeStored(credentials)
      setActive(credentials)
      setMe(who)
    } catch (error) {
      clear()
      throw error
    }
  }, [clear])

  const logout = useCallback(() => {
    clear()
    setNotice(null)
    if (active && 'sessionToken' in active) {
      void revokeSsh(active).catch(() => setNotice('이 탭에서 로그아웃했습니다. SSH 연결이 끊겨 서버 세션 종료를 확인하지 못했습니다.'))
    }
  }, [active, clear])

  useEffect(() => {
    let mounted = true
    initialSession?.then((result) => {
      if (!mounted) return
      setMe(result.me)
      setActive(result.credentials)
      setNotice(result.notice)
      setRestoring(false)
    })
    const expired = () => { clear(); setNotice(SSH_EXPIRED_NOTICE) }
    window.addEventListener(SSH_SESSION_EXPIRED, expired)
    return () => {
      mounted = false
      window.removeEventListener(SSH_SESSION_EXPIRED, expired)
    }
  }, [initialSession, clear])

  const sshPopupId = active && 'sessionToken' in active ? active.popupId : null
  return <SessionContext.Provider value={{ me, restoring, notice, sshPopupId, login, logout }}>{children}</SessionContext.Provider>
}
