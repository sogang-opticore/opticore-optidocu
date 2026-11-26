import { ApiError } from '../api/client'

function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return '알 수 없는 오류가 발생했습니다.'
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  if (!error) return null
  const code = error instanceof ApiError ? error.code : null
  return (
    <div className="notice notice-error" role="alert">
      <span>{errorText(error)}</span>
      {code && <code className="muted">{code}</code>}
      {onRetry && (
        <button type="button" className="button-small" onClick={onRetry}>
          다시 시도
        </button>
      )}
    </div>
  )
}
