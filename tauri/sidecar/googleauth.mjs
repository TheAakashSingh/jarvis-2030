// Sign in with the user's own Google account (OAuth 2.0 for desktop apps: PKCE, a loopback redirect to this computer,
// read-only Calendar access). The user makes the OAuth client in their own Google Cloud project (a Desktop app) and
// pastes its client ID and secret in Settings; nothing is shared with the developer. Tokens are kept in the secret
// store, never in the config or logs.
import crypto from 'node:crypto';
import http from 'node:http';

export const GOOGLE_AUTH = 'https://accounts.google.com/o/oauth2/v2/auth';
export const GOOGLE_TOKEN = 'https://oauth2.googleapis.com/token';
export const GOOGLE_CAL = 'https://www.googleapis.com/calendar/v3';
// Calendar events (read, create, invite) on the user's own calendar, and the email address. Nothing else: no mail,
// no Drive, no other calendars. Each is shown on Google's permission page when the user signs in.
export const GOOGLE_SCOPES = ['https://www.googleapis.com/auth/calendar.events', 'openid', 'email'];

// A Desktop OAuth client ID: digits, a dash, letters and digits, then .apps.googleusercontent.com.
export const isGoogleClientId = (v) => typeof v === 'string' && /^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$/.test(v.trim());
export const isGoogleClientSecret = (v) => typeof v === 'string' && /^[A-Za-z0-9_-]{16,80}$/.test(v.trim());

// PKCE: a random verifier, and its SHA-256 as the challenge sent with the sign-in page.
export function pkce() {
  const verifier = crypto.randomBytes(32).toString('base64url');
  const challenge = crypto.createHash('sha256').update(verifier).digest('base64url');
  return { verifier, challenge };
}

export function authUrl({ clientId, redirect, state, challenge, scopes = GOOGLE_SCOPES }) {
  const q = new URLSearchParams({
    client_id: clientId, redirect_uri: redirect, response_type: 'code', scope: scopes.join(' '), state,
    code_challenge: challenge, code_challenge_method: 'S256', access_type: 'offline', prompt: 'consent',
  });
  return `${GOOGLE_AUTH}?${q}`;
}

// The loopback redirect: a server on 127.0.0.1 on a free port, for one callback with the expected state.
// wait() gives the code; close() stops the server. Nothing is listened for beyond the one reply.
export function listenForCode({ state, timeout = 180000, host = '127.0.0.1' } = {}) {
  let server, timer, resolveWait, rejectWait;
  const done = new Promise((res, rej) => { resolveWait = res; rejectWait = rej; });
  const close = () => { clearTimeout(timer); try { server?.close(); } catch { /* already closed */ } };
  server = http.createServer((req, res) => {
    const u = new URL(req.url, `http://${host}`);
    if (u.pathname !== '/callback') { res.writeHead(404).end(); return; }
    const code = u.searchParams.get('code'), got = u.searchParams.get('state'), err = u.searchParams.get('error');
    const page = (text) => { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }).end(`<p>${text}</p>`); };
    if (err) { page('Sign-in was cancelled. You can close this window.'); close(); rejectWait(new Error('Google sign-in was cancelled')); return; }
    if (!code || got !== state) { page('That sign-in link did not match. Start the sign-in again from JARVIS.'); return; }
    page('Signed in. You can close this window and go back to JARVIS.');
    close(); resolveWait(code);
  });
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(0, host, () => {
      const { port } = server.address();
      timer = setTimeout(() => { close(); rejectWait(new Error('Google sign-in timed out')); }, timeout);
      resolve({ redirect: `http://${host}:${port}/callback`, wait: () => done, close });
    });
  });
}

async function tokenCall(body, fetchImpl) {
  const r = await fetchImpl(GOOGLE_TOKEN, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: new URLSearchParams(body), signal: AbortSignal.timeout(15000) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Error(`Google refused the sign-in: ${String(j.error_description ?? j.error ?? r.status).slice(0, 160)}`);
    e.status = r.status; e.googleError = j.error ?? null;
    throw e;
  }
  return j;
}

// The code for tokens. Returns { access_token, refresh_token, expires_in, id_token }.
export function exchangeCode({ clientId, clientSecret, code, verifier, redirect, fetchImpl = fetch }) {
  return tokenCall({ client_id: clientId, client_secret: clientSecret, code, code_verifier: verifier, redirect_uri: redirect, grant_type: 'authorization_code' }, fetchImpl);
}

// A new access token from the saved refresh token. invalid_grant means the user revoked access: sign in again.
export function refreshAccess({ clientId, clientSecret, refreshToken, fetchImpl = fetch }) {
  return tokenCall({ client_id: clientId, client_secret: clientSecret, refresh_token: refreshToken, grant_type: 'refresh_token' }, fetchImpl);
}

// The email the account signed in as, from the ID token's payload (no signature check needed: it came from Google
// over TLS in this exchange).
export function emailFromIdToken(idToken) {
  try { return JSON.parse(Buffer.from(String(idToken).split('.')[1], 'base64url').toString('utf8')).email ?? null; } catch { return null; }
}

// A new meeting on the primary calendar, with a Google Meet link made by Google, and invites to the attendees (Google
// emails them). Returns { id, link (the Meet), htmlLink (the event's page) }.
export async function createMeeting({ accessToken, title, start, end, attendees = [], timeZone = 'UTC', fetchImpl = fetch, requestId = crypto.randomUUID() }) {
  const body = {
    summary: String(title ?? 'Meeting').slice(0, 200),
    start: { dateTime: new Date(start).toISOString(), timeZone },
    end: { dateTime: new Date(end).toISOString(), timeZone },
    attendees: attendees.filter((a) => typeof a === 'string' && a.includes('@')).slice(0, 50).map((email) => ({ email })),
    conferenceData: { createRequest: { requestId, conferenceSolutionKey: { type: 'hangoutsMeet' } } },
  };
  const r = await fetchImpl(`${GOOGLE_CAL}/calendars/primary/events?conferenceDataVersion=1&sendUpdates=all`, {
    method: 'POST', headers: { Authorization: `Bearer ${accessToken}`, 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(20000),
  });
  if (!r.ok) { const e = new Error(`Google Calendar could not create the meeting (${r.status})`); e.status = r.status; throw e; }
  const j = await r.json();
  return { id: j.id, link: j.hangoutLink ?? null, htmlLink: j.htmlLink ?? null };
}

// The next meetings on the primary calendar, in time order: { title, start, end, allDay, link }. link is the video
// call (Google Meet) when the event has one, else the event's page.
export async function listEvents({ accessToken, from, to, max = 20, fetchImpl = fetch }) {
  const q = new URLSearchParams({ timeMin: from.toISOString(), timeMax: to.toISOString(), singleEvents: 'true', orderBy: 'startTime', maxResults: String(max) });
  const r = await fetchImpl(`${GOOGLE_CAL}/calendars/primary/events?${q}`, { headers: { Authorization: `Bearer ${accessToken}` }, signal: AbortSignal.timeout(15000) });
  if (!r.ok) { const e = new Error(`Google Calendar answered ${r.status}`); e.status = r.status; throw e; }
  const j = await r.json();
  return (j.items ?? []).filter((ev) => ev.status !== 'cancelled').map((ev) => {
    const allDay = !!ev.start?.date && !ev.start?.dateTime;
    const video = (ev.conferenceData?.entryPoints ?? []).find((p) => p.entryPointType === 'video')?.uri;
    return {
      title: String(ev.summary ?? '(no title)').slice(0, 200),
      start: ev.start?.dateTime ?? ev.start?.date ?? null,
      end: ev.end?.dateTime ?? ev.end?.date ?? null,
      allDay,
      link: ev.hangoutLink ?? video ?? ev.htmlLink ?? null,
    };
  });
}
