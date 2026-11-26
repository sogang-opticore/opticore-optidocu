import { describe, expect, it } from 'vitest'
import { chatbotUrl, contextFrom } from './chatbot'

describe('chatbot window', () => {
  it('opens with the RFQ the user is looking at', () => {
    expect(chatbotUrl()).toBe('/chatbot/window')
    expect(chatbotUrl('394b5e85-01a9')).toBe('/chatbot/window?rfq=394b5e85-01a9')
  })

  it('accepts an RFQ switch only from this app', () => {
    const origin = 'http://localhost:5173'
    const message = { type: 'optidocu-chatbot-context', rfqId: 'abc' }
    expect(contextFrom({ origin, data: message }, origin)).toEqual({ rfqId: 'abc' })
    expect(contextFrom({ origin, data: { ...message, rfqId: undefined } }, origin)).toEqual({ rfqId: '' })
    expect(contextFrom({ origin: 'https://evil.example', data: message }, origin)).toBeNull()
    expect(contextFrom({ origin, data: { type: 'other' } }, origin)).toBeNull()
    expect(contextFrom({ origin, data: null }, origin)).toBeNull()
  })
})
