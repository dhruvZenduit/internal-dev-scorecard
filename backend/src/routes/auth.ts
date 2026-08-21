import crypto from 'node:crypto';
import { Router } from 'express';
import type { Request, Response } from 'express';
import {
  generateRegistrationOptions,
  verifyRegistrationResponse,
  generateAuthenticationOptions,
  verifyAuthenticationResponse,
} from '@simplewebauthn/server';
import type {
  AuthenticationResponseJSON,
  AuthenticatorTransportFuture,
  RegistrationResponseJSON,
} from '@simplewebauthn/server';
import { config, cookieName } from '../config.js';
import { all, one, run, realDataPresent } from '../services/db.js';
import {
  createAuthSession,
  destroyAuthSession,
  cookieOptions,
  requireAuth,
  purgeExpired,
} from '../middleware/auth.js';
import type { ChallengeRow, CredentialRow, UserRow } from '../types.js';

export const authRouter: Router = Router();

const CHALLENGE_COOKIE = 'devscope_challenge';
const CHALLENGE_TTL_MS = 5 * 60 * 1000;

// Copied into a fresh Uint8Array: a Buffer's backing store types as
// ArrayBufferLike, which the WebAuthn types reject.
const toU8 = (b64url: string): Uint8Array<ArrayBuffer> => {
  const buf = Buffer.from(b64url, 'base64url');
  const out = new Uint8Array(buf.byteLength);
  out.set(buf);
  return out;
};
const fromU8 = (u8: Uint8Array): string => Buffer.from(u8).toString('base64url');

const parseTransports = (raw: string | null): AuthenticatorTransportFuture[] | undefined =>
  raw ? (JSON.parse(raw) as AuthenticatorTransportFuture[]) : undefined;

type CredentialLookup = Pick<CredentialRow, 'credential_id' | 'transports'>;

/** Credentials already enrolled for one user — used to build excludeCredentials. */
function credentialsForUser(userId: number): CredentialLookup[] {
  return all<CredentialLookup>(
    'SELECT credential_id, transports FROM webauthn_credentials WHERE user_id = ?',
    userId
  );
}

/** Credentials for one email — used to narrow allowCredentials at login. */
function credentialsForEmail(email: string): CredentialLookup[] {
  return all<CredentialLookup>(
    `SELECT c.credential_id, c.transports FROM webauthn_credentials c
       JOIN users u ON u.id = c.user_id WHERE u.email = ?`,
    email
  );
}

function credentialCount(): number {
  return one<{ n: number }>('SELECT COUNT(*) AS n FROM webauthn_credentials')?.n ?? 0;
}

type DemoState =
  | { available: true; codeRequired: boolean; reason?: undefined }
  | { available: false; codeRequired?: undefined; reason: string };

/** Is the demo sign-in usable right now, and if not, why not. */
function demoState(): DemoState {
  if (!config.demoMode) return { available: false, reason: 'DEMO_MODE is off on the server.' };
  if (realDataPresent()) {
    return {
      available: false,
      reason: 'Real audit data is present, so the demo account is disabled. Sign in with a passkey.',
    };
  }
  return { available: true, codeRequired: Boolean(config.demoAccessCode) };
}

function stashChallenge(
  res: Response,
  input: { challenge: string; kind: ChallengeRow['kind']; email?: string }
): void {
  purgeExpired();
  const info = run(
    'INSERT INTO webauthn_challenges (email, challenge, kind, expires_at) VALUES (?, ?, ?, ?)',
    input.email || null,
    input.challenge,
    input.kind,
    Date.now() + CHALLENGE_TTL_MS
  );
  res.cookie(CHALLENGE_COOKIE, String(info.lastInsertRowid), {
    ...cookieOptions(),
    maxAge: CHALLENGE_TTL_MS,
  });
}

function takeChallenge(req: Request, res: Response, kind: ChallengeRow['kind']): ChallengeRow | null {
  const id = req.cookies?.[CHALLENGE_COOKIE] as string | undefined;
  res.clearCookie(CHALLENGE_COOKIE, { path: '/' });
  if (!id) return null;

  const row = one<ChallengeRow>('SELECT * FROM webauthn_challenges WHERE id = ? AND kind = ?', id, kind);
  if (row) run('DELETE FROM webauthn_challenges WHERE id = ?', id);
  if (!row || row.expires_at < Date.now()) return null;
  return row;
}

function findOrCreateUser(email: string, displayName: string, viewerRole: UserRow['viewer_role']): UserRow {
  const existing = one<UserRow>('SELECT * FROM users WHERE email = ?', email);
  if (existing) return existing;
  const info = run(
    'INSERT INTO users (email, display_name, viewer_role) VALUES (?, ?, ?)',
    email,
    displayName,
    viewerRole
  );
  return one<UserRow>('SELECT * FROM users WHERE id = ?', Number(info.lastInsertRowid))!;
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
  if (!demo.available) {
    res.status(403).json({ error: demo.reason });
    return;
  }

  if (config.demoAccessCode) {
    const presented = String((req.body as { accessCode?: unknown } | undefined)?.accessCode ?? '');
    const a = Buffer.from(crypto.createHash('sha256').update(presented).digest('hex'));
    const b = Buffer.from(crypto.createHash('sha256').update(config.demoAccessCode).digest('hex'));
    if (!crypto.timingSafeEqual(a, b)) {
      res.status(401).json({ error: 'Wrong demo access code.' });
      return;
    }
  }

  const user = findOrCreateUser(config.demoEmail, config.demoName, 'coach');
  const { token } = createAuthSession(user.id);
  res.cookie(cookieName, token, cookieOptions());
  res.json({
    verified: true,
    demo: true,
    user: { email: user.email, displayName: user.display_name, isDemo: true },
  });
});

authRouter.post('/passkey/register/options', async (req, res, next) => {
  try {
    const body = (req.body ?? {}) as { email?: unknown; displayName?: unknown; inviteToken?: unknown };
    const email = String(body.email ?? '').trim().toLowerCase();
    const displayName = String(body.displayName ?? '').trim() || email;
    const inviteToken = String(body.inviteToken ?? '');

    if (!email) {
      res.status(400).json({ error: 'email is required.' });
      return;
    }

    const bootstrapping = credentialCount() === 0;
    if (!bootstrapping && (!config.inviteToken || inviteToken !== config.inviteToken)) {
      res.status(403).json({ error: 'A valid invite token is required to enrol a new passkey.' });
      return;
    }

    const user = findOrCreateUser(email, displayName, 'leadership');
    const existing = credentialsForUser(user.id);

    const options = await generateRegistrationOptions({
      rpName: config.rpName,
      rpID: config.rpId,
      userID: new Uint8Array(Buffer.from(String(user.id))),
      userName: user.email,
      userDisplayName: user.display_name,
      attestationType: 'none',
      excludeCredentials: existing.map((c) => ({
        id: c.credential_id,
        transports: parseTransports(c.transports),
      })),
      authenticatorSelection: { residentKey: 'preferred', userVerification: 'preferred' },
    });

    stashChallenge(res, { challenge: options.challenge, kind: 'registration', email });
    res.json(options);
  } catch (err) {
    next(err);
  }
});

authRouter.post('/passkey/register', async (req, res, next) => {
  try {
    const stored = takeChallenge(req, res, 'registration');
    if (!stored) {
      res.status(400).json({ error: 'Registration challenge expired. Start again.' });
      return;
    }

    const user = stored.email
      ? one<UserRow>('SELECT * FROM users WHERE email = ?', stored.email)
      : undefined;
    if (!user) {
      res.status(400).json({ error: 'Unknown enrolment.' });
      return;
    }

    const verification = await verifyRegistrationResponse({
      response: req.body as RegistrationResponseJSON,
      expectedChallenge: stored.challenge,
      expectedOrigin: config.origin,
      expectedRPID: config.rpId,
      requireUserVerification: false,
    });

    if (!verification.verified || !verification.registrationInfo) {
      res.status(400).json({ error: 'Passkey registration could not be verified.' });
      return;
    }

    const { credential, credentialDeviceType, credentialBackedUp } = verification.registrationInfo;
    run(
      `INSERT INTO webauthn_credentials
         (user_id, credential_id, public_key, counter, transports, device_type, backed_up)
       VALUES (?, ?, ?, ?, ?, ?, ?)`,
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

authRouter.post('/passkey/login/options', async (req, res, next) => {
  try {
    const email = String((req.body as { email?: unknown } | undefined)?.email ?? '')
      .trim()
      .toLowerCase();

    const allowCredentials = email
      ? credentialsForEmail(email).map((c) => ({
          id: c.credential_id,
          transports: parseTransports(c.transports),
        }))
      : undefined;

    const options = await generateAuthenticationOptions({
      rpID: config.rpId,
      userVerification: 'preferred',
      ...(allowCredentials?.length ? { allowCredentials } : {}),
    });

    stashChallenge(res, { challenge: options.challenge, kind: 'authentication', email });
    res.json(options);
  } catch (err) {
    next(err);
  }
});

authRouter.post('/passkey/login', async (req, res, next) => {
  try {
    const stored = takeChallenge(req, res, 'authentication');
    if (!stored) {
      res.status(400).json({ error: 'Login challenge expired. Start again.' });
      return;
    }

    const body = req.body as AuthenticationResponseJSON;
    const row = one<CredentialRow & { email: string; display_name: string }>(
      `SELECT c.*, u.email, u.display_name FROM webauthn_credentials c
         JOIN users u ON u.id = c.user_id WHERE c.credential_id = ?`,
      String(body?.id ?? '')
    );
    if (!row) {
      res.status(401).json({ error: 'Unknown passkey.' });
      return;
    }

    const verification = await verifyAuthenticationResponse({
      response: body,
      expectedChallenge: stored.challenge,
      expectedOrigin: config.origin,
      expectedRPID: config.rpId,
      requireUserVerification: false,
      credential: {
        id: row.credential_id,
        publicKey: toU8(row.public_key),
        counter: row.counter,
        transports: parseTransports(row.transports),
      },
    });

    if (!verification.verified) {
      res.status(401).json({ error: 'Passkey verification failed.' });
      return;
    }

    run(
      'UPDATE webauthn_credentials SET counter = ?, last_used_at = CURRENT_TIMESTAMP WHERE id = ?',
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
  destroyAuthSession(req.cookies?.[cookieName] as string | undefined);
  res.clearCookie(cookieName, { path: '/' });
  res.json({ ok: true });
});
