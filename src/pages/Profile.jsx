import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { api } from '../lib/api.js';
import { AxisBars } from '../components/AxisBars.jsx';
import { TrendLine } from '../components/TrendLine.jsx';
import { CoachingList, Empty, Loading, Notice } from '../components/ui.jsx';
import {
  confidenceLabel,
  formatDate,
  formatScore,
  roleLabel,
  tierLabel,
} from '../lib/format.js';

export function Profile() {
  const { id } = useParams();
  const [state, setState] = useState({ loading: true });
  const [openSession, setOpenSession] = useState(null);
  const [coachingOnly, setCoachingOnly] = useState(false);

  useEffect(() => {
    setState({ loading: true });
    api
      .developer(id)
      .then((data) => setState({ loading: false, ...data }))
      .catch((err) => setState({ loading: false, error: err.message }));
  }, [id]);

  if (state.loading) return <Loading what="this profile" />;
  if (state.error) return <Notice kind="error">{state.error}</Notice>;

  const { developer, sessions, axis_averages: axisAverages } = state;
  const scored = sessions.filter((s) => s.overall_score !== null);
  const latest = scored[scored.length - 1] || null;
  const allCoaching = sessions.flatMap((s) =>
    s.coaching_notes.map((n) => (typeof n === 'string' ? { point: n } : n))
  );

  return (
    <>
      <div className="page-head">
        <h1>{developer.name}</h1>
        <p>
          {roleLabel(developer.role_type)} · {developer.email} · {scored.length} audited{' '}
          {scored.length === 1 ? 'session' : 'sessions'}
        </p>
      </div>

      <div className="filters">
        <Link to="/" className="chip">← Team Overview</Link>
        <button
          className={coachingOnly ? 'primary' : ''}
          onClick={() => setCoachingOnly((v) => !v)}
        >
          {coachingOnly ? 'Show full internal view' : 'Coaching view (no scores)'}
        </button>
      </div>

      {coachingOnly ? (
        <div className="card">
          <h2 className="section">Coaching points for {developer.name}</h2>
          <p className="hint">
            This is the shape that is safe to share with the developer: specific points, no scores,
            no axis grades, no comparison to anyone else.
          </p>
          <CoachingList notes={allCoaching} emptyText="No coaching points recorded yet." />
        </div>
      ) : (
        <div className="stack">
          <div className="row">
            <div className="card">
              <TrendLine
                points={sessions.map((s) => ({
                  id: s.id,
                  date: s.session_date,
                  value: s.overall_score,
                  label: tierLabel(s.task_tier),
                }))}
              />
            </div>
            <div className="card">
              <AxisBars axes={axisAverages} title="Five-axis average across all audited sessions" />
              {latest ? (
                <div style={{ marginTop: 18 }}>
                  <AxisBars axes={latest.axes} title="Most recent session" showReference />
                </div>
              ) : null}
            </div>
          </div>

          <div className="card">
            <h2 className="section">Session history</h2>
            <p className="hint">Select a session to see its evidence: decisions found, and the coaching points it produced.</p>
            {sessions.length === 0 ? (
              <Empty>No sessions recorded for this developer.</Empty>
            ) : (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Project</th>
                      <th>Task size</th>
                      <th className="num">Overall</th>
                      <th>Confidence</th>
                      <th className="num">Coaching points</th>
                      <th className="num">Decisions</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {[...sessions].reverse().map((s) => (
                      <tr key={s.id}>
                        <td>{formatDate(s.session_date)}</td>
                        <td>{s.project_name || '—'}</td>
                        <td>{tierLabel(s.task_tier)}</td>
                        <td className="num">{formatScore(s.overall_score)}</td>
                        <td>{confidenceLabel(s.confidence)}</td>
                        <td className="num">{s.coaching_notes.length}</td>
                        <td className="num">
                          {s.decisions.filter((d) => d.kind === 'genuine').length}
                        </td>
                        <td>
                          <button
                            className="toggle-table"
                            onClick={() => setOpenSession(openSession === s.id ? null : s.id)}
                          >
                            {openSession === s.id ? 'Hide' : 'Open'}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {openSession
              ? (() => {
                  const s = sessions.find((x) => x.id === openSession);
                  if (!s) return null;
                  const genuine = s.decisions.filter((d) => d.kind === 'genuine');
                  const passive = s.decisions.filter((d) => d.kind === 'passive');
                  return (
                    <div className="session-detail">
                      <dl className="kv">
                        <dt>Session</dt>
                        <dd>
                          {formatDate(s.session_date)} · {s.project_name || 'unknown project'} ·{' '}
                          {tierLabel(s.task_tier)}
                        </dd>
                        <dt>Commit</dt>
                        <dd>{s.git_commit_ref || '—'}</dd>
                        <dt>What happened</dt>
                        <dd>{s.transcript_summary || '—'}</dd>
                      </dl>

                      {s.axes ? (
                        <div style={{ marginTop: 14, maxWidth: 460 }}>
                          <AxisBars axes={s.axes} title="This session" />
                        </div>
                      ) : null}

                      <div style={{ marginTop: 16 }}>
                        <h2 className="section">
                          Decisions found ({genuine.length} genuine, {passive.length} passive)
                        </h2>
                        <p className="hint">
                          Passive agreement is recorded, not counted as steering — "looks good, ship it" is
                          not a decision.
                        </p>
                        {s.decisions.length === 0 ? (
                          <p className="chart-sub">No decision points recorded.</p>
                        ) : (
                          s.decisions.map((d, i) => (
                            <div className="decision" key={i}>
                              <strong>{d.kind === 'genuine' ? '✓ Genuine' : '· Passive'}</strong>{' '}
                              {d.summary}
                              {d.evidence ? <div className="ev">{d.evidence}</div> : null}
                            </div>
                          ))
                        )}
                      </div>

                      <div style={{ marginTop: 16 }}>
                        <h2 className="section">Coaching points from this session</h2>
                        <CoachingList notes={s.coaching_notes} />
                      </div>
                    </div>
                  );
                })()
              : null}
          </div>
        </div>
      )}
    </>
  );
}
