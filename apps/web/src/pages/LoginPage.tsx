import { useState, type FormEvent } from 'react'
import { ErrorBox } from '../components/ErrorBox'
import { useSession } from '../sessionContext'

export function LoginPage() {
  const { login } = useSession()
  const [apiToken, setApiToken] = useState('')
  const [actorKey, setActorKey] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await login({ apiToken: apiToken.trim(), actorKey: actorKey.trim() })
    } catch (reason) {
      setError(reason)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <form className="card login-card" onSubmit={submit}>
        <h1>OptiDocu</h1>
        <p className="muted">RFQ 검토 담당자 로그인</p>
        <label>
          API 토큰
          <input
            type="password"
            autoComplete="off"
            value={apiToken}
            onChange={(e) => setApiToken(e.target.value)}
            placeholder="서버에 토큰을 설정하지 않았으면 비워 두세요"
          />
        </label>
        <label>
          담당자 키
          <input
            type="password"
            autoComplete="off"
            required
            value={actorKey}
            onChange={(e) => setActorKey(e.target.value)}
          />
        </label>
        <ErrorBox error={error} />
        <button type="submit" disabled={busy || !actorKey.trim()}>
          {busy ? '확인 중…' : '로그인'}
        </button>
        <p className="hint">키는 이 브라우저 탭에만 보관되고 탭을 닫으면 지워집니다(시연용).</p>
      </form>
    </div>
  )
}
