// The coding partner (Stage 2): review a project's changes before a commit, watch a project and re-run its tests
// on every save, and run its dev servers with their logs kept. Commands are fixed argv (no shell); a dev server is
// only ever one of the project's own scripts.
import { spawn as cpSpawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

// ---------- review before commit ----------
const SECRET = [
  [/AKIA[0-9A-Z]{16}/, 'an AWS access key'], [/-----BEGIN [A-Z ]*PRIVATE KEY-----/, 'a private key'],
  [/\b(?:sk|rk)-[A-Za-z0-9_-]{20,}/, 'an API secret key'], [/\bgh[pousr]_[A-Za-z0-9]{30,}/, 'a GitHub token'],
  [/\bxox[abposr]-[A-Za-z0-9-]{10,}/, 'a Slack token'], [/\b\d{8,10}:[A-Za-z0-9_-]{35}\b/, 'a Telegram bot token'],
  [/(?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*['"][^'"\s]{8,}['"]/i, 'a hard-coded password or key'],
];
const DEBUG = [
  [/\bconsole\.(?:log|debug)\(/, 'console.log'], [/^\s*debugger;?\s*$/, 'debugger'], [/\bdbg!\(/, 'dbg!'],
  [/\b(?:pdb|ipdb)\.set_trace\(|\bbreakpoint\(\)/, 'a Python breakpoint'], [/^\s*print\((?!.*file=)/, 'print('],
  [/\bfmt\.Println\("DEBUG/, 'a debug print'],
];
const CONFLICT = /^(?:<{7}|={7}|>{7})(?:\s|$)/;

/** Problems in the lines a unified diff adds: [{ kind: 'secret'|'debug'|'conflict'|'todo', what, file, line }]. */
export function scanDiff(diff) {
  const out = [];
  let file = null, line = 0;
  for (const raw of String(diff ?? '').split('\n')) {
    if (raw.startsWith('+++ ')) { file = raw.replace(/^\+\+\+ (?:b\/)?/, '').trim(); continue; }
    const h = /^@@ -\d+(?:,\d+)? \+(\d+)/.exec(raw);
    if (h) { line = Number(h[1]); continue; }
    if (raw.startsWith('-')) continue;
    if (raw.startsWith('+')) {
      const t = raw.slice(1);
      const test = /(?:^|\/)(?:tests?|__tests__|spec)\/|\.(?:test|spec)\.[a-z]+$/.test(file ?? '');
      for (const [re, what] of SECRET) if (re.test(t)) out.push({ kind: 'secret', what, file, line });
      if (!test) for (const [re, what] of DEBUG) if (re.test(t)) { out.push({ kind: 'debug', what, file, line }); break; }
      if (CONFLICT.test(t)) out.push({ kind: 'conflict', what: 'a merge-conflict marker', file, line });
      if (/\b(?:TODO|FIXME|XXX)\b/.test(t)) out.push({ kind: 'todo', what: t.trim().slice(0, 80), file, line });
      line++;
    } else if (!raw.startsWith('\\')) line++;
  }
  return out;
}

/** The review the model reads: what changed, what the scan found, and the diff itself (trimmed). */
export function reviewText({ dir, branch, stat, diff, untracked = [] }, { maxDiff = 14_000 } = {}) {
  const found = scanDiff(diff);
  const by = (k) => found.filter((f) => f.kind === k);
  const lines = (list) => list.slice(0, 12).map((f) => `  - ${f.file}:${f.line} ${f.what}`).join('\n');
  const parts = [`Changes in ${dir}${branch ? ` (branch ${branch})` : ''}:`, stat.trim() || '(no changes to tracked files)'];
  if (untracked.length) parts.push(`New files not yet added: ${untracked.slice(0, 15).join(', ')}${untracked.length > 15 ? ' …' : ''}`);
  if (by('secret').length) parts.push(`⚠ Possible secrets (never commit these):\n${lines(by('secret'))}`);
  if (by('conflict').length) parts.push(`⚠ Merge-conflict markers:\n${lines(by('conflict'))}`);
  if (by('debug').length) parts.push(`Debug leftovers:\n${lines(by('debug'))}`);
  if (by('todo').length) parts.push(`New TODOs:\n${lines(by('todo'))}`);
  if (!found.length) parts.push('The scan found no secrets, debug leftovers or conflict markers.');
  parts.push(`Diff${diff.length > maxDiff ? ` (first ${maxDiff} characters of ${diff.length})` : ''}:\n${diff.slice(0, maxDiff)}`);
  parts.push('Review it: real bugs and risky changes first, then the scan\'s findings; then suggest a commit message in this repo\'s style. Don\'t commit unless they say so.');
  return parts.join('\n\n');
}

// ---------- watch a project: re-run its tests on save ----------
const IGNORE = /(?:^|[\\/])(?:node_modules|\.git|target|dist|build|\.next|\.venv|venv|__pycache__|coverage|\.cache|\.turbo)(?:[\\/]|$)/;
const IGNORE_FILE = /(?:~|\.swp|\.swx|\.tmp|\.log|\.lock|\.pyc)$|(?:^|[\\/])\.#/;

/** Watches project folders; runSuite(entry) → { verdict, summary, failures } runs after each burst of saves. */
export function createProjectWatch({ runSuite, onResult = () => {}, debounceMs = 4000, watch = fs.watch, log = () => {} } = {}) {
  const list = new Map(); // dir → { dir, name, pick, watcher, timer, running, again, last }
  function changed(e, file) {
    if (!file || IGNORE.test(file) || IGNORE_FILE.test(file)) return;
    clearTimeout(e.timer);
    e.timer = setTimeout(() => run(e), debounceMs);
  }
  async function run(e) {
    if (e.running) { e.again = true; return; }
    e.running = true;
    try {
      const r = await runSuite(e);
      const was = e.last?.verdict;
      e.last = { ...r, at: Date.now() };
      // Told when it changes (or the first run fails): passing → failing, failing → passing, a new failure.
      const news = r.verdict !== was || (r.verdict !== 'passed' && String(r.failures) !== String(e.lastFailures));
      e.lastFailures = r.failures;
      if (news && (was || r.verdict !== 'passed')) onResult(e, r, was);
    } catch (err) {
      log('project_watch_failed', { message: String(err?.message ?? err).slice(0, 160) });
    } finally {
      e.running = false;
      if (e.again) { e.again = false; run(e); }
    }
  }
  return {
    start(dir, name, pick) {
      if (list.has(dir)) return list.get(dir);
      const e = { dir, name, pick, timer: null, running: false, again: false, last: null };
      e.watcher = watch(dir, { recursive: true }, (_ev, file) => changed(e, String(file ?? '')));
      e.watcher.on?.('error', () => {});
      list.set(dir, e);
      return e;
    },
    stop(dir) {
      const hit = dir === 'all' ? [...list.values()] : [...list.values()].filter((e) => e.dir === dir || e.name === dir);
      for (const e of hit) { clearTimeout(e.timer); e.watcher?.close?.(); list.delete(e.dir); }
      return hit.length;
    },
    list: () => [...list.values()],
    runNow: (dir) => { const e = list.get(dir); return e ? run(e) : null; },
  };
}

// ---------- dev servers ----------
/** How a project runs: its own scripts only. → [{ label, argv }] (first is the usual one). */
export function serverCommands(dir) {
  const out = [];
  const has = (f) => fs.existsSync(path.join(dir, f));
  if (has('package.json')) {
    let scripts = {};
    try { scripts = JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8')).scripts ?? {}; } catch {}
    const pm = has('pnpm-lock.yaml') ? 'pnpm' : has('yarn.lock') ? 'yarn' : has('bun.lockb') || has('bun.lock') ? 'bun' : 'npm';
    for (const s of ['dev', 'start', 'serve', 'preview', ...Object.keys(scripts)]) {
      if (scripts[s] && !out.some((o) => o.label === s)) out.push({ label: s, argv: [pm, 'run', s] });
    }
  }
  if (has('Cargo.toml')) out.push({ label: 'cargo run', argv: ['cargo', 'run'] });
  if (has('manage.py')) out.push({ label: 'runserver', argv: ['python3', 'manage.py', 'runserver'] });
  if (has('go.mod')) out.push({ label: 'go run', argv: ['go', 'run', '.'] });
  return out;
}

/** Running servers with the last lines of their output; onExit(server, code) when one stops by itself. */
export function createServers({ spawn = cpSpawn, onExit = () => {}, keep = 400, max = 6 } = {}) {
  const list = new Map();
  let n = 0;
  function start({ dir, name, label, argv }) {
    if (list.size >= max) throw new Error(`${max} servers are running already: stop one first.`);
    for (const s of list.values()) if (s.dir === dir && s.label === label) return s;
    const child = spawn('nice', ['-n', '5', ...argv], { cwd: dir, env: { ...process.env, FORCE_COLOR: '0', NO_COLOR: '1', BROWSER: 'none' }, stdio: ['ignore', 'pipe', 'pipe'], detached: true });
    const s = { id: `s${++n}`, dir, name, label, argv, child, lines: [], started: Date.now(), stopping: false, url: null };
    const take = (buf) => {
      for (const l of String(buf).split('\n')) {
        if (!l.trim()) continue;
        s.lines.push(l.replace(/\x1b\[[0-9;]*m/g, ''));
        const u = !s.url && /(https?:\/\/(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):\d+[^\s]*)/.exec(l);
        if (u) s.url = u[1].replace('0.0.0.0', 'localhost');
      }
      if (s.lines.length > keep) s.lines.splice(0, s.lines.length - keep);
    };
    child.stdout?.on('data', take); child.stderr?.on('data', take);
    child.on('error', (e) => { s.lines.push(`(couldn't start: ${e.message})`); });
    child.on('exit', (code, signal) => { list.delete(s.id); if (!s.stopping) onExit(s, code ?? signal); });
    list.set(s.id, s);
    return s;
  }
  function stop(id) {
    const hit = id === 'all' ? [...list.values()] : [...list.values()].filter((s) => s.id === id || s.name === id || s.label === id);
    for (const s of hit) { s.stopping = true; try { process.kill(-s.child.pid, 'SIGTERM'); } catch { try { s.child.kill('SIGTERM'); } catch {} } }
    return hit.length;
  }
  return {
    start, stop, list: () => [...list.values()],
    logs(id, lines = 60, grep = '') {
      const s = list.get(id) ?? [...list.values()].find((x) => x.name === id || x.label === id);
      if (!s) return null;
      const want = grep ? s.lines.filter((l) => l.toLowerCase().includes(grep.toLowerCase())) : s.lines;
      return want.slice(-lines).join('\n');
    },
    stopAll() { stop('all'); },
  };
}
