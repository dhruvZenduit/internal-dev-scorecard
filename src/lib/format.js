/**
 * Plain-language labels, everywhere. Nothing in the UI should require knowing
 * the scoring methodology to read — no "T1", no axis abbreviations.
 */

export const AXES = [
  { key: 'efficiency', label: 'Efficiency' },
  { key: 'direction', label: 'Direction' },
  { key: 'code_quality', label: 'Code Quality' },
  { key: 'user_focus', label: 'User Focus' },
  { key: 'planning', label: 'Planning' },
];

export const TIERS = [
  { key: 'small', label: 'Small tasks' },
  { key: 'medium', label: 'Medium tasks' },
  { key: 'large', label: 'Large tasks' },
];

export const tierLabel = (t) => TIERS.find((x) => x.key === t)?.label ?? 'Unclassified';

export const ROLE_LABELS = {
  feature: 'Feature development',
  bugfix: 'Bug fixing',
  mixed: 'Mixed workload',
};

export const roleLabel = (r) => ROLE_LABELS[r] ?? 'Role not set';

export const CONFIDENCE_LABELS = {
  high: 'High confidence',
  medium: 'Medium confidence',
  low: 'Low confidence — thin evidence',
};

export const confidenceLabel = (c) => CONFIDENCE_LABELS[c] ?? 'Confidence not recorded';

export function formatDate(value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

export function formatScore(n) {
  return n === null || n === undefined ? '—' : n.toFixed(1);
}

/** Trend text is words plus a sign, never colour alone. */
export function trendText(delta) {
  if (delta === null || delta === undefined) return { className: 'flat', text: 'No previous session' };
  if (Math.abs(delta) < 0.05) return { className: 'flat', text: 'Level with last session' };
  const dir = delta > 0 ? 'up' : 'down';
  const sign = delta > 0 ? '+' : '−';
  return { className: dir, text: `${sign}${Math.abs(delta).toFixed(1)} vs last session` };
}
