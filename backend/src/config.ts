import path from 'node:path';
import { fileURLToPath } from 'node:url';
import 'dotenv/config';

const here = path.dirname(fileURLToPath(import.meta.url));
const backendRoot = path.join(here, '..');

const bool = (v: string | undefined, fallback: boolean): boolean =>
  v === undefined ? fallback : /^(1|true|yes|on)$/i.test(v);

export type Effort = 'low' | 'medium' | 'high' | 'xhigh' | 'max';

const EFFORTS: readonly Effort[] = ['low', 'medium', 'high', 'xhigh', 'max'];

const effort = (v: string | undefined): Effort => {
  const candidate = (v || 'high') as Effort;
  if (!EFFORTS.includes(candidate)) {
    throw new Error(`DEVSCOPE_EFFORT must be one of ${EFFORTS.join(', ')} — got "${v}".`);
  }
  return candidate;
};

export const config = {
  env: process.env.NODE_ENV || 'development',
  port: Number(process.env.PORT || 4000),

  dbFile: process.env.DB_FILE || path.join(backendRoot, 'data', 'devscope.sqlite'),

  // Scoring engine. The key lives here and only here — never on a dev machine.
  anthropicApiKey: process.env.ANTHROPIC_API_KEY || '',
  model: process.env.DEVSCOPE_MODEL || 'claude-opus-5',
  effort: effort(process.env.DEVSCOPE_EFFORT),

  // Shared secret the collector sends as `Authorization: Bearer <token>`.
  collectorToken: process.env.COLLECTOR_TOKEN || '',

  // Passkeys. rpId must be the bare hostname the dashboard is served from.
  rpName: process.env.RP_NAME || 'ZenduIT DevScope',
  rpId: process.env.RP_ID || 'localhost',
  origin: process.env.ORIGIN || 'http://localhost:5173',

  // Registration is open only while no credential exists (first-run bootstrap),
  // unless an invite token is configured for adding later leadership users.
  inviteToken: process.env.INVITE_TOKEN || '',

  // Demo account: a passkey-free sign-in for showing the dashboard to people who
  // have no credential enrolled. Off unless DEMO_MODE is explicitly true, and
  // refused outright once real audit data is present (see routes/auth.ts).
  demoMode: bool(process.env.DEMO_MODE, false),
  demoEmail: (process.env.DEMO_EMAIL || 'demo@devscope.local').toLowerCase(),
  demoName: process.env.DEMO_NAME || 'Demo reviewer',
  // Optional shared code so a tunnelled demo is not open to whoever finds the URL.
  demoAccessCode: process.env.DEMO_ACCESS_CODE || '',

  sessionTtlHours: Number(process.env.SESSION_TTL_HOURS || 12),
  // Set false only for a throwaway local run; the dashboard is auth-gated by default.
  authEnabled: bool(process.env.AUTH_ENABLED, true),
  // Serve the built frontend (root `dist/`) from Express. On in the container.
  serveStatic: bool(process.env.SERVE_STATIC, false),
  staticDir: process.env.STATIC_DIR || path.join(backendRoot, '..', 'dist'),
} as const;

export const cookieName = 'devscope_session';
