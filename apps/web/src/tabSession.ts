import { ApiError, applyCredentials, authHeaders, sameOriginRequest, type SshCredentials, type TabCredentials } from './api/client'
import { getMe } from './api/endpoints'
import type { Me } from './api/types'

const STORAGE_KEY = 'optidocu.credentials'
export const SSH_EXPIRED_NOTICE = 'SSH 웹 세션이 만료되었습니다. 터미널에서 접속 명령을 다시 실행해 주세요.'

export function consumeTicket(location: Pick<Location, 'hash' | 'pathname' | 'search'>, history: History): string | null {
  const ticket = new URLSearchParams(location.hash.slice(1)).get('ssh-ticket')
  if (ticket !== null) history.replaceState(history.state, '', location.pathname + location.search)
  return ticket
}

function readStored(): TabCredentials | null {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    const item = JSON.parse(raw)
    if (typeof item?.sessionToken === 'string' && typeof item.popupId === 'string') return item
    if (typeof item?.apiToken === 'string' && typeof item.actorKey === 'string') return item
  } catch {
    // Private browsing can block tab storage.
  }
  return null
}

export function writeStored(value: TabCredentials | null) {
  try {
    if (value) sessionStorage.setItem(STORAGE_KEY, JSON.stringify(value))
    else sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    // Keep the current login in memory when tab storage is blocked.
  }
}

export async function revokeSsh(credentials: SshCredentials) {
  const response = await sameOriginRequest('/api/v1/ssh-session/logout', { method: 'POST', headers: authHeaders(credentials), keepalive: true })
  if (!response.ok && response.status !== 401) throw new Error('SSH 세션 종료 요청에 실패했습니다.')
}

async function redeemTicket(ticket: string): Promise<SshCredentials> {
  const res = await sameOriginRequest('/api/v1/ssh-session/redeem', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ticket }),
  })
  if (!res.ok) throw new Error('SSH 접속 링크가 만료되었거나 사용할 수 없습니다. 터미널에서 접속 명령을 다시 실행해 주세요.')
  const data = await res.json()
  if (typeof data.token !== 'string' || !data.token) throw new Error('서버의 SSH 세션 응답을 확인할 수 없습니다.')
  return { sessionToken: data.token, popupId: crypto.randomUUID() }
}

interface RestoredSession {
  me: Me | null
  credentials: TabCredentials | null
  notice: string | null
}

export type InitialSession = Promise<RestoredSession> | null

export function restoreTab(ticket: string | null): InitialSession {
  const stored = readStored()
  if (ticket === null && !stored) return null
  if (ticket !== null) writeStored(null)

  async function restore(): Promise<RestoredSession> {
    try {
      const active = ticket === null ? stored! : await redeemTicket(ticket)
      applyCredentials(active)
      const me = await getMe()
      writeStored(active)
      return { me, credentials: active, notice: null }
    } catch (error) {
      applyCredentials(null)
      writeStored(null)
      let notice = null
      if (ticket !== null || (stored && 'sessionToken' in stored)) {
        notice = error instanceof ApiError && error.status === 401
          ? SSH_EXPIRED_NOTICE
          : error instanceof Error && !(error instanceof TypeError)
            ? error.message : 'SSH 연결 상태를 확인한 뒤 터미널에서 접속 명령을 다시 실행해 주세요.'
      }
      return { me: null, credentials: null, notice }
    }
  }
  return restore()
}
