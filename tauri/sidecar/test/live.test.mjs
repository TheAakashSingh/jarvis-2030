import assert from 'node:assert/strict';
import { actionable, addressOnly, createLive, extraWords, heardSelf, liveDecision, sameRequest, steerNeeded, wordsOf } from '../live.mjs';

assert.deepEqual(wordsOf('Open Chrome, please!'), ['open', 'chrome', 'please']);
assert.equal(actionable('um'), false);
assert.equal(actionable('open it'), false);
assert.equal(actionable('Hey Jarvis.'), false, 'calling Jarvis is not the order');
assert.equal(addressOnly('Hey Jarvis.'), true);
assert.equal(actionable('Hey Jarvis open chrome'), true);
assert.equal(heardSelf('On it. Calm hello. Cursor is still working.', 'Hello. Cursor\'s agent is still working on Jarvis.'), true);
assert.equal(heardSelf('open chrome', 'Hello. Cursor\'s agent is still working on Jarvis.'), false);
assert.equal(actionable('open chrome'), true);
assert.equal(actionable('open chrome now'), true);
assert.equal(actionable('click the save button'), true);
assert.deepEqual(extraWords('open chrome now', 'open chrome now please'), []);
assert.deepEqual(extraWords('open chrome now', 'open chrome now and go to gmail'), ['go', 'gmail']);

assert.equal(steerNeeded('open chrome and go to gmail', 'open chrome and go to gmail then search'), false);
assert.equal(steerNeeded('open chrome', 'open chrome please'), false);
assert.equal(steerNeeded('click save', 'no wait click cancel'), true);
assert.equal(steerNeeded('open the settings page', 'play some music instead'), true);
assert.equal(sameRequest('open chrome now', 'open chrome now and go to gmail'), true);
assert.equal(sameRequest('click the save button please', 'click the save button, please'), true);

assert.equal(liveDecision({ text: 'open' }), 'wait');
assert.equal(liveDecision({ text: 'open chrome' }), 'start');
assert.equal(liveDecision({ text: 'open chrome now' }), 'start');
assert.equal(liveDecision({ started: 'open chrome now', text: 'open chrome now and go to gmail' }), 'hold');
assert.equal(liveDecision({ started: 'open chrome now', text: 'open chrome now and go to gmail', done: true }), 'extend');
assert.equal(liveDecision({ started: 'click save', text: 'no wait click cancel' }), 'steer');
assert.equal(liveDecision({ text: 'hi there friend', done: true }), 'start');
assert.equal(liveDecision({ text: 'no', done: true }), 'wait', 'a scrap of speech is not a request');
assert.equal(liveDecision({ started: 'open chrome now', text: 'no', done: true }), 'hold', 'a scrap does not steer');
assert.equal(liveDecision({ started: 'open chrome now', text: 'no wait', done: true }), 'steer');
// The 21:39 run: Parakeet rewrote a 33-character partial instead of growing it. That must not abort the task.
assert.equal(liveDecision({ started: 'open chrome and go to gmail now', text: 'open chrome and go to gmail now.', done: true }), 'hold');
assert.equal(liveDecision({ started: 'click the save', text: 'click the save button on this page', done: true }), 'extend');
assert.equal(liveDecision({ started: 'open chrome now', text: 'open chrome now', done: true }), 'hold');
assert.equal(liveDecision({ started: 'okay that is great', text: 'Okay, that\'s great.', done: true }), 'hold');
// The 22:08 run: a 28-character partial collapsed to 6 characters. That must not steer.
assert.equal(liveDecision({ started: 'open chrome and go to gmail now', text: 'open it' }), 'hold');
assert.equal(steerNeeded('open chrome and go to gmail now', 'open it'), false);

{
  const jobs = [];
  const live = createLive({
    early: true,
    wait: 5,
    every: 60_000,
    startWork: async (text, frame) => { jobs.push(['start', text, !!frame]); },
    steerWork: async (text) => { jobs.push(['steer', text]); },
    extendWork: async (text) => { jobs.push(['extend', text]); },
    capture: async () => ({ data: 'abc', mediaType: 'image/jpeg', pixels: [100, 50], bounds: [0, 0, 100, 50] }),
    show: () => {},
  });
  await live.begin();
  assert.equal(live.on, true);
  assert.equal(live.fresh()?.data, 'abc');
  live.partial('open chrome now');
  await new Promise((r) => setTimeout(r, 25));
  assert.deepEqual(jobs[0], ['start', 'open chrome now', true]);
  assert.equal(await live.final('open chrome now'), 'hold');
  assert.equal(jobs.length, 1, 'the final words do not start the same work twice');
  await live.listen();
  assert.equal(live.started, 'open chrome now', 'a later take keeps the work already started');
  live.partial('no wait open firefox now');
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(jobs[1][0], 'steer');
  live.stop();
  assert.equal(live.on, false);
}

{
  const jobs = [];
  const live = createLive({
    early: true,
    wait: 5,
    every: 60_000,
    startWork: async (text) => { jobs.push(['start', text]); },
    steerWork: async (text) => { jobs.push(['steer', text]); },
    extendWork: async (text) => { jobs.push(['extend', text]); },
    capture: async () => ({ data: 'abc', mediaType: 'image/jpeg' }),
    show: () => {},
  });
  await live.begin();
  live.partial('open chrome now');
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(jobs[0][0], 'start');
  assert.equal(await live.final('open chrome now and go to gmail'), 'extend');
  assert.deepEqual(jobs[1], ['extend', 'open chrome now and go to gmail']);
  live.stop();
}

{
  const jobs = [];
  const live = createLive({
    early: true,
    wait: 5,
    every: 60_000,
    startWork: async (text) => { jobs.push(['start', text]); },
    steerWork: async (text) => { jobs.push(['steer', text]); },
    extendWork: async (text) => { jobs.push(['extend', text]); },
    capture: async () => ({ data: 'abc', mediaType: 'image/jpeg' }),
    show: () => {},
  });
  await live.begin();
  live.partial('open chrome now');
  await new Promise((r) => setTimeout(r, 25));
  live.partial('open chrome now please');
  await new Promise((r) => setTimeout(r, 25));
  assert.equal(jobs.length, 1, 'a growing partial does not abort the task');
  live.stop();
}

{
  const { createTools } = await import('../tools.mjs');
  const noop = async () => {};
  const { tools, nextTurn, seedLiveShot } = createTools({
    allowActions: () => true, skipAllow: () => true, ui: () => {}, ask: async () => true, openUrl: noop, onCommitments: noop,
    showList: noop, fmtWhen: String, commitmentsText: () => '', userName: 'Aakash',
    liveFrame: () => ({ data: 'ZmFrZQ==', mediaType: 'image/jpeg', live: true, pixels: [200, 100], bounds: [0, 0, 200, 100] }),
  });
  nextTurn();
  const shot = await tools.find((t) => t.name === 'take_screenshot').execute({ target: 'screen' });
  assert.equal(shot.content[1].data, 'ZmFrZQ==', 'take_screenshot uses the live frame');
  assert.match(shot.content[0].text, /live/i);
  assert.match(shot.content[0].text, /200×100 px/, 'the live look says its pixel size so click_at can use it');
  seedLiveShot({ pixels: [200, 100], bounds: [0, 0, 200, 100] });
  try {
    await tools.find((t) => t.name === 'draw').execute({ target: 'screen', beats: [{ say: 'Here.', marks: [{ kind: 'point', at: { x: 10, y: 10 } }] }] }, { toolCallId: 'd1' });
  } catch (err) {
    assert.doesNotMatch(String(err.message), /Take a screenshot first/, 'a live frame already maps click_at');
  }
  const click = tools.find((t) => t.name === 'click_at');
  if (click) {
    try { await click.execute({ x: 10, y: 10 }); } catch { /* hands may be off in this test */ }
    try {
      await click.execute({ x: 12, y: 12 });
    } catch (err) {
      assert.doesNotMatch(String(err.message), /out of date/, 'a used live screenshot is refreshed from the newest frame');
    }
  }
}

// Regression (22:16–22:18): GPT-Live connected, then local partials and the final were dropped, so Jarvis heard
// the user and never answered.
{
  const { readFileSync } = await import('node:fs');
  const side = readFileSync(new URL('../sidekick.mjs', import.meta.url), 'utf8');
  assert.match(side, /voice_partial' && liveOn\(\) && live\?\.on\) \{[\s\S]*live\.partial/, 'local partials still start Live');
  assert.ok(!/voice_partial' && liveOn\(\) && live\?\.on && !gpt\?\.active/.test(side), 'GPT-Live does not swallow local partials');
  assert.ok(!/if \(gptWait\) await gptWait;\s*if \(gpt\?\.active\) return;/.test(side), 'a finished take still reaches Live');
  assert.ok(!/gptWait = startGptLive/.test(side), 'talk does not hand the take to GPT-Live');
  assert.ok(!/if \(gpt\?\.active \|\| gptPending\) return;\s*logLine\('live_start'/.test(side), 'Live start is not skipped while GPT-Live connects');
}

{
  const live = createLive({
    early: true,
    wait: 5,
    every: 60_000,
    startWork: async () => {},
    capture: async () => ({ data: 'abc', mediaType: 'image/jpeg' }),
    show: () => {},
  });
  await live.begin();
  live.workDone();
  assert.equal(live.on, true, 'finishing work does not stop always-on Live');
  live.heardNothing();
  assert.equal(live.on, true, 'silence does not stop always-on Live');
  assert.equal(await live.final('uh'), 'wait', 'a noise final does not start work');
  live.stop();
  assert.equal(live.on, false);
}

{
  const { readFileSync } = await import('node:fs');
  const host = readFileSync(new URL('../../../jarvis/host.js', import.meta.url), 'utf8');
  const notch = readFileSync(new URL('../../../jarvis/notch.js', import.meta.url), 'utf8');
  const side = readFileSync(new URL('../sidekick.mjs', import.meta.url), 'utf8');
  assert.match(host, /partial'\) \{ listen\?\.set\(m\.text\)/, 'listening paints the live words as they arrive');
  assert.match(notch, /heard\(text\) \{ st\.heard = String\(text/, 'the notch shows the words being heard');
  assert.ok(!/instantOnPartial|runInstant\(hit\)\.catch/.test(side), 'nothing runs from half a sentence, so nothing runs twice');
  assert.match(side, /config\.openMic === true && liveOn/, 'an open mic with no wake word is only by choice');
  assert.match(side, /alwaysListen/, 'Live listen stays on until they stop it');
  assert.match(side, /stop listening/, 'they can order listening to stop');
  assert.match(side, /speech\.playing\?\.\(\) \|\| \(saidPending && !busy\)/, 'Live ignores the mic while Jarvis is speaking');
  assert.match(side, /send\(\{ type: 'wake_hold', on \}\)/, 'speaking also holds the helper so the take cannot record Jarvis');
  assert.match(side, /heardSelf\(m\.text, lastSpoken\)/, 'a transcript of Jarvis\'s own reply is dropped');
  assert.match(side, /addressOnly\(m\.text\)/, 'Hey Jarvis alone does not start work');
  assert.match(side, /note === 'live' && !live\?\.talking/, 'Live does not say On it while they are still talking');
}

// What went wrong on the laptop (23 Dec): half a sentence started work, the rest of it aborted that work, and once a
// request had run, the next shorter one was "held" and never answered.
{
  const jobs = [];
  let working = false;
  const live = createLive({
    every: 60_000, restAfter: 40, resting: () => !working,
    startWork: async (t) => { jobs.push(['start', t]); }, steerWork: async (t) => { jobs.push(['steer', t]); }, extendWork: async (t) => { jobs.push(['extend', t]); },
    capture: async () => null,
  });
  await live.begin();
  for (const t of ['open a', 'open a chrome', 'open a chrome and search for']) live.partial(t);
  await new Promise((r) => setTimeout(r, 90));
  assert.equal(jobs.length, 0, 'half-heard words start nothing');
  await live.final('search the web for cheap flights to mumbai tomorrow morning');
  live.workDone();
  await live.listen();
  await live.final('open the files app');
  assert.deepEqual(jobs.map((j) => j[0]), ['start', 'start'], 'the next request is a new one, however short');
  await live.listen();
  await live.final('what is the battery level');
  assert.equal(jobs.at(-1)[0], 'steer', 'said while the last one still runs: it takes over');
  // A finished request queued behind another keeps the newer one's words.
  live.workDone({ more: true });
  assert.equal(live.started, 'what is the battery level');
  working = true; live.workDone();
  await new Promise((r) => setTimeout(r, 90));
  assert.equal(live.on, true, 'the screen session stays while something still needs it');
  working = false;
  await new Promise((r) => setTimeout(r, 90));
  assert.equal(live.on, false, 'and closes once things are quiet, so the screen is not recorded all day');
}

assert.equal(liveDecision({ started: 'open chrome and search for flights', text: "Okay, that's really great work", done: true }), 'hold', 'praise does not stop the work');

console.log('live: ok');
