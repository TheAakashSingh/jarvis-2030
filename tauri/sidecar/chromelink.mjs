// The user's own Chrome, in every profile the Jarvis extension (chrome/) is added to: tabs, sign-ins and all. Each
// profile's extension connects through Chrome's native messaging to a private socket here, and then takes the same
// commands as Jarvis's own Chrome (browser.mjs), so nothing listens on the network and only this extension gets in.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { cleanEnv, findChrome } from './browser.mjs';

export const EXTENSION_ID = 'gfjnpmemafnjgihjegemijaoiailekgg';
export const HOST_NAME = 'com.singhjitech.jarvis';
const FILES = ['manifest.json', 'sw.js', 'host.mjs'];
/** Where each Chrome-family browser looks for native messaging hosts, for the ones this user has. */
export const hostDirs = (home = os.homedir()) => ['google-chrome', 'google-chrome-beta', 'chromium', 'BraveSoftware/Brave-Browser', 'microsoft-edge', 'vivaldi']
  .map((d) => path.join(home, '.config', d)).filter((d) => fs.existsSync(d)).map((d) => path.join(d, 'NativeMessagingHosts'));

/** Puts the extension where the user can add it, and tells their browsers how to reach Jarvis. Run at every start:
 *  the app's own path can change between runs. Returns the extension's folder. */
export function installLink({ dir, socket, node = process.execPath, hosts = hostDirs(), from = path.join(path.dirname(fileURLToPath(import.meta.url)), 'chrome') }) {
  const ext = path.join(dir, 'Jarvis for Chrome'), run = path.join(dir, 'chrome-host');
  fs.mkdirSync(ext, { recursive: true }); fs.mkdirSync(run, { recursive: true, mode: 0o700 });
  for (const f of FILES) {
    const text = fs.readFileSync(path.join(from, f)), to = path.join(f === 'host.mjs' ? run : ext, f);
    if (!fs.existsSync(to) || !fs.readFileSync(to).equals(text)) fs.writeFileSync(to, text);
  }
  // Run from an AppImage, this program's own files vanish when Jarvis closes, but the helper outlives it: it gets a copy.
  if (/\/(?:\.mount_|appimage_extracted_)/.test(node)) {
    const own = path.join(run, 'node'), size = (f) => { try { return fs.statSync(f).size; } catch { return -1; } };
    if (size(own) !== size(node)) { fs.copyFileSync(node, `${own}.new`); fs.chmodSync(`${own}.new`, 0o700); fs.renameSync(`${own}.new`, own); }
    node = own;
  }
  const q = (s) => `'${s.replace(/'/g, `'\\''`)}'`, sh = path.join(run, 'host.sh');
  fs.writeFileSync(sh, `#!/bin/sh\nexec ${q(node)} ${q(path.join(run, 'host.mjs'))} ${q(socket)}\n`, { mode: 0o700 });
  const manifest = JSON.stringify({ name: HOST_NAME, description: 'Jarvis on this computer', path: sh, type: 'stdio', allowed_origins: [`chrome-extension://${EXTENSION_ID}/`] }, null, 2);
  for (const d of hosts) { try { fs.mkdirSync(d, { recursive: true }); fs.writeFileSync(path.join(d, `${HOST_NAME}.json`), manifest); } catch { /* a browser folder we can't write: that one just isn't offered */ } }
  return ext;
}

const read = (f) => { try { return JSON.parse(fs.readFileSync(f, 'utf8')); } catch { return null; } };
const BROWSERS = { 'google-chrome': ['google-chrome-stable', 'google-chrome'], 'google-chrome-beta': ['google-chrome-beta'], chromium: ['chromium', 'chromium-browser'], 'BraveSoftware/Brave-Browser': ['brave-browser'], 'microsoft-edge': ['microsoft-edge-stable', 'microsoft-edge'], vivaldi: ['vivaldi-stable', 'vivaldi'] };
/** Every Chrome profile on this computer, from Chrome's own list: { base, dir, name, email, last, has, running }. `has` is
 *  whether the Jarvis extension is in it and on, so the right one is opened, never "whichever Chrome picks". Chrome's
 *  files are only read, and only for this. */
export function chromeProfiles(home = os.homedir()) {
  const out = [];
  for (const base of Object.keys(BROWSERS)) {
    const root = path.join(home, '.config', base), state = read(path.join(root, 'Local State'))?.profile;
    if (!state?.info_cache) continue;
    let running = false;
    try { const pid = +fs.readlinkSync(path.join(root, 'SingletonLock')).split('-').pop(); process.kill(pid, 0); running = true; } catch { /* not open */ }
    for (const [dir, p] of Object.entries(state.info_cache)) {
      const has = ['Secure Preferences', 'Preferences'].some((f) => {
        const e = read(path.join(root, dir, f))?.extensions?.settings?.[EXTENSION_ID];
        const off = e?.disable_reasons;
        return !!e && e.state !== 0 && !(Array.isArray(off) ? off.length : off);
      });
      out.push({ base, dir, name: String(p.name ?? p.gaia_name ?? dir), email: String(p.user_name ?? ''), last: state.last_used === dir, at: +p.active_time || 0, has, running });
    }
  }
  return out;
}
/** The profile to open: the one they chose, else the one used last, among those Jarvis can work in. */
export function rightProfile(all, wanted = '') {
  const w = String(wanted ?? '').toLowerCase().trim(), list = all.filter((p) => p.has);
  return (w && list.find((p) => p.email.toLowerCase() === w || p.dir.toLowerCase() === w || p.name.toLowerCase() === w)) || list.find((p) => p.last) || list.sort((a, b) => b.at - a.at)[0] || null;
}
/** Opens their Chrome in exactly this profile (a page too, if given). With Chrome already open it's a new window there. */
export function openProfile(p, url = null, { env = process.env } = {}) {
  const dirs = [...String(env.PATH ?? '').split(':').filter(Boolean), '/usr/bin', '/usr/local/bin', '/snap/bin', '/opt/google/chrome'];
  const bin = p ? BROWSERS[p.base].flatMap((n) => dirs.map((d) => path.join(d, n))).find((f) => { try { fs.accessSync(f, fs.constants.X_OK); return true; } catch { return false; } }) ?? findChrome(env) : findChrome(env);
  if (!bin) return false;
  const c = spawn(bin, [...(p ? [`--profile-directory=${p.dir}`] : []), ...(url ? [url] : [])], { env: cleanEnv(env), stdio: 'ignore', detached: true });
  c.on('error', () => {}); c.unref();
  return true;
}

/** One connected profile as the connection browser.mjs drives: DevTools commands go to the tab, tab and window ones to
 *  the extension's own calls (a tab's id is both its target and its session). */
function profileConn(sock, onChange) {
  const waiting = new Map(), listeners = new Set();
  let n = 0;
  const say = (m) => { for (const fn of listeners) fn(m); };
  const ask = (op, more = {}, timeout = 20_000) => new Promise((res, rej) => {
    if (!me.open) return rej(new Error('Chrome was closed.'));
    const id = ++n, t = setTimeout(() => { waiting.delete(id); rej(new Error(`Chrome took too long (${more.method ?? op}).`)); }, timeout);
    waiting.set(id, { res, rej, t });
    sock.write(`${JSON.stringify({ id, op, ...more })}\n`);
  });
  const me = {
    open: true, own: true, email: '', focusedAt: Date.now(), ready: false,
    on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    async send(method, params = {}, sessionId, timeout) {
      switch (method) {
        case 'Target.setDiscoverTargets': return {};
        case 'Target.getTargets': return { targetInfos: (await ask('tabs')).map((t) => ({ targetId: String(t.id), type: 'page', title: t.title, url: t.url, show: t.show })) };
        case 'Target.createTarget': return { targetId: String((await ask('create', { url: params.url })).id) };
        case 'Target.attachToTarget': return { sessionId: params.targetId };
        case 'Target.activateTarget': return ask('show', { tabId: +params.targetId });
        case 'Target.closeTarget': return ask('close', { tabId: +params.targetId });
        case 'Page.navigate': await ask('go', { tabId: +sessionId, url: params.url }); return {};
        case 'Page.bringToFront': return ask('show', { tabId: +sessionId });
        // Turned on with the first real command: Chrome's own pages (a new tab) can be left but not worked in.
        case 'Page.enable': return ask('cdp', { tabId: +sessionId, method, params }, 2500).catch(() => ({}));
        default: return ask('cdp', { tabId: +sessionId, method, params }, timeout);
      }
    },
    drop() { sock.destroy(); },
    close() {}, // the user's Chrome stays as it is
  };
  let buf = '';
  sock.setEncoding('utf8');
  sock.on('data', (d) => {
    buf += d;
    for (let i; (i = buf.indexOf('\n')) >= 0;) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      let m; try { m = JSON.parse(line); } catch { continue; }
      if (m.id) { const w = waiting.get(m.id); if (!w) continue; waiting.delete(m.id); clearTimeout(w.t); if (m.error) w.rej(new Error(m.error)); else w.res(m.result); continue; }
      if (m.event === 'hello') { me.email = String(m.email ?? '').slice(0, 120); me.ready = true; onChange(); sock.write(`${JSON.stringify({ id: ++n, op: 'ping' })}\n`); }
      else if (m.event === 'focus' && m.focused) me.focusedAt = Date.now();
      else if (m.event === 'cdp') say({ method: m.method, params: m.params, sessionId: String(m.tabId) });
      else if (m.event === 'closed') say({ method: 'Target.targetDestroyed', params: { targetId: String(m.tabId) } });
      else if (m.event === 'detached') say({ method: 'Target.detachedFromTarget', params: { sessionId: String(m.tabId) } });
    }
  });
  sock.on('error', () => {});
  sock.on('close', () => { me.open = false; for (const w of waiting.values()) { clearTimeout(w.t); w.rej(new Error('Chrome was closed.')); } waiting.clear(); onChange(); });
  return me;
}

/** Listens for the extension. profiles(): the connected ones, the one used last first; pick(words): one by its address. */
export function createLink({ socket, onChange = () => {}, log = () => {} }) {
  const conns = new Set();
  let chosen = null, server = null;
  const live = () => [...conns].filter((c) => c.open && c.ready).sort((a, b) => b.focusedAt - a.focusedAt);
  const changed = () => { for (const c of conns) if (!c.open) conns.delete(c); if (chosen && !chosen.open) chosen = null; onChange(live().length); };
  return {
    async start() {
      fs.mkdirSync(path.dirname(socket), { recursive: true });
      fs.rmSync(socket, { force: true });
      server = net.createServer((s) => { conns.add(profileConn(s, changed)); });
      server.on('error', (e) => log(e.message));
      const mask = process.umask(0o177);
      try { await new Promise((r, j) => { server.once('error', j); server.listen(socket, r); }); } finally { process.umask(mask); }
      server.unref();
    },
    profiles: () => live().map((c, i) => ({ n: i + 1, email: c.email || `profile ${i + 1}`, current: c === (chosen ?? live()[0]) })),
    pick(words) {
      const w = String(words ?? '').toLowerCase().trim(), all = live();
      const c = /^\d+$/.test(w) ? all[+w - 1] : all.find((x) => x.email.toLowerCase().includes(w));
      if (!c) throw new Error(`No connected Chrome profile matches "${words}". Connected: ${all.map((x) => x.email || 'unnamed').join(', ') || 'none'}.`);
      chosen = c; return c.email;
    },
    current: () => (chosen?.open ? chosen : live()[0]) ?? null,
    async wait(ms) { const t0 = Date.now(); while (!live().length && Date.now() - t0 < ms) await new Promise((r) => setTimeout(r, 100)); return live()[0] ?? null; },
    stop() { server?.close(); for (const c of conns) { c.open = false; c.drop(); } },
  };
}
