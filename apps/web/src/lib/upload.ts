// Early checks before upload. The server enforces the real limits (OPTIDOCU_MAX_* may differ);
// these defaults mirror backend/config.py and backend/formats.py.
export const ACCEPTED = ['.md', '.pdf', '.docx', '.xlsx', '.hwp', '.hwpx', '.svg', '.eml']
export const LIMITS = { fileBytes: 10 * 1024 * 1024, files: 20, totalBytes: 50 * 1024 * 1024 }

export interface FileLike {
  name: string
  size: number
}

const extension = (name: string) => {
  const dot = name.lastIndexOf('.')
  return dot < 0 ? '' : name.slice(dot).toLowerCase()
}

export function uploadProblems(rfq: FileLike | null, attachments: FileLike[], limits = LIMITS): string[] {
  const problems: string[] = []
  if (!rfq) problems.push('고객 요청 원문 파일을 선택하세요.')
  const files = rfq ? [rfq, ...attachments] : attachments
  for (const file of files) {
    if (!ACCEPTED.includes(extension(file.name)))
      problems.push(`${file.name}: 지원하지 않는 형식입니다 (${ACCEPTED.join(', ')}).`)
    if (file.size === 0) problems.push(`${file.name}: 빈 파일입니다.`)
    if (file.size > limits.fileBytes) problems.push(`${file.name}: 파일당 ${limits.fileBytes / 1024 / 1024}MB를 넘습니다.`)
  }
  if (files.length > limits.files) problems.push(`한 번에 ${limits.files}개까지 올릴 수 있습니다.`)
  const total = files.reduce((sum, file) => sum + file.size, 0)
  if (total > limits.totalBytes) problems.push(`전체 크기가 ${limits.totalBytes / 1024 / 1024}MB를 넘습니다.`)
  return problems
}
