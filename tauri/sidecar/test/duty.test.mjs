// Duty Officer gates and candidate picking. Run: npm test
import assert from 'node:assert/strict';
import {
  canDutyTick, dutyCooldown, dutyKindPattern, dutyQuiet, dutyRunText, listenDutyMins, pickDutyCandidate, DUTY_MINS, DEFAULT_DUTY_MINS,
} from '../duty.mjs';

assert.equal(listenDutyMins(15), 15);
assert.equal(listenDutyMins(99), DEFAULT_DUTY_MINS);
assert.ok(DUTY_MINS.includes(30));

const idle = {
  dutyOn: true, quiet: false, proposing: false,
  busy: false, queued: false, voice: false, barOpen: false,
  onboarding: false, intro: false, loggingIn: false, asking: false,
  saidPending: false, autoListen: false,
};
assert.equal(canDutyTick(idle), true);
for (const [k, v] of [['busy', true], ['queued', 1], ['voice', true], ['barOpen', true], ['proposing', true],
  ['quiet', true], ['dutyOn', false], ['asking', true], ['saidPending', true], ['onboarding', true]]) {
  assert.equal(canDutyTick({ ...idle, [k]: v }), false, `blocked when ${k}=${v}`);
}

assert.equal(dutyQuiet({ dnd: true }), true);
assert.equal(dutyQuiet({ quietStart: 22, quietEnd: 8, dnd: false }, new Date(2026, 0, 1, 23)), true);
assert.equal(dutyQuiet({ quietStart: 22, quietEnd: 8, dnd: false }, new Date(2026, 0, 1, 12)), false);

const now = Date.UTC(2026, 0, 15, 12);
const overdue = pickDutyCandidate({
  commitments: [{ id: 'c1', text: 'Finish slides', due: now - 3600_000, status: 'open' }],
  meetings: [], facts: [], now,
});
assert.equal(overdue?.kind, 'commitment');
assert.equal(overdue?.key, 'duty:commitment:c1');
assert.equal(dutyKindPattern(overdue), 'duty:commitment');

const snoozed = pickDutyCandidate({
  commitments: [{ id: 'c1', text: 'Finish slides', due: now - 1000, status: 'open' }],
  snoozed: new Set(['duty:commitment:c1']),
  now,
});
assert.equal(snoozed, null, 'snoozed commitment is skipped');

const denied = pickDutyCandidate({
  commitments: [{ id: 'c1', text: 'Finish slides', due: now - 1000, status: 'open' }],
  denied: (k) => k === 'duty:commitment:c1',
  now,
});
assert.equal(denied, null);

const meeting = pickDutyCandidate({
  commitments: [],
  meetings: [{ id: 'm1', title: 'Standup', start: new Date(now + 30 * 60_000).toISOString() }],
  facts: [], now,
});
assert.equal(meeting?.kind, 'meeting');
assert.match(meeting.title, /Standup/);

const goal = pickDutyCandidate({
  commitments: [], meetings: [],
  facts: [{ id: 'f1', text: 'Working on shipping the Jarvis duty mode' }],
  now,
});
assert.equal(goal?.kind, 'goal');

const run = dutyRunText(overdue, { userName: 'Aakash', at: new Date(now) });
assert.match(run, /Duty Officer/);
assert.match(run, /Aakash approved/);
assert.match(run, /Finish slides/);
assert.match(run, /watch_screen/);

// A task that ran rests before it can be picked again (the same goal used to rerun every 5 minutes).
assert.equal(dutyCooldown({ kind: 'goal' }), 24 * 3600_000);
assert.equal(dutyCooldown({ kind: 'commitment' }), 4 * 3600_000);
assert.ok(dutyCooldown({ kind: 'other' }) > 60 * 60_000, 'unknown kinds still rest');
{
  const facts = [{ id: 'g1', text: 'Goal: ship Jarvis 2030' }];
  const first = pickDutyCandidate({ facts });
  assert.equal(first.key, 'duty:goal:g1');
  assert.equal(pickDutyCandidate({ facts, snoozed: new Set([first.key]) }), null, 'a resting goal is not picked again');
}

console.log('duty ok');
