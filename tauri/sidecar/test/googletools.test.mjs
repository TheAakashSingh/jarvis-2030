import assert from 'node:assert/strict';
import { createGoogleTools, createNotesTools, eventsText } from '../googletools.mjs';

// A Calendar stand-in: answers the events list and the create call, and records what it was asked.
function calendar(items = []) {
  const calls = [];
  const fetchImpl = async (url, opts = {}) => {
    calls.push({ url, method: opts.method ?? 'GET', body: opts.body ? JSON.parse(opts.body) : null });
    if (opts.method === 'POST') return new Response(JSON.stringify({ id: 'ev9', hangoutLink: 'https://meet.google.com/new-abc', htmlLink: 'https://calendar/ev9' }), { status: 200 });
    return new Response(JSON.stringify({ items }), { status: 200 });
  };
  return { calls, fetchImpl };
}
const toolNamed = (tools, name) => tools.find((t) => t.name === name);
const fixed = new Date('2026-12-02T09:00:00Z');
const base = (over = {}) => ({ getToken: async () => 'tok', now: () => fixed, userName: 'Aakash', ...over });

// Next events: time, title and link, in the order Google gives them.
{
  const cal = calendar([
    { summary: 'Standup', start: { dateTime: '2026-12-02T09:30:00Z' }, end: { dateTime: '2026-12-02T09:45:00Z' }, hangoutLink: 'https://meet.google.com/aaa' },
    { summary: 'Lunch', start: { dateTime: '2026-12-02T12:00:00Z' }, end: { dateTime: '2026-12-02T13:00:00Z' } },
  ]);
  const tools = createGoogleTools(base({ fetchImpl: cal.fetchImpl }));
  const out = await toolNamed(tools, 'calendar_next').execute({}, {});
  assert.match(out, /Standup/);
  assert.match(out, /https:\/\/meet\.google\.com\/aaa/);
  assert.match(out, /Lunch/);
  assert.equal(cal.calls[0].method, 'GET');
  assert.match(cal.calls[0].url, /maxResults=5/);
}

// Not signed in: a clear message, and no call to Google.
{
  const cal = calendar();
  const tools = createGoogleTools(base({ signedIn: () => false, fetchImpl: cal.fetchImpl }));
  await assert.rejects(toolNamed(tools, 'calendar_next').execute({}, {}), /isn't signed in/);
  assert.equal(cal.calls.length, 0);
}

// Creating a meeting: nothing is sent unless the user says yes.
{
  const cal = calendar();
  const asked = [];
  const tools = createGoogleTools(base({
    fetchImpl: cal.fetchImpl,
    ask: async (opts) => { asked.push(opts); return 'no'; },
    isYes: (v) => v === 'yes',
  }));
  const out = await toolNamed(tools, 'create_meeting').execute({ title: 'Design review', start: '2026-12-02T17:00:00+05:30', minutes: 45, attendees: ['a@example.com'] }, {});
  assert.match(out, /not allowed/);
  assert.equal(cal.calls.length, 0, 'no meeting is created without a yes');
  assert.match(asked[0].placeholder, /Design review/);
  assert.match(asked[0].placeholder, /invite a@example\.com/);
}

// With a yes: the meeting is created with a Meet link and the invite goes to the attendee.
{
  const cal = calendar();
  const tools = createGoogleTools(base({
    fetchImpl: cal.fetchImpl,
    ask: async () => 'yes',
    isYes: (v) => v === 'yes',
  }));
  const out = await toolNamed(tools, 'create_meeting').execute({ title: 'Design review', start: '2026-12-02T17:00:00+05:30', minutes: 45, attendees: ['a@example.com'] }, {});
  assert.match(out, /Meet link: https:\/\/meet\.google\.com\/new-abc/);
  assert.match(out, /Invites sent to a@example\.com/);
  const post = cal.calls.find((c) => c.method === 'POST');
  assert.ok(post);
  assert.equal(post.body.attendees[0].email, 'a@example.com');
  assert.equal(post.body.conferenceData.createRequest.conferenceSolutionKey.type, 'hangoutsMeet');
}

// Creating with a bad start time is refused before any call.
{
  const cal = calendar();
  const tools = createGoogleTools(base({ fetchImpl: cal.fetchImpl, ask: async () => 'yes', isYes: () => true }));
  await assert.rejects(toolNamed(tools, 'create_meeting').execute({ title: 'x', start: 'soon' }, {}), /valid date/);
  assert.equal(cal.calls.length, 0);
}

// Join: only a meeting that starts within 15 minutes (or is on now) is opened; a later one is not.
{
  const soon = { summary: 'Soon', start: { dateTime: '2026-12-02T09:10:00Z' }, end: { dateTime: '2026-12-02T09:40:00Z' }, hangoutLink: 'https://meet.google.com/soon' };
  const later = { summary: 'Later', start: { dateTime: '2026-12-02T11:00:00Z' }, end: { dateTime: '2026-12-02T11:30:00Z' }, hangoutLink: 'https://meet.google.com/later' };
  const opened = [];
  const cal = calendar([later, soon]);
  const tools = createGoogleTools(base({ fetchImpl: cal.fetchImpl, openUrl: async (u) => opened.push(u) }));
  const out = await toolNamed(tools, 'join_meeting').execute({}, {});
  assert.match(out, /Opened "Soon"/);
  assert.deepEqual(opened, ['https://meet.google.com/soon']);

  const none = createGoogleTools(base({ fetchImpl: calendar([later]).fetchImpl, openUrl: async (u) => opened.push(u) }));
  assert.match(await toolNamed(none, 'join_meeting').execute({}, {}), /No meeting/);
  assert.equal(opened.length, 1);
}

// Email: the confirmation shows the recipient and the text; without a yes nothing is sent.
{
  const cal = calendar();
  const asked = [];
  const tools = createGoogleTools(base({ fetchImpl: cal.fetchImpl, ask: async (o) => { asked.push(o); return 'no'; }, isYes: (v) => v === 'yes' }));
  const out = await toolNamed(tools, 'send_email').execute({ to: 'a@example.com', subject: 'Notes', body: 'Summary text' }, {});
  assert.match(out, /not allowed/);
  assert.equal(cal.calls.length, 0);
  assert.match(asked[0].placeholder, /a@example\.com/);
  assert.match(asked[0].placeholder, /Summary text/);
}

// With a yes: the email goes out.
{
  const sent = [];
  const fetchImpl = async (url, opts) => { sent.push(url); return new Response(JSON.stringify({ id: 'm7' }), { status: 200 }); };
  const tools = createGoogleTools(base({ fetchImpl, ask: async () => 'yes', isYes: (v) => v === 'yes' }));
  const out = await toolNamed(tools, 'send_email').execute({ to: 'a@example.com', subject: 'Notes', body: 'Summary text' }, {});
  assert.match(out, /Sent to a@example\.com/);
  assert.match(sent[0], /gmail\.googleapis\.com/);
}

// Docs: nothing is created without a yes.
{
  const sent = [];
  const fetchImpl = async (url) => { sent.push(url); return new Response(JSON.stringify({ documentId: 'd1' }), { status: 200 }); };
  const tools = createGoogleTools(base({ fetchImpl, ask: async () => 'no', isYes: (v) => v === 'yes' }));
  assert.match(await toolNamed(tools, 'create_doc').execute({ title: 'Notes', text: 'x' }, {}), /not allowed/);
  assert.equal(sent.length, 0);
}

// Meeting notes: starting always asks; with no speech model connected it says so and does not record.
{
  const fakeNotes = (on = false) => {
    const calls = [];
    return { calls, status: () => ({ on }), start: async (o) => { calls.push(['start', o]); return { source: 'speaker.monitor' }; },
      stop: async () => { calls.push(['stop']); return { title: 'Design review', text: 'We agreed.', lines: [{ text: 'We agreed.' }] }; },
      summarizeMeeting: async () => 'Summary: agreed.' };
  };
  const asked = [];
  const ask = async (o) => { asked.push(o); return 'yes'; };
  const isYes = (v) => v === 'yes';
  const notReady = fakeNotes();
  const tools1 = createNotesTools({ notes: notReady, ask, isYes, getToken: async () => 'tok', transcriberReady: () => false });
  assert.match(await toolNamed(tools1, 'start_notes').execute({ title: 'x' }, {}), /isn't ready/);
  assert.equal(notReady.calls.length, 0);

  const ready = fakeNotes();
  const tools2 = createNotesTools({ notes: ready, ask, isYes, getToken: async () => 'tok', transcriberReady: () => true });
  assert.match(await toolNamed(tools2, 'start_notes').execute({ title: 'Design review' }, {}), /Taking notes/);
  assert.equal(ready.calls[0][0], 'start');
  assert.match(asked[0].placeholder, /Let everyone on the call know/);

  const refusing = fakeNotes();
  const tools3 = createNotesTools({ notes: refusing, ask: async () => 'no', isYes, getToken: async () => 'tok', transcriberReady: () => true });
  assert.match(await toolNamed(tools3, 'start_notes').execute({ title: 'x' }, {}), /not started/);
  assert.equal(refusing.calls.length, 0);

  // Stopping: the summary comes back; a doc is made only with a yes.
  const cal = calendar();
  const stopping = fakeNotes(true);
  const tools4 = createNotesTools({ notes: stopping, ask: async () => 'no', isYes, getToken: async () => 'tok', transcriberReady: () => true, fetchImpl: cal.fetchImpl });
  const kept = await toolNamed(tools4, 'stop_notes').execute({ save_as_doc: true }, {});
  assert.match(kept, /Summary: agreed/);
  assert.equal(cal.calls.length, 0, 'no doc without a yes');

  const docCalls = [];
  const docsFetch = async (url, opts = {}) => {
    docCalls.push({ url, body: opts.body ? JSON.parse(opts.body) : null });
    return new Response(JSON.stringify({ documentId: 'doc42' }), { status: 200 });
  };
  const stopping2 = fakeNotes(true);
  const tools5 = createNotesTools({ notes: stopping2, ask: async () => 'yes', isYes, getToken: async () => 'tok', transcriberReady: () => true, fetchImpl: docsFetch });
  const doc = await toolNamed(tools5, 'stop_notes').execute({ save_as_doc: true }, {});
  assert.match(doc, /https:\/\/docs\.google\.com\/document\/d\/doc42\/edit/);
  assert.equal(docCalls[0].body.title, 'Notes: Design review');
  assert.match(docCalls[1].body.requests[0].insertText.text, /Summary: agreed/);

  const idle = createNotesTools({ notes: fakeNotes(false), ask, isYes, getToken: async () => 'tok', transcriberReady: () => true });
  assert.equal(await toolNamed(idle, 'stop_notes').execute({}, {}), 'No notes are running.');
}

// The events text: all-day events have no time; others show a time.
{
  assert.equal(eventsText([]), 'Nothing on the calendar.');
  const text = eventsText([{ title: 'Holiday', allDay: true, start: '2026-12-02', link: null }], fixed);
  assert.match(text, /All day: Holiday/);
}

console.log('googletools: ok');
