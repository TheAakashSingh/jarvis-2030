// Watchers: "tell me when …". Each one checks one thing every so often and fires once when its condition comes true;
// then the user is told (on screen when they're here, on the phone when away). Kept in DATA_DIR/watchers.json, so
// they survive a restart; each expires after a week. Probes are plain reads (no shell, no writes):
//   process  target: a name ("cargo", "npm run build")   when: 'stops' (default) | 'starts'
//   url      target: a web address                     when: 'changes' (default) | 'contains' | 'gone'   value: the text
//   battery  when: 'below' (default) | 'above'          value: percent
//   disk     target: a folder (default home)            value: free GB to fall below
//   file     target: a path                             when: 'changes' (default) | 'appears' | 'gone'
//   port     target: "host:port" or a port number       when: 'up' (default) | 'down'
import { execFile } from 'node:child_process';
import { createHash, randomBytes } from 'node:crypto';
import fs from 'node:fs/promises';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';

export const KINDS = ['process', 'url', 'battery', 'disk', 'file', 'port'];
const EVERY_S = { process: 10, file: 10, port: 20, battery: 120, disk: 300, url: 300 };
const WHEN = { process: ['stops', 'starts'], url: ['changes', 'contains', 'gone'], battery: ['below', 'above'], disk: ['below'], file: ['changes', 'appears', 'gone'], port: ['up', 'down'] };
export const LIFE_MS = 7 * 24 * 3600_000;
const MAX = 30;

const exec = (cmd, args) => new Promise((resolve) => execFile(cmd, args, { timeout: 5000 }, (err, stdout) => resolve({ code: err ? (err.code ?? 1) : 0, out: String(stdout ?? '') })));

// ---- the probes: each returns the thing's state now (compared with the state when the watcher started) ----
export const probes = {
  async process(target) {
    const r = await exec('pgrep', ['-i', '-f', '--', target]);
    const mine = new Set([String(process.pid), String(process.ppid)]);
    return r.out.split('\n').map((s) => s.trim()).filter((p) => p && !mine.has(p)).length > 0;
  },
  async url(target, { fetch: f = globalThis.fetch } = {}) {
    const r = await f(target, { redirect: 'follow', signal: AbortSignal.timeout(20_000), headers: { 'user-agent': 'Mozilla/5.0 (X11; Linux x86_64) Jarvis watcher' } });
    const html = await r.text();
    return html.replace(/<script[^]*?<\/script>|<style[^]*?<\/style>/gi, ' ').replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();
  },
  async battery() {
    const dir = '/sys/class/power_supply';
    for (const n of await fs.readdir(dir).catch(() => [])) {
      if (!/^BAT/i.test(n)) continue;
      const v = Number((await fs.readFile(path.join(dir, n, 'capacity'), 'utf8').catch(() => '')).trim());
      if (Number.isFinite(v)) return v;
    }
    return null;
  },
  async disk(target) {
    const r = await exec('df', ['-B1', '--output=avail', target || os.homedir()]);
    const n = Number(r.out.trim().split('\n').at(-1));
    return Number.isFinite(n) ? n / 1e9 : null;
  },
  async file(target) {
    const st = await fs.stat(target).catch(() => null);
    return st ? `${st.size}:${st.mtimeMs}` : null;
  },
  port(target) {
    const [host, port] = String(target).includes(':') ? String(target).split(':') : ['127.0.0.1', target];
    return new Promise((resolve) => {
      const s = net.connect({ host: host || '127.0.0.1', port: Number(port), timeout: 2000 });
      s.once('connect', () => { s.destroy(); resolve(true); });
      s.once('error', () => resolve(false));
      s.once('timeout', () => { s.destroy(); resolve(false); });
    });
  },
};

const hash = (t) => createHash('sha1').update(String(t)).digest('hex').slice(0, 16);

/** Whether a watcher fires, given its state now and the state when it started: { fire, detail }. */
export function decide(w, now) {
  const { kind, when, value } = w;
  if (now == null && kind !== 'file') return { fire: false };
  switch (kind) {
    case 'process': return when === 'starts' ? { fire: now === true, detail: `${w.target} is running` } : { fire: now === false, detail: `${w.target} has finished` };
    case 'url': {
      const text = String(now).toLowerCase(), v = String(value ?? '').toLowerCase();
      if (when === 'contains') return { fire: !!v && text.includes(v), detail: `"${value}" is now on ${w.target}` };
      if (when === 'gone') return { fire: !!v && !text.includes(v), detail: `"${value}" is no longer on ${w.target}` };
      return { fire: hash(now) !== w.base, detail: `${w.target} changed` };
    }
    case 'battery': return when === 'above' ? { fire: now >= value, detail: `battery is at ${now}%` } : { fire: now <= value, detail: `battery is down to ${now}%` };
    case 'disk': return { fire: now < value, detail: `only ${now.toFixed(1)} GB free on ${w.target || 'home'}` };
    case 'file':
      if (when === 'appears') return { fire: now != null, detail: `${w.target} is there now` };
      if (when === 'gone') return { fire: now == null, detail: `${w.target} is gone` };
      return { fire: now !== w.base, detail: now == null ? `${w.target} was deleted` : `${w.target} changed` };
    case 'port': return when === 'down' ? { fire: now === false, detail: `${w.target} stopped answering` } : { fire: now === true, detail: `${w.target} is answering` };
    default: return { fire: false };
  }
}

/** A watcher as words, for lists and the model. */
export function describe(w) {
  const v = w.value != null ? ` ${w.value}${w.kind === 'battery' ? '%' : w.kind === 'disk' ? ' GB' : ''}` : '';
  return `${w.id}: ${w.kind} ${w.target ?? ''} ${w.when}${v}${w.message ? ` → "${w.message}"` : ''}`.replace(/\s+/g, ' ').trim();
}

export function createWatchers({ file, probe = probes, onFire = () => {}, log = () => {}, now = () => Date.now(), fetch: f } = {}) {
  let list = [], timer = null, loaded = false;
  const save = async () => { await fs.mkdir(path.dirname(file), { recursive: true }); await fs.writeFile(file, JSON.stringify(list, null, 2)); };
  async function load() {
    try { list = JSON.parse(await fs.readFile(file, 'utf8')); } catch { list = []; }
    loaded = true;
    return list;
  }
  const read = (w) => (w.kind === 'url' ? probe.url(w.target, { fetch: f }) : probe[w.kind](w.target));

  /** Validates, takes the starting state, saves. → the watcher. */
  async function add({ kind, target = null, when = null, value = null, message = '' }) {
    if (!loaded) await load();
    if (!KINDS.includes(kind)) throw new Error(`I can watch: ${KINDS.join(', ')}.`);
    when = when || WHEN[kind][0];
    if (!WHEN[kind].includes(when)) throw new Error(`For ${kind}, "when" is one of: ${WHEN[kind].join(', ')}.`);
    if (['process', 'url', 'file', 'port'].includes(kind) && !target) throw new Error(`Say what ${kind} to watch.`);
    if (kind === 'battery') value = Number(value ?? (when === 'above' ? 95 : 20));
    if (kind === 'disk') value = Number(value ?? 5);
    if (kind === 'url' && when !== 'changes' && !value) throw new Error('Say which text to look for on the page.');
    if (list.length >= MAX) throw new Error(`That's ${MAX} watchers already: stop some first.`);
    const w = { id: `w${randomBytes(2).toString('hex')}`, kind, target, when, value, message: String(message || '').slice(0, 300), created: now(), every: EVERY_S[kind], lastCheck: 0 };
    let start;
    try { start = await read(w); } catch (e) { throw new Error(`I can't check that now: ${String(e?.message ?? e).slice(0, 120)}`); }
    if (kind === 'url' || kind === 'file') w.base = kind === 'url' ? hash(start) : start;
    // Already true at the start (a process that isn't running, a port that's up): nothing to wait for.
    const already = kind === 'process' || kind === 'port' || kind === 'battery' || kind === 'disk' || (kind === 'file' && when !== 'changes') || (kind === 'url' && when !== 'changes') ? decide(w, start) : { fire: false };
    if (already.fire) throw new Error(`That's already so: ${already.detail}.`);
    w.lastCheck = now();
    list.push(w);
    await save();
    log('watch_added', { kind, when });
    return w;
  }
  async function remove(id) {
    if (!loaded) await load();
    const before = list.length;
    list = list.filter((w) => w.id !== id && id !== 'all');
    await save();
    return before - list.length;
  }
  async function tick() {
    if (!loaded) await load();
    const t = now();
    let changed = false;
    for (const w of [...list]) {
      if (t - w.created > LIFE_MS) { list = list.filter((x) => x !== w); changed = true; log('watch_expired', { kind: w.kind }); continue; }
      if (t - (w.lastCheck ?? 0) < w.every * 1000) continue;
      w.lastCheck = t;
      let state;
      try { state = await read(w); } catch { continue; } // offline for a moment: try again next time
      const d = decide(w, state);
      if (!d.fire) continue;
      list = list.filter((x) => x !== w); changed = true;
      log('watch_fired', { kind: w.kind });
      try { await onFire(w, d.detail); } catch { /* telling failed; it still fired */ }
    }
    if (changed) await save();
  }
  return {
    load, add, remove, tick,
    list: () => [...list],
    start() { if (!timer) { timer = setInterval(() => tick().catch(() => {}), 5000); timer.unref?.(); } },
    stop() { clearInterval(timer); timer = null; },
  };
}
