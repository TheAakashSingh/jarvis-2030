// Stages 2–5: review scan, project watch, dev servers, laptop care parsing, files by meaning, routines, the
// timeline with undo, the weekly failure review. Run: npm test
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createProjectWatch, createServers, reviewText, scanDiff, serverCommands } from '../devtools.mjs';
import { cleanupRun, parseSensors } from '../care.mjs';
import { findFiles, indexFiles, nameWords } from '../filefind.mjs';
import { checkStep, createRoutines } from '../routines.mjs';
import { createTimeline, timelineText } from '../timeline.mjs';
import { failuresWeek } from '../digest.mjs';

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-s25-'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ---- review before commit ----
const diff = `diff --git a/src/app.js b/src/app.js
+++ b/src/app.js
@@ -1,2 +10,5 @@
 const a = 1;
+console.log('here', a);
+const key = "AKIAABCDEFGHIJKLMNOP";
+// TODO: remove this
+<<<<<<< HEAD
+++ b/test/app.test.js
@@ -0,0 +1,1 @@
+console.log('fine in a test');`;
const found = scanDiff(diff);
assert.deepEqual(found.map((f) => `${f.kind}:${f.file}:${f.line}`), ['debug:src/app.js:11', 'secret:src/app.js:12', 'todo:src/app.js:13', 'conflict:src/app.js:14']);
const rv = reviewText({ dir: '/p', branch: 'main', stat: ' src/app.js | 4 ++++', diff, untracked: ['new.txt'] });
assert.match(rv, /Possible secrets[\s\S]*an AWS access key/);
assert.match(rv, /New files not yet added: new\.txt/);
assert.match(reviewText({ dir: '/p', stat: '', diff: '+++ b/x.js\n@@ -0,0 +1 @@\n+const ok = 1;' }), /found no secrets/);

// ---- project watch: told only on news ----
const watchers = [];
const fakeWatch = (dir, opts, cb) => { const w = new EventEmitter(); w.fire = (f) => cb('change', f); w.close = () => {}; watchers.push(w); return w; };
let verdict = 'passed';
const told = [];
const pw = createProjectWatch({ watch: fakeWatch, debounceMs: 10, runSuite: async () => ({ verdict, summary: verdict, failures: verdict === 'passed' ? [] : ['adds numbers'] }), onResult: (e, r, was) => told.push(`${was ?? '-'}→${r.verdict}`) });
pw.start('/proj', 'proj', { test: ['npm', 'test'] });
watchers[0].fire('node_modules/x.js'); watchers[0].fire('.git/index'); await sleep(40);
assert.equal(told.length, 0, 'ignored folders never trigger a run');
watchers[0].fire('src/a.js'); await sleep(40);
assert.deepEqual(told, [], 'a first passing run is not news');
verdict = 'failed'; watchers[0].fire('src/a.js'); watchers[0].fire('src/b.js'); await sleep(40);
assert.deepEqual(told, ['passed→failed'], 'a burst of saves is one run');
watchers[0].fire('src/a.js'); await sleep(40);
assert.equal(told.length, 1, 'the same failure again is not news');
verdict = 'passed'; watchers[0].fire('src/a.js'); await sleep(40);
assert.deepEqual(told, ['passed→failed', 'failed→passed']);
assert.equal(pw.stop('proj'), 1);
assert.equal(pw.list().length, 0);

// ---- dev servers ----
const proj = path.join(tmp, 'web');
fs.mkdirSync(proj);
fs.writeFileSync(path.join(proj, 'package.json'), JSON.stringify({ scripts: { build: 'x', dev: 'vite' } }));
fs.writeFileSync(path.join(proj, 'pnpm-lock.yaml'), '');
assert.deepEqual(serverCommands(proj)[0], { label: 'dev', argv: ['pnpm', 'run', 'dev'] }, 'dev first, with the project\'s package manager');
const exits = [];
const sv = createServers({ onExit: (s, code) => exits.push(code) });
const s = sv.start({ dir: tmp, name: 'demo', label: 'demo', argv: [process.execPath, '-e', "console.log('ready on http://localhost:5173/'); setTimeout(() => process.exit(3), 300)"] });
await sleep(1200);
assert.equal(s.url, 'http://localhost:5173/');
assert.deepEqual(exits, [3], 'a crash is reported');
assert.equal(sv.list().length, 0);
const s2 = sv.start({ dir: tmp, name: 'long', label: 'long', argv: [process.execPath, '-e', "console.log('a'); console.log('ERR b'); setInterval(() => {}, 1000)"] });
await sleep(600);
assert.equal(sv.logs('long', 10, 'err'), 'ERR b');
assert.equal(sv.stop(s2.id), 1);
await sleep(400);
assert.deepEqual(exits, [3], 'stopping on purpose is not a crash');

// ---- laptop care ----
const temps = parseSensors('coretemp-isa-0000\nPackage id 0:  +72.0°C  (high = +100.0°C)\nCore 0:        +65.0°C\nfan1: 2000 RPM');
assert.deepEqual(temps[0], { name: 'Package id 0', c: 72 });
await assert.rejects(cleanupRun('everything'), /No clean-up called/);

// ---- files by meaning (fake embedder: a vector per topic word) ----
assert.equal(nameWords('/x/Car_Insurance-2026.pdf'), 'Car Insurance 2026 pdf');
const topics = ['insurance', 'resume', 'invoice'];
const embedder = { embed: async (texts) => texts.map((t) => { const v = new Float32Array(topics.map((w) => (t.toLowerCase().includes(w) ? 1 : 0)).concat([0.1])); const n = Math.hypot(...v); return v.map((x) => x / n); }) };
const files = [{ path: path.join(tmp, 'policy.pdf'), mtime: 1, size: 1 }, { path: path.join(tmp, 'cv.docx'), mtime: 2, size: 1 }];
const describe = async (f) => (f.path.endsWith('policy.pdf') ? 'policy (insurance cover)' : 'cv resume');
const indexFile = path.join(tmp, 'file-index.json');
const r1 = await indexFiles({ embedder, indexFile, list: async () => files, describe, max: 1 });
assert.deepEqual([r1.indexed, r1.left], [1, 1], 'a batch at a time');
const r2 = await indexFiles({ embedder, indexFile, list: async () => files, describe });
assert.deepEqual([r2.indexed, r2.left, r2.total], [1, 0, 2]);
assert.match((await findFiles('my insurance', { embedder, indexFile })).split('\n')[0], /policy\.pdf/);
assert.match((await findFiles('resume', { embedder, indexFile })).split('\n')[0], /cv\.docx/);
assert.match(await findFiles('x', { embedder, indexFile: path.join(tmp, 'none.json') }), /still being built/);

// ---- routines ----
assert.equal(checkStep({ open: 'code' }), null);
{
  const src = (await import('node:fs')).readFileSync(new URL('../moretools.mjs', import.meta.url), 'utf8');
  assert.equal(/z\.any\(/.test(src), false, 'OpenAI rejects a routine step value with no type');
  assert.match(src, /value: z\.union\(\[z\.number\(\), z\.string\(\)\]\)/, 'routine system values are a number or a string');
}
assert.match(checkStep({ fly: 1 }), /each step is one of/);
assert.match(checkStep({ wait: 600 }), /1 to 60/);
const rt = createRoutines({ file: path.join(tmp, 'routines.json') });
await assert.rejects(rt.save('x', []), /1 to 30 steps/);
await rt.save('Start Work', [{ open: 'code' }, { wait: 2 }, { say: 'Ready.' }], 'my morning');
assert.equal((await createRoutines({ file: path.join(tmp, 'routines.json') }).get('start work')).steps.length, 3, 'saved to disk');
assert.ok(await rt.get('work'), 'found by part of the name');
assert.equal(await rt.remove('start work'), true);
assert.equal((await rt.list()).length, 0);

// ---- timeline and undo ----
let clock = 1_000_000;
const tl = createTimeline({ dir: path.join(tmp, 'data'), now: () => clock++ });
const f = path.join(tmp, 'notes.txt');
fs.writeFileSync(f, 'old');
await tl.beforeWrite(f); fs.writeFileSync(f, 'new');
const g = path.join(tmp, 'fresh.txt');
await tl.beforeWrite(g); fs.writeFileSync(g, 'made by jarvis');
await tl.tool('run_command', { command: 'ls' }, { via: 'phone' });
assert.equal(tl.tool('recall', { query: 'x' }), null, 'read-only tools are not recorded');
const recent = await tl.recent();
assert.equal(recent.length, 3);
assert.match(timelineText(recent), /ran `ls` \[from the phone\]/);
assert.match(await tl.undo(), /Removed .*fresh\.txt/);
assert.equal(fs.existsSync(g), false);
assert.match(await tl.undo(), /Restored .*notes\.txt/);
assert.equal(fs.readFileSync(f, 'utf8'), 'old');
assert.match(await tl.undo(), /Nothing I changed/);

// ---- the weekly failure review ----
const logDir = path.join(tmp, 'logs');
fs.mkdirSync(logDir);
const d = new Date();
const day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
fs.writeFileSync(path.join(logDir, `${day}.log`), [
  'T tool {"turn":1,"id":"a","name":"open"}', 'T tool_error {"turn":1,"id":"a","result":"No app called foo"}',
  'T tool {"turn":2,"id":"b","name":"open"}', 'T tool_error {"turn":2,"id":"b","result":"No app called bar"}',
  'T tool {"turn":3,"id":"c","name":"recall"}', 'T tool_done {"turn":3,"id":"c"}',
].join('\n'));
const fw = await failuresWeek(logDir);
assert.deepEqual(fw.map(([t, e]) => [t, e.count]), [['open', 2]]);

fs.rmSync(tmp, { recursive: true, force: true });
console.log('stages25 ok');
