// The free voice on this computer: Kokoro-82M (Apache-2.0) through transformers.js and onnxruntime, in its own process
// (forked by kokoro.mjs) so a long sentence never holds up the brain and a crash here never takes it down.
// IPC in:  { type: 'say', id, text, voice, speed }  { type: 'stop', id }
// IPC out: { type: 'ready', ms, voices }  { type: 'audio', id, pcm (base64, 16-bit mono 24 kHz) }  { type: 'done', id }
//          { type: 'error', id?, message, fatal? }
// fp32 on purpose: on CPUs without int8 dot-product instructions (most laptops before 2020) q8 runs ~3x slower than
// real time, fp32 ~2x faster than it. The model downloads once (~330 MB) into JARVIS_KOKORO_CACHE.
import { env } from '@huggingface/transformers';
import { KokoroTTS } from 'kokoro-js';

const MODEL = process.env.JARVIS_KOKORO_MODEL || 'onnx-community/Kokoro-82M-v1.0-ONNX';
const DTYPE = process.env.JARVIS_KOKORO_DTYPE || 'fp32';
if (process.env.JARVIS_KOKORO_CACHE) env.cacheDir = process.env.JARVIS_KOKORO_CACHE;

const send = (m) => { try { process.send?.(m); } catch { /* parent gone */ } };
process.on('disconnect', () => process.exit(0));

/** Float samples (-1..1) → 16-bit little-endian PCM. */
export function toPcm16(f32) {
  const out = Buffer.alloc(f32.length * 2);
  for (let i = 0; i < f32.length; i++) {
    const s = Math.max(-1, Math.min(1, f32[i]));
    out.writeInt16LE(Math.round(s < 0 ? s * 0x8000 : s * 0x7fff), i * 2);
  }
  return out;
}

let tts = null;
const stopped = new Set();
const queue = [];
let busy = false;

async function pump() {
  if (busy || !tts) return;
  const job = queue.shift();
  if (!job) return;
  busy = true;
  try {
    if (!stopped.has(job.id)) {
      const voice = tts.voices[job.voice] ? job.voice : 'bm_george';
      const speed = Number.isFinite(job.speed) ? Math.min(1.4, Math.max(0.7, job.speed)) : 1;
      const a = await tts.generate(String(job.text), { voice, speed });
      if (!stopped.has(job.id)) send({ type: 'audio', id: job.id, pcm: toPcm16(a.audio).toString('base64') });
    }
    send({ type: 'done', id: job.id, seq: job.seq });
  } catch (e) {
    send({ type: 'error', id: job.id, seq: job.seq, message: String(e?.message ?? e).slice(0, 300) });
  } finally {
    busy = false;
    pump();
  }
}

process.on('message', (m) => {
  if (!m || typeof m !== 'object') return;
  if (m.type === 'say') { stopped.delete(m.id); queue.push(m); pump(); }
  else if (m.type === 'stop') { stopped.add(m.id); for (let i = queue.length - 1; i >= 0; i--) if (queue[i].id === m.id) { send({ type: 'done', id: m.id, seq: queue[i].seq }); queue.splice(i, 1); } }
});

if (process.send) {
  const t0 = Date.now();
  try {
    tts = await KokoroTTS.from_pretrained(MODEL, { dtype: DTYPE, device: 'cpu' });
    // One throwaway sentence: the first generate is ~3x slower than the rest (graph warm-up).
    await tts.generate('Ready.', { voice: 'bm_george' });
    send({ type: 'ready', ms: Date.now() - t0, voices: Object.keys(tts.voices) });
    pump();
  } catch (e) {
    send({ type: 'error', message: String(e?.message ?? e).slice(0, 300), fatal: true });
    setTimeout(() => process.exit(1), 100);
  }
}
