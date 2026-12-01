// The CHATBOT can live in its own window beside an RFQ's documents or assignment screen.
// window.open keeps the same origin, so the tab's login (sessionStorage) is copied into the new window.

export const CHATBOT_WINDOW = 'optidocu-chatbot'
const CONTEXT = 'optidocu-chatbot-context'

export const chatbotUrl = (rfqId?: string | null) => `/chatbot/window${rfqId ? `?rfq=${encodeURIComponent(rfqId)}` : ''}`

/** The RFQ an incoming message asks the chatbot window to use; null when the message is not ours. */
export function contextFrom(event: Pick<MessageEvent, 'origin' | 'data'>, origin: string): { rfqId: string } | null {
  const data = event.data as { type?: string; rfqId?: unknown } | null
  if (event.origin !== origin || data?.type !== CONTEXT) return null
  return { rfqId: typeof data.rfqId === 'string' ? data.rfqId : '' }
}

/**
 * Open the chatbot window, or bring it forward and switch its RFQ without losing the conversation.
 * Returns false when the browser blocked the window.
 */
export function openChatbotWindow(rfqId?: string | null, sshPopupId?: string | null): boolean {
  // An empty URL finds the open chatbot window by name without reloading it, even after this page reloaded;
  // when there is none it opens a blank window, which is then sent to the chatbot.
  const name = sshPopupId ? `${CHATBOT_WINDOW}-${sshPopupId}` : CHATBOT_WINDOW
  const win = window.open('', name, 'popup,width=1180,height=860')
  if (!win) return false
  let blank: boolean
  try {
    blank = win.location.href === 'about:blank'
  } catch {
    blank = false // navigated to another origin: leave it alone
  }
  if (blank) win.location.href = chatbotUrl(rfqId)
  else win.postMessage({ type: CONTEXT, rfqId: rfqId ?? '' }, window.location.origin)
  win.focus()
  return true
}
