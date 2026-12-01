import assert from 'node:assert/strict';
import { ElevenVoice, elevenAccount, elevenError, isElevenVoiceId, ELEVEN_DEFAULT_VOICE, ELEVEN_RATE } from '../elevenlabs.mjs';
import { PROVIDERS } from '../speaker.mjs';

// No real calls: fetch is a fake that records each request and answers with the next Response in line.
const wait = (ms = 0) => new Promise((r) => setTimeout(r, ms));
async function until(cond, ms = 2000) {
  const t = Date.now();
  while (!cond()) { if (Date.now() - t > ms) throw new Error('timed out'); await wait(5); }
}
const streamOf = (chunks) => new ReadableStream({ start(c) { for (const x of chunks) c.enqueue(x); c.close(); } });
function fakeFetch(answers, seen) {
  return async (url, opts) => {
    seen.push({ url, opts, body: JSON.parse(opts.body) });
    return answers.shift()(opts);
  };
}
const pcm = (...xs) => new Uint8Array(new Int16Array(xs).buffer);

// 1. One sentence: the request is right, the audio comes through, and onEnd comes once after it.
{
  const seen = [], got = [], events = [];
  const fetchImpl = fakeFetch([() => new Response(streamOf([new Uint8Array([1, 0, 2]), new Uint8Array([0, 3, 0])]), { status: 200 })], seen);
  const v = new ElevenVoice({ key: 'k-test', fetchImpl, onAudio: (b) => got.push(...b), onEnd: () => events.push('end'), onError: (e) => events.push(e) });
  v.open(); v.say('Hello there.'); v.end();
  await until(() => events.length);
  assert.deepEqual(events, ['end']);
  assert.deepEqual(got, [1, 0, 2, 0, 3, 0]); // the odd byte is carried into the next chunk, nothing lost
  assert.equal(seen[0].url, `https://api.elevenlabs.io/v1/text-to-speech/${ELEVEN_DEFAULT_VOICE}/stream?output_format=pcm_${ELEVEN_RATE}`);
  assert.equal(seen[0].opts.headers['xi-api-key'], 'k-test');
  assert.equal(seen[0].body.text, 'Hello there.');
  assert.equal(seen[0].body.model_id, 'eleven_flash_v2_5');
}

// 2. Two sentences: one request at a time, in order; the second waits for the first to finish.
{
  const seen = [], got = [], events = [];
  let first;
  const s1 = new ReadableStream({ start(c) { first = c; } });
  const fetchImpl = fakeFetch([() => new Response(s1, { status: 200 }), () => new Response(streamOf([pcm(9)]), { status: 200 })], seen);
  const v = new ElevenVoice({ key: 'k', fetchImpl, onAudio: (b) => got.push(...b), onEnd: () => events.push('end'), onError: (e) => events.push(e) });
  v.say('One.'); v.say('Two.'); v.end();
  await wait(10);
  assert.equal(seen.length, 1, 'the second sentence waits its turn');
  first.enqueue(pcm(1)); first.close();
  await until(() => events.length);
  assert.deepEqual(seen.map((s) => s.body.text), ['One.', 'Two.']);
  assert.deepEqual(got, [1, 0, 9, 0]);
  assert.deepEqual(events, ['end']);
}

// 3. A refused request: the error carries the status and ElevenLabs' message; nothing was heard.
{
  const seen = [], events = [];
  const fetchImpl = fakeFetch([() => new Response('{"detail":{"status":"invalid_api_key","message":"Invalid API key"}}', { status: 401 })], seen);
  const v = new ElevenVoice({ key: 'bad', fetchImpl, onAudio() {}, onEnd: () => events.push('end'), onError: (e) => events.push(e) });
  v.say('x'); v.end();
  await until(() => events.length);
  assert.ok(events[0] instanceof Error);
  assert.equal(events[0].status, 401);
  assert.match(events[0].message, /^ElevenLabs 401: Invalid API key$/);
  assert.equal(events[0].heard, false);
}

// 4. Abort mid-reply: silent (no onEnd, no onError), and later audio is dropped.
{
  const seen = [], got = [], events = [];
  let live;
  const s = new ReadableStream({ start(c) { live = c; } });
  const fetchImpl = fakeFetch([() => new Response(s, { status: 200 })], seen);
  const v = new ElevenVoice({ key: 'k', fetchImpl, onAudio: (b) => got.push(...b), onEnd: () => events.push('end'), onError: (e) => events.push(e) });
  v.say('Long one.'); v.end();
  await until(() => seen.length);
  v.abort();
  try { live.enqueue(pcm(5)); } catch { /* the reader was cancelled: fine */ }
  await wait(20);
  assert.deepEqual(events, []);
  assert.deepEqual(got, []);
  assert.equal(v.rebind({ onAudio() {}, onEnd() {}, onError() {} }), false, 'a closed voice cannot be reused');
}

// 5. Error without a JSON body: the status alone.
assert.equal(elevenError(500, '<html>oops</html>').message, 'ElevenLabs 500');
assert.equal(elevenError(429, '{"detail":"too many"}').message, 'ElevenLabs 429: too many');

// 6. The account check: good key with the characters left; a refused key; no network.
assert.deepEqual(await elevenAccount('k', { fetchImpl: async () => new Response('{"character_count":100,"character_limit":10000}', { status: 200 }) }), { ok: true, credit: 9900 });
assert.deepEqual(await elevenAccount('k', { fetchImpl: async () => new Response('', { status: 401 }) }), { ok: false, reason: 'key' });
// A restricted key: it can speak but can't read the account. Good key, credit unknown.
assert.deepEqual(await elevenAccount('k', { fetchImpl: async () => new Response('{"detail":{"status":"missing_permissions","message":"missing user_read"}}', { status: 401 }) }), { ok: true, credit: null });
assert.deepEqual(await elevenAccount('k', { fetchImpl: async () => new Response('{"detail":{"status":"invalid_api_key"}}', { status: 401 }) }), { ok: false, reason: 'key' });
assert.deepEqual(await elevenAccount('k', { fetchImpl: async () => { throw new Error('down'); } }), { ok: false, reason: 'network' });

// 7. Wired in as a speaker provider, at its own sample rate, with no prewarm (only Fish has one).
assert.equal(PROVIDERS.elevenlabs.Voice, ElevenVoice);
assert.equal(PROVIDERS.elevenlabs.rate, ELEVEN_RATE);
assert.equal(PROVIDERS.elevenlabs.defaultVoice, ELEVEN_DEFAULT_VOICE);

// 8. Voice IDs: the library's form is accepted; anything with spaces, punctuation or a wrong length isn't.
assert.equal(isElevenVoiceId(ELEVEN_DEFAULT_VOICE), true);
assert.equal(isElevenVoiceId(' 21m00Tcm4TlvDq8ikWAM '), true);
assert.equal(isElevenVoiceId('short'), false);
assert.equal(isElevenVoiceId('has spaces in it here'), false);
assert.equal(isElevenVoiceId('drop;table--xxxxxxxx'), false);
assert.equal(isElevenVoiceId(undefined), false);

console.log('elevenlabs: ok');
