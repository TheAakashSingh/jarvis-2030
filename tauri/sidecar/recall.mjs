// Recall: search what was said in past conversations on this computer (sessions/*.json and the raw turns a summary
// replaced, *.folded.jsonl). Plain word matching, no model and no network: fast, private, works offline.
import fs from 'node:fs/promises';
import path from 'node:path';

const STOP = new Set('the a an and or but to of in on at for with is are was were be it this that my me i you your we what how when where why can do does did just like about from have has had will would should could not no yes so if then than there their them they he she his her its our us please tell said say'.split(' '));
const SESSION = /^(\d{8})-(\d{6})-[a-z0-9]{6}(?:\.json|\.folded\.jsonl)$/;

/** Lowercase words worth matching, with a plain-English plural/-ing trimmed so "tests" finds "test". */
export function keywords(text) {
  const out = new Set();
  for (const w of String(text ?? '').toLowerCase().match(/[\p{L}\p{N}][\p{L}\p{N}_.-]*/gu) ?? []) {
    const t = w.replace(/[.-]+$/, '');
    if (t.length < 2 || STOP.has(t)) continue;
    out.add(stem(t));
  }
  return out;
}
const stem = (w) => (w.length > 4 && w.endsWith('ing') ? w.slice(0, -3) : w.length > 3 && w.endsWith('es') && !w.endsWith('ses') ? w.slice(0, -2) : w.length > 3 && w.endsWith('s') && !w.endsWith('ss') ? w.slice(0, -1) : w);

/** What a message said, as text: the words of user and assistant turns, tool calls by name. Tool output is skipped
 *  (it's long and mostly not what anyone said). */
export function messageText(m) {
  if (!m || (m.role !== 'user' && m.role !== 'assistant')) return '';
  if (typeof m.content === 'string') return m.content;
  if (!Array.isArray(m.content)) return '';
  return m.content.map((p) => (p?.type === 'text' ? p.text : p?.type === 'tool_call' ? `[${p.name}]` : '')).filter(Boolean).join(' ');
}

/** "2026-12-08 13:01" from a session id. */
export const sessionDate = (name) => {
  const m = SESSION.exec(name);
  return m ? `${m[1].slice(0, 4)}-${m[1].slice(4, 6)}-${m[1].slice(6, 8)} ${m[2].slice(0, 2)}:${m[2].slice(2, 4)}` : '';
};

/** A window of text around the first matching word. */
export function snippet(text, words, size = 320) {
  const low = text.toLowerCase();
  let at = -1;
  for (const w of words) { const i = low.indexOf(w); if (i >= 0 && (at < 0 || i < at)) at = i; }
  const start = Math.max(0, at - Math.floor(size / 3));
  const s = text.slice(start, start + size).replace(/\s+/g, ' ').trim();
  return `${start > 0 ? '…' : ''}${s}${start + size < text.length ? '…' : ''}`;
}

/** Scores messages: words matched (each once), more for rarer coverage of the query, a little for newer. */
export function rank(entries, query, { limit = 6 } = {}) {
  const want = [...keywords(query)];
  if (!want.length) return [];
  const scored = [];
  for (const e of entries) {
    const have = keywords(e.text);
    const hits = want.filter((w) => have.has(w)).length;
    if (!hits) continue;
    scored.push({ ...e, score: hits / want.length + (hits === want.length ? 1 : 0) + e.order * 1e-6 });
  }
  return scored.sort((a, b) => b.score - a.score).slice(0, limit).map((e) => ({ ...e, snippet: snippet(e.text, want) }));
}

/** Every message in the sessions folder, oldest first: { session, date, role, text, order }. */
export async function loadEntries(dir) {
  let names = [];
  try { names = (await fs.readdir(dir)).filter((n) => SESSION.test(n)).sort(); } catch { return []; }
  const out = [];
  for (const n of names) {
    let messages = [];
    try {
      const raw = await fs.readFile(path.join(dir, n), 'utf8');
      messages = n.endsWith('.jsonl') ? raw.split('\n').filter(Boolean).map((l) => { try { return JSON.parse(l); } catch { return null; } }) : (JSON.parse(raw).messages ?? []);
    } catch { continue; }
    for (const m of messages) {
      const text = messageText(m);
      if (text.trim()) out.push({ session: n.replace(/\..*$/, ''), date: sessionDate(n), role: m.role, text, order: out.length });
    }
  }
  return out;
}

/** The recall tool's answer, as text for the model. */
export async function recall(dir, query, { limit = 6, userName = 'The user' } = {}) {
  const hits = rank(await loadEntries(dir), query, { limit });
  if (!hits.length) return `Nothing in past conversations matches "${query}". Try other words, or it was never said here.`;
  return hits.map((h) => `${h.date} · ${h.role === 'user' ? userName : 'You'}: ${h.snippet}`).join('\n');
}
