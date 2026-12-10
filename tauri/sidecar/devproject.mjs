// Developer mode: find how a project is tested, run it, and boil the output down to what failed.
// detectProjects(dir) → candidates { dir, kind, name, test: [bin, ...args] }, best first (the folder itself, then up to
// two levels down, for monorepos). summarizeTests(output) → { passed, failed, failures, verdict } for the common runners.
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';

const SKIP_DIRS = new Set(['node_modules', '.git', 'target', 'dist', 'build', '.venv', 'venv', '__pycache__', '.next', '.cache', 'vendor', 'coverage']);
const readJson = (f) => { try { return JSON.parse(readFileSync(f, 'utf8')); } catch { return null; } };
const has = (dir, f) => existsSync(path.join(dir, f));

/** The test command for one folder, or null. */
export function detectProject(dir) {
  const pkg = has(dir, 'package.json') ? readJson(path.join(dir, 'package.json')) : null;
  if (pkg?.scripts?.test && !/no test specified/.test(pkg.scripts.test)) {
    const pm = has(dir, 'pnpm-lock.yaml') ? 'pnpm' : has(dir, 'yarn.lock') ? 'yarn' : has(dir, 'bun.lockb') || has(dir, 'bun.lock') ? 'bun' : 'npm';
    return { dir, kind: 'node', name: pkg.name || path.basename(dir), test: pm === 'yarn' ? ['yarn', 'test'] : [pm, 'test'], install: !has(dir, 'node_modules') ? [pm, 'install'] : null };
  }
  if (has(dir, 'Cargo.toml')) return { dir, kind: 'rust', name: path.basename(dir), test: ['cargo', 'test', '--quiet'] };
  if (has(dir, 'go.mod')) return { dir, kind: 'go', name: path.basename(dir), test: ['go', 'test', './...'] };
  if (has(dir, 'pyproject.toml') || has(dir, 'pytest.ini') || has(dir, 'setup.cfg') || has(dir, 'tox.ini') || (has(dir, 'tests') && readdirSafe(dir).some((f) => f.endsWith('.py')))) {
    const py = has(dir, '.venv/bin/python') ? path.join(dir, '.venv/bin/python') : has(dir, 'venv/bin/python') ? path.join(dir, 'venv/bin/python') : 'python3';
    return { dir, kind: 'python', name: path.basename(dir), test: [py, '-m', 'pytest', '-q'] };
  }
  if (has(dir, 'deno.json') || has(dir, 'deno.jsonc')) return { dir, kind: 'deno', name: path.basename(dir), test: ['deno', 'test'] };
  if (has(dir, 'Makefile') && /^test:/m.test(safeRead(path.join(dir, 'Makefile')))) return { dir, kind: 'make', name: path.basename(dir), test: ['make', 'test'] };
  return null;
}
const readdirSafe = (d) => { try { return readdirSync(d); } catch { return []; } };
const safeRead = (f) => { try { return readFileSync(f, 'utf8'); } catch { return ''; } };

/** This folder's tests, then its subfolders' (three levels), for repos that keep code in tauri/sidecar, apps/web, … */
export function detectProjects(root, { depth = 3 } = {}) {
  const out = [];
  const walk = (dir, d) => {
    const p = detectProject(dir);
    if (p) out.push(p);
    if (d >= depth) return;
    for (const n of readdirSafe(dir).sort()) {
      if (n.startsWith('.') || SKIP_DIRS.has(n)) continue;
      const sub = path.join(dir, n);
      try { if (statSync(sub).isDirectory()) walk(sub, d + 1); } catch { /* unreadable */ }
    }
  };
  walk(root, 0);
  return out;
}

/** A project by path, or by name in the usual places (the folders given, then one level inside them). */
export function findProjectDir(want, roots) {
  const w = String(want ?? '').trim();
  if (!w) return null;
  if (path.isAbsolute(w)) return existsSync(w) ? w : null;
  const low = w.toLowerCase();
  for (const r of roots) {
    if (!existsSync(r)) continue;
    const direct = path.join(r, w);
    if (existsSync(direct)) return direct;
    const hit = readdirSafe(r).find((n) => n.toLowerCase() === low) ?? readdirSafe(r).find((n) => n.toLowerCase().includes(low));
    if (hit) return path.join(r, hit);
  }
  return null;
}

const num = (s) => (s == null ? null : Number(String(s).replace(/,/g, '')));
/**
 * The verdict from a test run's output and exit code: { verdict: 'passed' | 'failed' | 'error', passed, failed,
 * failures: [names], summary }. Knows jest/vitest, mocha, node:test, pytest, cargo, go; else goes by the exit code.
 */
export function summarizeTests(output, exitCode) {
  const o = String(output ?? '');
  let passed = null, failed = null, m;
  if ((m = /Tests?:\s+(?:(\d+) failed,\s*)?(?:\d+ skipped,\s*)?(?:(\d+) passed)?/i.exec(o)) && (m[1] || m[2])) { failed = num(m[1]) ?? 0; passed = num(m[2]) ?? 0; } // jest, vitest
  else if ((m = /=+ (?:(\d+) failed)?(?:, )?(?:(\d+) passed)?.* in [\d.]+s/.exec(o)) && (m[1] || m[2])) { failed = num(m[1]) ?? 0; passed = num(m[2]) ?? 0; } // pytest
  else if ([...o.matchAll(/test result: \w+\. (\d+) passed; (\d+) failed/g)].length) { // cargo (one line per crate)
    passed = 0; failed = 0;
    for (const r of o.matchAll(/test result: \w+\. (\d+) passed; (\d+) failed/g)) { passed += num(r[1]); failed += num(r[2]); }
  } else if ((m = /# pass (\d+)[\s\S]*?# fail (\d+)/.exec(o))) { passed = num(m[1]); failed = num(m[2]); } // node:test
  else if ((m = /(\d+) passing[\s\S]*?(?:(\d+) failing)?/.exec(o)) && m[1]) { passed = num(m[1]); failed = num(m[2]) ?? 0; } // mocha
  const failures = new Set();
  for (const r of o.matchAll(/^(?:FAILED|FAIL|✕|✗|×|not ok \d+ -|--- FAIL:)\s+(.{3,160})$/gm)) failures.add(r[1].trim());
  for (const r of o.matchAll(/^test (\S+) \.\.\. FAILED$/gm)) failures.add(r[1]);
  for (const r of o.matchAll(/^(\S+\.test\.m?[jt]s) failed$/gm)) failures.add(r[1]);
  if (failed == null && failures.size) failed = failures.size;
  const verdict = exitCode === 0 && !failed ? 'passed' : failed ? 'failed' : exitCode === 0 ? 'passed' : 'error';
  const counts = passed != null || failed != null ? `${passed ?? '?'} passed, ${failed ?? 0} failed` : verdict === 'passed' ? 'all passed' : `exit code ${exitCode}`;
  return { verdict, passed, failed, failures: [...failures].slice(0, 20), summary: counts };
}

/** The part of a long output worth reading: the end, where failures and the summary land. */
export function failureTail(output, max = 6000) {
  const o = String(output ?? '');
  return o.length <= max ? o : `…${o.slice(-max)}`;
}
