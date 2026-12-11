// Is the user at this computer? 'here' or 'away': away when the screen is locked or nothing was touched for a while.
// GNOME (Wayland or X11) through its idle monitor and screensaver over D-Bus; KDE and others through the
// freedesktop screensaver; X11 through xprintidle. When none answer, they're taken to be here (never wrongly away).
// Jarvis talks out loud when they're here and messages the phone when they're away.
import { execFile } from 'node:child_process';

export const AWAY_AFTER_MS = 5 * 60_000;
const POLL_MS = 20_000;

const run = (cmd, args) => new Promise((resolve) => {
  execFile(cmd, args, { timeout: 3000 }, (err, stdout) => resolve(err ? null : String(stdout)));
});

/** Milliseconds since the last key or pointer move, or null when no idle monitor answers. */
export async function idleMs({ exec = run } = {}) {
  const g = await exec('gdbus', ['call', '--session', '--dest', 'org.gnome.Mutter.IdleMonitor', '--object-path', '/org/gnome/Mutter/IdleMonitor/Core', '--method', 'org.gnome.Mutter.IdleMonitor.GetIdletime']);
  const m = g && /\(uint64 (\d+),\)/.exec(g);
  if (m) return Number(m[1]);
  const x = await exec('xprintidle', []);
  if (x && /^\d+\s*$/.test(x)) return Number(x);
  return null;
}

/** Whether the screen is locked, or null when it can't be told. */
export async function locked({ exec = run } = {}) {
  for (const [dest, pathName, iface] of [
    ['org.gnome.ScreenSaver', '/org/gnome/ScreenSaver', 'org.gnome.ScreenSaver'],
    ['org.freedesktop.ScreenSaver', '/ScreenSaver', 'org.freedesktop.ScreenSaver'],
  ]) {
    const out = await exec('gdbus', ['call', '--session', '--dest', dest, '--object-path', pathName, '--method', `${iface}.GetActive`]);
    if (out && /\((true|false),\)/.test(out)) return out.includes('true');
  }
  return null;
}

/** 'away' or 'here' from what the probes said. */
export function judge({ idle, isLocked }, awayAfter = AWAY_AFTER_MS) {
  if (isLocked) return 'away';
  if (idle != null && idle >= awayAfter) return 'away';
  return 'here';
}

/** Watches presence and says when it changes: onAway(), onBack(awayForMs). */
export function createPresence({ exec = run, now = () => Date.now(), awayAfter = AWAY_AFTER_MS, onAway = () => {}, onBack = () => {}, log = () => {} } = {}) {
  let state = 'here', since = now(), timer = null;
  async function check() {
    const [idle, isLocked] = await Promise.all([idleMs({ exec }), locked({ exec })]);
    const next = judge({ idle, isLocked }, awayAfter);
    if (next !== state) {
      const was = since;
      state = next; since = now();
      log('presence', { state, idle, locked: isLocked });
      if (state === 'away') onAway(); else onBack(since - was);
    }
    return state;
  }
  return {
    check,
    start() { if (!timer) { timer = setInterval(() => check().catch(() => {}), POLL_MS); timer.unref?.(); check().catch(() => {}); } },
    stop() { clearInterval(timer); timer = null; },
    get state() { return state; },
    get away() { return state === 'away'; },
    get since() { return since; },
  };
}
