// The user's own Chrome through the Jarvis extension (chromelink.mjs, chrome/): a Chrome started with no remote
// debugging at all, the extension in it, and everything done through Chrome's native messaging.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { createBrowser, findChrome } from '../browser.mjs';
import { EXTENSION_ID, chromeProfiles, createLink, hostDirs, installLink, rightProfile } from '../chromelink.mjs';

const here = new URL('../chrome/', import.meta.url);
const man = JSON.parse(fs.readFileSync(new URL('manifest.json', here), 'utf8'));
const idOf = createHash('sha256').update(Buffer.from(man.key, 'base64')).digest('hex').slice(0, 32).replace(/./g, (c) => String.fromCharCode(97 + parseInt(c, 16)));
assert.equal(idOf, EXTENSION_ID, 'the one extension allowed in is the one shipped');
assert.ok(!man.content_scripts && !man.externally_connectable && !man.host_permissions, 'web pages have no way in');

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-link-'));
fs.mkdirSync(path.join(tmp, '.config/google-chrome'), { recursive: true });
assert.deepEqual(hostDirs(tmp), [path.join(tmp, '.config/google-chrome/NativeMessagingHosts')], 'only browsers they have');
// The profile Jarvis opens is one it can work in, not whichever Chrome opens by itself (25 Dec: the wrong Chrome).
{
  const root = path.join(tmp, '.config/google-chrome'), put = (d, on) => { fs.mkdirSync(path.join(root, d), { recursive: true }); fs.writeFileSync(path.join(root, d, 'Secure Preferences'), JSON.stringify({ extensions: { settings: on == null ? {} : { [EXTENSION_ID]: on ? { state: 1 } : { state: 0, disable_reasons: [1] } } } })); };
  fs.writeFileSync(path.join(root, 'Local State'), JSON.stringify({ profile: { last_used: 'Default', info_cache: { Default: { name: 'Home', user_name: 'a@x.in', active_time: 9 }, 'Profile 1': { name: 'Work', user_name: 'b@x.in', active_time: 5 }, 'Profile 2': { name: 'Old', user_name: '', active_time: 7 } } } }));
  put('Default', null); put('Profile 1', true); put('Profile 2', false);
  const all = chromeProfiles(tmp);
  assert.deepEqual(all.map((p) => [p.name, p.has]), [['Home', false], ['Work', true], ['Old', false]]);
  assert.equal(rightProfile(all).dir, 'Profile 1');
  put('Default', true); assert.equal(rightProfile(chromeProfiles(tmp)).name, 'Home', 'the one used last'); assert.equal(rightProfile(chromeProfiles(tmp), 'b@x.in').name, 'Work', 'unless they chose one');
  put('Default', null); put('Profile 1', null); assert.equal(rightProfile(chromeProfiles(tmp)), null);
}
const profile = path.join(tmp, 'profile'), socket = path.join(tmp, 'c.sock');
const ext = installLink({ dir: path.join(tmp, "it's here"), socket, hosts: [path.join(profile, 'NativeMessagingHosts')] });
assert.deepEqual(fs.readdirSync(ext).sort(), ['manifest.json', 'sw.js']);
if (!findChrome()) { console.log('chromelink: ok (no Chrome here, live part skipped)'); process.exit(0); }

const link = createLink({ socket });
await link.start();
assert.equal(fs.statSync(socket).mode & 0o777, 0o600, 'only this user can open it');

const LIST = `<!doctype html><title>spa music - Tube</title><div id=masthead-container><a href="/watch?v=nav">Logo video</a></div>
<ytd-ad-slot-renderer><h3><a href="/watch?v=ad">Buy a mattress now</a></h3></ytd-ad-slot-renderer>
<div><a href="/watch?v=one"><img width=160 height=90 alt=""><span>3:12:05</span></a><h3><a href="/watch?v=one">Relaxing Spa Music 3 Hours</a></h3></div>
<div><a href="/watch?v=two"><span>10:00</span></a><h3><a href="/watch?v=two">Morning Spa Piano</a></h3></div>
<input aria-label="Search box" name=q>`;
const srv = http.createServer((q, r) => { r.setHeader('content-type', 'text/html'); r.end(q.url.startsWith('/watch') ? `<title>Playing ${new URL(q.url, 'http://x').searchParams.get('v')}</title><p>Now playing` : LIST); });
await new Promise((r) => srv.listen(0, '127.0.0.1', r));
const base = `http://127.0.0.1:${srv.address().port}`;
const chrome = spawn(findChrome(), ['--headless=new', '--no-sandbox', `--user-data-dir=${profile}`, `--load-extension=${ext}`, '--no-first-run', `${base}/list`], { stdio: 'ignore' });
let code = 1;
try {
  assert.ok(await link.wait(20_000), 'the extension connects by itself');
  assert.equal(link.profiles().length, 1);
  assert.ok(!fs.existsSync(path.join(profile, 'DevToolsActivePort')), 'no debugging port is open');
  const b = createBrowser({ profile: path.join(tmp, 'unused'), chrome: '/bin/false', link: () => link.current() });
  assert.match((await b.read()).title, /spa music/, 'reads the tab they already had open');
  assert.equal(b.own, true);
  { const t = Date.now(); await b.open(); assert.ok(Date.now() - t < 1000, 'bringing Chrome forward is instant'); }
  const first = await b.nth('video', 1);
  assert.equal(first.label, 'Relaxing Spa Music 3 Hours', 'not the ad, not the site menu, and by its title');
  assert.equal((await b.nth('video', 2)).label, 'Morning Spa Piano');
  assert.equal((await b.nth('video', -1)).label, 'Morning Spa Piano');
  await assert.rejects(b.nth('video', 9), /only 2/);
  // Without their Chrome, no other one is started.
  await assert.rejects(createBrowser({ profile: path.join(tmp, 'unused'), chrome: '/bin/false', link: () => null, separate: () => false }).read(), /isn't connected/);

  const t0 = Date.now();
  assert.equal((await b.click({ id: (await b.nth('video', 1)).id })).title, 'Playing one');
  const took = Date.now() - t0;
  assert.ok(took < 3000, `a click is quick (${took} ms)`);
  assert.match((await b.history(-1)).url, /list$/);
  await b.fill({ field: 'Search box' }, 'jazz');
  assert.equal((await b.read()).controls.find((c) => c.label === 'Search box').value, 'jazz');
  await b.open(`${base}/watch?v=new`, { newTab: true });
  assert.equal((await b.tabs()).length, 2);
  assert.equal((await b.tabs()).find((t) => t.current).title, 'Playing new');
  await b.pickTab('spa music');
  assert.match((await b.read()).title, /spa music/);
  await b.pickTab('Playing', { close: true });
  assert.equal((await b.tabs()).length, 1);
  await b.quit();
  assert.equal((await b.tabs()).length, 1, "Jarvis never closes the user's own Chrome");
  // Jarvis closes and starts again: their Chrome is there in a moment, with nobody touching it.
  link.stop(); await new Promise((r) => setTimeout(r, 1500));
  const again = createLink({ socket }); await again.start(); const t1 = Date.now();
  assert.ok(await again.wait(4000), 'connected again by itself'); const back = Date.now() - t1;
  assert.match((await createBrowser({ profile: path.join(tmp, 'unused'), chrome: '/bin/false', link: () => again.current() }).read()).title, /spa music/);
  again.stop(); console.log(`  back ${back} ms after a restart`);
  assert.throws(() => link.pick('someone@else'), /No connected Chrome profile/);
  console.log(`chromelink: ok (real Chrome through the extension, click in ${took} ms)`);
  code = 0;
} catch (e) { console.error(e); } finally {
  chrome.kill(); link.stop(); srv.close();
  await new Promise((r) => setTimeout(r, 400));
  fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
process.exit(code);
