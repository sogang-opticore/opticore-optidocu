import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Layout } from './components/Layout'
import { IntakeDetailPage } from './pages/IntakeDetailPage'
import { IntakeListPage } from './pages/IntakeListPage'
import { IntakeNewPage } from './pages/IntakeNewPage'
import { LoginPage } from './pages/LoginPage'
import { QaPage } from './pages/QaPage'
import { ReviewPage } from './pages/review/ReviewPage'
import { SessionProvider } from './session'
import { useSession } from './sessionContext'

function Gate() {
  const { me, restoring } = useSession()
  if (restoring) return <p className="page muted">세션을 확인하는 중…</p>
  if (!me) return <LoginPage />
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<IntakeListPage />} />
        <Route path="rfqs/new" element={<IntakeNewPage />} />
        <Route path="rfqs/:id" element={<IntakeDetailPage />} />
        <Route path="rfqs/:id/review" element={<ReviewPage />} />
        <Route path="qa" element={<QaPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}

export default function App() {
  return (
    <SessionProvider>
      <BrowserRouter>
        <Gate />
      </BrowserRouter>
    </SessionProvider>
  )
}
