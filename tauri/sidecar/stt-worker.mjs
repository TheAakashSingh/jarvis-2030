// Voice notes from the phone, heard on this computer: Whisper (base, multilingual: English, Hindi and mixed speech)
// through transformers.js, in its own process (forked by voicenote.mjs) so it never holds up the brain.
// IPC in:  { type: 'hear', id, pcm (base64 Float32 mono 16 kHz) }
// IPC out: { type: 'ready', ms }  { type: 'text', id, text }  { type: 'error', id?, message, fatal? }
import { env, pipeline } from '@huggingface/transformers';

const MODEL = process.env.JARVIS_STT_MODEL || 'Xenova/whisper-base';
if (process.env.JARVIS_STT_CACHE) env.cacheDir = process.env.JARVIS_STT_CACHE;
const send = (m) => { try { process.send?.(m); } catch { /* parent gone */ } };
process.on('disconnect', () => process.exit(0));

let asr = null;
const queue = [];
let busy = false;
async function pump() {
  if (busy || !asr) return;
  const job = queue.shift();
  if (!job) return;
  busy = true;
  try {
    const buf = Buffer.from(job.pcm, 'base64');
    const audio = new Float32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4);
    const out = await asr(audio, { chunk_length_s: 30, stride_length_s: 5, task: 'transcribe' });
    send({ type: 'text', id: job.id, text: String(out?.text ?? '').trim() });
  } catch (e) {
    send({ type: 'error', id: job.id, message: String(e?.message ?? e) });
  }
  busy = false;
  pump();
}
process.on('message', (m) => { if (m?.type === 'hear') { queue.push(m); pump(); } });

const t0 = Date.now();
try {
  asr = await pipeline('automatic-speech-recognition', MODEL, { dtype: 'fp32', device: 'cpu' });
  send({ type: 'ready', ms: Date.now() - t0 });
  pump();
} catch (e) {
  send({ type: 'error', message: String(e?.message ?? e), fatal: true });
  setTimeout(() => process.exit(1), 50);
}
