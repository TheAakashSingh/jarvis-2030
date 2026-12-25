import assert from 'node:assert/strict';
import { instantOnPartial, matchInstant } from '../instant.mjs';

assert.equal(matchInstant('scroll down').kind, 'scroll');
assert.equal(matchInstant('scroll down').direction, 'down');
assert.equal(matchInstant('please scroll up a bit').amount, 2);
assert.equal(matchInstant('page down').amount, 10);
assert.equal(matchInstant('next tab').key, 'ctrl+tab');
assert.equal(matchInstant('previous tab').key, 'ctrl+shift+tab');
assert.equal(matchInstant('zoom in').key, 'ctrl+equal');
assert.equal(matchInstant('reload').key, 'ctrl+r');
assert.equal(matchInstant('go back').key, 'alt+left');
assert.equal(matchInstant('find').key, 'ctrl+f');
assert.equal(matchInstant('pause that').key, 'k');
assert.equal(matchInstant('open chrome').target, 'chrome');
assert.equal(matchInstant('open YouTube').kind, 'open');
assert.equal(matchInstant('move the mouse to the center').kind, 'move');
assert.equal(matchInstant('click').kind, 'click');
assert.equal(matchInstant('double click').count, 2);
assert.equal(matchInstant('right click').button, 3);
assert.equal(matchInstant('press enter').key, 'Return');
assert.equal(matchInstant('type hello').text, 'hello');
assert.equal(matchInstant('type a reply to Anna'), null, 'a typed sentence stays with the planner');
assert.equal(matchInstant('again', { kind: 'scroll', direction: 'down', amount: 3, at: Date.now() }).kind, 'scroll');
assert.equal(matchInstant('again'), null, 'again without a recent scroll is not instant');
assert.equal(matchInstant('scroll down and click play'), null, 'a longer task stays with the planner');
assert.equal(matchInstant('open chrome and search youtube'), null);
assert.equal(matchInstant('play spa music'), null, 'play with a title is a task, not a media key');
assert.equal(instantOnPartial('open chrome'), null, 'open waits so a longer sentence can follow');
assert.equal(instantOnPartial('click'), null, 'click waits so "click Settings" can follow');
assert.equal(instantOnPartial('scroll down').kind, 'scroll');
assert.equal(matchInstant('hey jarvis scroll down please').kind, 'scroll');

// 23 Dec, from the log: 'There's no app called "a chrome right now"'.
assert.equal(matchInstant('open a chrome right now').target, 'chrome');
assert.equal(matchInstant('Open up the Chrome browser for me please.').target, 'Chrome');
assert.equal(matchInstant('open whatsapp now').target, 'whatsapp');
const search = (t) => { const m = matchInstant(t); return m?.kind === 'search' ? [m.site, m.query] : m; };
assert.deepEqual(search('search youtube for spa music'), ['youtube', 'spa music']);
assert.deepEqual(search('search for flights to mumbai on google'), ['google', 'flights to mumbai']);
assert.deepEqual(search('open youtube and search for arijit singh songs'), ['youtube', 'arijit singh songs']);
assert.deepEqual(search('Open Chrome and search best laptops for coding.'), ['google', 'best laptops for coding']);
assert.deepEqual(search('google weather in noida'), ['google', 'weather in noida']);
assert.equal(matchInstant('google drive'), null);
assert.equal(matchInstant('search my files for the invoice'), null, 'their files are not the web');
assert.equal(matchInstant('open youtube and search for spa music and play the first one'), null, 'a longer job goes to the planner');

// 25 Dec: "click the first video" took 13 seconds of model and then hung; "open first video" looked for an app.
const nth = (t) => { const m = matchInstant(t); return m?.kind === 'nth' ? [m.what, m.n] : m?.kind ?? null; };
assert.deepEqual(nth('click the first video.'), ['video', 1]);
assert.deepEqual(nth('Open first video'), ['video', 1]);
assert.deepEqual(nth('click on the second result'), ['item', 2]);
assert.deepEqual(nth('play the last one'), ['item', -1]);
assert.deepEqual(nth('open the 3rd link please'), ['link', 3]);
assert.equal(nth('click the first name field and type my name'), null, 'a longer job goes to the model');
assert.deepEqual([matchInstant('play arijit singh songs on youtube').kind, matchInstant('play arijit singh songs on youtube').query], ['play', 'arijit singh songs']);
assert.equal(matchInstant('play the next one on youtube'), null);

const { isQuick, quickSystem } = await import('../quick.mjs');
for (const t of ['click the sign in button', 'open the settings page and turn on dark mode', 'go to the next page']) assert.ok(isQuick(t), t);
for (const t of ['remind me to call mum', 'write an email to Ravi', 'explain what is on my screen', 'fix the failing test', '(Reminder due)', 'how are you']) assert.ok(!isQuick(t), t);
assert.ok(isQuick('the blue one', { browsing: true }));
assert.ok(quickSystem({ name: 'J', user: 'A', voice: true }).length < 3200, 'short on purpose: that is what makes it quick');

console.log('instant: ok');
