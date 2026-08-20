import { AXES } from '../lib/format.js';

/**
 * The five-axis view. Bars, not a radar chart: magnitude compared across a fixed
 * set of labelled categories reads accurately on a bar and only approximately on
 * a polygon. One series, so no legend — the title names it.
 *
 * The hairline at 7 is the calibration reference ("solid, unremarkable work"),
 * labelled in the caption so the mark is never unexplained.
 */
export function AxisBars({ axes, title = 'Five-axis breakdown', showReference = true, compact = false }) {
  if (!axes) return <p className="chart-sub">Not scored yet.</p>;

  return (
    <div>
      {title ? <p className="chart-title">{title}</p> : null}
      {!compact && showReference ? (
        <p className="chart-sub">Scale 1–10. The hairline marks 7 — solid, unremarkable work.</p>
      ) : null}
      <div style={{ display: 'grid', gap: compact ? 5 : 8 }}>
        {AXES.map(({ key, label }) => {
          const value = axes[key];
          const pct = value === null || value === undefined ? 0 : (value / 10) * 100;
          return (
            <div className="axis-row" key={key}>
              <span className="label">{label}</span>
              <div className="axis-track">
                <div
                  className="axis-fill"
                  style={{ width: `${pct}%` }}
                  role="img"
                  aria-label={`${label}: ${value === null || value === undefined ? 'not scored' : value.toFixed(1)} out of 10`}
                />
                {showReference ? <div className="axis-ref" style={{ left: '70%' }} /> : null}
              </div>
              <span className="value">{value === null || value === undefined ? '—' : value.toFixed(1)}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
