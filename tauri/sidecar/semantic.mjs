// Recall by meaning: past messages and the question become vectors (embed-worker.mjs); the closest win, blended with
// plain word matches (recall.mjs) so exact names still count. Vectors are kept in DATA_DIR/recall-index.json, so each
// message is embedded once. If the model can't load (first run offline, no disk), recall falls back to words only.
import { fork as cpFork } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { keywords, loadEntries, rank, snippet } from './recall.mjs';

const WORKER = fileURLToPath(new URL('./embed-worker.mjs', import.meta.url));
export const EMBED_MODEL = 'Xenova/all-MiniLM-L6-v2';
// How much of a message is embedded (the model reads ~256 words at most), how many a batch, how many per question
// before answering with what's indexed (the rest are indexed in the background), and how long the model may load.
const EMBED_CHARS = 600, BATCH = 32, PER_QUERY = 256, LOAD_MS = 45_000, IDLE_MS = 3 * 60_000;
// A meaning match must be at least this close to count on its own.
// Bump when what's embedded changes, so old vectors are made again.
const INDEX_V = 3;
export const MIN_SIMILARITY = 0.36;

// What a message says, for meaning: without the "[Mon, Dec 7, 2026, 12:28 PM …]" stamp each user turn starts with
// and without voice cues ("[calm]"), which would make every short message look alike.
const STAMP = /^\s*\[(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,[^\]]{0,80}\]\s*/i;
export const plain = (text) => String(text).replace(STAMP, '').replace(/\[[a-z][a-z ]{1,20}\]\s*/gi, '').trim();
// Messages shorter than this ("Okay.", "check") match by words only: their meaning is too thin to rank.
const MIN_WORDS = 4;
const wordCount = (t) => (t.match(/[\p{L}\p{N}]+/gu) ?? []).length;

/** A stable key for one message: what it says (the same words said twice share a vector). */
export const entryKey = (e) => createHash('sha1').update(plain(e.text)).digest('base64url').slice(0, 16);
// Notes the app puts in the user's turn (a get-to-know-you brief, …) aren't anything anyone said.
const APP_NOTE = /^\s*\[[^\]]*(?:not typed by the user|a note from the app)/i;
/** Worth a vector: something someone said, long enough to have a meaning. */
export const meaningful = (e) => !APP_NOTE.test(e.text) && wordCount(plain(e.text)) >= MIN_WORDS;
/** Float32 rows from base64, copied out of Node's shared buffer pool (a view on it would be the whole pool). */
export function rows(b64, dim) {
  const buf = Buffer.from(b64, 'base64');
  const all = new Float32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4);
  const out = [];
  for (let r = 0; r < all.length / dim; r++) out.push(all.slice(r * dim, (r + 1) * dim));
  return out;
}

export function cosine(a, b) {
  let s = 0;
  for (let i = 0; i < a.length; i++) s += a[i] * b[i];
  return s; // both normalized
}

/** Word score (0..1, as recall.mjs counts it) blended with meaning (cosine). Best first. */
export function blend(entries, vectors, qvec, query, { limit = 6 } = {}) {
  const want = [...keywords(query)];
  const scored = [];
  for (const e of entries) {
    if (APP_NOTE.test(e.text)) continue;
    const v = vectors.get(entryKey(e));
    const sim = v && v.length === qvec.length ? cosine(v, qvec) : 0;
    const have = want.length ? keywords(e.text) : null;
    const hits = have ? want.filter((w) => have.has(w)).length : 0;
    const words = want.length ? hits / want.length : 0;
    if (sim < MIN_SIMILARITY && !hits) continue;
    scored.push({ ...e, sim, score: sim + 0.35 * words + (hits && hits === want.length ? 0.15 : 0) + e.order * 1e-7 });
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, limit).map((e) => ({ ...e, snippet: snippet(plain(e.text), want) }));
}

/** The embedding process: forked on first use, at low priority, and closed after a few idle minutes (it holds ~100 MB). */
export function createEmbedder({ fork = cpFork, script = WORKER, cacheDir, log = () => {}, idleMs = IDLE_MS, loadMs = LOAD_MS } = {}) {
  let child = null, ready = null, failed = null, seq = 0, idle = null;
  const waiting = new Map();
  const stop = () => { try { child?.kill(); } catch {} child = null; ready = null; };
  const touch = () => { clearTimeout(idle); idle = setTimeout(stop, idleMs); idle.unref?.(); };
  function start() {
    if (ready) return ready;
    ready = new Promise((resolve, reject) => {
      child = fork(script, [], { stdio: ['ignore', 'ignore', 'pipe', 'ipc'], env: { ...process.env, JARVIS_EMBED_CACHE: cacheDir ?? '' } });
      try { os.setPriority(child.pid, 10); } catch {}
      const t = setTimeout(() => { reject(new Error('the meaning model took too long to load')); stop(); }, loadMs);
      t.unref?.();
      child.stderr?.on('data', () => {});
      child.on('message', (m) => {
        if (m?.type === 'ready') { clearTimeout(t); failed = null; log('embed_ready', { ms: m.ms, dim: m.dim }); resolve(); }
        else if (m?.type === 'vectors') { const w = waiting.get(m.id); waiting.delete(m.id); w?.resolve(m); }
        else if (m?.type === 'error') {
          if (m.fatal) { clearTimeout(t); failed = m.message; log('embed_failed', { message: m.message }); reject(new Error(m.message)); }
          const w = waiting.get(m.id); waiting.delete(m.id); w?.reject(new Error(m.message));
        }
      });
      child.on('exit', () => { child = null; ready = null; for (const w of waiting.values()) w.reject(new Error('the meaning model stopped')); waiting.clear(); });
    });
    ready.catch(() => {});
    return ready;
  }
  async function embed(texts) {
    touch();
    await start();
    const out = [];
    for (let i = 0; i < texts.length; i += BATCH) {
      const id = ++seq;
      const m = await new Promise((resolve, reject) => { waiting.set(id, { resolve, reject }); child.send({ type: 'embed', id, texts: texts.slice(i, i + BATCH) }); });
      out.push(...rows(m.data, m.dim));
      touch();
    }
    return out;
  }
  return { embed, stop, get failed() { return failed; }, get running() { return !!child; } };
}

async function loadIndex(file) {
  try {
    const j = JSON.parse(await fs.readFile(file, 'utf8'));
    if (j.model !== EMBED_MODEL || j.v !== INDEX_V) return new Map();
    return new Map(Object.entries(j.items).map(([k, b]) => [k, rows(b, j.dim)[0]]));
  } catch { return new Map(); }
}
async function saveIndex(file, vectors, keep) {
  const items = {};
  for (const [k, v] of vectors) if (keep.has(k)) items[k] = Buffer.from(v.buffer, v.byteOffset, v.byteLength).toString('base64');
  const tmp = `${file}.tmp`;
  const dim = vectors.values().next().value?.length ?? 0;
  await fs.writeFile(tmp, JSON.stringify({ model: EMBED_MODEL, v: INDEX_V, dim, items }));
  await fs.rename(tmp, file);
}

/** Embeds what isn't indexed yet (at most max), saves the index; returns the vectors and how many are left. */
export async function indexEntries(entries, { embedder, indexFile, max = Infinity }) {
  const vectors = await loadIndex(indexFile);
  const keys = entries.map(entryKey);
  const todo = [];
  const seen = new Set();
  for (let i = entries.length - 1; i >= 0; i--) { // newest first
    if (!meaningful(entries[i]) || vectors.has(keys[i]) || seen.has(keys[i])) continue;
    seen.add(keys[i]);
    todo.push(i);
  }
  const now = todo.slice(0, max);
  if (now.length) {
    const vecs = await embedder.embed(now.map((i) => plain(entries[i].text).slice(0, EMBED_CHARS) || '.'));
    now.forEach((i, j) => vectors.set(keys[i], vecs[j]));
    await saveIndex(indexFile, vectors, new Set(keys));
  }
  return { vectors, left: todo.length - now.length };
}

/** The recall tool's answer: meaning and words blended, or words only when the model isn't available. */
export async function semanticRecall(dir, query, { embedder, indexFile, limit = 6, userName = 'The user', log = () => {} } = {}) {
  const entries = await loadEntries(dir);
  let hits, how = 'meaning';
  try {
    const { vectors, left } = await indexEntries(entries, { embedder, indexFile, max: PER_QUERY });
    if (left) setImmediate(() => indexEntries(entries, { embedder, indexFile }).catch(() => {}));
    const [qvec] = await embedder.embed([query]);
    hits = blend(entries, vectors, qvec, query, { limit });
  } catch (e) {
    log('recall_words_only', { message: String(e?.message ?? e) });
    hits = rank(entries, query, { limit });
    how = 'words';
  }
  if (!hits.length) return `Nothing in past conversations matches "${query}". Try other words, or it was never said here.`;
  const head = how === 'words' ? '(Matched by words only: the meaning model isn\'t available.)\n' : '';
  return head + hits.map((h) => `${h.date} · ${h.role === 'user' ? userName : 'You'}: ${h.snippet}`).join('\n');
}

/** Index everything in the background (after start-up, when nothing else is going on). */
export async function indexAll(dir, { embedder, indexFile }) {
  const entries = await loadEntries(dir);
  return (await indexEntries(entries, { embedder, indexFile })).left;
}
export const RECALL_INDEX = (dataDir) => path.join(dataDir, 'recall-index.json');
