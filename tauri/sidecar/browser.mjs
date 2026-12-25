// Chrome, by command: the user's own when the Jarvis extension is in it (chromelink.mjs), else one Jarvis starts. Driven through Chrome's DevTools protocol instead of guessed screen positions, so it works the
// same on Wayland and X11. It is a real, visible Chrome window with a profile of its own (Chrome refuses this kind of
// control on the everyday profile), and sign-ins made in it stay in it. Links, searches, clicks, form fields and
// reading a page all go through here; other apps stay with the hands helper.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

export const CHROMES = ['google-chrome-stable', 'google-chrome', 'chromium', 'chromium-browser', 'brave-browser', 'microsoft-edge-stable'];
/** The first Chrome-family browser on PATH (or in the usual places), or null. */
export function findChrome(env = process.env, exists = (f) => { try { fs.accessSync(f, fs.constants.X_OK); return true; } catch { return false; } }) {
  const dirs = [...String(env.PATH ?? '').split(':').filter(Boolean), '/usr/bin', '/usr/local/bin', '/snap/bin', '/opt/google/chrome'];
  for (const name of CHROMES) for (const d of dirs) { const f = path.join(d, name); if (exists(f)) return f; }
  return null;
}

/** The environment for Chrome: without what Jarvis's own package set for itself (its libraries, its forced X11). */
export function cleanEnv(env = process.env) {
  const out = { ...env };
  for (const k of Object.keys(out)) if (/^(LD_LIBRARY_PATH|LD_PRELOAD|GDK_BACKEND|GDK_PIXBUF_.*|GTK_(PATH|EXE_PREFIX|DATA_PREFIX|IM_MODULE_FILE)|GIO_MODULE_DIR|GIO_EXTRA_MODULES|GSETTINGS_SCHEMA_DIR|PYTHONHOME|PYTHONPATH|NODE_OPTIONS|APPDIR|APPIMAGE|ARGV0|JARVIS_.*)$/.test(k)) delete out[k];
  return out;
}

const SITES = {
  youtube: 'https://www.youtube.com/', google: 'https://www.google.com/', gmail: 'https://mail.google.com/', github: 'https://github.com/',
  whatsapp: 'https://web.whatsapp.com/', linkedin: 'https://www.linkedin.com/', facebook: 'https://www.facebook.com/', instagram: 'https://www.instagram.com/',
  twitter: 'https://x.com/', x: 'https://x.com/', reddit: 'https://www.reddit.com/', chatgpt: 'https://chatgpt.com/', claude: 'https://claude.ai/',
  amazon: 'https://www.amazon.in/', flipkart: 'https://www.flipkart.com/', netflix: 'https://www.netflix.com/', wikipedia: 'https://www.wikipedia.org/',
  'google drive': 'https://drive.google.com/', 'google maps': 'https://maps.google.com/', 'google calendar': 'https://calendar.google.com/', 'google docs': 'https://docs.google.com/',
};
/** A site by the name people say ("youtube", "whatsapp web"), or null. */
export const siteUrl = (name) => SITES[String(name ?? '').trim().toLowerCase().replace(/\s+(web|website|site|page)$/, '').replace(/\.com$/, '')] ?? null;
export const isChromeName = (name) => /^(?:google\s+chrome|chrome|chromium|(?:my\s+|the\s+|web\s+)?browser)$/i.test(String(name ?? '').trim());

const SEARCH = {
  google: 'https://www.google.com/search?q=', youtube: 'https://www.youtube.com/results?search_query=', github: 'https://github.com/search?q=',
  amazon: 'https://www.amazon.in/s?k=', flipkart: 'https://www.flipkart.com/search?q=', wikipedia: 'https://en.wikipedia.org/w/index.php?search=',
  maps: 'https://www.google.com/maps/search/',
};
export const SEARCH_SITES = Object.keys(SEARCH);
export const searchUrl = (query, site = 'google') => (SEARCH[String(site).toLowerCase()] ?? SEARCH.google) + encodeURIComponent(String(query ?? '').trim());

// ---------- in the page ----------
// One script, put in the page's isolated world: it can't be seen or changed by the page's own code. Elements keep the
// number they were listed under until the page is read again.
export const PAGE = String.raw`(() => {
  const J = (globalThis.__jarvis ??= { els: new Map(), n: 0 });
  const norm = (s) => String(s ?? '').replace(/\s+/g, ' ').trim();
  const low = (s) => norm(s).toLowerCase();
  const roots = () => { const out = [document]; const walk = (r) => { for (const e of r.querySelectorAll('*')) { if (e.shadowRoot) { out.push(e.shadowRoot); walk(e.shadowRoot); } if (e.tagName === 'IFRAME') { try { if (e.contentDocument) { out.push(e.contentDocument); walk(e.contentDocument); } } catch {} } } }; walk(document); return out; };
  const all = (sel) => roots().flatMap((r) => [...r.querySelectorAll(sel)]);
  const shown = (e) => { const b = e.getBoundingClientRect(); if (b.width < 2 || b.height < 2) return false; const s = getComputedStyle(e); return s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity !== 0; };
  const text = (e) => norm(e?.innerText ?? e?.textContent);
  const label = (e) => {
    const by = e.getAttribute('aria-labelledby');
    const named = by ? norm(by.split(/\s+/).map((i) => text(e.getRootNode().getElementById?.(i))).join(' ')) : '';
    const own = /^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName);
    const btn = own && /^(submit|button|reset)$/.test(e.type) ? norm(e.value) : '';
    const lab = own ? norm([...(e.labels ?? [])].map(text).join(' ')) : '';
    return norm(e.getAttribute('aria-label')) || named || lab || btn || (own ? '' : text(e)) || norm(e.placeholder) || norm(e.getAttribute('data-placeholder')) || norm(e.title) || norm(e.alt) || norm(e.querySelector?.('img[alt]')?.alt) || norm(e.name);
  };
  const role = (e) => e.getAttribute('role') || ({ A: 'link', BUTTON: 'button', SELECT: 'dropdown', TEXTAREA: 'text field', SUMMARY: 'button' })[e.tagName]
    || (e.tagName === 'INPUT' ? (/^(submit|button|reset|image)$/.test(e.type) ? 'button' : /^(checkbox|radio)$/.test(e.type) ? e.type : e.type === 'password' ? 'password field' : 'text field') : e.isContentEditable ? 'text field' : 'button');
  const CLICK = 'a[href],button,summary,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=tab],[role=menuitem],[role=option],[role=checkbox],[role=radio],[role=switch],[role=combobox],[role=textbox],[role=searchbox],[contenteditable=""],[contenteditable=true],[onclick]';
  const FIELD = 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=image]),textarea,select,[role=textbox],[role=searchbox],[role=combobox],[contenteditable=""],[contenteditable=true]';
  const secret = (e) => e.type === 'password' || /^(cc-|one-time-code|current-password|new-password)/.test(e.getAttribute('autocomplete') ?? '');
  const inView = (e) => { const b = e.getBoundingClientRect(); return b.bottom > 0 && b.top < innerHeight && b.right > 0 && b.left < innerWidth; };
  const value = (e) => (secret(e) ? '' : e.tagName === 'SELECT' ? norm(e.selectedOptions[0]?.text) : /^(checkbox|radio)$/.test(e.type) ? (e.checked ? 'on' : 'off') : e.isContentEditable ? text(e) : norm(e.value));
  const search = (e) => { const f = e.form; return e.type === 'search' || e.getAttribute('role') === 'searchbox' || /^(q|s|query|search|search_query|k)$/i.test(e.name ?? '') || /\bsearch\b/i.test(label(e)) || !!f && f.getAttribute('role') === 'search'; };
  const rank = (have, want) => { const a = low(have), b = low(want); return !a || !b ? 0 : a === b ? 3 : a.startsWith(b) ? 2 : a.includes(b) ? 1 : 0; };
  const find = (list, want, near) => {
    let hits = list.filter(shown).map((e) => ({ e, r: rank(label(e), want) })).filter((h) => h.r);
    const top = Math.max(0, ...hits.map((h) => h.r)); hits = hits.filter((h) => h.r === top).map((h) => h.e);
    hits = hits.filter((e) => !hits.some((o) => o !== e && e.contains(o))); // the innermost one, not its wrapper
    if (near && hits.length > 1) {
      const depth = (e) => { let d = 0; for (let p = e.parentElement; p; p = p.parentElement, d++) if (low(text(p)).includes(low(near))) return d; return 1e9; };
      const best = Math.min(...hits.map(depth)); hits = hits.filter((e) => depth(e) === best);
    }
    // The same link twice (a picture and its title) is one target.
    if (hits.length > 1 && hits.every((e) => e.href && e.href === hits[0].href)) hits = [hits[0]];
    // Two messages open: the one with the cursor in it.
    if (hits.length > 1) { const d = document.activeElement?.closest?.('[role=dialog],form,table'), v = d ? hits.filter((e) => d.contains(e)) : []; if (v.length === 1) hits = v; }
    if (hits.length > 1) { const v = hits.filter(inView); if (v.length === 1) hits = v; }
    return hits;
  };
  const pick = (a, sel) => {
    if (a.id != null) { const e = J.els.get(a.id); if (!e?.isConnected) return { error: 'The page changed since it was read, so that number is out of date. Read it again.' }; return { e }; }
    const hits = find(all(sel), a.text ?? a.field, a.near);
    if (!hits.length) return { error: 'Nothing on this page is called "' + (a.text ?? a.field) + '". On it now: ' + [...new Set(all(sel).filter((e) => shown(e) && inView(e)).map(label).filter(Boolean))].slice(0, 25).map((s) => s.slice(0, 50)).join(' | ') };
    if (hits.length > 1) return { error: '"' + (a.text ?? a.field) + '" is on this page ' + hits.length + ' times. Read the page and use the number, or add near.' };
    return { e: hits[0] };
  };
  const about = (e) => ({ label: label(e).slice(0, 120), role: role(e), secret: secret(e), search: search(e), value: value(e).slice(0, 200) });
  return {
    read({ max = 120 } = {}) {
      J.els.clear(); J.n = 0;
      const list = [];
      // What is open on top (a message being written, a dialog) comes first, then fields: on a busy page the list ends
      // long before it reaches them, and what matters most was never seen.
      const top = (e) => (e.closest?.('[role=dialog],[role=alertdialog],[aria-modal=true],dialog') ? 0 : e.matches?.(FIELD) ? 1 : 2);
      for (const e of all(CLICK).map((e, i) => ({ e, i, t: top(e) })).sort((a, b) => a.t - b.t || a.i - b.i).map((x) => x.e)) {
        if (list.length >= max || !shown(e)) continue;
        const l = label(e); if (!l) continue;
        const id = ++J.n; J.els.set(id, e);
        const v = /^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName) || e.isContentEditable ? value(e) : '';
        list.push({ id, role: role(e), label: l.slice(0, 90), ...(v ? { value: v.slice(0, 80) } : {}), ...(inView(e) ? {} : { off: true }) });
      }
      return { title: document.title, url: location.href, controls: list, text: norm(document.body?.innerText).slice(0, 6000), more: document.documentElement.scrollHeight > scrollY + innerHeight + 40 };
    },
    nth({ kind, n }) {
      const ad = 'ytd-ad-slot-renderer,ytd-in-feed-ad-layout-renderer,ytd-promoted-sparkles-web-renderer,[data-text-ad],#tads,#bottomads,[aria-label="Ads"],.AdHolder';
      const video = /\/watch\?v=|\/shorts\/|\/videos?\/[^/]+|youtu\.be\//;
      const chrome = 'nav,header,footer,[role=navigation],[role=banner],#guide,#masthead-container';
      const links = all('a[href]').filter((e) => shown(e) && !e.closest(ad) && !e.closest(chrome) && /^https?:/.test(e.href));
      const titled = (e) => !!e.querySelector('h1,h2,h3,h4,[role=heading]') || !!e.closest('h1,h2,h3,h4,[role=heading]');
      let list = kind === 'video' ? links.filter((e) => video.test(e.href)) : kind === 'link' ? links : links.filter(titled);
      if (kind === 'item' && !list.length) list = links;
      const seen = new Map();
      for (const e of list) {
        const u = new URL(e.href), key = kind === 'video' ? (u.searchParams.get('v') ?? u.pathname) : u.origin + u.pathname + u.search, l = label(e);
        // A thumbnail and its title are one entry; the title names it, its place is where the first of them is.
        const had = seen.get(key);
        if (!had) seen.set(key, { e, l }); else if (l.length > had.l.length && !/^[\d:. ]*$/.test(l)) { had.l = l; had.e = e; }
      }
      const rows = [...seen.values()].filter((r) => r.l && !/^[\d:. ]+$/.test(r.l));
      const r = n < 0 ? rows.at(n) : rows[n - 1];
      if (!r) return { error: rows.length ? 'There are only ' + rows.length + ' here.' : 'I see no ' + (kind === 'item' ? 'list' : kind + 's') + ' on this page.' };
      const id = ++J.n; J.els.set(id, r.e);
      return { id, label: r.l.slice(0, 120) };
    },
    what(a) { const p = pick(a, a.field != null ? FIELD : CLICK); return p.error ? p : about(p.e); },
    focused() { let e = document.activeElement; while (e?.shadowRoot?.activeElement) e = e.shadowRoot.activeElement; return !e || e === document.body ? null : about(e); },
    async spot(a) {
      const p = pick(a, a.field != null ? FIELD : CLICK); if (p.error) return p;
      p.e.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
      await new Promise((r) => setTimeout(r, 60));
      let b = p.e.getBoundingClientRect(), x = b.left + b.width / 2, y = b.top + b.height / 2;
      const top = p.e.getRootNode().elementFromPoint?.(x, y);
      if (top && top !== p.e && !p.e.contains(top) && !top.contains(p.e) && !(p.e.labels && [...p.e.labels].some((l) => l.contains(top)))) return { error: '"' + label(p.e).slice(0, 60) + '" is behind something else ("' + text(top).slice(0, 60) + '"). Close that first.' };
      for (let w = p.e.ownerDocument.defaultView; w !== globalThis.window && w?.frameElement; w = w.parent) { const f = w.frameElement.getBoundingClientRect(); x += f.left; y += f.top; }
      return { x, y, view: [globalThis.innerWidth, globalThis.innerHeight, globalThis.outerWidth], page: document.title, ...about(p.e) };
    },
    ready(a) {
      const p = pick(a, FIELD); if (p.error) return p;
      const e = p.e; if (secret(e)) return { error: 'That is a password or card field: only the user types in it.', secret: true };
      if (e.disabled || e.readOnly) return { error: '"' + label(e) + '" can\'t be edited.' };
      e.scrollIntoView({ block: 'center', behavior: 'instant' }); e.focus();
      if (e.select) e.select(); else { const s = getSelection(); s.selectAllChildren(e); }
      J.last = e; return { ...about(e), native: /^(date|time|month|week|datetime-local|color|range)$/.test(e.type) };
    },
    put(v) { const e = J.last; const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(e, v); e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); return true; },
    /** Puts the cursor in a field without touching what's in it (before a mail's signature, after a text field's text). */
    enter(a) {
      const p = pick(a, FIELD); if (p.error) return p;
      const e = p.e; if (secret(e)) return { error: 'That is a password or card field: only the user types in it.', secret: true };
      e.focus();
      if (e.isContentEditable) { const s = getSelection(), r = document.createRange(); r.setStart(e, 0); r.collapse(true); s.removeAllRanges(); s.addRange(r); }
      J.last = e; return about(e);
    },
    /** Goes to an open, still empty new message, if there is one. */
    blankMail() {
      const f = all('[aria-label="To recipients"],input[name=subjectbox]').filter(shown).find((e) => { const d = e.closest('[role=dialog],form,table') ?? document.body; return ![...d.querySelectorAll('input[name=subjectbox],[aria-label="To recipients"]')].some((x) => x.value) && !d.querySelector('[role=option][data-hovercard-id],[email]'); });
      if (!f) return false; f.focus(); return true;
    },
    /** The field with the cursor, remembered so typing never spills into another one. */
    here(a) {
      let e = document.activeElement; while (e?.shadowRoot?.activeElement) e = e.shadowRoot.activeElement;
      while (e?.tagName === 'IFRAME') { try { e = e.contentDocument.activeElement; } catch { return { error: 'The cursor is in a part of this page I can\'t type in.' }; } }
      if (!e || !(e.isContentEditable || /^(INPUT|TEXTAREA)$/.test(e.tagName))) return { error: 'There is no cursor in a text field on this page. Click where the words should go.' };
      if (secret(e)) return { error: 'That is a password or card field: only the user types in it.', secret: true };
      if (a.same && J.last !== e) return { error: 'The cursor moved to another field, so I stopped typing.' };
      J.last = e; return about(e);
    },
    /** The suggestions showing under a field. */
    hints() { return all('[role=option]').filter(shown).map((e) => { const id = ++J.n; J.els.set(id, e); return { id, label: label(e).slice(0, 120) }; }).filter((h) => h.label); },
    took() { const e = J.last; return !e?.isConnected ? null : e.isContentEditable ? text(e) : String(e.value ?? ''); },
    choose(a) {
      const p = pick(a, FIELD); if (p.error) return p;
      const e = p.e; if (e.tagName !== 'SELECT') return { custom: true, ...about(e) };
      const opts = [...e.options].map((o) => ({ o, r: rank(o.text, a.option) })).filter((x) => x.r).sort((x, y) => y.r - x.r);
      if (!opts.length) return { error: '"' + label(e) + '" has no option "' + a.option + '". It has: ' + [...e.options].slice(0, 30).map((o) => norm(o.text)).join(' | ') };
      e.value = opts[0].o.value; opts[0].o.selected = true;
      e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true }));
      return about(e);
    },
    scroll({ direction = 'down', to_end = false } = {}) {
      const box = [...document.querySelectorAll('*')].filter((e) => e.scrollHeight > e.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(e).overflowY) && e.clientHeight > innerHeight * 0.5).sort((a, b) => b.clientHeight * b.clientWidth - a.clientHeight * a.clientWidth)[0];
      const root = document.scrollingElement, page = root.scrollHeight > innerHeight + 40 ? root : box ?? root;
      const was = page.scrollTop, step = page.clientHeight * 0.8 * (direction === 'up' ? -1 : 1);
      page.scrollTo({ top: to_end ? (direction === 'up' ? 0 : page.scrollHeight) : was + step, behavior: 'instant' });
      return { moved: Math.round(page.scrollTop - was), end: page.scrollTop + page.clientHeight >= page.scrollHeight - 4 };
    },
  };
})()`;

// ---------- the connection ----------
function connect(url, WebSocketImpl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocketImpl(url), waiting = new Map(), listeners = new Set();
    let n = 0;
    const t = setTimeout(() => { reject(new Error('Chrome did not answer.')); try { ws.close(); } catch { /* gone */ } }, 8000);
    const conn = {
      open: true,
      on(fn) { listeners.add(fn); return () => listeners.delete(fn); },
      send(method, params = {}, sessionId, timeout = 20_000) {
        if (!conn.open) return Promise.reject(new Error('Chrome was closed.'));
        const id = ++n;
        return new Promise((res, rej) => {
          const timer = setTimeout(() => { waiting.delete(id); rej(new Error(`Chrome took too long (${method}).`)); }, timeout);
          waiting.set(id, { res, rej, timer });
          ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
        });
      },
      close() { try { ws.close(); } catch { /* gone */ } },
    };
    ws.addEventListener('open', () => { clearTimeout(t); resolve(conn); });
    ws.addEventListener('error', () => { clearTimeout(t); reject(new Error("Couldn't connect to Chrome.")); });
    ws.addEventListener('close', () => { conn.open = false; for (const w of waiting.values()) { clearTimeout(w.timer); w.rej(new Error('Chrome was closed.')); } waiting.clear(); });
    ws.addEventListener('message', (m) => {
      const d = JSON.parse(m.data);
      if (d.id) { const w = waiting.get(d.id); if (!w) return; waiting.delete(d.id); clearTimeout(w.timer); if (d.error) w.rej(new Error(d.error.message)); else w.res(d.result); } else for (const fn of listeners) fn(d);
    });
  });
}

const KEYS = {
  enter: ['Enter', 13, '\r'], return: ['Enter', 13, '\r'], tab: ['Tab', 9], escape: ['Escape', 27], esc: ['Escape', 27], backspace: ['Backspace', 8], delete: ['Delete', 46],
  up: ['ArrowUp', 38], down: ['ArrowDown', 40], left: ['ArrowLeft', 37], right: ['ArrowRight', 39], home: ['Home', 36], end: ['End', 35], pageup: ['PageUp', 33], pagedown: ['PageDown', 34], space: [' ', 32, ' '],
};
/** "ctrl+a", "Enter" → what Input.dispatchKeyEvent takes, or null. */
export function keyEvent(combo) {
  const parts = String(combo ?? '').toLowerCase().replace(/page_/g, 'page').split('+').map((s) => s.trim()).filter(Boolean);
  const k = parts.pop(); if (!k) return null;
  let modifiers = 0;
  for (const p of parts) { const m = { alt: 1, ctrl: 2, control: 2, cmd: 2, meta: 4, super: 4, shift: 8 }[p]; if (!m) return null; modifiers |= m; }
  if (KEYS[k]) { const [key, code, text] = KEYS[k]; return { key, windowsVirtualKeyCode: code, modifiers, ...(text && !(modifiers & 7) ? { text } : {}) }; }
  if (/^[a-z0-9]$/.test(k)) return { key: k, code: /\d/.test(k) ? `Digit${k}` : `Key${k.toUpperCase()}`, windowsVirtualKeyCode: k.toUpperCase().charCodeAt(0), modifiers, ...(modifiers & 7 ? {} : { text: modifiers & 8 ? k.toUpperCase() : k }), ...(modifiers === 2 && k === 'a' ? { commands: ['selectAll'] } : {}) };
  return null;
}

/** deps: profile (its folder), chrome (the program; found when left out), args (extra switches, for tests). */
/** Where a spot of a page is on the screen: p from a click ({ x, y, view }), win the browser window's [x, y, w, h]. */
export function onScreen(p, win) {
  const [iw, ih, ow] = p.view ?? [], z = iw > 0 && ow > 0 ? ow / iw : 0; // z: the page's zoom
  if (!(z > 0.2 && z < 6) || !win?.every(Number.isFinite)) return null;
  // A side panel or docked tools make the page narrower than its window, which isn't zoom: then the place is a guess, so none.
  const top = win[3] - ih * z;
  if (top < 0 || top > 320 || Math.abs(ow - win[2]) > 40) return null;
  return [win[0] + p.x * z, win[1] + top + p.y * z];
}
export function createBrowser({ profile, chrome = null, args = [], WebSocketImpl = globalThis.WebSocket, env = process.env, log = () => {}, link = null, aim = null, separate = () => true } = {}) {
  let conn = null, starting = null, current = null, listening = null;
  const sessions = new Map(); // targetId → { id, ctx }
  const portFile = path.join(profile, 'DevToolsActivePort');

  async function attachRunning() {
    let port, where;
    try { [port, where] = fs.readFileSync(portFile, 'utf8').trim().split('\n'); } catch { return null; }
    if (!/^\d+$/.test(port ?? '') || !where) return null;
    return connect(`ws://127.0.0.1:${port}${where}`, WebSocketImpl).catch(() => null);
  }
  async function start() {
    // Theirs or none: a second Chrome with nothing of theirs in it is never opened behind their back.
    if (!separate()) throw new Error("Your Chrome isn't connected to me right now.");
    let c = await attachRunning();
    if (!c) {
      const bin = chrome ?? findChrome(env);
      if (!bin) throw new Error('Google Chrome is not installed on this computer.');
      fs.mkdirSync(profile, { recursive: true, mode: 0o700 });
      fs.rmSync(portFile, { force: true });
      const p = spawn(bin, [`--user-data-dir=${profile}`, '--remote-debugging-port=0', '--remote-debugging-address=127.0.0.1', '--no-first-run', '--no-default-browser-check', '--hide-crash-restore-bubble', ...args, 'about:blank'], { detached: true, stdio: 'ignore', env: cleanEnv(env) });
      let failed = null; p.on('error', (e) => { failed = e; }); p.unref();
      for (let i = 0; i < 100 && !c; i++) { await sleep(150); if (failed) throw new Error(`Chrome didn't start: ${failed.message}`); c = await attachRunning(); }
      if (!c) throw new Error("Chrome started but didn't let Jarvis control it. Close every window of Jarvis's Chrome and try again.");
      log('started');
    }
    return use(c);
  }
  /** Makes `c` the connection everything goes to. */
  async function use(c) {
    sessions.clear(); current = null; listening?.();
    listening = c.on((ev) => {
      if (ev.method === 'Target.targetDestroyed' || ev.method === 'Target.targetCrashed') { sessions.delete(ev.params.targetId); if (current === ev.params.targetId) current = null; }
      if (ev.method === 'Target.detachedFromTarget') for (const [t, s] of sessions) if (s.id === ev.params.sessionId) sessions.delete(t);
      if (ev.method === 'Page.frameNavigated' && !ev.params.frame.parentId) for (const s of sessions.values()) if (s.id === ev.sessionId) s.ctx = null;
      if (ev.method === 'Page.javascriptDialogOpening') for (const s of sessions.values()) if (s.id === ev.sessionId) s.dialog = ev.params;
      if (ev.method === 'Page.javascriptDialogClosed') for (const s of sessions.values()) if (s.id === ev.sessionId) s.dialog = null;
    });
    await c.send('Target.setDiscoverTargets', { discover: true });
    conn = c;
    return c;
  }
  const up = async () => {
    const own = await link?.(); // their own Chrome, whenever it's connected
    if (own) { if (conn !== own) await use(own); return own; }
    if (conn?.open && !conn.own && separate()) return conn; starting ??= start().finally(() => { starting = null; }); return starting;
  };
  const pages = async () => (await conn.send('Target.getTargets')).targetInfos.filter((t) => t.type === 'page' && !/^(devtools|chrome-extension):/.test(t.url));

  async function session(targetId) {
    const had = sessions.get(targetId); if (had) return had;
    const { sessionId } = await conn.send('Target.attachToTarget', { targetId, flatten: true });
    const s = { id: sessionId, ctx: null, dialog: null, target: targetId }; sessions.set(targetId, s);
    await conn.send('Page.enable', {}, sessionId);
    return s;
  }
  const blocked = (s) => { if (s.dialog) throw new Error(`The page is showing a message: "${s.dialog.message.slice(0, 200)}". Ask the user to answer it.`); };
  async function world(s) {
    if (s.ctx) return s.ctx;
    const { frameTree } = await conn.send('Page.getFrameTree', {}, s.id);
    const { executionContextId } = await conn.send('Page.createIsolatedWorld', { frameId: frameTree.frame.id, worldName: 'jarvis' }, s.id);
    return (s.ctx = executionContextId);
  }
  async function call(s, fn, arg = {}) {
    blocked(s);
    const go = async () => {
      const r = await conn.send('Runtime.evaluate', { expression: `(${PAGE}).${fn}(${JSON.stringify(arg)})`, contextId: await world(s), awaitPromise: true, returnByValue: true }, s.id);
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description?.split('\n')[0] ?? 'The page refused that.');
      return r.result.value;
    };
    let v;
    try { v = await go(); } catch (e) { if (!/context|navigated/i.test(e.message)) throw e; s.ctx = null; await sleep(200); v = await go(); }
    if (v?.error) throw new Error(v.error);
    return v;
  }
  const evalIn = async (s, expression) => (await conn.send('Runtime.evaluate', { expression, returnByValue: true }, s.id, 4000)).result.value;

  /** The tab the user is looking at: the last one used while it still shows, else the one that shows now. */
  async function tab() {
    await up();
    const list = await pages();
    if (!list.length) { const { targetId } = await conn.send('Target.createTarget', { url: 'about:blank' }); current = targetId; return session(targetId); }
    // Their own Chrome says which tab is in front, so none has to be opened up to find out.
    const front = list.find((t) => t.show === 'focus');
    if (front) { current = front.targetId; return session(current); }
    // Never by trying each tab: a sleeping one takes seconds to answer, and there can be dozens (25 Dec: 17 s to open).
    if (conn.own) { current = (list.find((t) => t.targetId === current) ?? list.find((t) => t.show === 'visible') ?? list[0]).targetId; return session(current); }
    const looks = new Map();
    const look = async (t) => { if (!looks.has(t.targetId)) looks.set(t.targetId, await session(t.targetId).then((s) => (s.dialog ? 'focus' : evalIn(s, "document.hasFocus() ? 'focus' : document.visibilityState"))).catch(() => 'hidden')); return looks.get(t.targetId); };
    const cur = list.find((t) => t.targetId === current);
    if (cur && await look(cur) !== 'hidden') return session(cur.targetId);
    for (const want of ['focus', 'visible']) for (const t of list) if (await look(t) === want) { current = t.targetId; return session(current); }
    current = (cur ?? list[0]).targetId;
    return session(current);
  }
  /** Waits for the page to finish loading and its content to stop growing, up to `max` ms. */
  async function settle(s, max = 2500) {
    const t0 = Date.now(); let last = -1, same = 0;
    await sleep(120);
    while (Date.now() - t0 < max) {
      if (s.dialog) return;
      const [state, size] = (await evalIn(s, "[document.readyState, document.body ? document.body.innerText.length : 0]").catch(() => null)) ?? ['loading', -1];
      same = state !== 'loading' && size === last ? same + 1 : 0; last = size;
      if (same >= (state === 'complete' ? 1 : 3)) return;
      await sleep(120);
    }
  }
  async function where(s) {
    if (conn.own) { const t = (await pages()).find((x) => x.targetId === s.target); return { title: t?.title ?? '', url: t?.url ?? '' }; }
    const [title, url] = await evalIn(s, '[document.title, location.href]').catch(() => ['', '']); return { title, url };
  }
  /** Runs something that may open a new tab; follows it there. */
  async function following(fn, max) {
    const had = new Set((await pages()).map((t) => t.targetId));
    let s = await fn();
    await sleep(250);
    const fresh = (await pages()).find((t) => !had.has(t.targetId));
    if (fresh) { current = fresh.targetId; s = await session(current); }
    await settle(s, max);
    return { ...(await where(s)), newTab: !!fresh };
  }
  async function press(s, combo) {
    const k = keyEvent(combo); if (!k) throw new Error(`I don't know the key "${combo}".`);
    await conn.send('Input.dispatchKeyEvent', { type: k.text ? 'keyDown' : 'rawKeyDown', ...k }, s.id);
    const { text, commands, ...rest } = k;
    await conn.send('Input.dispatchKeyEvent', { type: 'keyUp', ...rest }, s.id);
  }

  return {
    get running() { return !!conn?.open; },
    async open(url = null, { newTab = false } = {}) {
      await up();
      if (conn.own) {
        // Straight there: the tab in front isn't touched (it may be asleep, or one of Chrome's own pages).
        const list = await pages(), front = list.find((t) => t.show === 'focus') ?? list.find((t) => t.show === 'visible');
        if (!url && front) { current = front.targetId; await conn.send('Target.activateTarget', { targetId: current }); return { title: front.title, url: front.url }; }
        if (!front || newTab || !/^(about:blank|chrome:\/\/(newtab|new-tab-page)\/?)$/.test(front.url)) {
          current = (await conn.send('Target.createTarget', { url: url ?? 'chrome://newtab/' })).targetId;
          if (!url) return { title: 'New Tab', url: 'chrome://newtab/' };
          const s = await session(current); await settle(s);
          const at = await where(s);
          if (/^chrome-error:/.test(at.url)) throw new Error(`Couldn't open ${url}. Check the address or the internet connection.`);
          return at;
        }
      }
      let s = await tab();
      if (url) {
        const now = await where(s);
        if (newTab || !/^(about:blank|chrome:\/\/(newtab|new-tab-page)\/?)$/.test(now.url)) { const { targetId } = await conn.send('Target.createTarget', { url }); current = targetId; s = await session(targetId); } else {
          const r = await conn.send('Page.navigate', { url }, s.id); s.ctx = null;
          // Chrome that is still starting can drop this: then the page gets a tab of its own.
          if (conn.own) {
            let went = false;
            for (let i = 0; i < 12 && !went; i++) { went = !/^(about:blank|chrome:\/\/|$)/.test((await where(s)).url); if (!went) await sleep(100); }
            if (!went) { const { targetId } = await conn.send('Target.createTarget', { url }); current = targetId; s = await session(targetId); }
          }
          if (r.errorText) throw new Error(`Couldn't open ${url} (${r.errorText.replace(/^net::/, '')}).`);
        }
        await settle(s);
        const at = await where(s);
        if (/^chrome-error:/.test(at.url)) throw new Error(`Couldn't open ${url}. Check the address or the internet connection.`);
      }
      await conn.send('Page.bringToFront', {}, s.id);
      return where(s);
    },
    async read(o) {
      const s = await tab();
      let p = await call(s, 'read', o);
      for (let i = 0; !p.controls.length && i < 8; i++) { await sleep(200); p = await call(s, 'read', o); } // still drawing itself
      return p;
    },
    /** Which Chrome this is: theirs (through the extension) or the one Jarvis starts. */
    get own() { return !!conn?.own; },
    /** The nth video, result or link of the page's main list: { id, label }. Waits a moment for a page still loading. */
    async nth(kind, n) {
      const s = await tab();
      for (let i = 0; ; i++) {
        try { return await call(s, 'nth', { kind, n }); } catch (e) { if (i > 14) throw e; await sleep(250); }
      }
    },
    /** What a click or field would hit, without touching it (so a risky one can be asked about first). */
    async what(a) { return call(await tab(), 'what', a); },
    async focused() { return call(await tab(), 'focused'); },
    async click(a) {
      return following(async () => {
        const s = await tab(), p = await call(s, 'spot', a);
        await aim?.({ ...p, title: p.page }); // Jarvis's pointer flies there first, so they see what it's about to click
        const at = { x: p.x, y: p.y, button: 'left', clickCount: 1 };
        await conn.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: p.x, y: p.y }, s.id);
        await conn.send('Input.dispatchMouseEvent', { type: 'mousePressed', ...at }, s.id);
        // A click that opens a message box only answers once it's closed.
        await conn.send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...at }, s.id, 3000).catch((e) => { if (!s.dialog) throw e; });
        return s;
      }, 2500);
    },
    async fill(a, text) {
      const s = await tab(), f = await call(s, 'ready', a), want = String(text ?? '');
      if (f.native) await call(s, 'put', want);
      else { await press(s, 'backspace'); if (want) await conn.send('Input.insertText', { text: want }, s.id); }
      await sleep(80);
      const got = await call(s, 'took');
      const flat = (v) => String(v ?? '').replace(/\s+/g, ' ').trim();
      // A field may format what it's given (a phone number, a price), but the letters and digits must be there.
      const bare = (v) => flat(v).toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
      if (got != null && flat(got) !== flat(want) && bare(got) !== bare(want)) throw new Error(`"${f.label}" didn't take the text: it now says "${flat(got).slice(0, 80)}".`);
      return f;
    },
    async enter(a) { return call(await tab(), 'enter', a); },
    async blankMail() { return call(await tab(), 'blankMail'); },
    async hints() { return call(await tab(), 'hints'); },
    /** Types where the cursor is, on `again` only if it's still in the same field. */
    async insert(text, { again = false } = {}) {
      const s = await tab(); blocked(s); await call(s, 'here', { same: again });
      await conn.send('Input.insertText', { text }, s.id);
    },
    async erase(n) {
      const s = await tab(); blocked(s); await call(s, 'here', { same: true });
      for (let i = 0; i < Math.min(n, 400); i++) await press(s, 'backspace');
    },
    async choose(a, option) {
      const s = await tab(), r = await call(s, 'choose', { ...a, option });
      if (!r.custom) return r;
      await this.click(a); await sleep(200);
      if (r.role === 'combobox' || r.role === 'text field') await conn.send('Input.insertText', { text: String(option) }, s.id).then(() => sleep(400));
      await this.click({ text: option });
      return r;
    },
    async key(combo) { return following(async () => { const s = await tab(); blocked(s); await press(s, combo); return s; }, 2500); },
    async scroll(a) {
      const s = await tab(); let r = await call(s, 'scroll', a);
      for (let i = 0; a?.to_end && i < 20; i++) { await sleep(500); const next = await call(s, 'scroll', a); r = { moved: r.moved + next.moved, end: next.end }; if (!next.moved) break; }
      return r;
    },
    async history(step) {
      const s = await tab();
      if (step === 0) await conn.send('Page.reload', {}, s.id);
      else {
        const h = await conn.send('Page.getNavigationHistory', {}, s.id), e = h.entries[h.currentIndex + step];
        if (!e) throw new Error(step < 0 ? 'There is no page to go back to.' : 'There is no page to go forward to.');
        await conn.send('Page.navigateToHistoryEntry', { entryId: e.id }, s.id);
      }
      s.ctx = null; await settle(s);
      return where(s);
    },
    async tabs() { await tab(); return (await pages()).map((t, i) => ({ n: i + 1, title: t.title, url: t.url, current: t.targetId === current })); },
    async pickTab(which, { close = false } = {}) {
      await tab();
      const list = await pages(), w = String(which ?? '').toLowerCase().trim();
      const t = !w ? list.find((x) => x.targetId === current) : /^\d+$/.test(w) ? list[+w - 1] : list.find((x) => x.title.toLowerCase().includes(w) || x.url.toLowerCase().includes(w));
      if (!t) throw new Error(`No open tab matches "${which}".`);
      if (close) { await conn.send('Target.closeTarget', { targetId: t.targetId }); sessions.delete(t.targetId); if (current === t.targetId) current = null; return { title: t.title, url: t.url }; }
      current = t.targetId;
      await conn.send('Target.activateTarget', { targetId: t.targetId });
      return where(await session(current));
    },
    disconnect() { listening?.(); conn?.close(); conn = null; sessions.clear(); },
    async quit() { if (conn?.own) return; if (await attachRunning().then((c) => { if (c) conn = c; return c; })) await conn.send('Browser.close').catch(() => {}); conn = null; sessions.clear(); },
  };
}
