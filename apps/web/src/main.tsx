import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { consumeTicket, restoreTab } from './tabSession'

// Scrub the address before rendering. StrictMode can mount components twice, but a ticket is single-use.
const initialSession = restoreTab(consumeTicket(window.location, window.history))

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App initialSession={initialSession} />
  </StrictMode>,
)
