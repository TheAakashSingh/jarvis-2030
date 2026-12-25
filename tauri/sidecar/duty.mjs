// Duty Officer: always-on propose → ask → run. Pure helpers here; sidekick owns timers and ask/enqueue.
import { inQuietHours } from './alerts.mjs';

export const DUTY_MINS = [5, 15, 30, 60];
export const DEFAULT_DUTY_MINS = 15;
export const listenDutyMins = (n) => (DUTY_MINS.includes(Number(n)) ? Number(n) : DEFAULT_DUTY_MINS);

/** Gates: same quiet idea as agent news. proposing: a Duty ask is already open. */
export function canDutyTick(s = {}) {
  return !!s.dutyOn
    && !s.quiet
    && !s.proposing
    && !s.busy && !s.queued && !s.voice && !s.barOpen
    && !s.onboarding && !s.intro && !s.loggingIn && !s.asking
    && !s.saidPending && !s.autoListen;
}

export function dutyQuiet(alerts = {}, now = new Date()) {
  return inQuietHours({ ...alerts, now: now instanceof Date ? now : new Date(now) });
}

/**
 * Pick one next task. Order: overdue commitments → soon meetings (prep) → goal-like facts.
 * → { key, kind, title, brief } or null.
 */
export function pickDutyCandidate({
  commitments = [],
  meetings = [],
  facts = [],
  snoozed = new Set(),
  denied = () => false,
  now = Date.now(),
} = {}) {
  const skip = (key) => snoozed.has(key) || denied(key);

  const open = (commitments ?? []).filter((c) => c && (c.status == null || c.status === 'open'));
  const overdue = open
    .filter((c) => c.due != null && c.due <= now)
    .sort((a, b) => (a.due ?? 0) - (b.due ?? 0));
  for (const c of overdue) {
    const key = `duty:commitment:${c.id}`;
    if (skip(key)) continue;
    return {
      key,
      kind: 'commitment',
      id: c.id,
      title: String(c.text ?? '').slice(0, 120),
      brief: `Help with this overdue commitment: "${c.text}". Do useful work toward it (open the right app, draft, check status). Ask only if you still need something only they know.`,
    };
  }

  const soon = (meetings ?? [])
    .map((e) => ({ ...e, t: Date.parse(e.start) }))
    .filter((e) => Number.isFinite(e.t) && e.t >= now && e.t - now <= 2 * 3600_000)
    .sort((a, b) => a.t - b.t);
  for (const e of soon) {
    const key = `duty:meeting:${e.id || e.start}`;
    if (skip(key)) continue;
    const mins = Math.max(1, Math.round((e.t - now) / 60_000));
    const name = e.title || e.summary || 'Untitled';
    return {
      key,
      kind: 'meeting',
      id: e.id || e.start,
      title: `Prep for "${name}" (in ~${mins}m)`,
      brief: `A meeting "${name}" starts in about ${mins} minutes. Prepare briefly: open the invite or doc if useful, summarize what they need, and say when you're ready. Don't join or message anyone without asking.`,
    };
  }

  const GOAL = /\b(goal|ship|build|launch|finish|working on|priority|okr)\b/i;
  for (const f of facts ?? []) {
    const text = String(f.text ?? '');
    if (!GOAL.test(text)) continue;
    const key = `duty:goal:${f.id}`;
    if (skip(key)) continue;
    return {
      key,
      kind: 'goal',
      id: f.id,
      title: text.slice(0, 120),
      brief: `Nudge progress on this lasting goal: "${text}". Take one concrete step on their computer if it helps (look, open, draft). Prefer watch_screen for multi-step app work. Don't send, pay or delete without asking.`,
    };
  }

  return null;
}

/** System message after they Allow a Duty proposal. */
export function dutyRunText(cand, { userName = 'the user', at = new Date() } = {}) {
  const when = at instanceof Date ? at.toISOString() : String(at);
  return `(System, not ${userName}: Duty Officer. ${userName} approved this run at ${when}. `
    + `Do the task below end to end. Prefer watch_screen for multi-step screen work (Cursor→browser test→fix when building). `
    + `Report briefly when done or stuck. Approved brief:\n${cand.brief})`;
}

/** How long a task rests after it ran, so the next tick picks something else instead of the same goal every few
 *  minutes (each run is a full model turn). */
export const DUTY_COOLDOWN_MS = { goal: 24 * 3600_000, commitment: 4 * 3600_000, meeting: 3 * 3600_000 };
export const dutyCooldown = (cand) => DUTY_COOLDOWN_MS[cand?.kind] ?? 6 * 3600_000;

/** Pattern id used for trust of "this kind of Duty work". */
export const dutyKindPattern = (cand) => `duty:${cand?.kind || 'task'}`;
