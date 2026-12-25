// Jarvis's own Chrome (browser.mjs): the pure parts always, and a real Chrome (headless, its own throwaway profile)
// against pages served here when one is installed.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { cleanEnv, createBrowser, findChrome, isChromeName, keyEvent, searchUrl, siteUrl } from '../browser.mjs';

// A click's place on the screen, for the pointer: the page sits at the window's foot, scaled by the page's zoom.
{
  const { onScreen } = await import('../browser.mjs');
  assert.deepEqual(onScreen({ x: 100, y: 50, view: [1200, 800, 1200] }, [40, 30, 1200, 890]), [140, 170]);
  assert.deepEqual(onScreen({ x: 100, y: 50, view: [600, 400, 1200] }, [0, 0, 1200, 890]), [200, 190], 'at 200% zoom');
  assert.equal(onScreen({ x: 1, y: 1, view: [1200, 800, 1200] }, [0, 0, 700, 890]), null, 'another window');
}

assert.equal(findChrome({ PATH: '/a:/b' }, (f) => f === '/b/chromium'), '/b/chromium');
assert.equal(findChrome({ PATH: '/a' }, () => false), null);
assert.deepEqual(cleanEnv({ HOME: '/h', DISPLAY: ':0', LD_LIBRARY_PATH: '/x', GDK_BACKEND: 'x11', APPDIR: '/y', JARVIS_HANDS: 'z' }), { HOME: '/h', DISPLAY: ':0' });
assert.equal(siteUrl('YouTube'), 'https://www.youtube.com/');
assert.equal(siteUrl('whatsapp web'), 'https://web.whatsapp.com/');
assert.equal(siteUrl('calculator'), null);
assert.ok(isChromeName('Google Chrome') && isChromeName('my browser') && !isChromeName('chrome remote desktop'));
assert.equal(searchUrl('spa music', 'youtube'), 'https://www.youtube.com/results?search_query=spa%20music');
assert.equal(searchUrl('a&b'), 'https://www.google.com/search?q=a%26b');
assert.equal(keyEvent('Enter').text, '\r');
assert.equal(keyEvent('ctrl+a').modifiers, 2);
assert.equal(keyEvent('nonsense'), null);

if (!findChrome()) { console.log('browser: ok (no Chrome here, live part skipped)'); process.exit(0); }

const FORM = `<!doctype html><title>Form</title><h1>Sign up</h1>
<form onsubmit="event.preventDefault();document.title='Sent '+name1.value+' '+country.value+' '+agree.checked">
<label for=name1>Full name</label><input id=name1 name=name1 value="old name">
<label>Email <input id=email type=email placeholder="you@example.com"></label>
<label for=country>Country</label><select id=country><option value=us>United States</option><option value=in>India</option></select>
<label><input id=agree type=checkbox> I agree</label>
<label for=pw>Password</label><input id=pw type=password>
<label for=stubborn>Stubborn</label><input id=stubborn oninput="this.value='nope'">
<div id=note contenteditable=true aria-label="Note">draft</div>
<button>Create profile</button></form>
<p><a href="/next">Next page</a> <a href="/next" target=_blank>Open in new tab</a></p>
<ul><li>Ana <button onclick="document.title='Reply Ana'">Reply</button></li><li>Ben <button onclick="document.title='Reply Ben'">Reply</button></li></ul>
<div style="position:relative;height:40px"><button id=under onclick="document.title='bad'">Hidden one</button><div style="position:absolute;inset:0;background:#fff">Cookie wall</div></div>
<x-card></x-card><script>customElements.define('x-card',class extends HTMLElement{connectedCallback(){this.attachShadow({mode:'open'}).innerHTML='<button onclick="document.title=\\'Shadow\\'">Shadow button</button>'}})</script>
<iframe srcdoc="<button onclick='parent.document.title=&quot;Framed&quot;'>Framed button</button>"></iframe>
<div style="height:3000px"></div><button onclick="document.title='Bottom'">Far below</button>`;
const srv = http.createServer((q, r) => { r.setHeader('content-type', 'text/html'); r.end(q.url === '/next' ? '<title>Next</title><p>Second page here</p>' : FORM); });
await new Promise((r) => srv.listen(0, '127.0.0.1', r));
const base = `http://127.0.0.1:${srv.address().port}`;
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-chrome-'));
const make = () => createBrowser({ profile, args: ['--headless=new', '--no-sandbox', '--window-size=1000,700'] });
const b = make();
try {
  assert.equal((await b.open(`${base}/`)).title, 'Form');
  const page = await b.read();
  assert.ok(page.controls.some((c) => c.role === 'text field' && c.label === 'Full name' && c.value === 'old name'));
  assert.match(page.text, /Sign up/);

  await b.fill({ field: 'Full name' }, 'Aakash Singh');
  await b.fill({ field: 'Email' }, 'a@b.co');
  await b.fill({ field: 'Note' }, 'hello there');
  await b.choose({ field: 'Country' }, 'india');
  await b.click({ text: 'I agree' });
  const filled = await b.read();
  const val = (l) => filled.controls.find((c) => c.label === l)?.value;
  assert.equal(val('Full name'), 'Aakash Singh', 'the old text is replaced, in the named field');
  assert.equal(val('Note'), 'hello there');
  assert.equal(val('Country'), 'India');
  await assert.rejects(b.fill({ field: 'Password' }, 'x'), /only the user types/);
  await assert.rejects(b.fill({ field: 'Stubborn' }, 'yes'), /didn't take the text/);
  await assert.rejects(b.fill({ field: 'Phone' }, '1'), /Nothing on this page is called "Phone"/);
  await assert.rejects(b.choose({ field: 'Country' }, 'Atlantis'), /has no option/);
  assert.equal((await b.click({ text: 'Create profile' })).title, 'Sent Aakash Singh in true');

  await assert.rejects(b.click({ text: 'Reply' }), /2 times/, 'never guesses between two');
  assert.equal((await b.click({ text: 'Reply', near: 'Ben' })).title, 'Reply Ben');
  await assert.rejects(b.click({ text: 'Hidden one' }), /behind something else/);
  assert.equal((await b.click({ text: 'Shadow button' })).title, 'Shadow');
  assert.equal((await b.click({ text: 'Framed button' })).title, 'Framed');
  assert.equal((await b.click({ text: 'Far below' })).title, 'Bottom', 'scrolls to it first');
  assert.ok((await b.scroll({ direction: 'up' })).moved < 0);
  assert.ok((await b.scroll({ direction: 'down' })).moved > 0);

  const id = page.controls.find((c) => c.label === 'Next page').id;
  const gone = await b.click({ text: 'Next page' });
  assert.equal(gone.title, 'Next');
  await assert.rejects(b.click({ id }), /out of date/);
  assert.equal((await b.history(-1)).url, `${base}/`);
  const opened = await b.click({ text: 'Open in new tab' });
  assert.ok(opened.newTab && opened.title === 'Next', 'follows a link into its new tab');
  assert.match((await b.read()).text, /Second page/);
  assert.equal((await b.tabs()).length, 2);
  await b.pickTab('', { close: true });
  assert.equal((await b.read()).url, `${base}/`);

  // Jarvis restarting finds the same Chrome again instead of opening another.
  b.disconnect();
  const again = make();
  assert.equal((await again.read()).url, `${base}/`);
  assert.equal((await again.tabs()).length, 1);
  await again.quit();
} finally {
  await b.quit().catch(() => {});
  srv.close();
  await new Promise((r) => setTimeout(r, 300));
  fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
console.log('browser: ok (with a real Chrome)');
process.exit(0);
