import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import http from 'node:http';
import {
  DOCS_API, GOOGLE_SCOPES, authUrl, buildMime, createDoc, createMeeting, emailFromIdToken, exchangeCode, isGoogleClientId, isGoogleClientSecret, listEvents, listenForCode, pkce, refreshAccess, sendMail,
} from '../googleauth.mjs';

// Client IDs and secrets: the shapes Google issues, and nothing else.
assert.equal(isGoogleClientId('123456789012-abc123def456.apps.googleusercontent.com'), true);
assert.equal(isGoogleClientId('not-a-client-id'), false);
assert.equal(isGoogleClientId(undefined), false);
assert.equal(isGoogleClientSecret('GOCSPX-abcdefghijklmnop'), true);
assert.equal(isGoogleClientSecret('short'), false);

// PKCE: the challenge is the SHA-256 of the verifier, base64url, with no padding.
{
  const { verifier, challenge } = pkce();
  assert.equal(challenge, crypto.createHash('sha256').update(verifier).digest('base64url'));
  assert.ok(verifier.length >= 43 && !/[+/=]/.test(verifier));
}

// The sign-in address asks for offline access, the S256 challenge and read-only calendar.
{
  const url = new URL(authUrl({ clientId: 'cid', redirect: 'http://127.0.0.1:5555/callback', state: 'st', challenge: 'ch' }));
  assert.equal(url.origin + url.pathname, 'https://accounts.google.com/o/oauth2/v2/auth');
  assert.equal(url.searchParams.get('code_challenge_method'), 'S256');
  assert.equal(url.searchParams.get('access_type'), 'offline');
  assert.equal(url.searchParams.get('redirect_uri'), 'http://127.0.0.1:5555/callback');
  assert.match(url.searchParams.get('scope'), /calendar\.events/);
  assert.equal(url.searchParams.get('state'), 'st');
}

// The loopback callback: the right state gives the code; a wrong state is refused and waits on.
{
  const cb = await listenForCode({ state: 'S1', timeout: 5000 });
  const hit = (qs) => new Promise((res, rej) => http.get(`${cb.redirect}?${qs}`, (r) => { r.resume(); r.on('end', () => res(r.statusCode)); }).on('error', rej));
  assert.equal(await hit('code=wrong&state=nope'), 200);
  assert.equal(await hit('code=abc&state=S1'), 200);
  assert.equal(await cb.wait(), 'abc');
  cb.close();
}

// The user cancels at Google: the wait fails with a plain reason.
{
  const cb = await listenForCode({ state: 'S2', timeout: 5000 });
  const p = cb.wait();
  p.catch(() => {}); // handled below
  await new Promise((res, rej) => http.get(`${cb.redirect}?error=access_denied&state=S2`, (r) => { r.resume(); r.on('end', res); }).on('error', rej));
  await assert.rejects(p, /cancelled/);
}

// The code exchange sends the verifier and returns the tokens; a refusal says why.
{
  const seen = [];
  const ok = await exchangeCode({
    clientId: 'cid', clientSecret: 'sec', code: 'code1', verifier: 'ver', redirect: 'http://127.0.0.1:1/callback',
    fetchImpl: async (url, opts) => { seen.push({ url, body: Object.fromEntries(opts.body) }); return new Response(JSON.stringify({ access_token: 'a', refresh_token: 'r', expires_in: 3599 }), { status: 200 }); },
  });
  assert.equal(ok.refresh_token, 'r');
  assert.equal(seen[0].url, 'https://oauth2.googleapis.com/token');
  assert.equal(seen[0].body.code_verifier, 'ver');
  assert.equal(seen[0].body.grant_type, 'authorization_code');
  await assert.rejects(
    exchangeCode({ clientId: 'c', clientSecret: 's', code: 'x', verifier: 'v', redirect: 'r', fetchImpl: async () => new Response(JSON.stringify({ error: 'invalid_grant', error_description: 'Bad code' }), { status: 400 }) }),
    (e) => e.status === 400 && e.googleError === 'invalid_grant' && /Bad code/.test(e.message),
  );
}

// A revoked grant comes back as invalid_grant, so the caller knows to sign in again.
{
  await assert.rejects(
    refreshAccess({ clientId: 'c', clientSecret: 's', refreshToken: 'r', fetchImpl: async () => new Response('{"error":"invalid_grant"}', { status: 400 }) }),
    (e) => e.googleError === 'invalid_grant',
  );
}

// The account's email is read from the ID token's payload.
{
  const payload = Buffer.from(JSON.stringify({ email: 'me@example.com' })).toString('base64url');
  assert.equal(emailFromIdToken(`h.${payload}.s`), 'me@example.com');
  assert.equal(emailFromIdToken('garbage'), null);
}

// Calendar: timed and all-day events in order, cancelled ones dropped, the Meet link preferred, the page as fallback.
{
  let url = '';
  const from = new Date('2026-12-01T00:00:00Z'), to = new Date('2026-12-02T00:00:00Z');
  const events = await listEvents({
    accessToken: 'tok', from, to,
    fetchImpl: async (u, opts) => {
      url = u;
      assert.equal(opts.headers.Authorization, 'Bearer tok');
      return new Response(JSON.stringify({ items: [
        { summary: 'Standup', start: { dateTime: '2026-12-01T09:00:00+05:30' }, end: { dateTime: '2026-12-01T09:15:00+05:30' }, hangoutLink: 'https://meet.google.com/abc-defg-hij' },
        { summary: 'Holiday', start: { date: '2026-12-01' }, end: { date: '2026-12-02' }, htmlLink: 'https://calendar.google.com/event?eid=1' },
        { summary: 'Dropped', status: 'cancelled', start: { dateTime: '2026-12-01T11:00:00Z' } },
        { summary: 'Call', start: { dateTime: '2026-12-01T12:00:00Z' }, end: { dateTime: '2026-12-01T12:30:00Z' }, conferenceData: { entryPoints: [{ entryPointType: 'video', uri: 'https://meet.google.com/xyz' }] } },
      ] }), { status: 200 });
    },
  });
  assert.equal(events.length, 3);
  assert.equal(events[0].title, 'Standup');
  assert.equal(events[0].link, 'https://meet.google.com/abc-defg-hij');
  assert.equal(events[1].allDay, true);
  assert.equal(events[1].link, 'https://calendar.google.com/event?eid=1');
  assert.equal(events[2].link, 'https://meet.google.com/xyz');
  assert.match(url, /singleEvents=true/);
  assert.match(url, /timeMin=2026-12-01T00%3A00%3A00\.000Z/);
  await assert.rejects(listEvents({ accessToken: 't', from, to, fetchImpl: async () => new Response('', { status: 401 }) }), (e) => e.status === 401);
}

// The scopes: calendar events, sending mail, and Docs. Never reading mail or browsing Drive.
assert.ok(GOOGLE_SCOPES.includes('https://www.googleapis.com/auth/calendar.events'));
assert.ok(GOOGLE_SCOPES.includes('https://www.googleapis.com/auth/gmail.send'));
assert.ok(GOOGLE_SCOPES.includes('https://www.googleapis.com/auth/documents'));
assert.ok(!GOOGLE_SCOPES.some((s) => /gmail\.(readonly|modify|compose)|drive/.test(s)));

// The email: addresses and subjects are checked; a non-ASCII subject is encoded; the body round-trips.
{
  const raw = buildMime({ to: 'a@example.com', subject: 'Notes from Design review', body: 'Line one\nLine two' });
  const msg = Buffer.from(raw, 'base64url').toString('utf8');
  assert.match(msg, /^To: a@example\.com\r\nSubject: Notes from Design review\r\n/);
  const bodyB64 = msg.split('\r\n\r\n')[1].replace(/\r\n/g, '');
  assert.equal(Buffer.from(bodyB64, 'base64').toString('utf8'), 'Line one\r\nLine two');
  const uni = Buffer.from(buildMime({ to: 'a@example.com', subject: 'Zoë’s plan', body: 'x' }), 'base64url').toString('utf8');
  assert.match(uni, /Subject: =\?UTF-8\?B\?/);
  assert.throws(() => buildMime({ to: 'a@example.com', subject: 'Hi\r\nBcc: evil@example.com', body: 'x' }), /line breaks/);
  assert.throws(() => buildMime({ to: 'a@example.com\r\nBcc: evil@example.com', subject: 'Hi', body: 'x' }), /address/);
  assert.throws(() => buildMime({ to: 'not-an-address', subject: 'Hi', body: 'x' }), /address/);
}

// Sending: the raw message goes to Gmail as the user; a refusal says so.
{
  let url = '', sent = null;
  const r = await sendMail({
    accessToken: 'tok', to: 'a@example.com', subject: 'Hi', body: 'Hello',
    fetchImpl: async (u, opts) => { url = u; sent = JSON.parse(opts.body); return new Response(JSON.stringify({ id: 'm1', threadId: 't1' }), { status: 200 }); },
  });
  assert.match(url, /gmail\.googleapis\.com\/gmail\/v1\/users\/me\/messages\/send$/);
  assert.ok(typeof sent.raw === 'string' && sent.raw.length > 20);
  assert.deepEqual(r, { id: 'm1', threadId: 't1' });
  await assert.rejects(sendMail({ accessToken: 't', to: 'a@example.com', subject: 'x', body: 'y', fetchImpl: async () => new Response('', { status: 403 }) }), (e) => e.status === 403);
}

// Docs: the document is created with its title, then the text is written at the start.
{
  const calls = [];
  const doc = await createDoc({
    accessToken: 'tok', title: 'Standup notes', text: 'Summary here',
    fetchImpl: async (u, opts) => {
      calls.push({ u, body: JSON.parse(opts.body) });
      if (u === DOCS_API) return new Response(JSON.stringify({ documentId: 'doc123' }), { status: 200 });
      return new Response('{}', { status: 200 });
    },
  });
  assert.equal(calls[0].body.title, 'Standup notes');
  assert.match(calls[1].u, /documents\/doc123:batchUpdate$/);
  assert.equal(calls[1].body.requests[0].insertText.text, 'Summary here');
  assert.equal(doc.link, 'https://docs.google.com/document/d/doc123/edit');
}

// Creating a meeting: a Meet link is requested from Google, the invites go to real addresses only, and the link comes back.
{
  let sent = null, url = '';
  const made = await createMeeting({
    accessToken: 'tok', title: 'Design review', start: '2026-12-02T10:00:00Z', end: '2026-12-02T10:30:00Z',
    attendees: ['a@example.com', 'not-an-email', 'b@example.com'], requestId: 'req-1',
    fetchImpl: async (u, opts) => {
      url = u; sent = JSON.parse(opts.body);
      return new Response(JSON.stringify({ id: 'ev1', hangoutLink: 'https://meet.google.com/new-meet', htmlLink: 'https://calendar.google.com/ev1' }), { status: 200 });
    },
  });
  assert.match(url, /conferenceDataVersion=1/);
  assert.match(url, /sendUpdates=all/);
  assert.equal(sent.conferenceData.createRequest.conferenceSolutionKey.type, 'hangoutsMeet');
  assert.equal(sent.conferenceData.createRequest.requestId, 'req-1');
  assert.deepEqual(sent.attendees, [{ email: 'a@example.com' }, { email: 'b@example.com' }]);
  assert.equal(made.link, 'https://meet.google.com/new-meet');
  await assert.rejects(createMeeting({ accessToken: 't', title: 'x', start: 0, end: 1000, fetchImpl: async () => new Response('', { status: 403 }) }), (e) => e.status === 403);
}

console.log('googleauth: ok');
