// Stage 1: presence (here / away), watchers (fire once, safely), the away log. Run: npm test
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createPresence, idleMs, judge, locked } from '../presence.mjs';
import { createWatchers, decide, describe } from '../watchers.mjs';
import { createAwayLog, repoDay } from '../digest.mjs';

// ---- presence ----
assert.equal(judge({ idle: 10_000, isLocked: false }), 'here');
assert.equal(judge({ idle: 6 * 60_000, isLocked: false }), 'away');
assert.equal(judge({ idle: 0, isLocked: true }), 'away', 'a locked screen is away');
assert.equal(judge({ idle: null, isLocked: null }), 'here', 'unknown is never wrongly away');
const gnome = (idle, lock) => async (cmd, args) => (cmd !== 'gdbus' ? null : args.join(' ').includes('IdleMonitor') ? `(uint64 ${idle},)` : args.join(' ').includes('org.gnome.ScreenSaver') ? `(${lock},)` : null);
assert.equal(await idleMs({ exec: gnome(1234, false) }), 1234);
assert.equal(await locked({ exec: gnome(0, true) }), true);
let idle = 0, lock = false, t = 0;
const events = [];
const p = createPresence({ exec: async (c, a) => gnome(idle, lock)(c, a), now: () => t, onAway: () => events.push('away'), onBack: (ms) => events.push(`back ${ms}`) });
await p.check(); assert.equal(p.state, 'here');
idle = 10 * 60_000; t = 1000; await p.check();
assert.equal(p.state, 'away');
idle = 0; t = 61_000; await p.check();
assert.deepEqual(events, ['away', 'back 60000']);

// ---- watchers ----
assert.deepEqual(decide({ kind: 'process', when: 'stops', target: 'cargo' }, false), { fire: true, detail: 'cargo has finished' });
assert.equal(decide({ kind: 'process', when: 'stops', target: 'cargo' }, true).fire, false);
assert.equal(decide({ kind: 'url', when: 'contains', value: 'In stock', target: 'u' }, 'now IN STOCK!').fire, true, 'case doesn\'t matter');
assert.equal(decide({ kind: 'battery', when: 'below', value: 20 }, 19).fire, true);
assert.equal(decide({ kind: 'battery', when: 'below', value: 20 }, null).fire, false, 'no battery, no alarm');
assert.equal(decide({ kind: 'disk', when: 'below', value: 5, target: '/' }, 3.2).detail, 'only 3.2 GB free on /');
assert.equal(decide({ kind: 'port', when: 'up', target: '3000' }, true).fire, true);

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-watch-'));
const file = path.join(dir, 'watchers.json');
let running = true, clock = 0;
const fired = [];
const fake = { process: async () => running, battery: async () => 50, disk: async () => 100, port: async () => false, file: async () => null, url: async () => 'out of stock' };
const w = createWatchers({ file, probe: fake, now: () => clock, onFire: (x, d) => fired.push(d) });
await assert.rejects(w.add({ kind: 'telepathy' }), /I can watch/);
await assert.rejects(w.add({ kind: 'process' }), /Say what process/);
await assert.rejects(w.add({ kind: 'port', target: '3000', when: 'down' }), /already so/, 'nothing to wait for');
const build = await w.add({ kind: 'process', target: 'cargo', message: 'Run the app next.' });
await w.add({ kind: 'url', target: 'https://shop.example/x', when: 'contains', value: 'In stock' });
assert.match(describe(build), /process cargo stops → "Run the app next."/);
clock = 5_000; await w.tick();
assert.equal(fired.length, 0, 'too soon to check again');
running = false; clock = 20_000; await w.tick();
assert.deepEqual(fired, ['cargo has finished']);
assert.equal(w.list().length, 1, 'fired once, then gone');
const again = createWatchers({ file, probe: fake, now: () => clock });
await again.load();
assert.equal(again.list().length, 1, 'kept across a restart');
clock = 8 * 24 * 3600_000; await again.tick();
assert.equal(again.list().length, 0, 'gone after a week');
assert.equal(await again.remove('all'), 0);
fs.rmSync(dir, { recursive: true, force: true });

// ---- away log and a repo's day ----
const log = createAwayLog({ max: 2 });
log.add('a'); log.add('b'); log.add('c');
assert.deepEqual(log.take().map((i) => i.text), ['b', 'c']);
assert.equal(log.size, 0);
assert.equal(await repoDay(os.tmpdir()), null, 'not a repo: nothing');
console.log('stage1 ok');
