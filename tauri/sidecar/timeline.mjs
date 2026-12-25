// The activity timeline (Stage 5): everything Jarvis did that changed something (files written, commands run, apps
// clicked, settings changed), newest last, in DATA_DIR/timeline.jsonl. File writes keep the old version in
// DATA_DIR/undo/ so they can be undone. Read-only tools aren't recorded.
import fs from 'node:fs/promises';
import path from 'node:path';

export const CHANGES = new Set(['write_file', 'run_command', 'act_in_app', 'system', 'open', 'clean_up', 'install_updates', 'start_server', 'stop_server', 'run_routine', 'draw', 'send_email', 'create_meeting', 'create_doc', 'schedule_job', 'install_skill', 'kill_process']);
const KEEP = 1500, UNDO_KEEP = 200;

const short = (name, args = {}) => {
  const a = args ?? {};
  if (name === 'write_file') return `wrote ${a.path}`;
  if (name === 'run_command') return `ran \`${String(a.command ?? '').slice(0, 120)}\``;
  if (name === 'open') return `opened ${a.target}`;
  if (name === 'system') return `system: ${a.action}${a.value != null ? ` ${a.value}` : ''}`;
  if (name === 'act_in_app') return `worked in ${a.target ?? a.app ?? 'an app'} (${(a.steps ?? []).length} steps)`;
  return `${name.replace(/_/g, ' ')} ${JSON.stringify(a).slice(0, 100)}`;
};

export function createTimeline({ dir, now = () => Date.now() }) {
  const file = path.join(dir, 'timeline.jsonl'), undoDir = path.join(dir, 'undo');
  let n = 0;
  async function add(entry) {
    await fs.mkdir(dir, { recursive: true });
    await fs.appendFile(file, `${JSON.stringify({ at: now(), ...entry })}\n`);
    if (++n % 50 === 0) await trim();
  }
  async function trim() {
    const lines = (await fs.readFile(file, 'utf8').catch(() => '')).split('\n').filter(Boolean);
    if (lines.length > KEEP) await fs.writeFile(file, `${lines.slice(-KEEP).join('\n')}\n`);
    const backups = (await fs.readdir(undoDir).catch(() => [])).sort();
    for (const b of backups.slice(0, Math.max(0, backups.length - UNDO_KEEP))) await fs.rm(path.join(undoDir, b), { force: true });
  }
  return {
    /** A tool call that finished. */
    tool(name, args, { ok = true, via = 'chat' } = {}) { if (CHANGES.has(name)) return add({ kind: 'tool', name, what: short(name, args), ok, via }).catch(() => {}); return null; },
    note: (what, extra = {}) => add({ kind: 'note', what, ...extra }).catch(() => {}),
    /** Before overwriting a file: keep the old one (or remember it didn't exist). → backup id */
    async beforeWrite(p) {
      await fs.mkdir(undoDir, { recursive: true });
      const id = `${now()}-${path.basename(p).replace(/[^\w.-]/g, '_').slice(0, 60)}`;
      const existed = await fs.copyFile(p, path.join(undoDir, id)).then(() => true, () => false);
      await add({ kind: 'write', path: p, undo: id, existed });
      return id;
    },
    async recent(count = 30) {
      const lines = (await fs.readFile(file, 'utf8').catch(() => '')).split('\n').filter(Boolean).slice(-count);
      return lines.map((l) => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
    },
    /** Undo a file write (the newest, or the one for this path): restore the old file, or remove a new one. */
    async undo(target = null) {
      const all = (await this.recent(KEEP)).filter((e) => e.kind === 'write' && !e.undone);
      const e = target ? all.reverse().find((x) => x.path === target || x.path.endsWith(target)) : all.at(-1);
      if (!e) return target ? `No change to ${target} I can undo.` : 'Nothing I changed can be undone.';
      if (e.existed) await fs.copyFile(path.join(undoDir, e.undo), e.path);
      else await fs.rm(e.path, { force: true });
      await add({ kind: 'note', what: `undid the change to ${e.path}`, undone: e.undo });
      const lines = (await fs.readFile(file, 'utf8')).split('\n').filter(Boolean).map((l) => { try { const j = JSON.parse(l); if (j.undo === e.undo) j.undone = true; return JSON.stringify(j); } catch { return l; } });
      await fs.writeFile(file, `${lines.join('\n')}\n`);
      return e.existed ? `Restored ${e.path} to how it was before ${new Date(e.at).toLocaleString()}.` : `Removed ${e.path}, which I had created.`;
    },
  };
}
export const timelineText = (items) => items.map((e) => `${new Date(e.at).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })} ${e.kind === 'write' ? `wrote ${e.path}${e.undone ? ' (undone)' : ''}` : e.what}${e.ok === false ? ' (failed)' : ''}${e.via === 'phone' ? ' [from the phone]' : ''}`).join('\n');
