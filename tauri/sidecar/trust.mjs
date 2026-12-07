// Graduated Allow trust: after enough Approvals of the same safe pattern, confirm() can skip asking.
// Risky patterns never auto-allow. Stored in ~/Jarvis/Data/trust.json (this computer only).
import path from 'node:path';
import { DIR, readJson, writeJson } from './store.mjs';

const FILE = path.join(DIR, 'trust.json');
export const TRUST_HITS = 3; // Allows in a row (no Deny) before allowAuto

let data = null;
const load = () => {
  if (data) return data;
  const j = readJson(FILE, { backup: true });
  data = j?.version === 1 && j.patterns && typeof j.patterns === 'object' ? j : { version: 1, patterns: {} };
  return data;
};
const save = () => writeJson(FILE, load(), { backup: true });

const entry = (id) => {
  const p = load().patterns[String(id)];
  return p && typeof p === 'object' ? p : null;
};

/** Normalize a pattern id (stable, short). */
export const trustId = (id) => String(id ?? '').trim().slice(0, 200);

/** True when this pattern may skip the Allow prompt (never for risky callers). */
export function allows(id) {
  const e = entry(trustId(id));
  return !!(e && e.allowAuto && !e.deny);
}

/** True when the user said Never for this pattern. */
export function denied(id) {
  return !!entry(trustId(id))?.deny;
}

/**
 * Record an Allow (ok=true) or Deny (ok=false).
 * Three Allows with no Deny → allowAuto. A Deny clears hits and clears allowAuto.
 * never: true also sets deny until clearDeny.
 */
export async function record(id, ok, { never = false, now = Date.now() } = {}) {
  const key = trustId(id);
  if (!key) return null;
  const all = load().patterns;
  const cur = entry(key) || { hits: 0, lastAt: null, allowAuto: false, deny: false };
  if (never) {
    all[key] = { hits: 0, lastAt: now, allowAuto: false, deny: true };
    await save();
    return { ...all[key] };
  }
  if (ok === false) {
    // Deny: reset trust for this pattern (does not permanent-block unless never).
    all[key] = { hits: 0, lastAt: now, allowAuto: false, deny: !!cur.deny };
    await save();
    return { ...all[key] };
  }
  if (cur.deny) return { ...cur };
  const hits = (cur.hits || 0) + 1;
  all[key] = { hits, lastAt: now, allowAuto: hits >= TRUST_HITS, deny: false };
  await save();
  return { ...all[key] };
}

/** Permanent block for a duty candidate (Never this). */
export async function deny(id, now = Date.now()) {
  return record(id, false, { never: true, now });
}

/** Clear a deny (and hits) from the panel. */
export async function clearDeny(id) {
  const key = trustId(id);
  if (!key || !load().patterns[key]) return null;
  delete load().patterns[key];
  await save();
  return true;
}

/** How many patterns currently auto-allow. */
export function trustedCount() {
  return Object.values(load().patterns).filter((p) => p?.allowAuto && !p?.deny).length;
}

/** Panel / tests: list patterns (newest first). */
export function listTrust() {
  return Object.entries(load().patterns)
    .map(([id, p]) => ({ id, hits: p.hits || 0, allowAuto: !!p.allowAuto, deny: !!p.deny, lastAt: p.lastAt ?? null }))
    .sort((a, b) => (b.lastAt ?? 0) - (a.lastAt ?? 0));
}

/** Reset in-memory cache (tests). */
export function resetTrustCache() { data = null; }

/** Reasons that must always ask, even if skipAllow or trust would skip. */
export const ALWAYS_ASK_RE = /\b(delete|force-?push|overwrite|pay|sign\s*out|publish|unpublish|send\b|erase|rm\s|drop\s+table|format\s)/i;

export const isAlwaysAsk = (text) => ALWAYS_ASK_RE.test(String(text ?? ''));
