import crypto from 'node:crypto';
import { config, cookieName } from '../config.js';
import { db, realDataPresent } from '../services/db.js';

export const hashToken = (t) => crypto.createHash('sha256').update(t).digest('hex');

export function createAuthSession(userId) {
  const token = crypto.randomBytes(32).toString('base64url');
  const expiresAt = Date.now() + config.sessionTtlHours * 3600 * 1000;
  db.prepare('INSERT INTO auth_sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)').run(
    hashToken(token),
    userId,
    expiresAt
  );
  return { token, expiresAt };
}

export function destroyAuthSession(token) {
  if (token) db.prepare('DELETE FROM auth_sessions WHERE token_hash = ?').run(hashToken(token));
}

export function cookieOptions() {
  return {
    httpOnly: true,
    sameSite: 'lax',
    // The dev frontend runs on http://localhost:5173; anything else is served
    // over the tunnel or a real host, where the cookie must be Secure.
    secure: !config.origin.startsWith('http://localhost'),
    maxAge: config.sessionTtlHours * 3600 * 1000,
    path: '/',
  };
}

/** Resolves req.user from the session cookie. Never throws. */
export function attachUser(req, _res, next) {
  req.user = null;
  const token = req.cookies?.[cookieName];
  if (token) {
    const row = db
      .prepare(
        `SELECT s.token_hash, s.expires_at, u.id, u.email, u.display_name, u.viewer_role
           FROM auth_sessions s JOIN users u ON u.id = s.user_id
          WHERE s.token_hash = ?`
      )
      .get(hashToken(token));
    if (row) {
      const demoSessionNowUnsafe =
        row.email === config.demoEmail && (!config.demoMode || realDataPresent());

      if (row.expires_at < Date.now() || demoSessionNowUnsafe) {
        // A demo session opened before the first real audit must not survive it.
        db.prepare('DELETE FROM auth_sessions WHERE token_hash = ?').run(row.token_hash);
      } else {
        req.user = {
          id: row.id,
          email: row.email,
          displayName: row.display_name,
          viewerRole: row.viewer_role,
        };
      }
    }
  }
  if (!req.user && !config.authEnabled) {
    // AUTH_ENABLED=false is a local-development escape hatch only.
    req.user = { id: 0, email: 'local@dev', displayName: 'Local dev', viewerRole: 'leadership' };
  }
  next();
}

export function requireAuth(req, res, next) {
  if (!req.user) return res.status(401).json({ error: 'Authentication required.' });
  next();
}

/** Collector uploads authenticate with a shared bearer token, not a passkey. */
export function requireCollector(req, res, next) {
  if (!config.collectorToken) {
    return res.status(503).json({
      error: 'COLLECTOR_TOKEN is not configured on the server, so uploads are refused.',
    });
  }
  const header = req.get('authorization') || '';
  const presented = header.startsWith('Bearer ') ? header.slice(7) : '';
  const a = Buffer.from(hashToken(presented));
  const b = Buffer.from(hashToken(config.collectorToken));
  if (!crypto.timingSafeEqual(a, b)) {
    return res.status(401).json({ error: 'Invalid collector token.' });
  }
  next();
}

/** Purge expired auth sessions and stale WebAuthn challenges. */
export function purgeExpired() {
  db.prepare('DELETE FROM auth_sessions WHERE expires_at < ?').run(Date.now());
  db.prepare('DELETE FROM webauthn_challenges WHERE expires_at < ?').run(Date.now());
}
