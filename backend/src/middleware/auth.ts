import crypto from 'node:crypto';
import type { CookieOptions, NextFunction, Request, RequestHandler, Response } from 'express';
import { config, cookieName } from '../config.js';
import { one, run, realDataPresent } from '../services/db.js';
import type { ViewerRole } from '../types.js';

export const hashToken = (t: string): string =>
  crypto.createHash('sha256').update(t).digest('hex');

export function createAuthSession(userId: number): { token: string; expiresAt: number } {
  const token = crypto.randomBytes(32).toString('base64url');
  const expiresAt = Date.now() + config.sessionTtlHours * 3600 * 1000;
  run(
    'INSERT INTO auth_sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)',
    hashToken(token),
    userId,
    expiresAt
  );
  return { token, expiresAt };
}

export function destroyAuthSession(token: string | undefined): void {
  if (token) run('DELETE FROM auth_sessions WHERE token_hash = ?', hashToken(token));
}

export function cookieOptions(): CookieOptions {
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

interface SessionLookupRow {
  token_hash: string;
  expires_at: number;
  id: number;
  email: string;
  display_name: string;
  viewer_role: ViewerRole;
}

/** Resolves req.user from the session cookie. Never throws. */
export const attachUser: RequestHandler = (req: Request, _res: Response, next: NextFunction) => {
  req.user = null;

  const token = req.cookies?.[cookieName] as string | undefined;
  if (token) {
    const row = one<SessionLookupRow>(
      `SELECT s.token_hash, s.expires_at, u.id, u.email, u.display_name, u.viewer_role
         FROM auth_sessions s JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ?`,
      hashToken(token)
    );

    if (row) {
      const demoSessionNowUnsafe =
        row.email === config.demoEmail && (!config.demoMode || realDataPresent());

      if (row.expires_at < Date.now() || demoSessionNowUnsafe) {
        // A demo session opened before the first real audit must not survive it.
        run('DELETE FROM auth_sessions WHERE token_hash = ?', row.token_hash);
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
};

export const requireAuth: RequestHandler = (req, res, next) => {
  if (!req.user) {
    res.status(401).json({ error: 'Authentication required.' });
    return;
  }
  next();
};

/** Collector uploads authenticate with a shared bearer token, not a passkey. */
export const requireCollector: RequestHandler = (req, res, next) => {
  if (!config.collectorToken) {
    res.status(503).json({
      error: 'COLLECTOR_TOKEN is not configured on the server, so uploads are refused.',
    });
    return;
  }

  const header = req.get('authorization') ?? '';
  const presented = header.startsWith('Bearer ') ? header.slice(7) : '';
  // Compared as fixed-length hashes so the comparison is timing-safe whatever
  // length the caller sends.
  const a = Buffer.from(hashToken(presented));
  const b = Buffer.from(hashToken(config.collectorToken));

  if (!crypto.timingSafeEqual(a, b)) {
    res.status(401).json({ error: 'Invalid collector token.' });
    return;
  }
  next();
};

/** Purge expired auth sessions and stale WebAuthn challenges. */
export function purgeExpired(): void {
  run('DELETE FROM auth_sessions WHERE expires_at < ?', Date.now());
  run('DELETE FROM webauthn_challenges WHERE expires_at < ?', Date.now());
}
