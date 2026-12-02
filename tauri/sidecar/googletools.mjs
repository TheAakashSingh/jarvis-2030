// The Google tools: what Jarvis can do with the user's own signed-in Google account. Calendar now (list, join,
// create a meeting); email and docs in a later step. Anything that sends an invite asks first, and nothing is
// created without a yes. Built like createMcpTools in mcp.mjs: the sidecar passes in the token, the confirmation and
// the allow-actions check.
import { z } from 'zod';
import { createDoc, createMeeting, listEvents, sendMail } from './googleauth.mjs';

const MINUTE = 60_000, DAY = 24 * 60 * MINUTE;
// A short time for a list: "9:00 AM", or the weekday for a later day.
export function whenText(iso, now = new Date()) {
  const d = new Date(iso);
  const sameDay = d.toDateString() === now.toDateString();
  return sameDay
    ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : d.toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' });
}

// One line per event: when, title, and the link to join (when there is one).
export function eventsText(events, now = new Date()) {
  if (!events.length) return 'Nothing on the calendar.';
  return events.map((e) => {
    const when = e.allDay ? 'All day' : whenText(e.start, now);
    return `- ${when}: ${e.title}${e.link ? ` (${e.link})` : ''}`;
  }).join('\n');
}

// Meeting notes tools: start (always asks first, since the people on the call should know), stop, and hand over a
// summary as a Google Doc. A transcript needs the speech model connected; until then start says so.
export function createNotesTools({ notes, ask, isYes, allowActions = () => true, getToken, transcriberReady = () => false, userName = 'the user', fetchImpl = fetch, ui = () => {} }) {
  // Always asks, even when the "skip the questions" setting is on: recording someone's meeting needs a yes each time.
  const confirm = async (question, ctx) => isYes(await ask({ placeholder: question, choices: ['Allow', "Don't allow"] }, ctx?.signal));
  return [
    {
      name: 'start_notes',
      description: `Start taking notes on the meeting audio playing on ${userName}'s computer (the other people's voices). JARVIS does not join the call. Everyone on the call should be told. It asks ${userName} to allow it first, every time.`,
      parameters: z.object({ title: z.string().min(1).max(200) }),
      timeoutMs: 120_000, executionMode: 'sequential',
      execute: async ({ title }, ctx) => {
        if (!allowActions()) throw new Error('Actions are off, so notes were not started.');
        if (!transcriberReady()) return "Notes can't start yet: the speech model that turns the audio into words isn't ready (download it on the Listening page).";
        if (notes.status().on) return 'Notes are already on for this meeting.';
        const ok = await confirm(`Take notes on the meeting audio for "${title}"? Let everyone on the call know.`, ctx);
        if (!ok) return 'Notes not started: it was not allowed.';
        const started = await notes.start({ title });
        ui({ kind: 'notes', on: true, title: String(title).slice(0, 80) });
        return `Taking notes on "${title}" now. Say "end notes" when the meeting is over. (${started.source})`;
      },
    },
    {
      name: 'stop_notes',
      description: `Stop the meeting notes and write a summary. If ${userName} asks, the summary becomes a Google Doc (asks first).`,
      parameters: z.object({ save_as_doc: z.boolean().optional() }),
      timeoutMs: 600_000, executionMode: 'sequential',
      execute: async ({ save_as_doc: saveAsDoc = false }, ctx) => {
        if (!notes.status().on) return 'No notes are running.';
        const meeting = await notes.stop();
        ui({ kind: 'notes', on: false });
        const summary = await notes.summarizeMeeting(meeting);
        if (!saveAsDoc) return `Notes on "${meeting.title}" are saved. Summary:\n${summary}`;
        const ok = await confirm(`Save the summary of "${meeting.title}" as a Google Doc?`, ctx);
        if (!ok) return `Notes saved, not put in a doc. Summary:\n${summary}`;
        const doc = await createDoc({ accessToken: await getToken(), title: `Notes: ${meeting.title}`, text: summary, fetchImpl });
        return `Notes on "${meeting.title}" saved as a Google Doc: ${doc.link}`;
      },
    },
  ];
}

// Today on the calendar, from local midnight to the next one: the text the morning briefing uses.
export async function todayMeetingsText({ getToken, fetchImpl = fetch, now = new Date() }) {
  const from = new Date(now); from.setHours(0, 0, 0, 0);
  const events = await listEvents({ accessToken: await getToken(), from, to: new Date(from.getTime() + DAY), max: 20, fetchImpl });
  return eventsText(events, now);
}

export function createGoogleTools({
  getToken, signedIn = () => true, ask, isYes, openUrl = () => {}, allowActions = () => true, skipAllow = () => false,
  userName = 'the user', fetchImpl = fetch, now = () => new Date(),
}) {
  const need = () => {
    if (!signedIn()) throw new Error(`Google isn't signed in yet. ${userName} can sign in under General in the panel.`);
    if (!allowActions()) throw new Error('Actions are off, so this calendar step was not taken.');
  };
  const confirm = async (question, ctx) => {
    if (skipAllow()) return true;
    return isYes(await ask({ placeholder: question, choices: ['Allow', "Don't allow"] }, ctx?.signal));
  };
  return [
    {
      name: 'calendar_next',
      description: `List ${userName}'s next calendar events (the next 7 days, up to 5), with their video links when they have one.`,
      parameters: z.object({}),
      timeoutMs: 30_000, executionMode: 'sequential',
      execute: async () => {
        need();
        const t = now();
        const events = await listEvents({ accessToken: await getToken(), from: t, to: new Date(t.getTime() + 7 * DAY), max: 5, fetchImpl });
        return eventsText(events, t);
      },
    },
    {
      name: 'join_meeting',
      description: `Open the video link of ${userName}'s next meeting that starts within 15 minutes (or is in progress) in their browser, so they join as themselves. Nothing is joined on their behalf.`,
      parameters: z.object({}),
      timeoutMs: 30_000, executionMode: 'sequential',
      execute: async () => {
        need();
        const t = now();
        const events = await listEvents({ accessToken: await getToken(), from: new Date(t.getTime() - 2 * 60 * MINUTE), to: new Date(t.getTime() + 15 * MINUTE), max: 10, fetchImpl });
        const ready = events.find((e) => e.link && !e.allDay && new Date(e.end) > t && new Date(e.start) <= new Date(t.getTime() + 15 * MINUTE));
        if (!ready) return 'No meeting with a link starts in the next 15 minutes.';
        await openUrl(ready.link);
        return `Opened "${ready.title}" in the browser.`;
      },
    },
    {
      name: 'send_email',
      description: `Send an email from ${userName}'s own Gmail account. Use only when ${userName} asks to send something. Shows the email and asks ${userName} to allow it first; nothing is sent without a yes.`,
      parameters: z.object({
        to: z.string().email(),
        subject: z.string().min(1).max(200),
        body: z.string().min(1).max(20000),
      }),
      timeoutMs: 120_000, executionMode: 'sequential',
      execute: async ({ to, subject, body }, ctx) => {
        need();
        const preview = body.length > 300 ? `${body.slice(0, 300)}...` : body;
        const ok = await confirm(`Send to ${to}, subject "${subject}": ${preview}`, ctx);
        if (!ok) return 'Not sent: the email was not allowed.';
        const sent = await sendMail({ accessToken: await getToken(), to, subject, body, fetchImpl });
        return `Sent to ${to}.${sent.id ? ` Gmail id ${sent.id}.` : ''}`;
      },
    },
    {
      name: 'create_doc',
      description: `Create a Google Doc in ${userName}'s Google Drive with the given text (for notes, summaries, plans). It asks ${userName} to allow it first.`,
      parameters: z.object({
        title: z.string().min(1).max(200),
        text: z.string().max(100000),
      }),
      timeoutMs: 120_000, executionMode: 'sequential',
      execute: async ({ title, text }, ctx) => {
        need();
        const ok = await confirm(`Create a Google Doc titled "${title}" (${text.length} characters)?`, ctx);
        if (!ok) return 'Not created: the document was not allowed.';
        const doc = await createDoc({ accessToken: await getToken(), title, text, fetchImpl });
        return `Created "${title}". Link: ${doc.link}`;
      },
    },
    {
      name: 'create_meeting',
      description: `Create a Google Calendar meeting with a Google Meet link, and invite the people given (Google emails them). Use only when ${userName} asks for a meeting. It asks ${userName} to allow it first.`,
      parameters: z.object({
        title: z.string().min(1).max(200),
        start: z.string().describe('When it starts, as an ISO 8601 time with its offset (e.g. 2026-12-02T17:00:00+05:30)'),
        minutes: z.number().int().min(5).max(480).optional().describe('Length in minutes (default 30)'),
        attendees: z.array(z.string().email()).max(50).optional(),
        time_zone: z.string().max(60).optional().describe('IANA time zone (default UTC)'),
      }),
      timeoutMs: 120_000, executionMode: 'sequential',
      execute: async ({ title, start, minutes = 30, attendees = [], time_zone: timeZone = 'UTC' }, ctx) => {
        need();
        const begin = new Date(start);
        if (Number.isNaN(begin.getTime())) throw new Error("That start time isn't a valid date and time.");
        const end = new Date(begin.getTime() + minutes * MINUTE);
        const who = attendees.length ? ` and invite ${attendees.join(', ')}` : '';
        const ok = await confirm(`Create "${title}" from ${whenText(begin, now())} for ${minutes} minutes${who}?`, ctx);
        if (!ok) return 'Not created: the meeting was not allowed.';
        const made = await createMeeting({ accessToken: await getToken(), title, start: begin, end, attendees, timeZone, fetchImpl });
        return `Created "${title}" for ${whenText(begin, now())}.${made.link ? ` Meet link: ${made.link}` : ''}${attendees.length ? ` Invites sent to ${attendees.join(', ')}.` : ''}`;
      },
    },
  ];
}
