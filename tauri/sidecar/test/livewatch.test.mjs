import assert from 'node:assert/strict';
import { createLiveWatch, lookingText } from '../livewatch.mjs';

// Idle: not watching.
{
  const ui = [];
  const w = createLiveWatch({ ui: (m) => ui.push(m), now: () => 1000 });
  assert.equal(w.on, false);
  assert.deepEqual(w.status(), { on: false });
  assert.equal(w.needsRefresh(), false);
}

// Start / look / stop; overlay events; never watches when idle after stop.
{
  const ui = [];
  let t = 1000;
  const w = createLiveWatch({ ui: (m) => ui.push(m), now: () => t });
  const started = w.start('browser');
  assert.equal(started.on, true);
  assert.equal(started.target, 'browser');
  assert.equal(w.on, true);
  assert.equal(ui.at(-1).kind, 'watch');
  assert.equal(ui.at(-1).on, true);
  assert.equal(ui.at(-1).target, 'browser');

  assert.equal(w.needsRefresh(), true, 'never looked yet');
  w.notedLook();
  assert.equal(w.status().looks, 1);
  assert.equal(w.needsRefresh(500), false);
  t = 1600;
  assert.equal(w.needsRefresh(500), true);

  w.stop();
  assert.equal(w.on, false);
  assert.equal(ui.at(-1).on, false);
  assert.equal(w.needsRefresh(), false);
}

// lookingText never says screenshot.
{
  const s = lookingText('front', { withFrame: true, withControls: true });
  assert.match(s, /Looking at the front window \(live watch\)/);
  assert.match(s, /fresh frame/i);
  assert.match(s, /Controls and text/);
  assert.doesNotMatch(s, /screenshot/i);
  assert.match(lookingText('screen'), /whole desktop/);
  assert.match(lookingText('Firefox'), /Firefox/);
}

// Tools are registered on createTools (names only — no real capture).
{
  const { createTools } = await import('../tools.mjs');
  const noop = async () => {};
  const { tools, liveWatch, nextTurn } = createTools({
    allowActions: () => false, ui: () => {}, ask: noop, openUrl: noop, onCommitments: noop,
    showList: noop, fmtWhen: String, commitmentsText: () => '', userName: 'Aakash',
  });
  const names = tools.map((t) => t.name);
  assert.ok(names.includes('watch_screen'));
  assert.ok(names.includes('stop_watching'));
  assert.equal(await tools.find((t) => t.name === 'stop_watching').execute({}), 'Not watching the screen.');
  liveWatch.start('front');
  assert.equal(liveWatch.on, true);
  assert.match(await tools.find((t) => t.name === 'stop_watching').execute({}), /Stopped watching/);
  assert.equal(liveWatch.on, false);
  liveWatch.start('browser');
  nextTurn();
  assert.equal(liveWatch.on, false, 'a new request clears leftover watch');
}

console.log('livewatch: ok');
