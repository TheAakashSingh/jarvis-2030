// The Chrome side of Jarvis: carries out what the Jarvis app on this computer asks, through Chrome's native messaging
// (chrome/host.mjs). A web page can't reach it: it takes no messages from pages and injects nothing into them.
const HOST = 'com.singhjitech.jarvis';
let port = null, retry = 0;
const attached = new Map(); // tabId → when it was last used
const badge = (on) => { chrome.action.setBadgeText({ text: on ? '' : '!' }); chrome.action.setTitle({ title: on ? 'Jarvis is connected' : 'Jarvis is not running' }); };
const post = (m) => { try { port?.postMessage(m); } catch { /* gone: onDisconnect handles it */ } };

async function connect() {
  if (port) return;
  const p = chrome.runtime.connectNative(HOST);
  port = p;
  p.onMessage.addListener((m) => {
    if (m.op === 'lost') { badge(false); letGo(); return; } // Jarvis closed; the helper waits for it to be back
    retry = 0; badge(true); run(m).then((result) => post({ id: m.id, result }), (e) => post({ id: m.id, error: String(e?.message ?? e) }));
  });
  p.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    if (port === p) port = null;
    badge(false); letGo();
    // Quick tries first (Jarvis restarting), then the alarm keeps trying every half minute.
    if (retry++ < 5) setTimeout(connect, 1000 * retry);
  });
  const who = await new Promise((r) => chrome.identity.getProfileUserInfo({ accountStatus: 'ANY' }, (i) => r(i?.email ?? '')));

  post({ event: 'hello', email: who, version: chrome.runtime.getManifest().version });
  focus();
}
const focus = async () => { const w = await chrome.windows.getLastFocused().catch(() => null); post({ event: 'focus', focused: !!w?.focused }); };

async function attach(tabId) {
  if (!attached.has(tabId)) {
    try { await chrome.debugger.attach({ tabId }, '1.3'); }
    catch (e) {
      if (/already attached/i.test(e.message)) throw new Error('Developer tools or another extension is controlling this tab. Close that first.');
      if (/cannot access|cannot attach|chrome:\/\//i.test(e.message)) throw new Error("Chrome doesn't let extensions work on this page (its own settings pages and the Web Store).");
      throw e;
    }
  }
  attached.set(tabId, Date.now());
}
// Lets go of a tab that hasn't been needed for a while, so Chrome's "is debugging this browser" bar goes away.
function letGo(idle = 0) { for (const [tabId, at] of attached) if (Date.now() - at >= idle) { attached.delete(tabId); chrome.debugger.detach({ tabId }).catch(() => {}); } }

const brief = (t, last) => ({ id: t.id, title: t.title ?? '', url: t.url ?? t.pendingUrl ?? '', show: t.active ? (t.windowId === last ? 'focus' : 'visible') : 'hidden' });
async function run(m) {
  switch (m.op) {
    case 'ping': return true;
    case 'tabs': {
      const w = await chrome.windows.getLastFocused({ windowTypes: ['normal'] }).catch(() => null);
      return (await chrome.tabs.query({ windowType: 'normal' })).map((t) => brief(t, w?.id));
    }
    case 'create': {
      const w = await chrome.windows.getLastFocused({ windowTypes: ['normal'] }).catch(() => null);
      if (!w) { const made = await chrome.windows.create({ url: m.url, focused: true }); return { id: made.tabs[0].id }; }
      return { id: (await chrome.tabs.create({ url: m.url, windowId: w.id, active: true })).id };
    }
    case 'go': await chrome.tabs.update(m.tabId, { url: m.url }); return true;
    case 'show': { const t = await chrome.tabs.update(m.tabId, { active: true }); await chrome.windows.update(t.windowId, { focused: true }); return true; }
    case 'close': await chrome.tabs.remove(m.tabId); return true;
    case 'cdp': await attach(m.tabId); return chrome.debugger.sendCommand({ tabId: m.tabId }, m.method, m.params ?? {});
    default: throw new Error(`Unknown request ${m.op}`);
  }
}
chrome.debugger.onEvent.addListener((src, method, params) => { if (/^Page\.(javascriptDialog|frameNavigated)/.test(method)) post({ event: 'cdp', tabId: src.tabId, method, params }); });
chrome.debugger.onDetach.addListener((src, reason) => { attached.delete(src.tabId); post({ event: 'detached', tabId: src.tabId, reason }); });
chrome.tabs.onRemoved.addListener((tabId) => { attached.delete(tabId); post({ event: 'closed', tabId }); });
chrome.windows.onFocusChanged.addListener(() => focus());
chrome.alarms.create('jarvis', { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => { letGo(25_000); if (!port) connect(); else post({ event: 'alive' }); });
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.action.onClicked.addListener(() => { retry = 0; connect(); });
connect();
