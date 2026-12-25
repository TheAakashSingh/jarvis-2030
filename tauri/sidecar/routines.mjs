// Routines (Stage 3): one phrase, many steps — "start work" opens the editor, the project, the browser tabs and
// music; "wrap up" closes things out. Saved in DATA_DIR/routines.json. Each step runs through the ordinary tools
// (open, run_command, system), so every safety check and Allow still applies.
import fs from 'node:fs/promises';
import path from 'node:path';

export const STEP_KINDS = ['open', 'run', 'system', 'say', 'wait'];
const norm = (n) => String(n ?? '').trim().toLowerCase().replace(/\s+/g, ' ');

/** A step as the tool gives it → a clean step, or an error message. */
export function checkStep(s) {
  if (!s || typeof s !== 'object') return 'a step must be an object';
  const kind = STEP_KINDS.find((k) => s[k] != null);
  if (!kind) return `each step is one of: ${STEP_KINDS.map((k) => `{${k}: …}`).join(', ')}`;
  if (kind === 'wait') { const n = Number(s.wait); return n > 0 && n <= 60 ? null : 'wait is 1 to 60 seconds'; }
  if (kind === 'system' && typeof s.system !== 'object') return 'system steps are {system: {action, value}}';
  return null;
}

export function createRoutines({ file }) {
  let all = null;
  const load = async () => { if (all) return all; try { all = JSON.parse(await fs.readFile(file, 'utf8')); } catch { all = {}; } return all; };
  const save = async () => { await fs.mkdir(path.dirname(file), { recursive: true }); await fs.writeFile(file, JSON.stringify(all, null, 2)); };
  return {
    async save(name, steps, about = '') {
      await load();
      if (!norm(name)) throw new Error('A routine needs a name.');
      if (!Array.isArray(steps) || !steps.length || steps.length > 30) throw new Error('A routine has 1 to 30 steps.');
      for (const [i, s] of steps.entries()) { const bad = checkStep(s); if (bad) throw new Error(`Step ${i + 1}: ${bad}.`); }
      all[norm(name)] = { name: String(name).trim(), about: String(about).slice(0, 200), steps, saved: Date.now() };
      await save();
      return all[norm(name)];
    },
    async get(name) {
      await load();
      const n = norm(name);
      return all[n] ?? Object.values(all).find((r) => norm(r.name).includes(n) || n.includes(norm(r.name))) ?? null;
    },
    async remove(name) { await load(); const r = await this.get(name); if (!r) return false; delete all[norm(r.name)]; await save(); return true; },
    async list() { await load(); return Object.values(all); },
  };
}

/** A routine as one line per step. */
export const routineText = (r) => `${r.name}${r.about ? ` — ${r.about}` : ''}:\n${r.steps.map((s, i) => `  ${i + 1}. ${Object.entries(s).map(([k, v]) => `${k} ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' ')}`).join('\n')}`;
