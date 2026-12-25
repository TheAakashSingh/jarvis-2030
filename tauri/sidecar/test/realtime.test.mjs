import assert from 'node:assert/strict';
import { LIVE_RATE, createRealtime, evenPcm, isLiveApiKey, sessionStart } from '../realtime.mjs';

assert.equal(isLiveApiKey('sk-test'), true);
assert.equal(isLiveApiKey('eyJhbGciOi'), false);
assert.equal(isLiveApiKey(''), false);
assert.equal(LIVE_RATE, 16_000);
assert.equal(evenPcm(Buffer.from([1, 2, 3])).length, 2);

const start = sessionStart({ instructions: 'Be brief.' });
assert.equal(start.type, 'session.start');
assert.equal(start.session.model, 'gpt-live-1.2');
assert.equal(start.session.delegation.type, 'client');
assert.equal(start.session.audio.format.rate, 16_000);

{
  const sent = [];
  class FakeWS {
    constructor() { this.readyState = 0; this.listeners = {}; queueMicrotask(() => { this.readyState = 1; this.listeners.open?.(); }); }
    addEventListener(n, fn) { this.listeners[n] = fn; }
    send(s) {
      sent.push(JSON.parse(s));
      if (JSON.parse(s).type === 'session.start') this.listeners.message?.({ data: JSON.stringify({ type: 'session.started', session: { id: 'live_1' } }) });
    }
    close() { this.readyState = 3; }
  }
  const live = createRealtime({ WebSocketImpl: FakeWS });
  let heard = '';
  live.on('transcript', (t) => { heard = t.text; });
  await live.connect('sk-test', { instructions: 'Be brief.' });
  assert.equal(live.active, true);
  assert.equal(sent[0].type, 'session.start');
  live.appendPcm(Buffer.from([0, 1, 2, 3]));
  assert.equal(sent.at(-1).type, 'session.input_audio.append');
  live.quiet('del_1');
  assert.equal(sent.at(-1).type, 'session.thinking.append');
  live.speak('del_1', 'Opened Chrome.');
  assert.equal(sent.at(-1).content, 'Opened Chrome.');
  live.close();
}

await assert.rejects(() => createRealtime().connect('not-a-key'), /API key/);

console.log('realtime: ok');
