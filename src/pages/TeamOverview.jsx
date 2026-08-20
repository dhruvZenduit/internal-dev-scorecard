import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../lib/api.js';
import { AxisBars } from '../components/AxisBars.jsx';
import { Empty, FlagChip, Loading, Notice, Trend } from '../components/ui.jsx';
import { formatDate, formatScore, roleLabel, tierLabel, confidenceLabel } from '../lib/format.js';

export function TeamOverview() {
  const [state, setState] = useState({ loading: true });
  const [onlyFlagged, setOnlyFlagged] = useState(false);
  const [role, setRole] = useState('all');

  useEffect(() => {
    api
      .developers()
      .then((data) => setState({ loading: false, ...data }))
      .catch((err) => setState({ loading: false, error: err.message }));
  }, []);

  const developers = useMemo(() => {
    const rows = state.developers || [];
    return rows.filter(
      (d) => (!onlyFlagged || d.flagged) && (role === 'all' || d.role_type === role)
    );
  }, [state.developers, onlyFlagged, role]);

  if (state.loading) return <Loading what="the team overview" />;
  if (state.error) return <Notice kind="error">{state.error}</Notice>;

  const flaggedCount = (state.developers || []).filter((d) => d.flagged).length;
  const unscored = (state.developers || []).filter((d) => !d.latest).length;

  return (
    <>
      <div className="page-head">
        <h1>Team Overview</h1>
        <p>
          One card per developer, with their most recent audit. Scores are an internal trend metric —
          what goes to the developer is the coaching points, not the number.
        </p>
      </div>

      <div className="filters">
        <span className="chip">
          {(state.developers || []).length} developers · {flaggedCount} flagged
          {unscored ? ` · ${unscored} not yet audited` : ''}
        </span>
        <label className="chip" style={{ cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={onlyFlagged}
            onChange={(e) => setOnlyFlagged(e.target.checked)}
            style={{ marginRight: 6 }}
          />
          Only those needing a conversation
        </label>
        <select value={role} onChange={(e) => setRole(e.target.value)} aria-label="Filter by role">
          <option value="all">All roles</option>
          <option value="feature">Feature development</option>
          <option value="bugfix">Bug fixing</option>
          <option value="mixed">Mixed workload</option>
        </select>
      </div>

      {developers.length === 0 ? (
        <Empty>
          No developers match this filter. Run the collector against a project to create the first audit.
        </Empty>
      ) : (
        <div className="card-grid">
          {developers.map((d) => (
            <article className="card" key={d.id}>
              <header className="dev-card-head">
                <div>
                  <h3>
                    <Link to={`/developers/${d.id}`}>{d.name}</Link>
                  </h3>
                  <div className="meta">{roleLabel(d.role_type)}</div>
                  <div className="meta">
                    {d.sessions_scored} {d.sessions_scored === 1 ? 'session' : 'sessions'} audited
                  </div>
                </div>
                <div className="right">
                  <div className="hero-figure">{formatScore(d.latest?.overall_score ?? null)}</div>
                  <div className="hero-label">Latest overall</div>
                </div>
              </header>

              {d.latest ? (
                <>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
                    <FlagChip flagged={d.flagged} />
                    <span className="chip">{tierLabel(d.latest.task_tier)}</span>
                    <span className="chip">{confidenceLabel(d.latest.confidence)}</span>
                  </div>
                  <div style={{ marginBottom: 10 }}>
                    <Trend delta={d.trend} />
                  </div>
                  <AxisBars axes={d.latest.axes} title={null} compact />
                  <div className="meta" style={{ marginTop: 12, color: 'var(--ink-muted)', fontSize: 12.5 }}>
                    Last audited {formatDate(d.latest.session_date)} · average{' '}
                    {formatScore(d.average_overall)} · {d.coaching_points} coaching{' '}
                    {d.coaching_points === 1 ? 'point' : 'points'}
                  </div>
                </>
              ) : (
                <p className="chart-sub">Not audited yet.</p>
              )}
            </article>
          ))}
        </div>
      )}
    </>
  );
}
