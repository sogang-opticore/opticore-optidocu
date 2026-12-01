import { createContext, useContext } from 'react'
import type { Credentials } from './api/client'
import type { Me } from './api/types'

export interface SessionValue {
  me: Me | null
  restoring: boolean
  notice: string | null
  sshPopupId: string | null
  login: (credentials: Credentials) => Promise<void>
  logout: () => void
}

export const SessionContext = createContext<SessionValue | null>(null)

export function useSession(): SessionValue {
  const value = useContext(SessionContext)
  if (!value) throw new Error('useSession outside SessionProvider')
  return value
}

/** The signed-in actor; only for pages rendered behind the login gate. */
export function useMe(): Me {
  const { me } = useSession()
  if (!me) throw new Error('useMe without a signed-in actor')
  return me
}
