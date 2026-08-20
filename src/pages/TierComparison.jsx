import { useEffect, useState } from 'react';
import { api } from '../lib/api.js';
import { TierBars } from '../components/TierBars.jsx';
import { AxisBars } from '../components/AxisBars.jsx';
import { Empty, Loading, Notice } from '../components/ui.jsx';
import { TIERS, formatScore, roleLabel, tierLabel } from '../lib/format.js';

export function TierComparison() {
  const [state, setState] = useState({ loading: true });
  const [scope, setScope] = useState('team');

  useEffect(() => {
    api
      .tierComparison()
      .then((data) => setState({ loading: false, ...data }))
      .catch((err) => setState({ loading: false, error: err.message }));
  }, []);

  if (state.loading) return <Loading what="the tier comparison" />;
  if (state.error) return <Notice kind="error">{state.error}</Notice>;

  const { team, developers } = state;
  const hasData = team.some((t) => t.sessions > 0);

  const teamGroup = [
    {
      label: 'Whole team',
      tiers: team.map((t) => ({ tier: t.tier, overall: t.overall, sessions: t.sessions })),
    },
  ];
  const devGroups = developers.map((d) => ({
    label: d.developer_name,
    tiers: d.tiers,
  }));

  return (
    <>
      <div className="page-head">
        <h1>Tier Comparison</h1>
        <p>
          How scores move with task size. A developer who scores well on small tasks and poorly on large
          ones needs different coaching from one who is level across the board.
        </p>
      </div>

      {!hasData ? (
        <Empty>No scored sessions yet, so there is nothing to compare.</Empty>
      ) : (
        <div className="stack">
          <div className="filters">
            <button className={scope === 'team' ? 'primary' : ''} onClick={() => setScope('team')}>
              Team-wide
            </button>
            <button className={scope === 'developer' ? 'primary' : ''} onClick={() => setScope('developer')}>
              Per developer
            </button>
          </div>

          <div className="card">
            <TierBars
              groups={scope === 'team' ? teamGroup : devGroups}
              title={scope === 'team' ? 'Overall score by task size' : 'Overall score by task size, per developer'}
              subtitle="Scale 1–10. Every bar is labelled with its value; the hairline marks 7."
            />
          </div>

          <div className="row">
            {team.map((t) => (
              <div className="card" key={t.tier}>
                <p className="chart-title">{tierLabel(t.tier)}</p>
                <p className="chart-sub">
                  {t.sessions} {t.sessions === 1 ? 'session' : 'sessions'} · overall{' '}
                  {formatScore(t.overall)}
                </p>
                {t.sessions ? (
                  <AxisBars axes={t.axes} title={null} compact />
                ) : (
                  <p className="chart-sub">No sessions at this size yet.</p>
                )}
              </div>
            ))}
          </div>

          <div className="card">
            <h2 className="section">Full distribution</h2>
            <p className="hint">Session counts in brackets — a single session at a size is not a pattern.</p>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Developer</th>
                    <th>Role</th>
                    {TIERS.map((t) => (
                      <th className="num" key={t.key}>
                        {t.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {developers.map((d) => (
                    <tr key={d.developer_id}>
                      <td>{d.developer_name}</td>
                      <td>{roleLabel(d.role_type)}</td>
                      {d.tiers.map((t) => (
                        <td className="num" key={t.tier}>
                          {formatScore(t.overall)}
                          <span style={{ color: 'var(--ink-muted)' }}>
                            {t.sessions ? ` (${t.sessions})` : ''}
                          </span>
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
