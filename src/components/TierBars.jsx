import { useState } from 'react';
import { TIERS, formatScore } from '../lib/format.js';

const SERIES = ['var(--series-1)', 'var(--series-2)', 'var(--series-3)'];

/**
 * Grouped bars: one group per row (a developer, or the team), three bars per
 * group for Small / Medium / Large tasks. Three series is the validated
 * all-pairs cap for this palette, and every bar carries a direct value label —
 * which is also the relief the light-mode aqua slot requires.
 */
export function TierBars({ groups, title, subtitle }) {
  const [showTable, setShowTable] = useState(false);
  const [hover, setHover] = useState(null);

  const rowH = 26;
  const barH = 6;
  const gap = 2; // 2px surface gap between adjacent bars, per mark spec
  const labelW = 168;
  const valueW = 42;
  const width = 640;
  const plotW = width - labelW - valueW;
  const height = groups.length * (rowH * 3 + 14) + 6;

  const scale = (v) => (v === null || v === undefined ? 0 : (v / 10) * plotW);

  return (
    <div className="chart-wrap">
      {title ? <p className="chart-title">{title}</p> : null}
      {subtitle ? <p className="chart-sub">{subtitle}</p> : null}

      <div className="legend">
        {TIERS.map((t, i) => (
          <span key={t.key}>
            <span className="swatch" style={{ background: SERIES[i] }} />
            {t.label}
          </span>
        ))}
      </div>

      {showTable ? (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Group</th>
                {TIERS.map((t) => (
                  <th className="num" key={t.key}>{t.label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => (
                <tr key={g.label}>
                  <td>{g.label}</td>
                  {TIERS.map((t) => {
                    const row = g.tiers.find((x) => x.tier === t.key);
                    return (
                      <td className="num" key={t.key}>
                        {formatScore(row?.overall ?? null)}
                        <span style={{ color: 'var(--ink-muted)' }}>
                          {row?.sessions ? ` (${row.sessions})` : ''}
                        </span>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <svg viewBox={`0 0 ${width} ${height}`} width="100%" height={height} role="img" aria-label={title}>
          {/* gridlines at 5 and the 7 calibration reference */}
          {[5, 7, 10].map((t) => (
            <g key={t}>
              <line
                x1={labelW + scale(t)}
                x2={labelW + scale(t)}
                y1={0}
                y2={height - 4}
                stroke={t === 7 ? 'var(--axis)' : 'var(--grid)'}
                strokeWidth={t === 7 ? 2 : 1}
              />
            </g>
          ))}

          {groups.map((g, gi) => {
            const groupTop = gi * (rowH * 3 + 14);
            return (
              <g key={g.label}>
                <text x={0} y={groupTop + 14} fontSize="12.5" fill="var(--ink-2)">
                  {g.label.length > 24 ? `${g.label.slice(0, 23)}…` : g.label}
                </text>
                {TIERS.map((t, ti) => {
                  const row = g.tiers.find((x) => x.tier === t.key);
                  const value = row?.overall ?? null;
                  const y = groupTop + 4 + ti * (barH + gap + 4);
                  const w = scale(value);
                  const key = `${g.label}-${t.key}`;
                  return (
                    <g
                      key={t.key}
                      onMouseEnter={() =>
                        setHover({ key, label: `${g.label} · ${t.label}`, value, sessions: row?.sessions ?? 0 })
                      }
                      onMouseLeave={() => setHover(null)}
                    >
                      {/* hit target larger than the mark */}
                      <rect x={labelW} y={y - 3} width={plotW} height={barH + 6} fill="transparent" />
                      {value === null ? (
                        <text x={labelW + 2} y={y + barH} fontSize="11" fill="var(--ink-muted)">
                          no sessions
                        </text>
                      ) : (
                        <>
                          <rect
                            x={labelW}
                            y={y}
                            width={Math.max(w, 3)}
                            height={barH}
                            rx="3"
                            fill={SERIES[ti]}
                            opacity={hover && hover.key !== key ? 0.55 : 1}
                          />
                          <text
                            x={labelW + plotW + valueW - 4}
                            y={y + barH}
                            textAnchor="end"
                            fontSize="11.5"
                            fill="var(--ink)"
                            style={{ fontVariantNumeric: 'tabular-nums' }}
                          >
                            {formatScore(value)}
                          </text>
                        </>
                      )}
                    </g>
                  );
                })}
              </g>
            );
          })}
        </svg>
      )}

      {hover && !showTable ? (
        <div className="readout" style={{ marginTop: 10 }}>
          {hover.label}: <strong>{formatScore(hover.value)}</strong> across {hover.sessions}{' '}
          {hover.sessions === 1 ? 'session' : 'sessions'}
        </div>
      ) : null}

      <button className="toggle-table" onClick={() => setShowTable((v) => !v)}>
        {showTable ? 'Show chart' : 'Show as table'}
      </button>
    </div>
  );
}
