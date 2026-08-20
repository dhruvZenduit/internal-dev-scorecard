import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../lib/api.js';
import { Empty, Loading, Notice } from '../components/ui.jsx';
import { formatDate, formatScore, roleLabel, tierLabel, confidenceLabel } from '../lib/format.js';

const COLUMNS = [
  { key: 'session_date', label: 'Date' },
  { key: 'developer_name', label: 'Developer' },
  { key: 'project_name', label: 'Project' },
  { key: 'task_tier', label: 'Task size' },
  { key: 'overall_score', label: 'Overall', num: true },
  { key: 'confidence', label: 'Confidence' },
  { key: 'genuine_decisions', label: 'Genuine decisions', num: true },
  { key: 'coaching_points', label: 'Coaching points', num: true },
  { key: 'status', label: 'Status' },
];

const TIER_ORDER = { small: 0, medium: 1, large: 2 };

export function SessionLog() {
  const [state, setState] = useState({ loading: true });
  const [sort, setSort] = useState({ key: 'session_date', dir: 'desc' });
  const [query, setQuery] = useState('');

  useEffect(() => {
    api
      .sessions()
      .then((data) => setState({ loading: false, ...data }))
      .catch((err) => setState({ loading: false, error: err.message }));
  }, []);

  const rows = useMemo(() => {
    const all = state.sessions || [];
    const q = query.trim().toLowerCase();
    const filtered = q
      ? all.filter((s) =>
          [s.developer_name, s.project_name, s.transcript_summary, s.git_commit_ref]
            .filter(Boolean)
            .some((v) => String(v).toLowerCase().includes(q))
        )
      : all;

    const dir = sort.dir === 'asc' ? 1 : -1;
    return [...filtered].sort((a, b) => {
      let av = a[sort.key];
      let bv = b[sort.key];
      if (sort.key === 'task_tier') {
        av = TIER_ORDER[av] ?? -1;
        bv = TIER_ORDER[bv] ?? -1;
      }
      if (av === null || av === undefined) return 1;
      if (bv === null || bv === undefined) return -1;
      if (typeof av === 'number' && typeof bv === 'number') return (av - bv) * dir;
      return String(av).localeCompare(String(bv)) * dir;
    });
  }, [state.sessions, sort, query]);

  if (state.loading) return <Loading what="the session log" />;
  if (state.error) return <Notice kind="error">{state.error}</Notice>;

  const toggleSort = (key) =>
    setSort((s) => ({ key, dir: s.key === key && s.dir === 'desc' ? 'asc' : 'desc' }));

  const failed = rows.filter((r) => r.status === 'failed');

  return (
    <>
      <div className="page-head">
        <h1>Session Log</h1>
        <p>Every session that has been submitted, scored or not. This is the audit trail.</p>
      </div>

      <div className="filters">
        <input
          type="search"
          placeholder="Search developer, project, commit or summary"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          style={{ minWidth: 300 }}
        />
        <span className="chip">{rows.length} of {(state.sessions || []).length} sessions</span>
      </div>

      {failed.length ? (
        <div style={{ marginBottom: 16 }}>
          <Notice kind="error">
            {failed.length} {failed.length === 1 ? 'upload' : 'uploads'} failed to score. The error is in
            the Status column — the transcript is kept, so a re-run does not need another collection.
          </Notice>
        </div>
      ) : null}

      {rows.length === 0 ? (
        <Empty>No sessions match this search.</Empty>
      ) : (
        <div className="card">
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  {COLUMNS.map((c) => (
                    <th
                      key={c.key}
                      className={`sortable${c.num ? ' num' : ''}`}
                      onClick={() => toggleSort(c.key)}
                      title="Sort by this column"
                    >
                      {c.label}
                      {sort.key === c.key ? (sort.dir === 'asc' ? ' ▲' : ' ▼') : ''}
                    </th>
                  ))}
                  <th>What happened</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((s) => (
                  <tr key={s.id}>
                    <td>{formatDate(s.session_date)}</td>
                    <td>
                      <Link to={`/developers/${s.developer_id}`}>{s.developer_name}</Link>
                      <div style={{ color: 'var(--ink-muted)', fontSize: 12 }}>{roleLabel(s.role_type)}</div>
                    </td>
                    <td>{s.project_name || '—'}</td>
                    <td>{tierLabel(s.task_tier)}</td>
                    <td className="num">{formatScore(s.overall_score)}</td>
                    <td>{s.overall_score === null ? '—' : confidenceLabel(s.confidence)}</td>
                    <td className="num">{s.genuine_decisions}</td>
                    <td className="num">{s.coaching_points}</td>
                    <td>
                      {s.status === 'failed' ? (
                        <span className="chip flag" title={s.error || ''}>⚑ Failed</span>
                      ) : s.status === 'scored' ? (
                        <span className="chip ok">✓ Scored</span>
                      ) : (
                        <span className="chip">⟳ {s.status === 'received' ? 'Scoring' : 'Not scored'}</span>
                      )}
                    </td>
                    <td style={{ maxWidth: 340 }}>{s.transcript_summary || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
