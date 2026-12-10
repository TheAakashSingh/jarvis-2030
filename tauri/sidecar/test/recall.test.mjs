// Recall: search past conversations by words. Run: npm test
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { keywords, messageText, rank, recall, sessionDate } from '../recall.mjs';

assert.deepEqual([...keywords('What did we decide about the Tests?')], ['decide', 'test']);
assert.equal(sessionDate('20261208-130114-9ebbb2.json'), '2026-12-08 13:01');
assert.equal(messageText({ role: 'assistant', content: [{ type: 'text', text: 'Opening it' }, { type: 'tool_call', name: 'open' }] }), 'Opening it [open]');
assert.equal(messageText({ role: 'tool', content: [{ type: 'text', text: 'huge output' }] }), '', 'tool output is skipped');

const entries = [
  { text: 'We picked Svelte for the panel', order: 0 },
  { text: 'Svelte panel with a HUD look, decided', order: 1 },
  { text: 'lunch at noon', order: 2 },
];
const r = rank(entries, 'svelte panel decided');
assert.equal(r[0].order, 1, 'all words matched ranks first');
assert.equal(r.length, 2, 'no match, no hit');
assert.deepEqual(rank(entries, 'the of and'), [], 'stop words alone find nothing');

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'recall-'));
fs.writeFileSync(path.join(dir, '20261201-090000-aaaaaa.json'), JSON.stringify({ messages: [{ role: 'user', content: 'My DeepSeek key stopped working' }, { role: 'assistant', content: [{ type: 'text', text: 'Check the balance on platform.deepseek.com' }] }] }));
fs.writeFileSync(path.join(dir, '20261202-100000-bbbbbb.folded.jsonl'), JSON.stringify({ at: 1, role: 'user', content: 'remind me about the deepseek invoice' }) + '\nnot json\n');
fs.writeFileSync(path.join(dir, 'notes.txt'), 'deepseek');
const out = await recall(dir, 'deepseek key', { userName: 'Aakash' });
assert.match(out.split('\n')[0], /^2026-12-01 09:00 · Aakash: My DeepSeek key stopped working/);
assert.match(out, /invoice/, 'folded turns are searched too');
assert.doesNotMatch(out, /notes\.txt/);
assert.match(await recall(dir, 'zebra'), /^Nothing in past conversations/);
assert.match(await recall(path.join(dir, 'missing'), 'deepseek'), /^Nothing/);
fs.rmSync(dir, { recursive: true, force: true });

console.log('recall tests: passed');
