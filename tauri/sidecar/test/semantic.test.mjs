// Recall by meaning (semantic.mjs) with a fake embedder: cleaning, blending, the index, and the words-only fallback.
// Run: npm test
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { blend, cosine, entryKey, indexEntries, meaningful, plain, rows, semanticRecall } from '../semantic.mjs';

assert.equal(plain('[Mon, Dec 7, 2026, 12:28:23 PM Asia/Calcutta] Okay then'), 'Okay then');
assert.equal(plain('[calm] Duty step done'), 'Duty step done');
assert.equal(meaningful({ text: '[Mon, Dec 7, 2026, 12:28 PM] Okay.' }), false, 'too short to mean much');
assert.equal(meaningful({ text: '[Getting to know you: a note from the app, not typed by the user] a long brief here' }), false);
assert.equal(meaningful({ text: 'my laptop fan is very loud today' }), true);
assert.equal(entryKey({ text: '[Mon, Dec 7, 2026, 1:00 PM] the same words here' }), entryKey({ text: 'the same words here' }), 'the stamp is not the meaning');

// rows(): small base64 strings live in Node's shared pool; each row must be its own dim-long array.
const v = new Float32Array([1, 0, 0, 0, 1, 0]);
const r = rows(Buffer.from(v.buffer).toString('base64'), 3);
assert.equal(r.length, 2);
assert.equal(r[0].length, 3);
assert.equal(r[0].buffer.byteLength, 12, 'not a view on the whole pool');
assert.equal(cosine(r[0], r[1]), 0);

// A fake meaning: one axis per topic word.
const TOPICS = ['slow', 'voice', 'money'];
const SYN = { sluggish: 'slow', lag: 'slow', laggy: 'slow', speak: 'voice', sound: 'voice', balance: 'money', credit: 'money' };
const vec = (t) => {
  const x = new Float32Array(TOPICS.length);
  for (const w of t.toLowerCase().match(/[a-z]+/g) ?? []) { const k = TOPICS.indexOf(SYN[w] ?? w); if (k >= 0) x[k] += 1; }
  const n = Math.hypot(...x) || 1;
  return x.map((a) => a / n);
};
let calls = 0;
const fake = { embed: async (texts) => { calls += texts.length; return texts.map(vec); } };

const entries = [
  { session: 's1', date: 'd1', role: 'user', text: 'my laptop feels sluggish and laggy today', order: 0 },
  { session: 's1', date: 'd1', role: 'assistant', text: 'want me to change how I sound when I speak', order: 1 },
  { session: 's2', date: 'd2', role: 'user', text: 'the openrouter account has no balance left now', order: 2 },
  { session: 's2', date: 'd2', role: 'user', text: 'ok', order: 3 },
];
const qv = vec('slow');
const vectors = new Map(entries.map((e) => [entryKey(e), vec(e.text)]));
const hits = blend(entries, vectors, qv, 'computer running slow', { limit: 3 });
assert.equal(hits[0].order, 0, 'meaning finds "sluggish" for "slow" with no shared word');
assert.ok(hits.every((h) => h.order !== 3), 'a one-word message never ranks by meaning');

// The index: embedded once, kept on disk; a second search embeds only the question.
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-sem-'));
const indexFile = path.join(dir, 'recall-index.json');
const first = await indexEntries(entries, { embedder: fake, indexFile });
assert.equal(first.left, 0);
assert.equal(first.vectors.size, 3, 'the short "ok" has no vector');
calls = 0;
await indexEntries(entries, { embedder: fake, indexFile });
assert.equal(calls, 0, 'nothing embedded twice');
assert.ok(fs.statSync(indexFile).size < 4000, 'small on disk');

// semanticRecall end to end over a sessions folder, and the fallback when the model can't load.
const sessions = path.join(dir, 'sessions');
fs.mkdirSync(sessions);
fs.writeFileSync(path.join(sessions, '20261208-130114-abcdef.json'), JSON.stringify({ messages: entries.map(({ role, text }) => ({ role, content: text })) }));
const out = await semanticRecall(sessions, 'running out of credit', { embedder: fake, indexFile: path.join(dir, 'i2.json') });
assert.match(out.split('\n')[0], /no balance/);
const broken = { embed: async () => { throw new Error('offline'); } };
const words = await semanticRecall(sessions, 'openrouter balance', { embedder: broken, indexFile: path.join(dir, 'i3.json') });
assert.match(words, /words only/);
assert.match(words, /no balance/);
fs.rmSync(dir, { recursive: true, force: true });
console.log('semantic ok');
