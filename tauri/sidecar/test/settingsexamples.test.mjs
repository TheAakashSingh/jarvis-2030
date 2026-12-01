// The copy-paste starter in docs/ (settings.classic.example.json) uses only real
// settings, so it can't drift from DEFAULTS in sidekick.mjs. Run: npm test
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { KEYS as BRAIN_KEYS } from '../secondbrain.mjs';

const src = (p) => readFileSync(fileURLToPath(new URL(p, import.meta.url)), 'utf8');

// sidekick.mjs runs at import, so DEFAULTS is read as text: its top-level keys, comments and nested objects dropped.
const side = src('../sidekick.mjs');
const start = side.indexOf('const DEFAULTS = {');
assert.ok(start >= 0, 'DEFAULTS is in sidekick.mjs');
const body = side.slice(start + 'const DEFAULTS = {'.length, side.indexOf('\n};', start))
  .replace(/\/\/[^\n]*/g, '')
  .replace(/\{[^{}]*\}/g, '{}')
  .replace(/'[^'\n]*'/g, "''");
const DEFAULT_KEYS = new Set([...body.matchAll(/(\w+)\s*:/g)].map((m) => m[1]));
for (const k of ['provider', 'allowActions', 'secondBrain', 'tts']) assert.ok(DEFAULT_KEYS.has(k), `the DEFAULTS reader finds ${k}`);
assert.ok(!DEFAULT_KEYS.has('code'), 'nested keys are not top-level ones');

const example = (name) => JSON.parse(src(`../../../docs/${name}`));
const classic = example('settings.classic.example.json');

for (const [name, c] of [['classic', classic]]) {
  for (const k of Object.keys(c)) assert.ok(DEFAULT_KEYS.has(k), `${name} example: ${k} is a real setting`);
  for (const k of Object.keys(c.secondBrain ?? {})) assert.ok(BRAIN_KEYS.includes(k), `${name} example: secondBrain.${k} is a real location`);
  assert.equal(typeof c.secondBrain?.root, 'string', `${name} example has a second brain root`);
  assert.equal(c.allowActions, false, `${name} example keeps actions off`);
}


// The README points to both.
const readme = src('../../../README.md');
assert.match(readme, /docs\/settings\.classic\.example\.json/);
console.log('settings examples tests: passed');
