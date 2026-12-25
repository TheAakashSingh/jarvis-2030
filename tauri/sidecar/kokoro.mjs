// Kokoro, the free voice that runs on this computer (kokoro-worker.mjs does the work in its own process).
// - No key, no account, no network once the model is downloaded (~330 MB, the first time it's used).
// - KokoroVoice has the same shape as ElevenVoice/FishVoice (open, say, end, abort, rebind; onAudio, onEnd, onError),
//   so the speaker treats it like any other service: sentence by sentence, beats made once and kept.
// - All of a reply's sentences go to the worker as they come, so the next one renders while this one plays.
// - The worker is started on first use and kept warm. If it crashes it's started again on the next sentence; three
//   crashes in five minutes and it stays off until the app restarts (reported once, the reply stays text).
import { fork as cpFork } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA_DIR } from './datadir.mjs';
import { cueFeel } from './speech.mjs';

export const KOKORO_RATE = 24000;
// British, calm, a little dry: the butler. Every voice the model ships works; these are the ones offered by name.
export const KOKORO_DEFAULT_VOICE = 'bm_george';
export const KOKORO_VOICES = {
  bm_george: 'George (British, male)', bm_lewis: 'Lewis (British, male, deep)', bm_daniel: 'Daniel (British, male)', bm_fable: 'Fable (British, male, young)',
  am_michael: 'Michael (American, male)', am_adam: 'Adam (American, male)', am_onyx: 'Onyx (American, male, deep)', am_eric: 'Eric (American, male)',
  bf_emma: 'Emma (British, female)', bf_isabella: 'Isabella (British, female)', af_heart: 'Heart (American, female, warm)', af_bella: 'Bella (American, female)',
  af_nicole: 'Nicole (American, female, soft)', af_sarah: 'Sarah (American, female)', hf_alpha: 'Alpha (Hindi, female)', hm_omega: 'Omega (Hindi, male)',
};
export const isKokoroVoice = (v) => typeof v === 'string' && /^[abefhijpz][fm]_[a-z]+$/.test(v);

// How a feeling sounds (speech.mjs FEELS, read from the sentence's cue): Kokoro has no emotion control, so pace carries
// it, with the words the model picks ("[laughing] Ha ha"). The cues themselves are taken out: Kokoro would read them.
export const FEEL_SPEED = { joy: 1.08, laugh: 1.08, warm: 0.95, sad: 0.88, cry: 0.86, angry: 1.06, shout: 1.1, surprised: 1.06, scared: 1.1, curious: 1, smug: 0.98, flat: 0.95, determined: 1.03, tired: 0.85 };
export const speedFor = (feel) => FEEL_SPEED[feel] ?? 1;
/** A sentence as Kokoro should hear it: { text, speed } with voice cues ([laughing], [warm]) taken out. */
export function forKokoro(sentence, base = 1) {
  const feel = cueFeel(sentence);
  const text = String(sentence).replace(/\[[^\]\n]{1,60}\]\s*/g, '').replace(/\s+/g, ' ').trim();
  return { text, speed: base * speedFor(feel) };
}

const CRASH_LIMIT = 3, CRASH_WINDOW = 5 * 60_000;
export const KOKORO_CACHE = path.join(DATA_DIR, 'models', 'kokoro');
const WORKER = fileURLToPath(new URL('./kokoro-worker.mjs', import.meta.url));

/** The worker process and who is waiting on it. state: off → loading → ready; failed after too many crashes. */
export function createKokoroEngine({ fork = cpFork, script = WORKER, cacheDir = KOKORO_CACHE, log = () => {}, now = () => Date.now() } = {}) {
  let child = null, state = 'off', loadedIn = null, lastError = null;
  const waiting = new Map(); // voice id → { onAudio, onDone, onError }
  const crashes = [];
  const pendingStart = []; // messages sent before the worker said ready

  function start() {
    if (child || state === 'failed') return;
    state = 'loading';
    const t0 = now();
    log('kokoro_start', {});
    child = fork(script, [], { stdio: ['ignore', 'ignore', 'pipe', 'ipc'], env: { ...process.env, JARVIS_KOKORO_CACHE: cacheDir } });
    child.stderr?.on('data', (d) => { const s = String(d).trim(); if (s && !/^\s*$/.test(s)) log('kokoro_stderr', { text: s.slice(0, 300) }); });
    child.on('message', (m) => {
      if (m?.type === 'ready') {
        state = 'ready'; loadedIn = m.ms ?? now() - t0; lastError = null;
        log('kokoro_ready', { ms: loadedIn });
        for (const msg of pendingStart.splice(0)) child?.send(msg);
        return;
      }
      const w = m?.id != null ? waiting.get(m.id) : null;
      if (m?.type === 'error' && m.fatal) { lastError = m.message; log('kokoro_failed', { message: m.message }); return; }
      if (!w) return;
      if (m.type === 'audio') w.onAudio(Buffer.from(m.pcm, 'base64'));
      else if (m.type === 'done') w.onDone(m.seq);
      else if (m.type === 'error') w.onError(Object.assign(new Error(m.message), { reason: 'error' }), m.seq);
    });
    child.on('exit', (code) => {
      const was = child; child = null; pendingStart.length = 0;
      if (state !== 'stopping') {
        const t = now();
        crashes.push(t);
        while (crashes.length && t - crashes[0] > CRASH_WINDOW) crashes.shift();
        log('kokoro_exit', { code, crashes: crashes.length });
        const err = Object.assign(new Error(lastError ? `The local voice couldn't start: ${lastError}` : 'The local voice stopped.'), { reason: 'local' });
        for (const w of waiting.values()) w.onError(err);
        waiting.clear();
      }
      state = crashes.length >= CRASH_LIMIT ? 'failed' : 'off';
      void was;
    });
    child.on('error', (e) => log('kokoro_error', { message: e.message }));
  }

  function post(msg) {
    start();
    if (!child) return false;
    if (state === 'ready') child.send(msg); else pendingStart.push(msg);
    return true;
  }

  return {
    get state() { return state; },
    get loadedIn() { return loadedIn; },
    get lastError() { return lastError; },
    /** Starts the worker ahead of the first reply (the model takes ~10 s to load). */
    warm() { start(); },
    /** Sends one sentence; false when the voice is off for good (too many crashes). */
    say(id, seq, text, voice, speed, handlers) {
      waiting.set(id, handlers);
      return post({ type: 'say', id, seq, text, voice, speed });
    },
    stop(id) { if (waiting.delete(id) && child) post({ type: 'stop', id }); },
    release(id) { waiting.delete(id); },
    shutdown() { if (child) { state = 'stopping'; child.kill(); } },
  };
}

let shared = null;
export const kokoroEngine = (opts) => (shared ??= createKokoroEngine(opts));

/** Always "ok": there is no account. Whether it can really speak shows on the first sentence. */
export const kokoroAccount = async () => ({ ok: true, credit: null });

let nextId = 0;
export class KokoroVoice {
  constructor({ voice = KOKORO_DEFAULT_VOICE, speed = 1, engine = kokoroEngine(), onAudio, onEnd, onError }) {
    Object.assign(this, { voice: isKokoroVoice(voice) ? voice : KOKORO_DEFAULT_VOICE, speed, engine, onAudio, onEnd, onError });
    this.id = `k${process.pid}-${++nextId}`;
    this.state = 'new'; // new → open → ending → done
    this.sent = 0; this.finished = 0; this.heard = false;
  }

  open() { if (this.state === 'new') this.state = 'open'; return this; }

  say(sentence) {
    if (this.state === 'done' || this.state === 'ending' || !sentence) return;
    const { text, speed } = forKokoro(sentence, this.speed);
    if (!/[\p{L}\p{N}]/u.test(text)) return; // a cue alone ("[break]"): nothing to say
    this.open();
    const seq = this.sent++;
    const ok = this.engine.say(this.id, seq, text, this.voice, speed, {
      onAudio: (pcm) => { if (this.state === 'done') return; this.heard = true; this.onAudio?.(new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength)); },
      onDone: () => { this.finished++; this.maybeFinish(); },
      onError: (err) => this.fail(err),
    });
    if (!ok) this.fail(Object.assign(new Error('The local voice is off after crashing; restart Jarvis to try it again.'), { reason: 'local' }));
  }

  end() {
    if (this.state === 'done' || this.state === 'ending') return;
    if (!this.sent) { this.close(); this.onEnd?.(); return; }
    this.state = 'ending';
    this.maybeFinish();
  }

  maybeFinish() { if (this.state === 'ending' && this.finished >= this.sent) { this.close(); this.onEnd?.(); } }

  abort() { if (this.state !== 'done') { this.engine.stop(this.id); this.close(); } }

  rebind({ onAudio, onEnd, onError }) {
    if (this.state === 'done') return false;
    Object.assign(this, { onAudio, onEnd, onError });
    return true;
  }

  close() { if (this.state === 'done') return; this.state = 'done'; this.engine.release(this.id); }

  fail(err) {
    if (this.state === 'done') return;
    this.close();
    err.heard = this.heard;
    this.onError?.(err);
  }
}
