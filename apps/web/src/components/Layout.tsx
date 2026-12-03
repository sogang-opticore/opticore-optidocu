import { Link, NavLink, Outlet, useLocation, useMatch } from 'react-router-dom'
import { openChatbotWindow } from '../lib/chatbot'
import { isOwner, roleSummary } from '../lib/format'
import { useMe, useSession } from '../sessionContext'
import { Icon } from './Icon'

// The menu is a top bar only (meeting of 11/30): no side bar and no option for one.
export function Layout() {
  const me = useMe()
  const { logout, sshPopupId } = useSession()
  const { pathname, search } = useLocation()
  // On an RFQ's pages the chatbot window opens with that RFQ chosen.
  const onRfq = useMatch('/rfqs/:id/*')?.params.id
  const rfqId = onRfq && onRfq !== 'new' ? onRfq : null
  // Screens with a document beside them use the whole width.
  const wide = pathname.startsWith('/chatbot') || (pathname === '/history' && new URLSearchParams(search).has('open'))
  return (
    <div className="app">
      <header className="topbar">
        <div className="topbar-inner">
          <Link to="/" className="brand">
            <span className="brand-mark" aria-hidden="true" />
            OptiDocu
          </Link>
          <nav className="nav" aria-label="주 메뉴">
            <NavLink to="/" end>
              <Icon name="list" />
              RFQ 목록
            </NavLink>
            <NavLink to="/history">
              <Icon name="db" />
              과거 이력
            </NavLink>
            <NavLink to="/chatbot">
              <Icon name="chat" />
              챗봇
            </NavLink>
            {isOwner(me) && (
              <NavLink to="/rfqs/new">
                <Icon name="plus" />새 RFQ 접수
              </NavLink>
            )}
          </nav>
          <div className="who">
            <button
              type="button"
              className="button-small button-ghost"
              onClick={() => openChatbotWindow(rfqId, sshPopupId)}
              aria-label="챗봇 새 창"
              title={rfqId ? '이 RFQ를 고른 채 챗봇을 새 창으로 엽니다' : '챗봇을 새 창으로 엽니다'}
            >
              <Icon name="out" />
              <span className="button-label">챗봇 새 창</span>
            </button>
            <span className="who-name">
              <strong>{me.actor}</strong>
              <span className="muted">{roleSummary(me)}</span>
            </span>
            <button type="button" className="button-small button-ghost" onClick={logout}>
              로그아웃
            </button>
          </div>
        </div>
      </header>
      <main className={wide ? 'page page-wide' : 'page'}>
        <Outlet />
      </main>
    </div>
  )
}
