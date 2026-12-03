import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { ChatbotPage } from './pages/ChatbotPage'
import { HistoryPage } from './pages/HistoryPage'
import { IntakeDetailPage } from './pages/IntakeDetailPage'
import { IntakeListPage } from './pages/IntakeListPage'
import { IntakeNewPage } from './pages/IntakeNewPage'
import { LoginPage } from './pages/LoginPage'
import { ReviewPage } from './pages/review/ReviewPage'
import { SessionProvider } from './session'
import { useSession } from './sessionContext'
import type { InitialSession } from './tabSession'

function Gate() {
  const { me, restoring } = useSession()
  if (restoring) return <p className="page muted">세션을 확인하는 중…</p>
  if (!me) return <LoginPage />
  return (
    <Routes>
      {/* The chatbot window opened beside an RFQ screen: no app navigation, just the conversation. */}
      <Route path="chatbot/window" element={<ChatbotPage popup />} />
      <Route element={<Layout />}>
        <Route index element={<IntakeListPage />} />
        <Route path="rfqs/new" element={<IntakeNewPage />} />
        <Route path="rfqs/:id" element={<IntakeDetailPage />} />
        <Route path="rfqs/:id/review" element={<ReviewPage />} />
        <Route path="history" element={<HistoryPage />} />
        <Route path="chatbot" element={<ChatbotPage />} />
        <Route path="qa" element={<Navigate to="/chatbot" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}

export default function App({ initialSession }: { initialSession: InitialSession }) {
  return (
    <SessionProvider initialSession={initialSession}>
      <BrowserRouter>
        <Gate />
      </BrowserRouter>
    </SessionProvider>
  )
}
