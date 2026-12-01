import { useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import { ErrorBox } from '../components/ErrorBox'
import { useSession } from '../sessionContext'

// Say which of the two values was refused, so a failed login points at the field to fix.
const LOGIN_ERRORS: Record<string, string> = {
  unauthorized: 'API 토큰이 맞지 않습니다. 서버에 설정한 OPTIDOCU_API_TOKEN 값을 넣으세요(설정하지 않은 서버면 비워 둡니다).',
  actor_unauthorized: '등록되지 않은 담당자 키입니다. 조직 설정(OPTIDOCU_A_DIRECTORY)에 해시로 등록한 키인지 확인하세요.',
  directory_missing: '서버에 조직 설정(OPTIDOCU_A_DIRECTORY)이 없습니다. 백엔드 설정을 확인하세요.',
  directory_invalid: '서버의 조직 설정 파일을 읽을 수 없습니다. 백엔드 설정을 확인하세요.',
}

function loginError(reason: unknown): unknown {
  if (reason instanceof ApiError && LOGIN_ERRORS[reason.code])
    return new ApiError(reason.status, reason.code, LOGIN_ERRORS[reason.code], reason.stage)
  return reason
}

export function LoginPage() {
  const { login, notice } = useSession()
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
      setError(loginError(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login">
      <form className="card login-card" onSubmit={submit}>
        <h1>OptiDocu</h1>
        <p className="muted">RFQ 검토 담당자 로그인</p>
        {notice && <p role="status">{notice}</p>}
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
