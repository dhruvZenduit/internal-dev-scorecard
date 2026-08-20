const jsonHeaders = { 'content-type': 'application/json' };

async function request(path, options = {}) {
  const res = await fetch(`/api${path}`, { credentials: 'same-origin', ...options });
  const text = await res.text();
  let body;
  try {
    body = text ? JSON.parse(text) : {};
  } catch {
    body = { error: text };
  }
  if (!res.ok) {
    const err = new Error(body.error || `${res.status} ${res.statusText}`);
    err.status = res.status;
    err.details = body.details;
    throw err;
  }
  return body;
}

export const api = {
  me: () => request('/auth/me'),
  logout: () => request('/auth/logout', { method: 'POST' }),

  demoLogin: (body) =>
    request('/auth/demo', { method: 'POST', headers: jsonHeaders, body: JSON.stringify(body || {}) }),

  registerOptions: (body) =>
    request('/auth/passkey/register/options', { method: 'POST', headers: jsonHeaders, body: JSON.stringify(body) }),
  register: (body) =>
    request('/auth/passkey/register', { method: 'POST', headers: jsonHeaders, body: JSON.stringify(body) }),
  loginOptions: (body) =>
    request('/auth/passkey/login/options', { method: 'POST', headers: jsonHeaders, body: JSON.stringify(body) }),
  login: (body) =>
    request('/auth/passkey/login', { method: 'POST', headers: jsonHeaders, body: JSON.stringify(body) }),

  developers: () => request('/developers'),
  developer: (id) => request(`/developers/${id}`),
  coaching: (id) => request(`/developers/${id}/coaching`),
  projects: () => request('/projects'),
  projectSessions: (id) => request(`/projects/${id}/sessions`),
  tierComparison: () => request('/tier-comparison'),
  sessions: () => request('/sessions'),
  health: () => request('/health'),
};
