import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { applyCredentials, getJson } from '../api/client'
import { consumeTicket, restoreTab, revokeSsh, SSH_EXPIRED_NOTICE, writeStored } from '../tabSession'

let store: Map<string, string>
const fetch = vi.fn<typeof globalThis.fetch>()
const me = { actor: 'qa-person', scopes: [] }
const token = 'short-lived-test-session'

beforeEach(() => {
  store = new Map()
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => store.set(key, value),
    removeItem: (key: string) => store.delete(key),
  })
  vi.stubGlobal('window', new EventTarget())
  vi.stubGlobal('fetch', fetch.mockReset())
})
afterEach(() => { applyCredentials(null); vi.unstubAllGlobals() })

describe('SSH web login', () => {
  it('scrubs the ticket while preserving routing and ignores ordinary fragments', () => {
    const history = { state: null, replaceState: vi.fn() } as unknown as History
    const location = { hash: '#ssh-ticket=one-time-code', pathname: '/chatbot', search: '?rfq=test' }
    expect(consumeTicket(location, history)).toBe('one-time-code')
    expect(history.replaceState).toHaveBeenCalledWith(null, '', '/chatbot?rfq=test')
    expect(consumeTicket({ ...location, hash: '#citation-1' }, history)).toBeNull()
    expect(history.replaceState).toHaveBeenCalledTimes(1)
  })

  it('redeems once, checks the actor, and can restore in a refreshed tab or a copied popup', async () => {
    fetch.mockResolvedValueOnce(Response.json({ token }))
      .mockResolvedValueOnce(Response.json(me))
      .mockResolvedValueOnce(Response.json(me))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
    const bootstrap = restoreTab('one-use-secret')
    const [first, second] = await Promise.all([bootstrap, bootstrap])
    expect(first).toEqual(second)
    expect(first?.me).toEqual(me)
    expect(fetch.mock.calls[0]).toEqual(['/api/v1/ssh-session/redeem', expect.objectContaining({
      body: '{"ticket":"one-use-secret"}', mode: 'same-origin', redirect: 'error', referrerPolicy: 'strict-origin',
    })])
    const getMe = fetch.mock.calls[1]
    expect(getMe[0]).toBe('/api/v1/a-pipeline/me')
    const headers = new Headers(getMe[1]?.headers)
    expect(headers.get('Authorization')).toBe('Bearer ' + token)
    expect(headers.has('X-A-Actor-Key')).toBe(false)
    expect(getMe[1]).toMatchObject({ mode: 'same-origin', redirect: 'error' })
    expect([...store.values()].join('')).not.toContain('one-use-secret')
    const restored = await restoreTab(null)
    expect(restored).toEqual(first)
    expect(fetch.mock.calls.filter(([path]) => path === '/api/v1/ssh-session/redeem')).toHaveLength(1)
    if (!first?.credentials || !('sessionToken' in first.credentials)) throw new Error('missing SSH session')
    await revokeSsh(first.credentials)
    expect(fetch.mock.calls[3][0]).toBe('/api/v1/ssh-session/logout')
    expect(new Headers(fetch.mock.calls[3][1]?.headers).get('Authorization')).toBe('Bearer ' + token)
  })

  it('clears an old login if a fresh link is invalid', async () => {
    writeStored({ apiToken: 'legacy', actorKey: 'somebody-else' })
    fetch.mockResolvedValueOnce(new Response(null, { status: 401 }))
    const result = await restoreTab('expired')
    expect(result?.me).toBeNull()
    expect(result?.notice).toContain('접속 링크')
    expect(store.size).toBe(0)
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('notifies on expiry and removes an expired stored session', async () => {
    writeStored({ sessionToken: token, popupId: 'old' })
    const handler = vi.fn()
    window.addEventListener('optidocu:ssh-session-expired', handler)
    fetch.mockResolvedValueOnce(new Response(null, { status: 401 }))
    expect((await restoreTab(null))?.notice).toBe(SSH_EXPIRED_NOTICE)
    expect(handler).toHaveBeenCalledOnce()
    expect(store.size).toBe(0)
  })

  it('still sends both headers when an existing manual login is restored', async () => {
    writeStored({ apiToken: 'legacy-service', actorKey: 'old-key' })
    fetch.mockResolvedValueOnce(Response.json(me)).mockResolvedValueOnce(Response.json({}))
    expect((await restoreTab(null))?.me).toEqual(me)
    await getJson('/api/v1/qa/settings')
    const headers = new Headers(fetch.mock.calls[1][1]?.headers)
    expect(headers.get('Authorization')).toBe('Bearer legacy-service')
    expect(headers.get('X-A-Actor-Key')).toBe('old-key')
  })
})
