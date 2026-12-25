// The phone link (telegram.mjs) against a fake Telegram: pairing, strangers ignored, buttons, splitting. Run: npm test
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { chunks, createTelegram, isBotToken, isPairing } from '../telegram.mjs';

assert.ok(isBotToken('123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw0'));
assert.ok(!isBotToken('not a token'));
assert.ok(isPairing('/pair 123456', '123456') && isPairing('123456', '123456') && isPairing('/start 123456', '123456'));
assert.ok(!isPairing('/pair 123457', '123456') && !isPairing('123456', null));
const long = 'a'.repeat(3000) + '\n\n' + 'b'.repeat(3000);
assert.deepEqual(chunks(long).map((c) => c[0]), ['a', 'b'], 'split at the paragraph');
assert.ok(chunks('x'.repeat(9000)).every((c) => c.length <= 4000));

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-tg-'));
const file = path.join(dir, 'telegram.json');
const sent = [];
const fakeFetch = async (url, opts) => {
  const method = url.split('/').at(-1);
  const body = opts?.body && typeof opts.body === 'string' ? JSON.parse(opts.body) : {};
  if (method === 'getMe') return { json: async () => ({ ok: true, result: { username: 'my_jarvis_bot' } }) };
  if (method === 'sendMessage') { sent.push(body); return { json: async () => ({ ok: true, result: { message_id: sent.length } }) }; }
  return { json: async () => ({ ok: true, result: true }) };
};
const got = [];
const tg = createTelegram({ file, fetch: fakeFetch, onMessage: (m) => got.push(m) });
await tg.load();
await assert.rejects(tg.setToken('nope'), /doesn't look like a bot token/);
const { bot, code } = await tg.setToken('123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw0');
assert.equal(bot, 'my_jarvis_bot');
assert.match(code, /^\d{6}$/);
assert.equal((fs.statSync(file).mode & 0o777), 0o600, 'the token file is private');

const msg = (id, text) => ({ message: { from: { id, first_name: 'Aakash' }, chat: { type: 'private' }, text } });
await tg._handle(msg(1, 'hello'));
assert.equal(got.length, 0, 'nobody is answered before pairing');
await tg._handle(msg(1, `/pair ${code}`));
assert.equal(tg.state.owner, 'Aakash');
assert.equal(tg.state.code, null, 'the code is used up');
assert.match(sent.at(-1).text, /Paired/);
await tg._handle(msg(2, 'open my bank app'));
assert.equal(got.length, 0, 'a stranger is ignored, even with the bot');
await tg._handle(msg(1, 'run my tests'));
assert.equal(got.at(-1).text, 'run my tests');

// Buttons: Allow / Don't allow, answered from the phone.
const answer = tg.choose('Delete the build folder?', ['Allow', "Don't allow"]);
await new Promise((r) => setImmediate(r));
const data = sent.at(-1).reply_markup.inline_keyboard[0][1].callback_data;
await tg._handle({ callback_query: { id: 'q', from: { id: 2 }, data: data.replace(/:1$/, ':0') } });
await tg._handle({ callback_query: { id: 'q', from: { id: 1 }, data } });
assert.equal(await answer, "Don't allow", "only the owner's tap counts");

// A typed answer goes to the question, not to a new request.
const typed = tg.askText('Which folder?');
await new Promise((r) => setImmediate(r));
const before = got.length;
await tg._handle(msg(1, '~/projects/api'));
assert.equal(await typed, '~/projects/api');
assert.equal(got.length, before);

// Reloaded from disk: still paired.
const again = createTelegram({ file, fetch: fakeFetch });
await again.load();
assert.ok(again.paired);
fs.rmSync(dir, { recursive: true, force: true });
console.log('telegram ok');
