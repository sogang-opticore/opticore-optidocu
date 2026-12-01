import { NavLink, Outlet, useMatch } from 'react-router-dom'
import { openChatbotWindow } from '../lib/chatbot'
import { isOwner, roleSummary } from '../lib/format'
import { useMe, useSession } from '../sessionContext'

export function Layout() {
  const me = useMe()
  const { logout, sshPopupId } = useSession()
  // On an RFQ's pages the chatbot window opens with that RFQ chosen.
  const onRfq = useMatch('/rfqs/:id/*')?.params.id
  const rfqId = onRfq && onRfq !== 'new' ? onRfq : null
  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-inner">
          <span className="brand">OptiDocu</span>
          <nav className="nav">
            <NavLink to="/" end>
              RFQ 목록
            </NavLink>
            {isOwner(me) && <NavLink to="/rfqs/new">새 RFQ 접수</NavLink>}
            <NavLink to="/chatbot">CHATBOT</NavLink>
            <button
              type="button"
              className="button-small button-ghost"
              onClick={() => openChatbotWindow(rfqId, sshPopupId)}
              title={rfqId ? '이 RFQ를 고른 채 CHATBOT을 새 창으로 엽니다' : 'CHATBOT을 새 창으로 엽니다'}
            >
              ↗ 새 창
            </button>
          </nav>
          <div className="who">
            <strong>{me.actor}</strong>
            <span className="muted">{roleSummary(me)}</span>
            <button type="button" className="button-small button-ghost" onClick={logout}>
              로그아웃
            </button>
          </div>
        </div>
      </header>
      <main className="page">
        <Outlet />
      </main>
    </div>
  )
}
