// A voice note (Telegram's ogg/opus, or any audio) to text: ffmpeg decodes it to 16 kHz mono, stt-worker.mjs hears it.
// The worker starts on the first note, runs at low priority, and closes after a few quiet minutes (~300 MB).
import { execFile, fork as cpFork } from 'node:child_process';
import os from 'node:os';
import { fileURLToPath } from 'node:url';

const WORKER = fileURLToPath(new URL('./stt-worker.mjs', import.meta.url));
const IDLE_MS = 4 * 60_000, LOAD_MS = 120_000, HEAR_MS = 180_000;
export const MAX_SECONDS = 300;

/** Audio file → Float32 mono 16 kHz samples (at most MAX_SECONDS). */
export function decode(file, { run = execFile } = {}) {
  return new Promise((resolve, reject) => {
    run('ffmpeg', ['-v', 'error', '-i', file, '-t', String(MAX_SECONDS), '-ac', '1', '-ar', '16000', '-f', 'f32le', 'pipe:1'],
      { encoding: 'buffer', maxBuffer: MAX_SECONDS * 16000 * 4 + 1024 }, (err, stdout) => {
        if (err) return reject(new Error(err.code === 'ENOENT' ? 'ffmpeg is needed to hear voice notes' : `couldn't read the voice note: ${String(err.message).slice(0, 120)}`));
        resolve(stdout);
      });
  });
}

export function createListener({ fork = cpFork, script = WORKER, cacheDir, log = () => {}, decodeAudio = decode } = {}) {
  let child = null, ready = null, seq = 0, idle = null;
  const waiting = new Map();
  const stop = () => { try { child?.kill(); } catch {} child = null; ready = null; };
  const touch = () => { clearTimeout(idle); idle = setTimeout(stop, IDLE_MS); idle.unref?.(); };
  function start() {
    if (ready) return ready;
    ready = new Promise((resolve, reject) => {
      child = fork(script, [], { stdio: ['ignore', 'ignore', 'pipe', 'ipc'], env: { ...process.env, JARVIS_STT_CACHE: cacheDir ?? '' } });
      try { os.setPriority(child.pid, 10); } catch {}
      const t = setTimeout(() => { reject(new Error('the speech model took too long to load')); stop(); }, LOAD_MS);
      child.stderr?.on('data', () => {});
      child.on('message', (m) => {
        if (m?.type === 'ready') { clearTimeout(t); log('stt_ready', { ms: m.ms }); resolve(); }
        else if (m?.type === 'text') { const w = waiting.get(m.id); waiting.delete(m.id); w?.resolve(m.text); }
        else if (m?.type === 'error') {
          if (m.fatal) { clearTimeout(t); log('stt_failed', { message: m.message }); reject(new Error(m.message)); }
          const w = waiting.get(m.id); waiting.delete(m.id); w?.reject(new Error(m.message));
        }
      });
      child.on('exit', () => { child = null; ready = null; for (const w of waiting.values()) w.reject(new Error('the speech model stopped')); waiting.clear(); });
    });
    ready.catch(() => {});
    return ready;
  }
  async function hear(file) {
    const pcm = await decodeAudio(file);
    if (pcm.length < 16000 * 4 * 0.3) return '';
    touch();
    await start();
    const id = ++seq;
    const text = await new Promise((resolve, reject) => {
      waiting.set(id, { resolve, reject });
      setTimeout(() => { if (waiting.delete(id)) reject(new Error('hearing the voice note took too long')); }, HEAR_MS).unref?.();
      child.send({ type: 'hear', id, pcm: pcm.toString('base64') });
    });
    touch();
    return text;
  }
  return { hear, stop };
}
