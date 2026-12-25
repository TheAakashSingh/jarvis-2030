// Acting while they're still talking: the steps, when each runs, corrections, and a whole mail in a real Chrome.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import https from 'node:https';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { createStream, createTyper, joinSpelled, parseSteps, spokenAddress, waitFor } from '../stream.mjs';

const apps = new Set(['files', 'text editor', 'calculator', 'visual studio code', 'google chrome']);
const kinds = (t, c = {}) => { const r = parseSteps(t, { apps, ...c }); return [...r.steps.map((s) => s.kind), ...(r.rest ? [`rest:${r.rest}`] : [])]; };

// What is an order, and what is the model's.
assert.deepEqual(kinds("Open Gmail. Write a mail to Rahul saying I'll be late and open the door, send it."), ['open', 'compose', 'to', 'dictate', 'send']);
assert.equal(parseSteps("write a mail saying I'll be late and open the door", { apps }).steps.at(-1).text, "I'll be late and open the door", 'an order inside their message is part of the message');
assert.deepEqual(kinds('open text editor and type hello how are you then save it'), ['open', 'dictate', 'key']);
assert.deepEqual(kinds('open YouTube and search relaxing music and play the first video'), ['open', 'search', 'nth']);
assert.equal(parseSteps('open youtube and search relaxing music', { apps }).steps[1].site, 'youtube', 'searches where they just went');
for (const t of ['how do I open gmail', "don't open gmail", 'remind me to open gmail', 'what is the time', 'write a poem about rain', 'write a letter to my boss', 'search my files for budget', 'open the file I downloaded yesterday', 'send a message to rahul']) assert.deepEqual(kinds(t), [`rest:${t}`], t);
assert.deepEqual(kinds('open whatsapp and message rahul'), ['open', 'rest:message rahul']);
assert.equal(parseSteps('open gmail no youtube', { apps }).steps[0].target, 'youtube');
assert.equal(parseSteps('okay so now open Gmail in a new tab please', { apps }).steps[0].target, 'Gmail');
assert.deepEqual(kinds('skip the ad'), ['skipAd']);
assert.equal(parseSteps('volume to forty percent', { apps }).steps[0].value, 40);
assert.equal(spokenAddress('rahul dot sharma at gmail dot com'), 'rahul.sharma@gmail.com');
// Spelled out, as people give an address (25 Dec: "type a case double a k a s…" went in as words).
assert.equal(spokenAddress('double a k a s h at the rate gmail dot com'), 'aakash@gmail.com');
assert.equal(spokenAddress('r a h u l one two at gmail.com'), 'rahul12@gmail.com');
assert.equal(joinSpelled('my code is x y z nine and I am a man'), 'my code is xyz9 and I am a man');
assert.equal(joinSpelled('I have a plan'), 'I have a plan');
assert.equal(parseSteps('write a mail to A, A, K, A, S, H at gmail dot com saying hi', { apps }).steps[1].who, 'aakash@gmail.com');
assert.equal(parseSteps('open my gmail account', { apps }).steps[0].target, 'gmail');
assert.deepEqual(kinds('open google chrome. can open a google chrome.'), ['open'], 'said twice, done once');
assert.deepEqual(kinds('use my work profile'), ['profile']); assert.deepEqual(kinds('clear it'), ['clear']);
assert.deepEqual(kinds('and bring the files too', { mail: true, dictating: 'mail' }), ['dictate'], 'a breath in the middle of a message');
assert.deepEqual(kinds('what time is it', { mail: true, dictating: 'mail' }), ['rest:what time is it'], 'a question is never typed into the message');
// What can't be taken back never runs from half a sentence.
for (const t of ['close the window', 'close tab', 'paste']) assert.equal(waitFor(parseSteps(t, { apps }).steps[0]), null, t);
assert.equal(waitFor(parseSteps('write a mail saying hi, send it', { apps }).steps.at(-1)), null);

// The clock is ours here: when each step starts.
function rig(ctx = {}) {
  let t = 0; const timers = new Set(), log = [], typed = {};
  const s = createStream({
    now: () => t, context: () => ({ apps, ...ctx }),
    schedule: (fn, ms) => { const h = { fn, at: t + ms }; timers.add(h); return h; }, cancel: (h) => timers.delete(h),
    run: async (x) => { if (x.target === 'calculator') throw new Error('no calculator'); log.push([x.kind, x.target ?? x.who ?? x.query ?? x.key ?? '', t]); },
    typer: (into) => createTyper({ type: async (x) => { typed[into] = (typed[into] ?? '') + x; }, erase: async (n) => { typed[into] = typed[into].slice(0, -n); typed.erased = (typed.erased ?? 0) + n; } }),
  });
  const go = async (ms) => { const end = t + ms; for (;;) { const h = [...timers].sort((a, b) => a.at - b.at)[0]; if (!h || h.at > end) break; t = h.at; timers.delete(h); h.fn(); await new Promise(setImmediate); } t = end; await new Promise(setImmediate); };
  return { s, log, typed, go, say: async (w, ms = 300) => { s.hear(w); await go(ms); } };
}
{
  const r = rig();
  await r.say('open'); await r.say('open gmail');
  assert.deepEqual(r.log, [['open', 'gmail', 450]], 'Gmail opens 150 ms after the word, with them still talking');
  await r.say('open gmail and write'); await r.say('open gmail and write a mail', 200);
  assert.deepEqual(r.log[1], ['compose', '', 1020]);
  await r.say('open gmail and write a mail to'); await r.say('open gmail and write a mail to rahul', 200);
  assert.equal(r.log.length, 2, 'who it is for waits until the name is over');
  await r.say('open gmail and write a mail to rahul saying', 100);
  assert.deepEqual(r.log[2].slice(0, 2), ['to', 'rahul']);
  await r.say('open gmail and write a mail to rahul saying I will be late');
  assert.equal(r.typed.mail, 'I will be', 'their words appear as they say them, all but the one still being heard');
  await r.say('open gmail and write a mail to rahul saying I will be there late send it', 100);
  assert.equal(r.typed.mail, 'I will be there late');
  assert.ok(!r.log.some((x) => x[0] === 'send'), 'nothing is sent before they finish');
  const d = await r.s.done('open gmail and write a mail to rahul saying I will be there late, send it.');
  assert.equal(r.log.at(-1)[0], 'send'); assert.equal(d.rest, ''); assert.equal(d.error, null);
  assert.equal(r.log.filter((x) => x[0] === 'open').length, 1, 'each step runs once however often it is heard');
}
{
  const r = rig(); // taken back
  await r.say('open gmail'); await r.say('open gmail no'); await r.say('open gmail no youtube', 400);
  assert.deepEqual(r.log.map((x) => x[1]), ['gmail', 'youtube']);
  await r.s.done('open gmail, no, youtube'); assert.equal(r.log.length, 2);
}
{
  const r = rig(); // a longer name isn't opened as the shorter one
  await r.say('open google', 400); await r.say('open google docs', 400);
  assert.deepEqual(r.log.map((x) => x[1]), ['google docs']);
}
{
  const r = rig(); // a request that only starts like a dictation types nothing
  await r.say('type a'); await r.say('type a nice'); await r.say('type a nice reply to anna');
  assert.deepEqual(r.typed, {}); assert.equal((await r.s.done('type a nice reply to Anna')).rest, 'type a nice reply to Anna');
}
{
  const r = rig(); // a step fails: what's left goes on, nothing after it ran
  const d = await r.s.done('open calculator and scroll down');
  assert.match(d.error.message, /no calculator/); assert.equal(d.rest, 'open calculator, scroll down'); assert.equal(r.log.length, 0);
}
{
  const r = rig(); // Stop
  r.s.hear('open gmail'); r.s.reset(); await r.go(2000); assert.deepEqual(r.log, []);
}

// Any app: the words land in the window that opened, by its own id, and a second thought is corrected there.
{
  const { createDoer } = await import('../doer.mjs');
  const did = []; let front = { id: '1', app: 'Code' };
  const doer = createDoer({
    browse: async () => assert.fail('not the browser'), page: () => assert.fail('not the browser'), instant: async () => false,
    hands: async (what) => { assert.equal(what, 'front'); return { window: front }; },
    tool: async (name, a) => { if (name === 'open') { setTimeout(() => { front = { id: '7', app: 'Text Editor' }; }, 300); return 'Opened Text Editor.'; } did.push([a.target ?? name, a.steps ? a.steps.map((x) => x.text ?? x.key).join(' ') : `${a.action} ${a.value}`]); },
  });
  const st = createStream({ run: doer.run, typer: doer.typer, context: () => ({ ...doer.context(), apps }) });
  st.hear('open text editor and type hello how'); await new Promise((r) => setTimeout(r, 900));
  assert.deepEqual(did, [['window:7', 'hello']], 'typed in the window that opened, not the one before it');
  const r = await st.done('Open text editor and type hello who are you, then save it. Volume to 40%.');
  assert.equal(r.error, null, r.error?.message);
  assert.deepEqual(did.slice(1), [['window:7', ' who are you'], ['front', 'ctrl+s'], ['system', 'volume_set 40']]);
}

// A real Chrome, a page that behaves like Gmail, and the words arriving as the mic would give them.
const { createBrowser, findChrome } = await import('../browser.mjs');
const { createDoer } = await import('../doer.mjs');
const { openssl } = { openssl: (() => { try { execFileSync('openssl', ['version']); return true; } catch { return false; } })() };
if (process.platform !== 'linux' || !findChrome() || !openssl) { console.log('stream: ok (no Chrome here for the live part)'); process.exit(0); }
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'jv-stream-'));
execFileSync('openssl', ['req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', path.join(dir, 'k'), '-out', path.join(dir, 'c'), '-days', '2', '-subj', '/CN=mail.google.com'], { stdio: 'ignore' });
const inbox = `<title>Inbox - Gmail</title><div role="button" id="c" tabindex=0>Compose</div><input aria-label="Search mail" name=q>
${Array.from({ length: 150 }, (_, i) => `<a href="#${i}">Mail ${i}</a>`).join('')}<div id=d role=dialog aria-label="New Message" hidden><input aria-label="To recipients" role="combobox"><ul id=l></ul><input name="subjectbox" aria-label="Subject"><div aria-label="Message Body" role="textbox" contenteditable="true"><br><br>-- <br>Aakash</div><div role="button" id=s aria-label="Send (Ctrl-Enter)">Send</div></div>
<script>document.querySelector('#c').onclick=()=>{d.hidden=false};if(location.search.includes('view=cm'))d.hidden=false;const people=['Rahul Verma rahul@x.in','Priya Shah priya@x.in','Priya Nair pn@x.in'];
const to=document.querySelector('[role=combobox]');to.oninput=()=>setTimeout(()=>{l.innerHTML='';for(const p of people)if(to.value&&p.toLowerCase().includes(to.value.toLowerCase())){const o=document.createElement('li');o.setAttribute('role','option');o.textContent=p;o.onclick=()=>{to.value=p.split(' ').pop();l.innerHTML=''};l.append(o)}},150);
s.onclick=()=>{document.title='sent'}</script>`;
const server = https.createServer({ key: fs.readFileSync(path.join(dir, 'k')), cert: fs.readFileSync(path.join(dir, 'c')) }, (q, r) => { r.setHeader('content-type', 'text/html'); setTimeout(() => r.end(inbox), 200); });
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const b = createBrowser({ profile: path.join(dir, 'p'), args: ['--headless=new', '--no-sandbox', '--ignore-certificate-errors', '--no-proxy-server', `--host-resolver-rules=MAP * 127.0.0.1:${server.address().port}`] });
const asked = [], notes = [];
const browse = async (a) => {
  if (a.do === 'open') return b.open(a.url, { newTab: a.new_tab });
  if (a.do === 'click') { asked.push(a.text); return b.click({ text: a.text }); }
  throw new Error(`not in this test: ${a.do}`);
};
let used = false;
const doer = createDoer({ browse, page: () => b, browsing: () => used, hands: async () => { throw new Error('no window list'); }, instant: async () => false, note: (t) => notes.push(t),
  tool: async (name, a) => { assert.equal(name, 'open'); await b.open('https://mail.google.com/'); used = true; return 'Opened Gmail. Use the browser tool to work on it.'; } });
const state = async () => (await b.read({ max: 30 })).controls;
const body = async () => (await state()).find((c) => c.label === 'Message Body')?.value;
try {
  await b.open('about:blank');
  const t0 = Date.now(), steps = [];
  const stream = createStream({ run: doer.run, typer: doer.typer, context: () => ({ ...doer.context(), apps }), onStep: (e) => steps.push({ ...e, at: Date.now() - t0 }) });
  // About 2.5 words a second, a reading every 300 ms or so.
  const words = "open gmail and write a mail to rahul saying I will be late today please start without me send it".split(' ');
  let grew = 0;
  for (let i = 0; i < words.length; i++) {
    stream.hear(words.slice(0, i + 1).join(' ')); await new Promise((r) => setTimeout(r, 380));
    if (i === 14) grew = (await body())?.length ?? 0;
  }
  const bodyWhile = await body(); // still talking as far as the mic knows
  const r = await stream.done("Open Gmail and write a mail to Rahul saying I will be late today, please start without me. Send it.");
  assert.equal(r.error, null, r.error?.message); assert.equal(r.rest, '');
  assert.ok(steps[0].kind === 'open' && steps[0].after < 400, `opening began ${steps[0].after} ms after the words`);
  assert.ok(grew > 0, 'the message was growing while they spoke');
  assert.match(bodyWhile, /^I will be late today please start without me/);
  assert.deepEqual(asked, ['Send'], 'Send goes through the tool that asks');
  const [to, , text] = [(await state()).find((c) => c.label === 'To recipients').value, 0, await body()];
  assert.equal(to, 'rahul@x.in'); assert.match(text, /^I will be late today, please start without me\.?\s*-- Aakash$/, 'the signature is still there');
  assert.equal((await b.tabs()).find((x) => x.current).title, 'sent');
  console.log('  heard → began / took (ms):', steps.filter((s) => s.after != null).map((s) => `${s.kind} ${s.after}/${s.ms}`).join(', '));
  // Two people of that name: never a guess.
  await stream.done('write a mail to Priya');
  assert.match(notes.at(-1), /2 people called Priya/);
  // The message being written is the first thing seen on a page full of mails.
  assert.ok((await b.read({ max: 45 })).controls.slice(0, 6).some((c) => c.label === 'To recipients'), 'an open message is never cut off the list');
  // "Type …" with the cursor in To: letters become the address.
  await b.fill({ field: 'To recipients' }, ''); await b.enter({ field: 'To recipients' });
  const r2 = await stream.done('type double a k a s h at the rate gmail dot com'); assert.equal(r2.error, null, r2.error?.message);
  assert.equal((await state()).find((c) => c.label === 'To recipients').value, 'aakash@gmail.com');
  // Typing stops if the cursor goes somewhere else, and never lands in a password box.
  await b.enter({ field: 'Message Body' }); await b.insert('a'); await b.enter({ field: 'Search mail' }).then(() => b.enter({ field: 'Subject' }));
  await b.click({ field: 'Search mail' }); await assert.rejects(b.insert('x', { again: true }), /moved to another field/);
  console.log('stream: ok (with a real Chrome)');
} finally { await b.quit().catch(() => {}); server.close(); }
process.exit(0);
