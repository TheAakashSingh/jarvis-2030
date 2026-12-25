// Stages 2–5 as tools: the coding partner (review, project watch, dev servers), laptop care (health, clean-up,
// updates), files by meaning, routines, the activity timeline with undo, and the privacy switch.
// Anything that runs a project's code, deletes or changes something asks first (Allow), like every other tool.
import os from 'node:os';
import path from 'node:path';
import { z } from 'zod';
import { reviewText, serverCommands } from './devtools.mjs';
import { CLEANUPS, cleanupRun, cleanupScan, cleanupText, healthReport, updatesCheck } from './care.mjs';
import { FILE_INDEX, findFiles } from './filefind.mjs';
import { routineText } from './routines.mjs';
import { timelineText } from './timeline.mjs';
import { detectProjects, findProjectDir } from './devproject.mjs';

const HOME = os.homedir();
const ROOTS = (fileDir) => [fileDir && path.join(fileDir, 'projects'), path.join(HOME, 'Desktop', 'mine'), path.join(HOME, 'Desktop'), path.join(HOME, 'projects'), path.join(HOME, 'code'), path.join(HOME, 'src'), path.join(HOME, 'dev'), HOME].filter(Boolean);
const isPath = (p) => /^~|^[\\/]/.test(p);
const sleep = (ms, signal) => new Promise((r) => { const t = setTimeout(r, ms); signal?.addEventListener?.('abort', () => { clearTimeout(t); r(); }); });

/**
 * deps: { run, confirm, allowActions, actionsOff, userName, expand, fileDir, dataDir, embedder, more: () => ({
 *   projectWatch, servers, routines, timeline, setPrivacy, privacy, runSuite }), callTool(name, args, ctx), speak }
 */
export function createMoreTools(d) {
  const m = () => d.more?.() ?? {};
  const project = (p) => {
    const dir = findProjectDir(isPath(p) ? d.expand(p) : p, ROOTS(d.fileDir?.()));
    if (!dir) throw new Error(`Couldn't find a project called "${p}". Give its folder path.`);
    return dir;
  };
  const need = () => { if (!d.allowActions()) throw new Error(d.actionsOff); };
  const git = (dir, ...args) => d.run('git', ['-C', dir, ...args], { timeout: 20_000 });

  return [
    // ---------- B2: review before commit ----------
    {
      name: 'review_changes',
      description: `Review a code project's uncommitted changes before ${d.userName} commits: the diff, plus a scan for secrets, debug leftovers (console.log, dbg!, breakpoints), merge-conflict markers and new TODOs. Then point out real bugs and suggest a commit message. Read-only; never commits.`,
      parameters: z.object({ project: z.string().describe('Folder path or project name'), staged: z.boolean().optional().describe('Only what is staged (git add)') }),
      execute: async ({ project: p, staged = false }) => {
        const dir = project(p);
        const root = await git(dir, 'rev-parse', '--show-toplevel');
        if (root.err) throw new Error(`${dir} isn't a git repository.`);
        const top = root.stdout.trim();
        const [st, stat, diff, un] = await Promise.all([
          git(top, 'status', '--short', '--branch'),
          git(top, 'diff', staged ? '--cached' : 'HEAD', '--stat'),
          git(top, 'diff', staged ? '--cached' : 'HEAD', '--no-color', '-U2'),
          git(top, 'ls-files', '--others', '--exclude-standard'),
        ]);
        return reviewText({ dir: top, branch: st.stdout.split('\n')[0].replace(/^## /, ''), stat: stat.stdout, diff: diff.stdout, untracked: un.stdout.split('\n').filter(Boolean) });
      },
    },
    // ---------- B1: project watch ----------
    {
      name: 'watch_project',
      description: `Watch a code project and re-run its tests after every save; ${d.userName} is told only when something breaks or gets fixed. action "start" (asks first: it runs the project's code), "stop" (a project or "all"), "list".`,
      parameters: z.object({ action: z.enum(['start', 'stop', 'list']), project: z.string().optional(), which: z.string().optional().describe('Which test suite, for a repo with several') }),
      execute: async ({ action, project: p, which }, ctx) => {
        const pw = m().projectWatch;
        if (!pw) return 'Project watch isn\'t available here.';
        if (action === 'list') { const l = pw.list(); return l.length ? l.map((e) => `${e.name} (${e.dir})${e.last ? ` — last run ${e.last.verdict}: ${e.last.summary}` : ' — no run yet'}`).join('\n') : 'Not watching any project.'; }
        if (action === 'stop') return `Stopped watching ${pw.stop(p ? (isPath(p) ? d.expand(p) : p) : 'all')} project(s).`;
        need();
        if (!p) throw new Error('Say which project.');
        const dir = project(p);
        const all = detectProjects(dir);
        const w = String(which ?? '').toLowerCase();
        const pick = w ? all.find((x) => path.relative(dir, x.dir).toLowerCase().includes(w) || x.name.toLowerCase().includes(w)) : all[0];
        if (!pick) throw new Error(`No tests found in ${dir}.`);
        if (!(await d.confirm(`Watch ${path.basename(dir)} and run \`${pick.test.join(' ')}\` after every save? It runs the project's own code.`, ctx, { pattern: `run_tests:${pick.dir}` }))) throw new Error(`${d.userName} said no.`);
        pw.start(dir, path.basename(dir), pick);
        pw.runNow(dir);
        return `Watching ${dir}: tests (\`${pick.test.join(' ')}\`) run a few seconds after each save. I'll speak up only when something breaks or is fixed.`;
      },
    },
    // ---------- B4: dev servers ----------
    {
      name: 'dev_server',
      description: `Run a project's dev server in the background and read its logs ("start the frontend", "any errors in the server?"). action "start" (one of the project's own scripts, asks first), "logs" (last lines, optional grep), "stop" (id, name or "all"), "list". A server that crashes is reported.`,
      parameters: z.object({ action: z.enum(['start', 'stop', 'logs', 'list']), project: z.string().optional(), script: z.string().optional().describe('e.g. dev, start, preview'), id: z.string().optional(), grep: z.string().optional(), lines: z.number().optional() }),
      execute: async ({ action, project: p, script, id, grep, lines = 60 }, ctx) => {
        const sv = m().servers;
        if (!sv) return 'Dev servers aren\'t available here.';
        const listing = () => sv.list().map((s) => `${s.id}: ${s.name} \`${s.argv.join(' ')}\`${s.url ? ` at ${s.url}` : ''}, up ${Math.round((Date.now() - s.started) / 60_000)} min`).join('\n');
        if (action === 'list') return listing() || 'No dev servers running.';
        if (action === 'stop') return `Stopped ${sv.stop(id ?? p ?? 'all')} server(s).`;
        if (action === 'logs') {
          const target = id ?? p ?? sv.list()[0]?.id;
          const out = target ? sv.logs(target, Math.min(400, lines), grep) : null;
          return out == null ? `No such server. Running: ${listing() || 'none'}.` : out || '(no output yet)';
        }
        need();
        if (!p) throw new Error('Say which project.');
        const dir = project(p);
        const cmds = serverCommands(dir);
        if (!cmds.length) throw new Error(`${dir} has no dev or start script I recognise.`);
        const c = script ? cmds.find((x) => x.label === script || x.label.includes(script)) : cmds[0];
        if (!c) throw new Error(`No script "${script}". It has: ${cmds.map((x) => x.label).join(', ')}.`);
        if (!(await d.confirm(`Start \`${c.argv.join(' ')}\` in ${path.relative(HOME, dir)}?`, ctx, { pattern: `dev_server:${dir}` }))) throw new Error(`${d.userName} said no.`);
        const s = sv.start({ dir, name: path.basename(dir), label: c.label, argv: c.argv });
        await sleep(6000, ctx?.signal);
        return `Started ${s.id}: \`${c.argv.join(' ')}\`${s.url ? `, serving at ${s.url}` : ''}. First lines:\n${s.lines.slice(-15).join('\n') || '(nothing yet)'}`;
      },
    },
    // ---------- C1, C2: laptop care ----------
    {
      name: 'system_health',
      description: `The laptop's health ("why is it slow?", "is it overheating?"): load, memory and swap, temperatures, the busiest processes, disks, failed services, apps at login. Diagnose from it; offer fixes (closing a runaway app needs ${d.userName}'s yes).`,
      parameters: z.object({}),
      execute: async () => healthReport({ exec: async (c, a, o) => { const r = await d.run(c, a, o); return { ok: !r.err, out: r.stdout ?? '', err: r.stderr ?? '' }; } }),
    },
    {
      name: 'clean_up',
      description: `Free disk space. action "scan" shows what could go (trash, caches, Docker leftovers, big old downloads) and how much each frees; "run" with an id from the scan cleans that one, after ${d.userName}'s Allow. Big downloads are only listed, never deleted by this tool.`,
      parameters: z.object({ action: z.enum(['scan', 'run']), id: z.enum(Object.keys(CLEANUPS)).optional() }),
      timeoutMs: 12 * 60_000,
      execute: async ({ action, id }, ctx) => {
        if (action === 'scan') return cleanupText(await cleanupScan());
        need();
        if (!id) throw new Error('Say which clean-up (id from the scan).');
        if (!(await d.confirm(`Clean up: ${CLEANUPS[id].label}? This deletes it for good.`, ctx, { risky: true }))) throw new Error(`${d.userName} said no.`);
        return cleanupRun(id);
      },
    },
    {
      name: 'check_updates',
      description: 'Which software updates are waiting (apt, with security ones counted; snap; flatpak). Installing them needs the admin password, so suggest the Software Updater or a terminal.',
      parameters: z.object({}),
      timeoutMs: 60_000,
      execute: async () => updatesCheck(),
    },
    // ---------- C3: files by meaning ----------
    {
      name: 'find_file',
      description: `Find ${d.userName}'s files by what they're about, not their exact name ("the insurance PDF from last month", "my resume", "that screenshot of the error"): Documents, Downloads, Desktop, Pictures, Music, Videos, indexed in the background (PDF and text contents too).`,
      parameters: z.object({ query: z.string() }),
      execute: async ({ query }) => findFiles(query, { embedder: d.embedder(), indexFile: FILE_INDEX(d.dataDir) }),
    },
    // ---------- A3: routines ----------
    {
      name: 'routine',
      description: `Named routines: one phrase runs many steps ("start work", "wrap up", "movie time"). action "save" (name, steps, about), "run", "list", "delete". Steps, in order, each one of: {open: "app, folder, file or URL"}, {run: "shell command"}, {system: {action, value}} (as the system tool), {say: "words"}, {wait: seconds}. Every step goes through the usual tool and its safety checks.`,
      parameters: z.object({
        action: z.enum(['save', 'run', 'list', 'delete']), name: z.string().optional(), about: z.string().optional(),
        steps: z.array(z.object({ open: z.string().optional(), run: z.string().optional(), system: z.object({ action: z.string(), value: z.union([z.number(), z.string()]).optional() }).optional(), say: z.string().optional(), wait: z.number().optional() })).optional(),
      }),
      timeoutMs: 10 * 60_000,
      execute: async ({ action, name, about, steps }, ctx) => {
        const rt = m().routines;
        if (!rt) return 'Routines aren\'t available here.';
        if (action === 'list') { const l = await rt.list(); return l.length ? l.map(routineText).join('\n') : 'No routines yet. Make one, e.g. "when I say start work, open VS Code, my project and YouTube Music".'; }
        if (!name) throw new Error('Say which routine.');
        if (action === 'save') { const r = await rt.save(name, (steps ?? []).map((s) => Object.fromEntries(Object.entries(s).filter(([, v]) => v != null))), about); return `Saved:\n${routineText(r)}`; }
        if (action === 'delete') return (await rt.remove(name)) ? `Deleted the routine "${name}".` : `No routine called "${name}".`;
        const r = await rt.get(name);
        if (!r) throw new Error(`No routine called "${name}". Ask me to list them.`);
        const done = [];
        for (const [i, s] of r.steps.entries()) {
          if (ctx?.signal?.aborted) break;
          try {
            if (s.wait != null) await sleep(Number(s.wait) * 1000, ctx?.signal);
            else if (s.say != null) d.speak?.(s.say);
            else if (s.open != null) await d.callTool('open', { target: s.open }, ctx);
            else if (s.run != null) await d.callTool('run_command', { command: s.run }, ctx);
            else if (s.system != null) await d.callTool('system', s.system, ctx);
            done.push(`${i + 1} ok`);
          } catch (e) { done.push(`${i + 1} failed: ${String(e?.message ?? e).slice(0, 120)}`); }
        }
        return `Ran "${r.name}": ${done.join('; ')}.`;
      },
    },
    // ---------- F1: timeline and undo ----------
    {
      name: 'timeline',
      description: `What you (Jarvis) did that changed something: files written, commands run, apps clicked, settings changed, with times and whether it came from the phone. action "recent" (count), or "undo" a file you wrote (the newest, or one by path): it restores the old file, or removes one you created. Undo asks first.`,
      parameters: z.object({ action: z.enum(['recent', 'undo']), count: z.number().optional(), path: z.string().optional() }),
      execute: async ({ action, count = 25, path: p }, ctx) => {
        const tl = m().timeline;
        if (!tl) return 'The timeline isn\'t available here.';
        if (action === 'recent') { const l = await tl.recent(Math.min(200, count)); return l.length ? timelineText(l) : 'Nothing recorded yet.'; }
        need();
        if (!(await d.confirm(`Undo my change to ${p ?? 'the file I wrote last'}?`, ctx))) throw new Error(`${d.userName} said no.`);
        return tl.undo(p ? d.expand(p) : null);
      },
    },
    // ---------- F2: privacy ----------
    {
      name: 'privacy',
      description: `The privacy switch: on = you stop listening (voice off) and won't look at the screen until ${d.userName} turns it off. Use it when they say "privacy mode", "stop listening", "don't look".`,
      parameters: z.object({ on: z.boolean() }),
      execute: async ({ on }) => { m().setPrivacy?.(on); return on ? 'Privacy on: not listening, not looking at the screen.' : 'Privacy off: listening and screen are back.'; },
    },
  ];
}
