import { NavLink, Outlet } from 'react-router-dom'
import { isOwner, roleSummary } from '../lib/format'
import { useMe, useSession } from '../sessionContext'

export function Layout() {
  const me = useMe()
  const { logout } = useSession()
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
            <NavLink to="/qa">질의응답</NavLink>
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
