import assert from 'node:assert/strict';
import {
  alertTick, batteryText, commandFailText, DEFAULT_ALERTS, diskText, inQuietHours, meetingSoonText,
} from '../alerts.mjs';

assert.equal(inQuietHours({ quietStart: 22, quietEnd: 8, now: new Date('2026-12-01T23:00:00') }), true);
assert.equal(inQuietHours({ quietStart: 22, quietEnd: 8, now: new Date('2026-12-01T10:00:00') }), false);
assert.equal(inQuietHours({ quietStart: 9, quietEnd: 17, now: new Date('2026-12-01T12:00:00') }), true);
assert.equal(inQuietHours({ dnd: true, now: new Date('2026-12-01T12:00:00') }), true);
assert.equal(inQuietHours({ quietStart: 22, quietEnd: 22, now: new Date('2026-12-01T22:00:00') }), false);

{
  const now = Date.parse('2026-12-01T12:00:00Z');
  const events = [
    { id: 'a', title: 'Design', start: new Date(now + 8 * 60_000).toISOString() },
    { id: 'b', title: 'Later', start: new Date(now + 30 * 60_000).toISOString() },
  ];
  assert.match(meetingSoonText(events, { now }), /Design.*8 minute/);
  assert.equal(meetingSoonText(events, { now, withinMs: 5 * 60_000 }), null);
}

assert.match(batteryText({ percent: 15, charging: false }), /15 percent/);
assert.equal(batteryText({ percent: 15, charging: true }), null);
assert.equal(batteryText({ percent: 50, charging: false }), null);

assert.match(diskText({ freeBytes: 2 * 1024 ** 3 }), /2 GB/);
assert.equal(diskText({ freeBytes: 10 * 1024 ** 3 }), null);
assert.match(commandFailText({ title: 'backup', code: 1 }), /backup.*exit 1/);
assert.equal(commandFailText({ code: 0 }), null);

{
  const now = Date.parse('2026-12-01T12:00:00Z');
  const seen = new Set();
  const fired = await alertTick({
    config: { ...DEFAULT_ALERTS, quietStart: 22, quietEnd: 8 },
    now,
    seen,
    listMeetings: async () => [{ id: 'm1', title: 'Standup', start: new Date(now + 5 * 60_000).toISOString() }],
    battery: { percent: 12, charging: false },
    disk: { freeBytes: 1.5 * 1024 ** 3 },
    commandFails: [{ id: 'c1', title: 'sync', code: 2 }],
  });
  assert.equal(fired.length, 4);
  assert.ok(fired.some((a) => /Standup/.test(a.text)));
  assert.ok(fired.some((a) => /12 percent/.test(a.text)));
  assert.ok(fired.some((a) => /GB free/.test(a.text)));
  assert.ok(fired.some((a) => /sync/.test(a.text)));

  // Same tick keys are not repeated.
  const again = await alertTick({
    config: DEFAULT_ALERTS, now, seen,
    listMeetings: async () => [{ id: 'm1', title: 'Standup', start: new Date(now + 5 * 60_000).toISOString() }],
    battery: { percent: 12, charging: false },
    disk: { freeBytes: 1.5 * 1024 ** 3 },
    commandFails: [],
  });
  assert.equal(again.length, 0);

  // Quiet hours silence everything.
  const quiet = await alertTick({
    config: { ...DEFAULT_ALERTS, quietStart: 0, quietEnd: 23 },
    now, seen: new Set(),
    listMeetings: async () => [{ id: 'm2', title: 'X', start: new Date(now + 5 * 60_000).toISOString() }],
    battery: { percent: 5, charging: false },
  });
  assert.equal(quiet.length, 0);

  // Per-alert off switch.
  const off = await alertTick({
    config: { ...DEFAULT_ALERTS, meeting: false, battery: false, disk: false, command: false },
    now, seen: new Set(),
    listMeetings: async () => [{ id: 'm3', title: 'Y', start: new Date(now + 5 * 60_000).toISOString() }],
    battery: { percent: 5, charging: false },
    disk: { freeBytes: 100 },
    commandFails: [{ code: 1 }],
  });
  assert.equal(off.length, 0);
}

console.log('alerts: ok');
