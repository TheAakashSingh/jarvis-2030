// Developer mode: finding a project's tests and reading their results. Run: npm test
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { detectProject, detectProjects, failureTail, findProjectDir, summarizeTests } from '../devproject.mjs';

const root = fs.mkdtempSync(path.join(os.tmpdir(), 'devproject-'));
const mk = (rel, files) => { const d = path.join(root, rel); fs.mkdirSync(d, { recursive: true }); for (const [f, t] of Object.entries(files)) { fs.mkdirSync(path.dirname(path.join(d, f)), { recursive: true }); fs.writeFileSync(path.join(d, f), t); } return d; };

const web = mk('shop', { 'package.json': JSON.stringify({ name: 'shop', scripts: { test: 'vitest run' } }), 'pnpm-lock.yaml': '' });
assert.deepEqual(detectProject(web).test, ['pnpm', 'test']);
assert.deepEqual(detectProject(web).install, ['pnpm', 'install'], 'no node_modules yet');
assert.equal(detectProject(mk('empty-node', { 'package.json': JSON.stringify({ scripts: { test: 'echo "Error: no test specified" && exit 1' } }) })), null, "npm init's placeholder isn't a test");
assert.equal(detectProject(mk('rs', { 'Cargo.toml': '' })).kind, 'rust');
assert.deepEqual(detectProject(mk('py', { 'pyproject.toml': '', '.venv/bin/python': '' })).test.slice(1), ['-m', 'pytest', '-q']);
assert.equal(detectProject(mk('mk', { Makefile: 'build:\n\tcc x.c\ntest:\n\t./t.sh\n' })).kind, 'make');
assert.equal(detectProject(mk('mk2', { Makefile: 'build:\n\tcc x.c\n' })), null);

const mono = mk('mono', { 'README.md': '' });
mk('mono/apps/api', { 'go.mod': '' });
mk('mono/apps/web/node_modules/x', { 'package.json': JSON.stringify({ scripts: { test: 'jest' } }) });
mk('mono/apps/web', { 'package.json': JSON.stringify({ name: 'web', scripts: { test: 'jest' } }) });
assert.deepEqual(detectProjects(mono).map((p) => path.relative(mono, p.dir)), ['apps/api', 'apps/web'], 'subfolders, node_modules skipped');

assert.equal(findProjectDir('SHOP', [root]), web, 'by name, any case');
assert.equal(findProjectDir('sho', [root]), web, 'by part of the name');
assert.equal(findProjectDir(web, []), web, 'by path');
assert.equal(findProjectDir('nothing-here', [root]), null);
fs.rmSync(root, { recursive: true, force: true });

// Reading results
assert.deepEqual(summarizeTests('Tests:       2 failed, 10 passed, 12 total', 1), { verdict: 'failed', passed: 10, failed: 2, failures: [], summary: '10 passed, 2 failed' });
assert.equal(summarizeTests('Tests:  5 passed, 5 total', 0).verdict, 'passed');
const py = summarizeTests('FAILED tests/test_cart.py::test_total - AssertionError\n==== 1 failed, 7 passed in 0.42s ====', 1);
assert.deepEqual([py.passed, py.failed, py.failures], [7, 1, ['tests/test_cart.py::test_total - AssertionError']]);
const rs = summarizeTests('test api::login ... FAILED\ntest result: FAILED. 4 passed; 1 failed; 0 ignored\ntest result: ok. 3 passed; 0 failed;', 101);
assert.deepEqual([rs.passed, rs.failed, rs.failures], [7, 1, ['api::login']]);
assert.equal(summarizeTests('--- FAIL: TestSum (0.00s)\nFAIL', 1).failed, 1, 'go');
assert.deepEqual(summarizeTests('skipallow.test.mjs failed', 1).failures, ['skipallow.test.mjs'], 'this repo\'s runner');
assert.equal(summarizeTests('whatever', 0).summary, 'all passed');
assert.equal(summarizeTests('segfault', 139).verdict, 'error');
assert.equal(failureTail('x'.repeat(10), 5), '…xxxxx');

console.log('devproject tests: passed');
