import crypto from 'node:crypto';
import { Router } from 'express';
import {
  generateRegistrationOptions,
  verifyRegistrationResponse,
  generateAuthenticationOptions,
  verifyAuthenticationResponse,
} from '@simplewebauthn/server';
import { config, cookieName } from '../config.js';
import { db, realDataPresent } from '../services/db.js';
import {
  createAuthSession,
  destroyAuthSession,
  cookieOptions,
  requireAuth,
  purgeExpired,
} from '../middleware/auth.js';

export const authRouter = Router();

const CHALLENGE_COOKIE = 'devscope_challenge';
const CHALLENGE_TTL_MS = 5 * 60 * 1000;

const toU8 = (b64url) => new Uint8Array(Buffer.from(b64url, 'base64url'));
const fromU8 = (u8) => Buffer.from(u8).toString('base64url');

function credentialCount() {
  return db.prepare('SELECT COUNT(*) AS n FROM webauthn_credentials').get().n;
}

/** Is the demo sign-in usable right now, and if not, why not. */
function demoState() {
  if (!config.demoMode) return { available: false, reason: 'DEMO_MODE is off on the server.' };
  if (realDataPresent()) {
    return {
      available: false,
      reason: 'Real audit data is present, so the demo account is disabled. Sign in with a passkey.',
    };
  }
  return { available: true, codeRequired: Boolean(config.demoAccessCode) };
}

function stashChallenge(res, { challenge, kind, email }) {
  purgeExpired();
  const info = db
    .prepare('INSERT INTO webauthn_challenges (email, challenge, kind, expires_at) VALUES (?, ?, ?, ?)')
    .run(email || null, challenge, kind, Date.now() + CHALLENGE_TTL_MS);
  res.cookie(CHALLENGE_COOKIE, String(info.lastInsertRowid), {
    ...cookieOptions(),
    maxAge: CHALLENGE_TTL_MS,
  });
}

function takeChallenge(req, res, kind) {
  const id = req.cookies?.[CHALLENGE_COOKIE];
  res.clearCookie(CHALLENGE_COOKIE, { path: '/' });
  if (!id) return null;
  const row = db.prepare('SELECT * FROM webauthn_challenges WHERE id = ? AND kind = ?').get(id, kind);
  if (row) db.prepare('DELETE FROM webauthn_challenges WHERE id = ?').run(id);
  if (!row || row.expires_at < Date.now()) return null;
  return row;
}

/** Who am I — the frontend calls this on load to decide login vs dashboard. */
authRouter.get('/me', (req, res) => {
  const demo = demoState();
  res.json({
    user: req.user ? { ...req.user, isDemo: req.user.email === config.demoEmail } : null,
    // First-run bootstrap: with no credential on file, anyone reaching the box
    // can enrol. After that, enrolment needs the invite token from .env.
    registrationOpen: credentialCount() === 0,
    inviteRequired: credentialCount() > 0 && Boolean(config.inviteToken),
    authEnabled: config.authEnabled,
    demoAvailable: demo.available,
    demoCodeRequired: Boolean(demo.codeRequired),
    demoUnavailableReason: demo.available ? null : demo.reason,
  });
});

/**
 * POST /api/auth/demo — sign in as the demo reviewer without a passkey.
 * Deliberately narrow: env-gated, disabled as soon as real data exists, and it
 * stores no credential of any kind. It is for walking someone through the
 * dashboard on mock data, not for access to a real audit.
 */
authRouter.post('/demo', (req, res) => {
  const demo = demoState();
  if (!demo.available) return res.status(403).json({ error: demo.reason });

  if (config.demoAccessCode) {
    const presented = String(req.body?.accessCode || '');
    const a = Buffer.from(crypto.createHash('sha256').update(presented).digest('hex'));
    const b = Buffer.from(crypto.createHash('sha256').update(config.demoAccessCode).digest('hex'));
    if (!crypto.timingSafeEqual(a, b)) {
      return res.status(401).json({ error: 'Wrong demo access code.' });
    }
  }

  let user = db.prepare('SELECT * FROM users WHERE email = ?').get(config.demoEmail);
  if (!user) {
    const info = db
      .prepare('INSERT INTO users (email, display_name, viewer_role) VALUES (?, ?, ?)')
      .run(config.demoEmail, config.demoName, 'coach');
    user = db.prepare('SELECT * FROM users WHERE id = ?').get(info.lastInsertRowid);
  }

  const { token } = createAuthSession(user.id);
  res.cookie(cookieName, token, cookieOptions());
  res.json({
    verified: true,
    demo: true,
    user: { email: user.email, displayName: user.display_name, isDemo: true },
  });
});

authRouter.post('/passkey/register/options', (req, res) => {
  const email = String(req.body?.email || '').trim().toLowerCase();
  const displayName = String(req.body?.displayName || '').trim() || email;
  const inviteToken = String(req.body?.inviteToken || '');
  if (!email) return res.status(400).json({ error: 'email is required.' });

  const bootstrapping = credentialCount() === 0;
  if (!bootstrapping) {
    if (!config.inviteToken || inviteToken !== config.inviteToken) {
      return res.status(403).json({ error: 'A valid invite token is required to enrol a new passkey.' });
    }
  }

  let user = db.prepare('SELECT * FROM users WHERE email = ?').get(email);
  if (!user) {
    const info = db
      .prepare('INSERT INTO users (email, display_name, viewer_role) VALUES (?, ?, ?)')
      .run(email, displayName, 'leadership');
    user = db.prepare('SELECT * FROM users WHERE id = ?').get(info.lastInsertRowid);
  }

  const existing = db
    .prepare('SELECT credential_id, transports FROM webauthn_credentials WHERE user_id = ?')
    .all(user.id);

  generateRegistrationOptions({
    rpName: config.rpName,
    rpID: config.rpId,
    userID: new Uint8Array(Buffer.from(String(user.id))),
    userName: user.email,
    userDisplayName: user.display_name,
    attestationType: 'none',
    excludeCredentials: existing.map((c) => ({
      id: c.credential_id,
      transports: c.transports ? JSON.parse(c.transports) : undefined,
    })),
    authenticatorSelection: { residentKey: 'preferred', userVerification: 'preferred' },
  })
    .then((options) => {
      stashChallenge(res, { challenge: options.challenge, kind: 'registration', email });
      res.json(options);
    })
    .catch((err) => res.status(500).json({ error: err.message }));
});

authRouter.post('/passkey/register', async (req, res, next) => {
  try {
    const stored = takeChallenge(req, res, 'registration');
    if (!stored) return res.status(400).json({ error: 'Registration challenge expired. Start again.' });

    const user = db.prepare('SELECT * FROM users WHERE email = ?').get(stored.email);
    if (!user) return res.status(400).json({ error: 'Unknown enrolment.' });

    const verification = await verifyRegistrationResponse({
      response: req.body,
      expectedChallenge: stored.challenge,
      expectedOrigin: config.origin,
      expectedRPID: config.rpId,
      requireUserVerification: false,
    });
    if (!verification.verified || !verification.registrationInfo) {
      return res.status(400).json({ error: 'Passkey registration could not be verified.' });
    }

    const { credential, credentialDeviceType, credentialBackedUp } = verification.registrationInfo;
    db.prepare(
      `INSERT INTO webauthn_credentials
         (user_id, credential_id, public_key, counter, transports, device_type, backed_up)
       VALUES (?, ?, ?, ?, ?, ?, ?)`
    ).run(
      user.id,
      credential.id,
      fromU8(credential.publicKey),
      credential.counter ?? 0,
      credential.transports ? JSON.stringify(credential.transports) : null,
      credentialDeviceType ?? null,
      credentialBackedUp ? 1 : 0
    );

    const { token } = createAuthSession(user.id);
    res.cookie(cookieName, token, cookieOptions());
    res.json({ verified: true, user: { email: user.email, displayName: user.display_name } });
  } catch (err) {
    next(err);
  }
});

authRouter.post('/passkey/login/options', (req, res) => {
  const email = String(req.body?.email || '').trim().toLowerCase();
  let allowCredentials;
  if (email) {
    const rows = db
      .prepare(
        `SELECT c.credential_id, c.transports FROM webauthn_credentials c
           JOIN users u ON u.id = c.user_id WHERE u.email = ?`
      )
      .all(email);
    allowCredentials = rows.map((c) => ({
      id: c.credential_id,
      transports: c.transports ? JSON.parse(c.transports) : undefined,
    }));
  }

  generateAuthenticationOptions({
    rpID: config.rpId,
    userVerification: 'preferred',
    ...(allowCredentials?.length ? { allowCredentials } : {}),
  })
    .then((options) => {
      stashChallenge(res, { challenge: options.challenge, kind: 'authentication', email });
      res.json(options);
    })
    .catch((err) => res.status(500).json({ error: err.message }));
});

authRouter.post('/passkey/login', async (req, res, next) => {
  try {
    const stored = takeChallenge(req, res, 'authentication');
    if (!stored) return res.status(400).json({ error: 'Login challenge expired. Start again.' });

    const credentialId = String(req.body?.id || '');
    const row = db
      .prepare(
        `SELECT c.*, u.email, u.display_name FROM webauthn_credentials c
           JOIN users u ON u.id = c.user_id WHERE c.credential_id = ?`
      )
      .get(credentialId);
    if (!row) return res.status(401).json({ error: 'Unknown passkey.' });

    const verification = await verifyAuthenticationResponse({
      response: req.body,
      expectedChallenge: stored.challenge,
      expectedOrigin: config.origin,
      expectedRPID: config.rpId,
      requireUserVerification: false,
      credential: {
        id: row.credential_id,
        publicKey: toU8(row.public_key),
        counter: row.counter,
        transports: row.transports ? JSON.parse(row.transports) : undefined,
      },
    });
    if (!verification.verified) return res.status(401).json({ error: 'Passkey verification failed.' });

    db.prepare('UPDATE webauthn_credentials SET counter = ?, last_used_at = CURRENT_TIMESTAMP WHERE id = ?').run(
      verification.authenticationInfo.newCounter,
      row.id
    );

    const { token } = createAuthSession(row.user_id);
    res.cookie(cookieName, token, cookieOptions());
    res.json({ verified: true, user: { email: row.email, displayName: row.display_name } });
  } catch (err) {
    next(err);
  }
});

authRouter.post('/logout', requireAuth, (req, res) => {
  destroyAuthSession(req.cookies?.[cookieName]);
  res.clearCookie(cookieName, { path: '/' });
  res.json({ ok: true });
});

// Kept out of the router's exported surface: used by app.js for a startup log.
export function hasAnyCredential() {
  return credentialCount() > 0;
}

