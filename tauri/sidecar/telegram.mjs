// Jarvis from your phone, anywhere: a Telegram bot the user makes with @BotFather. Long polling (no open port on
// this computer, works behind any router); only the one Telegram account that paired with the code shown in the
// panel is answered, everything else is ignored. The token and the owner live in DATA_DIR/telegram.json (0600).
//
//   const tg = createTelegram({ file, onMessage, log });  tg.setToken(token)  tg.start()  tg.send(text)
//   onMessage({ text, photo (a local file or null), voice (a local file or null), from })
import fs from 'node:fs/promises';
import { randomInt } from 'node:crypto';
import os from 'node:os';
import path from 'node:path';

const API = 'https://api.telegram.org';
export const MAX_TEXT = 4000; // Telegram's cap is 4096
const POLL_S = 50;

/** A bot token as @BotFather gives it: digits, a colon, 35 url-safe characters. */
export const isBotToken = (t) => /^\d{5,12}:[A-Za-z0-9_-]{30,50}$/.test(String(t ?? '').trim());
/** A fresh six-digit pairing code. */
export const newCode = () => String(randomInt(100000, 1000000));
/** Long text in pieces Telegram accepts, split at paragraph or line ends where it can. */
export function chunks(text, max = MAX_TEXT) {
  const out = [];
  let rest = String(text ?? '').trim();
  while (rest.length > max) {
    let cut = rest.lastIndexOf('\n\n', max);
    if (cut < max / 2) cut = rest.lastIndexOf('\n', max);
    if (cut < max / 2) cut = rest.lastIndexOf(' ', max);
    if (cut < max / 2) cut = max;
    out.push(rest.slice(0, cut).trim());
    rest = rest.slice(cut).trim();
  }
  if (rest) out.push(rest);
  return out;
}
/** "/pair 123456" or just "123456" with the right code. */
export const isPairing = (text, code) => !!code && new RegExp(`^(?:/(?:pair|start)\\s+)?${code}$`).test(String(text ?? '').trim());

export function createTelegram({ file, onMessage = () => {}, log = () => {}, fetch: f = globalThis.fetch, tmp = os.tmpdir(), sleep = (ms) => new Promise((r) => setTimeout(r, ms)) } = {}) {
  let cfg = { token: null, owner: null, code: null, bot: null };
  let running = false, offset = 0, abort = null, status = 'off', lastError = null;
  const waiting = new Map(); // callback id -> resolve, for buttons
  let nextText = null; // resolve, for a typed answer

  async function load() {
    try { cfg = { ...cfg, ...JSON.parse(await fs.readFile(file, 'utf8')) }; } catch { /* first run */ }
    return cfg;
  }
  async function save() {
    await fs.mkdir(path.dirname(file), { recursive: true });
    await fs.writeFile(file, JSON.stringify(cfg, null, 2), { mode: 0o600 });
    await fs.chmod(file, 0o600).catch(() => {});
  }
  async function call(method, body, signal) {
    const isForm = body instanceof FormData;
    const r = await f(`${API}/bot${cfg.token}/${method}`, {
      method: 'POST', signal, body: isForm ? body : JSON.stringify(body ?? {}), headers: isForm ? undefined : { 'content-type': 'application/json' },
    });
    const j = await r.json().catch(() => ({ ok: false, description: `HTTP ${r.status}` }));
    if (!j.ok) { const e = new Error(j.description || 'Telegram said no'); e.code = j.error_code; throw e; }
    return j.result;
  }

  async function setToken(token) {
    token = String(token ?? '').trim();
    if (!isBotToken(token)) throw new Error("That doesn't look like a bot token from @BotFather (digits, a colon, then letters).");
    const prev = cfg.token;
    cfg.token = token;
    try {
      const me = await call('getMe');
      cfg.bot = me.username;
    } catch (e) {
      cfg.token = prev;
      throw new Error(`Telegram didn't accept that token: ${e.message}`);
    }
    cfg.owner = null;
    cfg.code = newCode();
    await save();
    return { bot: cfg.bot, code: cfg.code };
  }
  async function unpair() {
    cfg.owner = null; cfg.code = cfg.token ? newCode() : null;
    await save();
  }
  async function forget() {
    stop();
    cfg = { token: null, owner: null, code: null, bot: null };
    await fs.rm(file, { force: true });
  }

  async function send(text, { buttons = null, chat = cfg.owner?.id } = {}) {
    if (!chat || !cfg.token) return null;
    let last = null;
    const parts = chunks(text || '…');
    for (let i = 0; i < parts.length; i++) {
      const reply_markup = buttons && i === parts.length - 1 ? { inline_keyboard: [buttons.map(([label, data]) => ({ text: label, callback_data: data }))] } : undefined;
      last = await call('sendMessage', { chat_id: chat, text: parts[i], reply_markup, disable_web_page_preview: true });
    }
    return last;
  }
  async function sendPhoto(data, caption = '', mediaType = 'image/jpeg') {
    if (!cfg.owner?.id) return null;
    const form = new FormData();
    form.append('chat_id', String(cfg.owner.id));
    if (caption) form.append('caption', caption.slice(0, 1000));
    form.append('photo', new Blob([Buffer.from(data, 'base64')], { type: mediaType }), mediaType === 'image/png' ? 'screen.png' : 'screen.jpg');
    return call('sendPhoto', form);
  }
  const typing = () => (cfg.owner?.id ? call('sendChatAction', { chat_id: cfg.owner.id, action: 'typing' }).catch(() => {}) : null);

  /** A question with buttons; resolves to the chosen label (or null when the signal aborts). */
  async function choose(question, choices, signal) {
    const id = `c${Date.now().toString(36)}${randomInt(1000)}`;
    await send(question, { buttons: choices.map((c, i) => [c, `${id}:${i}`]) });
    return new Promise((resolve) => {
      waiting.set(id, (i) => resolve(choices[i] ?? null));
      signal?.addEventListener('abort', () => { waiting.delete(id); resolve(null); }, { once: true });
    });
  }
  /** A question answered by their next message. */
  async function askText(question, signal) {
    await send(question);
    return new Promise((resolve) => {
      nextText = resolve;
      signal?.addEventListener('abort', () => { if (nextText === resolve) nextText = null; resolve(null); }, { once: true });
    });
  }

  async function download(fileId, ext) {
    const meta = await call('getFile', { file_id: fileId });
    const r = await f(`${API}/file/bot${cfg.token}/${meta.file_path}`);
    if (!r.ok) throw new Error(`download failed (${r.status})`);
    const out = path.join(tmp, `jarvis-phone-${Date.now()}${ext}`);
    await fs.writeFile(out, Buffer.from(await r.arrayBuffer()));
    return out;
  }

  async function handle(u) {
    if (u.callback_query) {
      const q = u.callback_query;
      if (q.from?.id !== cfg.owner?.id) return;
      call('answerCallbackQuery', { callback_query_id: q.id }).catch(() => {});
      const [id, i] = String(q.data ?? '').split(':');
      const done = waiting.get(id);
      if (done) { waiting.delete(id); done(Number(i)); }
      return;
    }
    const m = u.message;
    if (!m?.from || m.chat?.type !== 'private') return;
    const text = m.text ?? m.caption ?? '';
    if (!cfg.owner) {
      if (isPairing(text, cfg.code)) {
        cfg.owner = { id: m.from.id, name: [m.from.first_name, m.from.last_name].filter(Boolean).join(' ') || m.from.username || 'you' };
        cfg.code = null;
        await save();
        log('phone_paired', { name: cfg.owner.name });
        await send(`Paired. I'm listening, ${cfg.owner.name.split(' ')[0]}. Type, send a voice note or a photo, or try /status, /screen, /stop.`);
      } else {
        log('phone_ignored', { reason: 'not paired' });
      }
      return;
    }
    if (m.from.id !== cfg.owner.id) { log('phone_ignored', { reason: 'stranger' }); return; }
    if (nextText && text) { const r = nextText; nextText = null; r(text); return; }
    let photo = null, voice = null;
    try {
      if (m.photo?.length) photo = await download(m.photo.at(-1).file_id, '.jpg');
      const v = m.voice ?? m.audio;
      if (v) voice = await download(v.file_id, v.mime_type?.includes('ogg') ? '.ogg' : '.audio');
    } catch (e) { log('phone_download_failed', { message: e.message }); }
    await onMessage({ text, photo, voice, from: cfg.owner.name });
  }

  async function loop() {
    let backoff = 2000;
    while (running) {
      abort = new AbortController();
      try {
        const updates = await call('getUpdates', { offset, timeout: POLL_S, allowed_updates: ['message', 'callback_query'] }, abort.signal);
        status = 'on'; lastError = null; backoff = 2000;
        for (const u of updates) {
          offset = u.update_id + 1;
          handle(u).catch((e) => log('phone_error', { message: String(e?.message ?? e).slice(0, 200) }));
        }
      } catch (e) {
        if (!running) break;
        lastError = e.code === 401 ? 'Telegram no longer accepts the bot token.' : 'Offline: retrying.';
        status = e.code === 401 ? 'failed' : 'retrying';
        log('phone_poll_failed', { code: e.code ?? null, message: String(e?.message ?? e).slice(0, 120) });
        if (e.code === 401) { running = false; break; }
        if (e.code === 409) backoff = 15_000; // another copy is polling the same bot
        await sleep(backoff);
        backoff = Math.min(backoff * 2, 60_000);
      }
    }
  }
  function start() {
    if (running || !cfg.token) return;
    running = true; status = 'starting';
    loop();
  }
  function stop() {
    running = false; status = 'off';
    abort?.abort();
    for (const r of waiting.values()) r(-1);
    waiting.clear();
    if (nextText) { nextText(null); nextText = null; }
  }

  return {
    load, setToken, unpair, forget, start, stop, send, sendPhoto, typing, choose, askText,
    get state() { return { set: !!cfg.token, bot: cfg.bot, owner: cfg.owner?.name ?? null, code: cfg.owner ? null : cfg.code, status, error: lastError }; },
    get paired() { return !!cfg.owner && !!cfg.token; },
    _handle: handle, // tests
  };
}
