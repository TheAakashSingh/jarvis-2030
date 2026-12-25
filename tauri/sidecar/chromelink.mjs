// The user's own Chrome, in every profile the Jarvis extension (chrome/) is added to: tabs, sign-ins and all. Each
// profile's extension connects through Chrome's native messaging to a private socket here, and then takes the same
// commands as Jarvis's own Chrome (browser.mjs), so nothing listens on the network and only this extension gets in.
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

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
  const q = (s) => `'${s.replace(/'/g, `'\\''`)}'`, sh = path.join(run, 'host.sh');
  fs.writeFileSync(sh, `#!/bin/sh\nexec ${q(node)} ${q(path.join(run, 'host.mjs'))} ${q(socket)}\n`, { mode: 0o700 });
  const manifest = JSON.stringify({ name: HOST_NAME, description: 'Jarvis on this computer', path: sh, type: 'stdio', allowed_origins: [`chrome-extension://${EXTENSION_ID}/`] }, null, 2);
  for (const d of hosts) { try { fs.mkdirSync(d, { recursive: true }); fs.writeFileSync(path.join(d, `${HOST_NAME}.json`), manifest); } catch { /* a browser folder we can't write: that one just isn't offered */ } }
  return ext;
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
        case 'Page.enable': return ask('cdp', { tabId: +sessionId, method, params }).catch(() => ({}));
        default: return ask('cdp', { tabId: +sessionId, method, params }, timeout);
      }
    },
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
    stop() { server?.close(); for (const c of conns) c.open = false; },
  };
}
