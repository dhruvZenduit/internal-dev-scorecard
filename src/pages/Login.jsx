import { useState } from 'react';
import { startRegistration, startAuthentication } from '@simplewebauthn/browser';
import { api } from '../lib/api.js';
import { Notice } from '../components/ui.jsx';

/**
 * Passkeys only — there is no password field anywhere in this tool.
 * Enrolment is open while no credential exists (first run on the Mac Mini);
 * after that it needs the invite token from the server's .env.
 */
export function Login({ status, onSignedIn }) {
  const [email, setEmail] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [inviteToken, setInviteToken] = useState('');
  const [accessCode, setAccessCode] = useState('');
  const [mode, setMode] = useState(status?.registrationOpen ? 'register' : 'login');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const run = async (fn) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err.message || String(err));
    } finally {
      setBusy(false);
    }
  };

  const doRegister = () =>
    run(async () => {
      const options = await api.registerOptions({ email, displayName, inviteToken });
      const attestation = await startRegistration({ optionsJSON: options });
      const result = await api.register(attestation);
      if (result.verified) onSignedIn();
    });

  const doLogin = () =>
    run(async () => {
      const options = await api.loginOptions({ email });
      const assertion = await startAuthentication({ optionsJSON: options });
      const result = await api.login(assertion);
      if (result.verified) onSignedIn();
    });

  const doDemo = () =>
    run(async () => {
      const result = await api.demoLogin({ accessCode });
      if (result.verified) onSignedIn();
    });

  return (
    <div className="login-wrap">
      <div className="card login-card">
        <h1>ZenduIT DevScope</h1>
        <p>
          Internal developer assessment. Passkey sign-in only — no passwords are stored, and no data
          leaves company infrastructure.
        </p>

        {error ? (
          <div style={{ marginBottom: 14 }}>
            <Notice kind="error">{error}</Notice>
          </div>
        ) : null}

        {mode === 'register' ? (
          <>
            {status?.registrationOpen ? (
              <div style={{ marginBottom: 14 }}>
                <Notice>
                  No passkey is enrolled yet, so this first enrolment is open. Every later one needs the
                  invite token.
                </Notice>
              </div>
            ) : null}

            <div className="field">
              <label htmlFor="email">Work email</label>
              <input
                id="email"
                type="email"
                autoComplete="username webauthn"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="name">Display name</label>
              <input id="name" value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
            </div>
            {!status?.registrationOpen ? (
              <div className="field">
                <label htmlFor="invite">Invite token</label>
                <input
                  id="invite"
                  type="password"
                  value={inviteToken}
                  onChange={(e) => setInviteToken(e.target.value)}
                />
              </div>
            ) : null}

            <button className="primary" disabled={busy || !email} onClick={doRegister}>
              {busy ? 'Enrolling…' : 'Enrol a passkey'}
            </button>
            <button style={{ marginLeft: 8 }} disabled={busy} onClick={() => setMode('login')}>
              I already have one
            </button>
          </>
        ) : (
          <>
            <div className="field">
              <label htmlFor="login-email">Work email (optional)</label>
              <input
                id="login-email"
                type="email"
                autoComplete="username webauthn"
                placeholder="Leave blank to pick a passkey"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
            <button className="primary" disabled={busy} onClick={doLogin}>
              {busy ? 'Waiting for your passkey…' : 'Sign in with a passkey'}
            </button>
            <button style={{ marginLeft: 8 }} disabled={busy} onClick={() => setMode('register')}>
              Enrol a new passkey
            </button>
          </>
        )}

        {status?.demoAvailable ? (
          <div className="demo-block">
            <p className="demo-note">
              Or look around on mock data. The demo account is read-only in practice — every developer
              in it is invented, and it stops working as soon as real audit data exists.
            </p>
            {status.demoCodeRequired ? (
              <div className="field">
                <label htmlFor="access-code">Demo access code</label>
                <input
                  id="access-code"
                  type="password"
                  value={accessCode}
                  onChange={(e) => setAccessCode(e.target.value)}
                />
              </div>
            ) : null}
            <button disabled={busy} onClick={doDemo}>
              {busy ? 'Signing in…' : 'Continue with the demo account'}
            </button>
          </div>
        ) : status?.demoUnavailableReason && status.demoUnavailableReason.includes('Real audit data') ? (
          <p className="demo-note">
            The demo account is disabled because real audit data is present.
          </p>
        ) : null}
      </div>
    </div>
  );
}
