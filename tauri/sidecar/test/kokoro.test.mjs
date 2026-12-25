// The free local voice: the engine that runs kokoro-worker.mjs, and KokoroVoice, with a fake worker. Run: npm test
// The real model: JARVIS_KOKORO_LIVE=1 node test/kokoro.test.mjs (downloads ~330 MB the first time).
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { KokoroVoice, createKokoroEngine, forKokoro, isKokoroVoice, speedFor } from '../kokoro.mjs';
import { toPcm16 } from '../kokoro-worker.mjs';

// Cues become pace, and are never read out
assert.deepEqual(forKokoro('[laughing] Ha ha, it worked!'), { text: 'Ha ha, it worked!', speed: speedFor('laugh') });
assert.ok(forKokoro('[sad] It failed.').speed < 1);
assert.equal(forKokoro('Plain words.').speed, 1);
assert.ok(isKokoroVoice('bm_george') && isKokoroVoice('hf_alpha') && !isKokoroVoice('../x') && !isKokoroVoice(''));
assert.deepEqual([...toPcm16(new Float32Array([0, 1, -1, 2]))], [0, 0, 0xff, 0x7f, 0x00, 0x80, 0xff, 0x7f], 'floats → 16-bit, clipped');

// A fake worker: answers each sentence with 4 bytes of audio, then done.
function fakeFork({ readyAfter = 0, crash = false } = {}) {
  const children = [];
  const fork = () => {
    const c = new EventEmitter();
    c.sent = [];
    c.stderr = new EventEmitter();
    c.kill = () => c.emit('exit', null);
    c.send = (m) => {
      c.sent.push(m);
      if (m.type !== 'say') return;
      setImmediate(() => {
        if (crash) return c.emit('exit', 1);
        c.emit('message', { type: 'audio', id: m.id, pcm: Buffer.from([1, 2, 3, 4]).toString('base64') });
        c.emit('message', { type: 'done', id: m.id, seq: m.seq });
      });
    };
    setTimeout(() => c.emit('message', { type: 'ready', ms: 5 }), readyAfter);
    children.push(c);
    return c;
  };
  return { fork, children };
}
const speakAll = (engine, sentences) => new Promise((resolve) => {
  const audio = [];
  const v = new KokoroVoice({ engine, onAudio: (pcm) => audio.push([...pcm]), onEnd: () => resolve({ audio, err: null }), onError: (err) => resolve({ audio, err }) }).open();
  for (const s of sentences) v.say(s);
  v.end();
});

{
  const f = fakeFork({ readyAfter: 10 });
  const logs = [];
  const engine = createKokoroEngine({ fork: f.fork, log: (k) => logs.push(k) });
  assert.equal(engine.state, 'off');
  const { audio, err } = await speakAll(engine, ['One.', '[break]', 'Two.']);
  assert.equal(err, null);
  assert.equal(audio.length, 2, 'a cue alone is not spoken');
  assert.equal(f.children.length, 1, 'one worker for every sentence');
  assert.equal(engine.state, 'ready');
  assert.ok(logs.includes('kokoro_ready'));
  assert.deepEqual(f.children[0].sent.map((m) => m.text), ['One.', 'Two.'], 'queued until ready, then sent in order');
  // A second reply reuses the warm worker.
  await speakAll(engine, ['Three.']);
  assert.equal(f.children.length, 1);
  // Nothing said: ends at once.
  assert.deepEqual(await speakAll(engine, []), { audio: [], err: null });
  // Abort tells the worker to drop the rest.
  const v = new KokoroVoice({ engine, onAudio() {}, onEnd() {}, onError() {} }).open();
  v.say('Long one.'); v.abort();
  assert.equal(f.children[0].sent.at(-1).type, 'stop');
  engine.shutdown();
}

// Crashes: the reply fails (and stays text); after three it stays off.
{
  const f = fakeFork({ crash: true });
  const engine = createKokoroEngine({ fork: f.fork });
  for (let i = 1; i <= 3; i++) {
    const { err } = await speakAll(engine, ['Hello.']);
    assert.ok(err, `crash ${i} reported`);
    assert.equal(err.heard, false);
  }
  assert.equal(engine.state, 'failed');
  const { err } = await speakAll(engine, ['Hello.']);
  assert.match(err.message, /off after crashing/);
  assert.equal(f.children.length, 3, 'no fourth start');
}

if (process.env.JARVIS_KOKORO_LIVE) {
  const engine = createKokoroEngine({ log: (k, d) => console.log(k, JSON.stringify(d)) });
  const t0 = Date.now();
  const { audio, err } = await speakAll(engine, ['Good evening.', '[happy] All the tests passed.']);
  assert.equal(err, null);
  const bytes = audio.reduce((n, a) => n + a.length, 0);
  console.log(`live: ${(bytes / 2 / 24000).toFixed(2)} s of audio in ${Date.now() - t0} ms (with model load)`);
  engine.shutdown();
}

console.log('kokoro tests: passed');
