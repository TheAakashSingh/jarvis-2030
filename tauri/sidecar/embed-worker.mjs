// Meaning search for recall: a small sentence-embedding model (all-MiniLM-L6-v2, Apache-2.0, ~23 MB at q8) through
// transformers.js, in its own process (forked by semantic.mjs) so indexing never holds up the brain.
// IPC in:  { type: 'embed', id, texts }
// IPC out: { type: 'ready', ms, dim }  { type: 'vectors', id, dim, data (base64 Float32, one row per text) }
//          { type: 'error', id?, message, fatal? }
import { env, pipeline } from '@huggingface/transformers';

const MODEL = process.env.JARVIS_EMBED_MODEL || 'Xenova/all-MiniLM-L6-v2';
if (process.env.JARVIS_EMBED_CACHE) env.cacheDir = process.env.JARVIS_EMBED_CACHE;
const send = (m) => { try { process.send?.(m); } catch { /* parent gone */ } };
process.on('disconnect', () => process.exit(0));

let extract = null;
const queue = [];
let busy = false;

async function pump() {
  if (busy || !extract) return;
  const job = queue.shift();
  if (!job) return;
  busy = true;
  try {
    const out = await extract(job.texts, { pooling: 'mean', normalize: true });
    const dim = out.dims.at(-1);
    send({ type: 'vectors', id: job.id, dim, data: Buffer.from(new Float32Array(out.data).buffer).toString('base64') });
  } catch (e) {
    send({ type: 'error', id: job.id, message: String(e?.message ?? e) });
  }
  busy = false;
  pump();
}

process.on('message', (m) => {
  if (m?.type === 'embed') { queue.push(m); pump(); }
});

const t0 = Date.now();
try {
  extract = await pipeline('feature-extraction', MODEL, { dtype: 'q8', device: 'cpu' });
  const probe = await extract(['ready'], { pooling: 'mean', normalize: true });
  send({ type: 'ready', ms: Date.now() - t0, dim: probe.dims.at(-1) });
  pump();
} catch (e) {
  send({ type: 'error', message: String(e?.message ?? e), fatal: true });
  setTimeout(() => process.exit(1), 50);
}
