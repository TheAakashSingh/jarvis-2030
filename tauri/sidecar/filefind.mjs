// Find files by meaning (Stage 3): "that insurance PDF from last month". Documents, Downloads and Desktop (and
// Pictures' names) are indexed in the background with the same small model as recall (semantic.mjs): each file's
// name and folder, plus the start of its text for documents (pdftotext for PDFs). Re-indexed when a file changes.
import { execFile } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { checkRead, BLOCK } from './safety.mjs';
import { cosine, rows } from './semantic.mjs';

const HOME = os.homedir();
export const FILE_ROOTS = ['Documents', 'Downloads', 'Desktop', 'Pictures', 'Music', 'Videos'].map((d) => path.join(HOME, d));
const SKIP = /(?:^|\/)(?:node_modules|\.git|target|dist|build|\.venv|venv|__pycache__|\.cache|\.next|vendor)(?:\/|$)/;
const TEXT = new Set(['.txt', '.md', '.csv', '.json', '.html', '.htm', '.rtf', '.log', '.yml', '.yaml', '.xml', '.tex', '.org']);
const MAX_FILES = 4000, INDEX_V = 1;
const pdfText = (file) => new Promise((resolve) => execFile('pdftotext', ['-l', '2', '-q', file, '-'], { timeout: 15_000, maxBuffer: 4 << 20 }, (err, out) => resolve(err ? '' : String(out))));

/** Words a file name holds: "Car_Insurance-2026.pdf" → "Car Insurance 2026 pdf". */
export const nameWords = (p) => path.basename(p).replace(/[._-]+/g, ' ').replace(/([a-z])([A-Z])/g, '$1 $2').trim();

/** Files under the roots (not code projects' build folders), newest first. */
export async function listFiles(roots = FILE_ROOTS, { depth = 4, max = MAX_FILES } = {}) {
  const out = [];
  async function walk(dir, d) {
    let names;
    try { names = await fs.readdir(dir, { withFileTypes: true }); } catch { return; }
    for (const n of names) {
      if (n.name.startsWith('.')) continue;
      const p = path.join(dir, n.name);
      if (SKIP.test(p)) continue;
      if (n.isDirectory()) { if (d < depth) await walk(p, d + 1); }
      else if (n.isFile()) {
        if (checkRead(p, HOME).level === BLOCK) continue; // secrets and private data never go into the index
        const st = await fs.stat(p).catch(() => null);
        if (st) out.push({ path: p, size: st.size, mtime: st.mtimeMs });
      }
    }
  }
  for (const r of roots) await walk(r, 0);
  return out.sort((a, b) => b.mtime - a.mtime).slice(0, max);
}

/** What a file is about, for the model: its name, folder and the start of its text. */
export async function describeFile(f) {
  const ext = path.extname(f.path).toLowerCase();
  let body = '';
  if (f.size < 20e6) {
    if (ext === '.pdf') body = await pdfText(f.path);
    else if (TEXT.has(ext)) body = await fs.readFile(f.path, 'utf8').catch(() => '');
  }
  const folder = path.relative(HOME, path.dirname(f.path));
  return `${nameWords(f.path)} (in ${folder}) ${body.replace(/\s+/g, ' ').slice(0, 900)}`;
}

const key = (f) => `${f.path}|${Math.round(f.mtime)}`;
async function load(file) {
  try { const j = JSON.parse(await fs.readFile(file, 'utf8')); if (j.v !== INDEX_V) return new Map(); return new Map(Object.entries(j.items).map(([k, b]) => [k, rows(b, j.dim)[0]])); } catch { return new Map(); }
}
async function save(file, vecs) {
  const items = {}; let dim = 0;
  for (const [k, v] of vecs) { items[k] = Buffer.from(v.buffer, v.byteOffset, v.byteLength).toString('base64'); dim = v.length; }
  await fs.writeFile(`${file}.tmp`, JSON.stringify({ v: INDEX_V, dim, items }));
  await fs.rename(`${file}.tmp`, file);
}

/** Indexes new and changed files (at most `max` now). → { indexed, left } */
export async function indexFiles({ embedder, indexFile, roots, max = Infinity, list = listFiles, describe = describeFile }) {
  const files = await list(roots);
  const vecs = await load(indexFile);
  const keep = new Set(files.map(key));
  for (const k of [...vecs.keys()]) if (!keep.has(k)) vecs.delete(k);
  const todo = files.filter((f) => !vecs.has(key(f)));
  const now = todo.slice(0, max);
  for (let i = 0; i < now.length; i += 32) {
    const batch = now.slice(i, i + 32);
    const texts = await Promise.all(batch.map(describe));
    const out = await embedder.embed(texts);
    batch.forEach((f, j) => vecs.set(key(f), out[j]));
  }
  await save(indexFile, vecs);
  return { indexed: now.length, left: todo.length - now.length, total: vecs.size };
}

/** The best files for a question: meaning, a lift for name words, and a little for recent ones. */
export async function findFiles(query, { embedder, indexFile, limit = 8, now = Date.now() }) {
  const vecs = await load(indexFile);
  if (!vecs.size) return 'The file index is still being built (it happens in the background); try again in a few minutes, or search by name with search_files.';
  const [q] = await embedder.embed([query]);
  const words = String(query).toLowerCase().match(/[\p{L}\p{N}]{3,}/gu) ?? [];
  const scored = [];
  for (const [k, v] of vecs) {
    const [p, m] = k.split('|');
    const name = nameWords(p).toLowerCase();
    const hits = words.filter((w) => name.includes(w)).length;
    const ageDays = (now - Number(m)) / 864e5;
    scored.push({ p, m: Number(m), s: cosine(v, q) + 0.12 * hits + (ageDays < 45 ? 0.03 : 0) });
  }
  scored.sort((a, b) => b.s - a.s);
  const best = scored.slice(0, limit).filter((x) => x.s > 0.25);
  if (!best.length) return `No file seems to match "${query}".`;
  return best.map((x) => `${x.p.replace(HOME, '~')} (changed ${new Date(x.m).toISOString().slice(0, 10)})`).join('\n');
}
export const FILE_INDEX = (dataDir) => path.join(dataDir, 'file-index.json');
