// Voice notes (voicenote.mjs) with a fake decoder and a fake worker. Run: npm test
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { createListener } from '../voicenote.mjs';

let forks = 0;
const fakeFork = () => {
  forks++;
  const c = new EventEmitter();
  c.pid = process.pid; c.stderr = new EventEmitter(); c.kill = () => c.emit('exit');
  c.send = (m) => setImmediate(() => c.emit('message', { type: 'text', id: m.id, text: `heard ${Buffer.from(m.pcm, 'base64').length} bytes` }));
  setImmediate(() => c.emit('message', { type: 'ready', ms: 1 }));
  return c;
};
const second = Buffer.alloc(16000 * 4);
const l = createListener({ fork: fakeFork, decodeAudio: async () => second });
assert.equal(await l.hear('a.ogg'), `heard ${second.length} bytes`);
assert.equal(await l.hear('b.ogg'), `heard ${second.length} bytes`);
assert.equal(forks, 1, 'one worker for many notes');
const quiet = createListener({ fork: fakeFork, decodeAudio: async () => Buffer.alloc(100) });
assert.equal(await quiet.hear('c.ogg'), '', 'a click is not speech');
const broken = createListener({ fork: fakeFork, decodeAudio: async () => { throw new Error('ffmpeg is needed to hear voice notes'); } });
await assert.rejects(broken.hear('d.ogg'), /ffmpeg/);
l.stop();
console.log('voicenote ok');
