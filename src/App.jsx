import { useCallback, useEffect, useState } from 'react';
import { NavLink, Route, Routes, Navigate } from 'react-router-dom';
import { api } from './lib/api.js';
import { TeamOverview } from './pages/TeamOverview.jsx';
import { Profile } from './pages/Profile.jsx';
import { TierComparison } from './pages/TierComparison.jsx';
import { SessionLog } from './pages/SessionLog.jsx';
import { Login } from './pages/Login.jsx';
import { Loading, Notice } from './components/ui.jsx';

const THEME_KEY = 'devscope-theme';

function useTheme() {
  const [theme, setTheme] = useState(() => {
    try {
      return localStorage.getItem(THEME_KEY) || 'system';
    } catch {
      return 'system';
    }
  });

  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'system') root.removeAttribute('data-theme');
    else root.setAttribute('data-theme', theme);
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      /* private window — the choice just does not persist */
    }
  }, [theme]);

  return [theme, setTheme];
}

export function App() {
  const [status, setStatus] = useState({ loading: true });
  const [theme, setTheme] = useTheme();

  const refresh = useCallback(() => {
    api
      .me()
      .then((data) => setStatus({ loading: false, ...data }))
      .catch((err) => setStatus({ loading: false, error: err.message }));
  }, []);

  useEffect(refresh, [refresh]);

  if (status.loading) return <Loading what="DevScope" />;
  if (status.error) {
    return (
      <main>
        <Notice kind="error">
          Cannot reach the DevScope backend: {status.error}. Start it with{' '}
          <code>python -m app.main</code> in <code>backend/</code>.
        </Notice>
      </main>
    );
  }

  if (!status.user) return <Login status={status} onSignedIn={refresh} />;

  const signOut = async () => {
    await api.logout().catch(() => {});
    refresh();
  };

  return (
    <div className="shell">
      {status.user.isDemo ? (
        <div className="demo-bar">
          Demo account · every developer, session and score below is invented mock data
        </div>
      ) : null}

      <header className="topbar">
        <div className="brand">
          ZenduIT DevScope<span>internal audit</span>
        </div>
        <nav className="nav">
          <NavLink to="/" end className={({ isActive }) => (isActive ? 'active' : '')}>
            Team Overview
          </NavLink>
          <NavLink to="/tiers" className={({ isActive }) => (isActive ? 'active' : '')}>
            Tier Comparison
          </NavLink>
          <NavLink to="/sessions" className={({ isActive }) => (isActive ? 'active' : '')}>
            Session Log
          </NavLink>
        </nav>
        <div className="topbar-right">
          <select value={theme} onChange={(e) => setTheme(e.target.value)} aria-label="Theme">
            <option value="system">Match system</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
          <span>{status.user.displayName || status.user.email}</span>
          {status.authEnabled ? <button onClick={signOut}>Sign out</button> : <span className="chip flag">⚑ Auth disabled</span>}
        </div>
      </header>

      <main>
        <Routes>
          <Route path="/" element={<TeamOverview />} />
          <Route path="/developers/:id" element={<Profile />} />
          <Route path="/tiers" element={<TierComparison />} />
          <Route path="/sessions" element={<SessionLog />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
