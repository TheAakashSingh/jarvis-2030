// Graduated Allow trust. Run: npm test
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'jarvis-trust-test-'));
process.env.HOME = TMP; process.env.USERPROFILE = TMP; delete process.env.JARVIS_DATA_DIR;
process.on('exit', () => fs.rmSync(TMP, { recursive: true, force: true }));

const T = await import('../trust.mjs');
const { DIR, flushWrites } = await import('../store.mjs');
assert.ok(DIR.startsWith(TMP));

T.resetTrustCache();
assert.equal(T.allows('run_command:ls'), false);
assert.equal(T.trustedCount(), 0);

await T.record('run_command:ls', true);
await T.record('run_command:ls', true);
assert.equal(T.allows('run_command:ls'), false, 'two Allows are not enough');
await T.record('run_command:ls', true);
assert.equal(T.allows('run_command:ls'), true, 'three Allows unlock auto');
assert.equal(T.trustedCount(), 1);

await T.record('run_command:ls', false);
assert.equal(T.allows('run_command:ls'), false, 'Deny resets trust');
assert.equal(T.trustedCount(), 0);

await T.deny('duty:commitment:c1');
assert.equal(T.denied('duty:commitment:c1'), true);
assert.equal(T.allows('duty:commitment:c1'), false);
await T.record('duty:commitment:c1', true);
assert.equal(T.denied('duty:commitment:c1'), true, 'Allow does not clear a Never');
await T.clearDeny('duty:commitment:c1');
assert.equal(T.denied('duty:commitment:c1'), false);

assert.equal(T.isAlwaysAsk('Click Delete? It could delete, pay, send or sign out.'), true);
assert.equal(T.isAlwaysAsk('Overwrite ~/notes.txt?'), true);
assert.equal(T.isAlwaysAsk('Run `ls`?'), false);

await flushWrites();
assert.ok(fs.existsSync(path.join(DIR, 'trust.json')));
console.log('trust ok');
