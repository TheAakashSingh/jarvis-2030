// Carries out the steps stream.mjs hears, in Chrome or in any app, without a model. Each one either works or throws
// words that can be said to the user; what's risky (Send, Delete) asks first, the same way the model's tools do.
import { siteUrl } from './browser.mjs';
import { FOLDERS, createTyper, spokenAddress } from './stream.mjs';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const GMAIL = 'https://mail.google.com/mail/', WRITE = `${GMAIL}?view=cm&fs=1&tf=1`;
const CHROME = /chrome|chromium/i;

/**
 * deps: browse(action, ctx) the browser tool · page() the browser itself (browser.mjs) · tool(name, args) any other tool ·
 * hands(...args) the desktop helper · instant(hit) the old one-shot commands · browsing(ms) was it in Chrome lately ·
 * note(text) shows a line.
 */
export function createDoer({ browse, page, tool, hands, useProfile = async () => { throw new Error('No profiles here.'); }, instant, browsing = () => false, note = () => {}, now = () => Date.now() }) {
  let place = { where: null, at: 0 }, mailAt = 0, dictated = { into: null, at: 0 }, opening = null, site = null, lastScroll = null, typed = null;
  const at = (where) => { place = { where, at: now() }; };
  const until = async (job, ms, gap = 120) => { const end = now() + ms; for (;;) { try { const r = await job(); if (r) return r; } catch (e) { if (now() > end) throw e; } if (now() > end) return null; await sleep(gap); } };

  /** 'web' when Chrome is in front, else 'app'. With no window list (Wayland, no GNOME extension) it goes by what was last done. */
  async function where() {
    if (opening) await opening;
    if (now() - place.at < 20_000 && place.where) return place.where;
    const front = await hands('front').catch(() => null);
    const name = `${front?.window?.app ?? ''} ${front?.window?.bundle ?? ''}`.trim();
    if (name) return CHROME.test(name) ? 'web' : 'app';
    return browsing(90_000) ? 'web' : 'app';
  }
  /** Waits for an app just started to be in front, so the next words don't land in the window before it. */
  const arrive = (before) => { opening = until(async () => { const f = await hands('front'); return f?.window?.id && f.window.id !== before; }, 4000, 150).catch(() => sleep(1200)).finally(() => { opening = null; }); };

  async function open(s) {
    const t = s.target, folder = FOLDERS[t.toLowerCase()], url = siteUrl(t) ?? (/^[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(t) ? `https://${t}` : null);
    if (!folder && url) {
      // Already open in a tab: that's there at once, and nothing in it is lost.
      const host = new URL(url).host.replace(/^www\./, '');
      const tab = browsing(600_000) ? (await page().tabs().catch(() => [])).find((x) => { try { return new URL(x.url).host.replace(/^www\./, '') === host; } catch { return false; } }) : null;
      if (tab) { await page().pickTab(String(tab.n)); at('web'); site = t.toLowerCase(); return; }
    }
    const before = (await hands('front').catch(() => null))?.window?.id ?? null;
    const said = String(await tool('open', { target: folder ?? (url && !siteUrl(t) ? url : t) }));
    if (/browser tool/i.test(said)) { at('web'); site = t.toLowerCase(); } else { at('app'); site = null; arrive(before); }
  }

  // ---------- mail (Gmail in Chrome) ----------
  const field = (name, ms = 6000) => until(() => page().enter({ field: name }), ms);
  async function compose() {
    const b = page();
    const tabs = browsing(600_000) ? await b.tabs().catch(() => []) : [];
    const here = tabs.find((x) => x.current && x.url.startsWith(GMAIL));
    let up = false;
    // An empty new message that's open already is the one to use, not a second one.
    if (here) up = !!(await b.blankMail().catch(() => false));
    if (here && !up) {
      // Gmail takes a moment to load: its Compose button is pressed as soon as it's there.
      up = !!(await until(() => b.click({ text: 'Compose' }), 7000, 200).catch(() => null));
    }
    if (!up) await browse({ do: 'open', url: WRITE, brief: true });
    at('web'); mailAt = now();
    const ready = await until(() => b.enter({ field: 'To recipients' }), 9000, 150).catch(() => null);
    if (!ready) {
      const now_ = (await b.tabs().catch(() => [])).find((x) => x.current);
      throw new Error(/accounts\.google\.com|workspace\.google\.com/.test(now_?.url ?? '') ? 'Gmail needs you to sign in first. Sign in on the page I opened, then tell me again.' : "Gmail's new message didn't open.");
    }
  }
  async function to(s) {
    if (!(await field('To recipients'))) throw new Error("I can't find the To field.");
    await fillTo(s.who, 'To recipients');
    mailAt = now();
  }
  async function fillTo(who, name) {
    const b = page(), s = { who };
    await b.fill({ field: name }, s.who);
    typed = { at: now(), clear: () => b.fill({ field: name }, '') };
    if (s.who.includes('@')) { await b.key('Enter'); return; }
    // The people Gmail knows by that name. One: that's them. Several: theirs to pick, never a guess.
    const hits = await until(async () => { const h = await b.hints(); return h.length ? h : null; }, 1800, 120).catch(() => null);
    if (hits?.length === 1) { await b.click({ id: hits[0].id }); return; }
    note(hits ? `I know ${hits.length} people called ${s.who}. Pick the right one in the To list.` : `No contact called ${s.who}. I left the name there for you to fix.`);
  }
  async function send() {
    if (now() - mailAt > 10 * 60_000) throw new Error("There's no mail I was writing.");
    await browse({ do: 'click', text: 'Send', brief: true }, { toolCallId: 'spoken' }); // asks first
    mailAt = 0; dictated.into = null;
  }

  // ---------- typing ----------
  function typer(into, { more = false } = {}) {
    let mode = null, first = true, win = null, address = false;
    // In a mail, "type …" with the cursor still in To: letters or an address belong there, anything else is the message.
    let inTo = false;
    const begin = async (raw) => {
      if (into === 'cursor') {
        const f = await page().focused().catch(() => null);
        inTo = /^(?:to|cc|bcc)\b/i.test(f?.label ?? '');
        if (inTo && /^(?:(?:double|triple)\s|[a-z0-9]\s)/i.test(raw ?? '')) { mode = 'web'; address = true; return; }
        if (f && !inTo && /text|combobox|searchbox/.test(f.role)) { mode = 'web'; return; }
      }
      if (into === 'mail' || into === 'cursor') { mode = 'web'; if (!more && !(await field('Message Body'))) throw new Error("I can't find where the message goes."); return; }
      mode = await where();
      if (mode === 'web') { const f = await page().focused().catch(() => null); address = /^(?:to|cc|bcc)\b|recipient|e-?mail address/i.test(f?.label ?? ''); }
      if (mode === 'app') { const f = await hands('front').catch(() => null); win = f?.window?.id && f.window.id !== 'wayland' ? `window:${f.window.id}` : 'front'; }
    };
    const act = (steps) => tool('act_in_app', { target: win ?? 'front', steps }, { brief: true, toolCallId: 'spoken' });
    const w = createTyper({
      type: async (t) => {
        const text = first && more ? ` ${t}` : t;
        if (mode === 'web') await page().insert(text, { again: !first || more }); else await act([{ do: 'type', text }]);
        first = false;
      },
      erase: async (n) => {
        if (mode === 'web') return page().erase(n);
        for (let left = n; left > 0; left -= 40) await act(Array.from({ length: Math.min(40, left) }, () => ({ do: 'key', key: 'BackSpace' })));
      },
    });
    return { async update(text, last, raw) {
      if (!mode) await begin(raw ?? text);
      if (last && inTo && !address && spokenAddress(raw ?? text).includes('@')) { await w.update('', true); address = true; await field('To recipients'); }
      if (address) {
        // The cursor is in a To field: an address is put together from what was said and goes in once, whole.
        if (!last) return;
        await fillTo(spokenAddress(raw ?? text), await page().focused().then((f) => f?.label));
        return;
      }
      await w.update(text, last); typed = { at: now(), clear: () => w.update('', true) }; dictated = { into, at: now() }; if (into !== 'here') mailAt = now(); } };
  }

  async function run(s) {
    switch (s.kind) {
      case 'open': return open(s);
      case 'switch': {
        const r = await hands('act', JSON.stringify({ app: s.target, steps: [] })).catch(() => null);
        if (r && r.ok !== false) { at(CHROME.test(s.target) ? 'web' : 'app'); return; }
        return open(s);
      }
      case 'profile': await useProfile(s.name); at('web'); site = null; return;
      case 'compose': return compose();
      case 'to': return to(s);
      case 'subject': if (!(await field('Subject'))) throw new Error("I can't find the subject."); await page().fill({ field: 'Subject' }, s.text); return;
      case 'send': return send();
      case 'search': await browse({ do: 'search', query: s.query, site: s.site, brief: true }); at('web'); site = s.site; return;
      case 'play': case 'nth': if (!(await instant(s))) throw new Error("That didn't work on this page."); at('web'); return;
      case 'press':
        if (await where() === 'web') await browse({ do: 'click', text: s.label, brief: true }, { toolCallId: 'spoken' });
        else await tool('act_in_app', { target: 'front', steps: [{ do: 'click_text', text: s.label }] }, { brief: true, toolCallId: 'spoken' });
        return;
      case 'skipAd': {
        for (const text of ['Skip ad', 'Skip ads', 'Skip Ad', 'Skip']) { const hit = (await page().read({ max: 200 })).controls.find((c) => c.label.toLowerCase() === text.toLowerCase()); if (hit) { await page().click({ id: hit.id }); return; } }
        throw new Error("There's no Skip button on the page right now.");
      }
      case 'clear': if (!typed || now() - typed.at > 120_000) throw new Error("There's nothing I typed just now to clear."); await typed.clear(); typed = null; return;
      case 'closeTab':
        if (await where() === 'web') await browse({ do: 'close_tab' }, { toolCallId: 'spoken' }); else await tool('act_in_app', { target: 'front', steps: [{ do: 'key', key: 'ctrl+w' }] }, { brief: true });
        return;
      case 'system': await tool('system', { action: s.action, value: s.value }, { toolCallId: 'spoken' }); return;
      case 'key': {
        const web = await where() === 'web';
        // Return in a web page goes through the browser tool, which asks before it could send something.
        if (web && /^(?:Return|Escape|tab)$/i.test(s.key)) { await browse({ do: 'key', key: s.key === 'Return' ? 'Enter' : s.key, brief: true }, { toolCallId: 'spoken' }); return; }
        if (web && ['alt+left', 'alt+right', 'ctrl+r'].includes(s.key)) { if (!(await instant({ ...s, kind: 'key' }))) throw new Error("That didn't work."); return; }
        await tool('act_in_app', { target: 'front', steps: [{ do: 'key', key: s.key }] }, { brief: true, toolCallId: 'spoken' });
        if (/^(?:super\+|alt\+)/i.test(s.key)) place = { where: null, at: 0 }; // another window may be in front now
        return;
      }
      default: if (!(await instant(s))) throw new Error("That didn't work."); if (s.kind === 'scroll') lastScroll = { ...s, at: now() };
    }
  }
  return {
    run, typer, where,
    /** What the words mean depends on what was just done. */
    context: () => ({
      mail: now() - mailAt < 180_000, site: place.where === 'web' && now() - place.at < 120_000 ? site : null, lastScroll,
      dictating: dictated.into && now() - dictated.at < 7000 ? dictated.into : null,
    }),
    /** As they start talking: a message being written in Gmail (by them or the model) makes "subject …" and "say …" mean it. */
    look: async () => { if (!browsing(600_000)) return; const t = (await page().tabs().catch(() => [])).find((x) => x.current); if (t && /^https:\/\/mail\.google\.com\/.*[?&#](?:compose=|view=cm)/.test(t.url)) mailAt = now(); },
    settled: () => opening ?? Promise.resolve(),
  };
}
