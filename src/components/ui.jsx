import { trendText } from '../lib/format.js';

export function Notice({ children, kind = 'warning' }) {
  return <div className={`notice${kind === 'error' ? ' error' : ''}`}>{children}</div>;
}

export function Empty({ children }) {
  return <p className="empty">{children}</p>;
}

export function Loading({ what = 'data' }) {
  return <p className="empty">Loading {what}…</p>;
}

/** Flags carry an icon plus a word — never colour alone. */
export function FlagChip({ flagged }) {
  return flagged ? (
    <span className="chip flag">⚑ Needs a coaching conversation</span>
  ) : (
    <span className="chip ok">✓ No coaching flag</span>
  );
}

export function Trend({ delta }) {
  const { className, text } = trendText(delta);
  const glyph = className === 'up' ? '▲' : className === 'down' ? '▼' : '—';
  return (
    <span className={`delta ${className}`}>
      {glyph} {text}
    </span>
  );
}

export function CoachingList({ notes, emptyText = 'No coaching points recorded for this session.' }) {
  if (!notes?.length) return <p className="chart-sub">{emptyText}</p>;
  return (
    <div className="coaching">
      {notes.map((n, i) => (
        <div className="coaching-item" key={i}>
          <div className="point">{n.point}</div>
          {n.why_it_matters ? <div className="why">{n.why_it_matters}</div> : null}
          {n.next_time ? <div className="next">{n.next_time}</div> : null}
        </div>
      ))}
    </div>
  );
}
