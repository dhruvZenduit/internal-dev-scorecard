import { useRef, useState } from 'react';
import { formatDate, formatScore } from '../lib/format.js';

/**
 * Overall score over time — one series, so no legend box; the title names it.
 * Crosshair + tooltip on hover, 2px line, 8px markers, recessive grid.
 */
export function TrendLine({ points, title = 'Overall score over time', height = 190 }) {
  const [hover, setHover] = useState(null);
  const wrapRef = useRef(null);

  const scored = points.filter((p) => p.value !== null && p.value !== undefined);
  if (scored.length === 0) return <p className="chart-sub">No scored sessions yet.</p>;

  const pad = { top: 12, right: 14, bottom: 26, left: 30 };
  const width = 640;
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;

  const yMin = 0;
  const yMax = 10;
  const x = (i) => (scored.length === 1 ? innerW / 2 : (i / (scored.length - 1)) * innerW) + pad.left;
  const y = (v) => pad.top + innerH - ((v - yMin) / (yMax - yMin)) * innerH;

  const path = scored.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join(' ');
  const ticks = [0, 2, 4, 6, 8, 10];

  const onMove = (event) => {
    const rect = event.currentTarget.getBoundingClientRect();
    // The tooltip is absolutely positioned against .chart-wrap, which also holds
    // the title and caption — so offset by where the svg sits inside it.
    const wrapRect = wrapRef.current?.getBoundingClientRect() ?? rect;
    const offsetX = rect.left - wrapRect.left;
    const offsetY = rect.top - wrapRect.top;
    const relX = ((event.clientX - rect.left) / rect.width) * width;
    let nearest = 0;
    let best = Infinity;
    scored.forEach((_, i) => {
      const d = Math.abs(x(i) - relX);
      if (d < best) {
        best = d;
        nearest = i;
      }
    });
    setHover({
      index: nearest,
      left: offsetX + (x(nearest) / width) * rect.width,
      top: offsetY + (y(scored[nearest].value) / height) * rect.height,
    });
  };

  return (
    <div className="chart-wrap" ref={wrapRef}>
      <p className="chart-title">{title}</p>
      <p className="chart-sub">Scale 1–10. The hairline at 7 is the calibration reference.</p>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        width="100%"
        height={height}
        role="img"
        aria-label={`Overall score across ${scored.length} scored sessions`}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line
              x1={pad.left}
              x2={width - pad.right}
              y1={y(t)}
              y2={y(t)}
              stroke={t === 7 ? 'var(--axis)' : 'var(--grid)'}
              strokeWidth={t === 7 ? 2 : 1}
            />
            <text x={pad.left - 7} y={y(t) + 4} textAnchor="end" fontSize="10.5" fill="var(--ink-muted)">
              {t}
            </text>
          </g>
        ))}

        <path d={path} fill="none" stroke="var(--series-1)" strokeWidth="2" strokeLinejoin="round" />

        {scored.map((p, i) => (
          <circle
            key={p.id ?? i}
            cx={x(i)}
            cy={y(p.value)}
            r={hover?.index === i ? 5.5 : 4}
            fill="var(--series-1)"
            stroke="var(--surface)"
            strokeWidth="2"
          />
        ))}

        {hover ? (
          <line
            x1={x(hover.index)}
            x2={x(hover.index)}
            y1={pad.top}
            y2={pad.top + innerH}
            stroke="var(--axis)"
            strokeWidth="1"
            strokeDasharray="3 3"
          />
        ) : null}

        <text x={pad.left} y={height - 8} fontSize="10.5" fill="var(--ink-muted)">
          {formatDate(scored[0].date)}
        </text>
        {scored.length > 1 ? (
          <text x={width - pad.right} y={height - 8} textAnchor="end" fontSize="10.5" fill="var(--ink-muted)">
            {formatDate(scored[scored.length - 1].date)}
          </text>
        ) : null}
      </svg>

      {hover ? (
        <div className="tooltip" style={{ left: hover.left, top: hover.top }}>
          <strong>{formatScore(scored[hover.index].value)}</strong>
          {' · '}
          {formatDate(scored[hover.index].date)}
          {scored[hover.index].label ? ` · ${scored[hover.index].label}` : ''}
        </div>
      ) : null}
    </div>
  );
}
