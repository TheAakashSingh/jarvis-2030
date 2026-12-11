// What's been going on, for the morning and evening briefings and the welcome-back note: the git projects that moved
// in the last day (commits, uncommitted changes, branch), and the log of what happened while the user was away.
// Plain reads (git log / status), no network.
import { execFile } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';

const SKIP = new Set(['node_modules', 'target', 'dist', 'build', '.venv', 'venv', '.cache', '.git', 'vendor', '.next']);
export const PROJECT_ROOTS = (home = os.homedir()) => ['Desktop/mine', 'Desktop', 'projects', 'code', 'src', 'dev', 'work'].map((p) => path.join(home, p));

const git = (dir, args) => new Promise((resolve) => execFile('git', ['-C', dir, ...args], { timeout: 8000 }, (err, out) => resolve(err ? null : String(out))));

/** Git repositories under the roots, at most `depth` folders down. */
export async function findRepos(roots, { depth = 2, max = 40 } = {}) {
  const out = new Set();
  async function walk(dir, d) {
    if (out.size >= max) return;
    let names;
    try { names = await fs.readdir(dir, { withFileTypes: true }); } catch { return; }
    if (names.some((n) => n.name === '.git')) { out.add(dir); return; }
    if (d >= depth) return;
    for (const n of names) if (n.isDirectory() && !SKIP.has(n.name) && !n.name.startsWith('.')) await walk(path.join(dir, n.name), d + 1);
  }
  for (const r of roots) await walk(r, 0);
  return [...out];
}

/** One repo's last day: { name, branch, commits, dirty, last } or null when nothing moved. */
export async function repoDay(dir, { since = '24 hours ago' } = {}) {
  const [log, status, branch] = await Promise.all([
    git(dir, ['log', `--since=${since}`, '--pretty=%s', '-n', '30']),
    git(dir, ['status', '--porcelain']),
    git(dir, ['branch', '--show-current']),
  ]);
  if (log == null) return null;
  const commits = log.split('\n').filter(Boolean);
  const dirty = (status ?? '').split('\n').filter(Boolean).length;
  if (!commits.length && !dirty) return null;
  return { name: path.basename(dir), dir, branch: (branch ?? '').trim() || null, commits: commits.length, last: commits[0] ?? null, dirty };
}

/** The projects that moved, as lines for the model. */
export async function projectsDigest({ roots = PROJECT_ROOTS(), since } = {}) {
  const repos = await findRepos(roots);
  const days = (await Promise.all(repos.map((r) => repoDay(r, { since })))).filter(Boolean)
    .sort((a, b) => b.commits - a.commits || b.dirty - a.dirty).slice(0, 8);
  if (!days.length) return 'No project activity in the last day.';
  return days.map((d) => `- ${d.name}${d.branch ? ` (${d.branch})` : ''}: ${d.commits ? `${d.commits} commit${d.commits === 1 ? '' : 's'}, latest "${d.last}"` : 'no commits'}${d.dirty ? `; ${d.dirty} uncommitted change${d.dirty === 1 ? '' : 's'}` : ''}`).join('\n');
}

/** What happened while they were away: a short in-memory log, cleared when told. */
export function createAwayLog({ max = 40, now = () => Date.now() } = {}) {
  let items = [];
  return {
    add(text) { items.push({ at: now(), text: String(text).slice(0, 300) }); if (items.length > max) items = items.slice(-max); },
    take() { const t = items; items = []; return t; },
    get size() { return items.length; },
  };
}

/** Its own failures over the last days, from the daily logs: tool → { count, samples } (for the weekly self-review). */
export async function failuresWeek(logDir, { days = 7, now = Date.now() } = {}) {
  const byTool = new Map();
  for (let i = 0; i < days; i++) {
    const day = new Date(now - i * 864e5);
    const name = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}.log`;
    const text = await fs.readFile(path.join(logDir, name), 'utf8').catch(() => '');
    const names = new Map();
    for (const line of text.split('\n')) {
      const m = /^\S+ (tool|tool_error) (\{.*\})$/.exec(line);
      if (!m) continue;
      let j; try { j = JSON.parse(m[2]); } catch { continue; }
      if (m[1] === 'tool') { names.set(j.id, j.name); continue; }
      const tool = names.get(j.id) ?? 'unknown';
      const e = byTool.get(tool) ?? { count: 0, samples: [] };
      e.count++;
      const msg = String(j.result ?? '').replace(/\s+/g, ' ').slice(0, 140);
      if (e.samples.length < 3 && !e.samples.includes(msg)) e.samples.push(msg);
      byTool.set(tool, e);
    }
  }
  return [...byTool.entries()].sort((a, b) => b[1].count - a[1].count);
}
export const failuresText = (list) => list.slice(0, 8).map(([t, e]) => `- ${t}: ${e.count} failure${e.count === 1 ? '' : 's'}, e.g. ${e.samples.map((s) => `"${s}"`).join('; ')}`).join('\n');
