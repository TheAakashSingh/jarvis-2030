// Laptop care (Stage 3): a health report ("why is it slow?"), what could be cleaned up and how much it frees, and
// whether updates are waiting. Reads use fixed argv; the clean-ups are a fixed list, each run only after an Allow.
import { execFile } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';

const run = (cmd, args, { timeout = 15_000 } = {}) => new Promise((resolve) => execFile(cmd, args, { timeout, maxBuffer: 8 << 20 }, (err, stdout, stderr) => resolve({ ok: !err, out: String(stdout ?? ''), err: String(stderr ?? '') })));
export const gb = (b) => `${(b / 1e9).toFixed(b >= 1e10 ? 0 : 1)} GB`;
const mb = (b) => (b >= 1e9 ? gb(b) : `${Math.round(b / 1e6)} MB`);

/** Temperatures from `sensors`: the hottest few, as "Package id 0 72°C". */
export function parseSensors(text) {
  const out = [];
  for (const l of String(text).split('\n')) {
    const m = /^([^:]{2,40}):\s+\+?(-?\d+(?:\.\d+)?)°C/.exec(l);
    if (m) out.push({ name: m[1].trim(), c: Number(m[2]) });
  }
  return out.sort((a, b) => b.c - a.c);
}

/** The health report, as text for the model. */
export async function healthReport({ exec = run } = {}) {
  const [top, mem, disks, temps, failed, swap] = await Promise.all([
    exec('ps', ['-eo', 'pid,comm,%cpu,%mem,etime', '--sort=-%cpu']),
    exec('ps', ['-eo', 'pid,comm,%mem,rss', '--sort=-rss']),
    exec('df', ['-h', '-x', 'tmpfs', '-x', 'devtmpfs', '-x', 'squashfs', '-x', 'overlay', '-x', 'efivarfs', '--output=target,size,used,avail,pcent']),
    exec('sensors', []),
    exec('systemctl', ['--failed', '--no-legend', '--plain']),
    fs.readFile('/proc/meminfo', 'utf8').catch(() => ''),
  ]);
  const info = Object.fromEntries(String(swap).split('\n').map((l) => l.split(/:\s+/)).filter((p) => p.length === 2).map(([k, v]) => [k, Number(v.split(' ')[0]) * 1024]));
  const total = os.totalmem(), avail = info.MemAvailable ?? os.freemem();
  const [l1, l5] = os.loadavg(), cores = os.cpus().length;
  const hot = parseSensors(temps.out).slice(0, 4);
  const autostart = await fs.readdir(path.join(os.homedir(), '.config', 'autostart')).catch(() => []);
  const lines = [
    `CPU: load ${l1.toFixed(2)} (1 min), ${l5.toFixed(2)} (5 min) on ${cores} threads${l1 > cores ? ' — overloaded' : l1 > cores * 0.7 ? ' — busy' : ''}.`,
    `Memory: ${gb(total - avail)} used of ${gb(total)} (${Math.round(((total - avail) / total) * 100)}%); swap used ${gb((info.SwapTotal ?? 0) - (info.SwapFree ?? 0))} of ${gb(info.SwapTotal ?? 0)}.`,
    hot.length ? `Temperatures: ${hot.map((t) => `${t.name} ${t.c}°C`).join(', ')}${hot[0].c >= 85 ? ' — running hot' : ''}.` : 'Temperatures: not readable.',
    `Up ${Math.round(os.uptime() / 3600)} hours. ${autostart.length} apps start at login.`,
    `Top by CPU:\n${top.out.split('\n').slice(1, 8).join('\n')}`,
    `Top by memory:\n${mem.out.split('\n').slice(1, 7).join('\n')}`,
    `Disks:\n${disks.out.trim()}`,
    failed.out.trim() ? `Failed services:\n${failed.out.trim()}` : 'No failed services.',
  ];
  return lines.join('\n');
}

const du = async (p, exec) => { const r = await exec('du', ['-sb', p], { timeout: 60_000 }); const n = Number(r.out.split('\t')[0]); return Number.isFinite(n) ? n : 0; };
const HOME = os.homedir();
// The clean-ups Jarvis can do: each with how it's measured and the exact way it's done.
export const CLEANUPS = {
  trash: { label: 'The trash', path: path.join(HOME, '.local/share/Trash'), argv: ['gio', 'trash', '--empty'] },
  thumbnails: { label: 'Thumbnail cache', path: path.join(HOME, '.cache/thumbnails'), remove: true },
  npm: { label: 'npm download cache', path: path.join(HOME, '.npm/_cacache'), argv: ['npm', 'cache', 'clean', '--force'] },
  pip: { label: 'pip download cache', path: path.join(HOME, '.cache/pip'), remove: true },
  cargo: { label: 'Cargo download cache', path: path.join(HOME, '.cargo/registry/cache'), remove: true },
  docker: { label: 'Unused Docker data (stopped containers, dangling images, build cache)', argv: ['docker', 'system', 'prune', '-f'] },
};

/** What could be cleaned and how much each frees; plus big old downloads, listed only (never deleted in bulk). */
export async function cleanupScan({ exec = run } = {}) {
  const items = [];
  for (const [id, c] of Object.entries(CLEANUPS)) {
    if (id === 'docker') {
      const r = await exec('docker', ['system', 'df', '--format', '{{.Type}}\t{{.Reclaimable}}']);
      if (r.ok && r.out.trim()) items.push({ id, label: c.label, size: r.out.trim().split('\n').map((l) => l.replace('\t', ': ')).join(', ') });
      continue;
    }
    const exists = await fs.stat(c.path).then(() => true, () => false);
    if (!exists) continue;
    const bytes = await du(c.path, exec);
    if (bytes > 5e6) items.push({ id, label: c.label, bytes, size: mb(bytes) });
  }
  const big = await exec('find', [path.join(HOME, 'Downloads'), '-maxdepth', '2', '-type', 'f', '-size', '+200M', '-mtime', '+60', '-printf', '%s\t%p\n'], { timeout: 30_000 });
  const old = big.out.split('\n').filter(Boolean).map((l) => { const [s, p] = l.split('\t'); return { bytes: Number(s), path: p }; }).sort((a, b) => b.bytes - a.bytes).slice(0, 10);
  return { items, old };
}
export function cleanupText({ items, old }) {
  const parts = [items.length ? `Can be cleaned (id: what, size):\n${items.map((i) => `- ${i.id}: ${i.label}, ${i.size}`).join('\n')}` : 'Nothing worth cleaning in the caches.'];
  if (old.length) parts.push(`Big downloads untouched for 2+ months (only they can decide; never delete these without naming each):\n${old.map((o) => `- ${mb(o.bytes)} ${o.path}`).join('\n')}`);
  parts.push('The system log and apt cache need the admin password, so they are not offered.');
  return parts.join('\n');
}
/** Runs one clean-up. → text */
export async function cleanupRun(id, { exec = run } = {}) {
  const c = CLEANUPS[id];
  if (!c) throw new Error(`No clean-up called ${id}. Options: ${Object.keys(CLEANUPS).join(', ')}.`);
  const before = c.path ? await du(c.path, exec) : 0;
  if (c.remove) {
    for (const n of await fs.readdir(c.path).catch(() => [])) await fs.rm(path.join(c.path, n), { recursive: true, force: true });
  } else {
    const r = await exec(c.argv[0], c.argv.slice(1), { timeout: 10 * 60_000 });
    if (!r.ok) throw new Error(`${c.label}: ${(r.err || r.out).trim().slice(0, 200) || 'failed'}`);
    if (id === 'docker') return `${c.label}: ${r.out.trim().split('\n').at(-1)}`;
  }
  const after = c.path ? await du(c.path, exec) : 0;
  return `${c.label}: freed ${mb(Math.max(0, before - after))}.`;
}

/** Waiting updates: apt (names), snap and flatpak. */
export async function updatesCheck({ exec = run } = {}) {
  const [apt, snap, flat] = await Promise.all([
    exec('apt', ['list', '--upgradable'], { timeout: 30_000 }),
    exec('snap', ['refresh', '--list'], { timeout: 30_000 }),
    exec('flatpak', ['remote-ls', '--updates'], { timeout: 30_000 }),
  ]);
  const pk = apt.out.split('\n').filter((l) => l.includes('[upgradable')).map((l) => l.split('/')[0]);
  const sn = snap.ok ? snap.out.split('\n').slice(1).filter(Boolean).map((l) => l.split(/\s+/)[0]) : [];
  const fp = flat.ok ? flat.out.split('\n').filter(Boolean).length : 0;
  const security = apt.out.split('\n').filter((l) => /-security/.test(l)).length;
  return `${pk.length} apt update${pk.length === 1 ? '' : 's'}${security ? ` (${security} security)` : ''}${pk.length ? `: ${pk.slice(0, 15).join(', ')}${pk.length > 15 ? ' …' : ''}` : ''}. ${sn.length} snap${sn.length === 1 ? '' : 's'}${sn.length ? ` (${sn.join(', ')})` : ''}. ${fp} flatpak${fp === 1 ? '' : 's'}.`;
}
