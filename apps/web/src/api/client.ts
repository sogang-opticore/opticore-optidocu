// One place for the two credential headers and the backend error envelope
// {"error": {"code", "stage", "message"}}.

export interface Credentials {
  apiToken: string // OPTIDOCU_API_TOKEN of the server; empty when the server has none
  actorKey: string // personal key checked against the A pipeline directory
}

export interface SshCredentials {
  sessionToken: string
  popupId: string
}

export type TabCredentials = Credentials | SshCredentials
export const SSH_SESSION_EXPIRED = 'optidocu:ssh-session-expired'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly stage: string | null

  constructor(status: number, code: string, message: string, stage: string | null = null) {
    super(message)
    this.status = status
    this.code = code
    this.stage = stage
  }
}

// Empty means the same origin (the Vite proxy in development).
const BASE: string = import.meta.env.VITE_API_BASE ?? ''

let credentials: TabCredentials | null = null

export function applyCredentials(next: TabCredentials | null) {
  credentials = next
}

export function authHeaders(current: TabCredentials | null, extra?: HeadersInit): Headers {
  const headers = new Headers(extra)
  if (current && 'sessionToken' in current) {
    headers.set('Authorization', `Bearer ${current.sessionToken}`)
    return headers
  }
  if (current?.apiToken) headers.set('Authorization', `Bearer ${current.apiToken}`)
  if (current?.actorKey) headers.set('X-A-Actor-Key', current.actorKey)
  return headers
}

export async function toApiError(response: Response): Promise<ApiError> {
  let body: unknown = null
  try {
    body = await response.json()
  } catch {
    // Not JSON: a proxy page or an empty body.
  }
  const error = (body as { error?: { code?: string; message?: string; stage?: string | null } } | null)?.error
  // A gateway status without the backend's envelope means the dev proxy (or a reverse proxy) found no backend.
  if (!error && [502, 503, 504].includes(response.status))
    return new ApiError(
      response.status,
      'backend_unreachable',
      `백엔드 서버에 연결하지 못했습니다(HTTP ${response.status}). 백엔드가 실행 중인지 확인하세요.`,
    )
  return new ApiError(
    response.status,
    error?.code ?? 'http_error',
    error?.message ?? `요청이 실패했습니다 (HTTP ${response.status}).`,
    error?.stage ?? null,
  )
}

// SSH credentials belong only to the web origin, even if a legacy API base is configured.
export function sameOriginRequest(path: string, init: RequestInit): Promise<Response> {
  return fetch(path, { ...init, mode: 'same-origin', redirect: 'error', credentials: 'omit', referrerPolicy: 'strict-origin', cache: 'no-store' })
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const current = credentials
  let response: Response
  try {
    const request = { ...init, headers: authHeaders(current, init.headers) }
    response = current && 'sessionToken' in current
      ? await sameOriginRequest(path, request)
      : await fetch(BASE + path, request)
  } catch {
    throw new ApiError(0, 'network_error', '서버에 연결할 수 없습니다. 백엔드가 실행 중인지 확인하세요.')
  }
  if (!response.ok) {
    if (response.status === 401 && current === credentials && current && 'sessionToken' in current) {
      window.dispatchEvent(new Event(SSH_SESSION_EXPIRED))
    }
    throw await toApiError(response)
  }
  return response
}

export async function getJson<T>(path: string): Promise<T> {
  return (await send(path)).json() as Promise<T>
}

export async function postJson<T>(path: string, body: unknown): Promise<T> {
  const response = await send(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return response.json() as Promise<T>
}

export async function patchJson<T>(path: string, body: unknown): Promise<T> {
  const response = await send(path, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return response.json() as Promise<T>
}

export async function postForm<T>(path: string, form: FormData): Promise<T> {
  return (await send(path, { method: 'POST', body: form })).json() as Promise<T>
}

export async function getBlob(path: string): Promise<Blob> {
  return (await send(path)).blob()
}

/** The file name of `attachment; filename="…"` (or RFC 5987 `filename*=UTF-8''…`), else null. */
export function filenameFrom(disposition: string | null): string | null {
  if (!disposition) return null
  const encoded = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(disposition)
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1].trim())
    } catch {
      // Fall back to the plain name.
    }
  }
  const plain = /filename\s*=\s*"([^"]*)"|filename\s*=\s*([^;]+)/i.exec(disposition)
  const name = (plain?.[1] ?? plain?.[2] ?? '').trim()
  return name || null
}

/** A file download with the name the server gave it. */
export async function getFile(path: string): Promise<{ blob: Blob; filename: string | null }> {
  const response = await send(path)
  return { blob: await response.blob(), filename: filenameFrom(response.headers.get('Content-Disposition')) }
}
