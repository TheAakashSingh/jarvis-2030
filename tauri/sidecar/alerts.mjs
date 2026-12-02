// Proactive alerts: meeting soon, a watched command's failure, low battery, low disk. Each one has an on/off
// switch and quiet hours. Alerts are spoken through the speaker the caller passes in; this module only decides
// when to fire and what to say.
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import fs from 'node:fs/promises';
import os from 'node:os';

const execFileAsync = promisify(execFile);

export const ALERT_KINDS = [
  { id: 'meeting', label: 'Meeting soon', hint: 'Speak up about 10 minutes before a Google Calendar event.' },
  { id: 'command', label: 'Command failed', hint: 'Speak when a watched shell command exits with an error.' },
  { id: 'battery', label: 'Low battery', hint: 'Speak when the battery drops below 20% while unplugged.' },
  { id: 'disk', label: 'Low disk', hint: 'Speak when free space on the home disk drops below 5 GB.' },
];

export const DEFAULT_ALERTS = {
  meeting: true,
  command: true,
  battery: true,
  disk: true,
  quietStart: 22, // local hour, inclusive
  quietEnd: 8, // local hour, exclusive (wraps past midnight)
  dnd: false,
};

/** True when quiet hours or do-not-disturb should silence alerts. Quiet wraps past midnight. */
export function inQuietHours({ quietStart = 22, quietEnd = 8, dnd = false, now = new Date() } = {}) {
  if (dnd) return true;
  const h = now.getHours();
  if (quietStart === quietEnd) return false;
  if (quietStart < quietEnd) return h >= quietStart && h < quietEnd;
  return h >= quietStart || h < quietEnd;
}

export function meetingSoonText(events, { withinMs = 10 * 60_000, now = Date.now() } = {}) {
  const soon = (events ?? []).filter((e) => {
    const t = Date.parse(e.start);
    return Number.isFinite(t) && t >= now && t - now <= withinMs;
  });
  if (!soon.length) return null;
  const e = soon.sort((a, b) => Date.parse(a.start) - Date.parse(b.start))[0];
  const mins = Math.max(1, Math.round((Date.parse(e.start) - now) / 60_000));
  const name = e.title || e.summary || 'Untitled';
  return `Your meeting "${name}" starts in about ${mins} minute${mins === 1 ? '' : 's'}.`;
}

export function batteryText(info) {
  if (!info || info.percent == null) return null;
  if (info.charging) return null;
  if (info.percent > 20) return null;
  return `Battery is at ${Math.round(info.percent)} percent and unplugged.`;
}

export function diskText(info) {
  if (!info || info.freeBytes == null) return null;
  const gb = info.freeBytes / (1024 ** 3);
  if (gb >= 5) return null;
  return `Only ${gb < 1 ? `${Math.round(gb * 10) / 10}` : Math.round(gb)} GB free on the home disk.`;
}

export function commandFailText({ title, code } = {}) {
  if (code == null || code === 0) return null;
  return `The watched command${title ? ` "${title}"` : ''} failed (exit ${code}).`;
}

/** Read battery via upower (Linux). Returns { percent, charging } or null. */
export async function readBattery(exec = execFileAsync) {
  try {
    const { stdout: devices } = await exec('upower', ['-e'], { timeout: 5000 });
    const bat = String(devices).split('\n').map((s) => s.trim()).find((s) => /battery/i.test(s));
    if (!bat) return null;
    const { stdout } = await exec('upower', ['-i', bat], { timeout: 5000 });
    const percent = Number((/percentage:\s*([\d.]+)/i.exec(stdout) || [])[1]);
    const state = (/state:\s*(\S+)/i.exec(stdout) || [])[1] || '';
    if (!Number.isFinite(percent)) return null;
    return { percent, charging: /charg/i.test(state) && !/discharg/i.test(state) };
  } catch {
    return null;
  }
}

/** Free bytes on the filesystem that holds `dir` (home by default). */
export async function readDisk(dir = os.homedir(), statfs = fs.statfs?.bind(fs)) {
  try {
    if (typeof statfs !== 'function') return null;
    const s = await statfs(dir);
    const freeBytes = Number(s.bavail ?? s.bfree) * Number(s.bsize ?? s.frsize ?? 0);
    if (!Number.isFinite(freeBytes)) return null;
    return { freeBytes, totalBytes: Number(s.blocks) * Number(s.bsize ?? s.frsize ?? 0) };
  } catch {
    return null;
  }
}

/**
 * One tick of the alert loop. Sources are injected so tests don't need upower or Google.
 * Returns the spoken lines that should fire (already de-duplicated against `seen`).
 */
export async function alertTick({
  config = DEFAULT_ALERTS,
  now = Date.now(),
  seen = new Set(),
  listMeetings = async () => [],
  battery = null,
  disk = null,
  commandFails = [],
} = {}) {
  if (inQuietHours({ ...config, now: new Date(now) })) return [];
  const out = [];
  const fire = (key, text) => {
    if (!text || seen.has(key)) return;
    seen.add(key);
    out.push({ key, text });
  };
  if (config.meeting !== false) {
    const events = await listMeetings();
    const text = meetingSoonText(events, { now });
    if (text) {
      const e = (events ?? []).find((x) => text.includes(x.title || x.summary || 'Untitled')) || events?.[0];
      fire(`meeting:${e?.id || e?.start || text}`, text);
    }
  }
  if (config.battery !== false) {
    const info = battery ?? await readBattery();
    const text = batteryText(info);
    if (text) fire(`battery:${Math.round(info.percent)}`, text);
  }
  if (config.disk !== false) {
    const info = disk ?? await readDisk();
    const text = diskText(info);
    if (text) fire(`disk:${Math.floor((info.freeBytes || 0) / (1024 ** 3))}`, text);
  }
  if (config.command !== false) {
    for (const c of commandFails) {
      const text = commandFailText(c);
      if (text) fire(`command:${c.id || c.title || text}:${c.at || ''}`, text);
    }
  }
  return out;
}

export function createAlerts({
  getConfig = () => ({ ...DEFAULT_ALERTS }),
  listMeetings = async () => [],
  speak = async () => {},
  log = () => {},
  now = () => Date.now(),
  intervalMs = 60_000,
  readBatteryImpl = readBattery,
  readDiskImpl = readDisk,
}) {
  const seen = new Set();
  let timer = null;
  let commandFails = [];

  const tick = async () => {
    const config = getConfig() || DEFAULT_ALERTS;
    try {
      const fired = await alertTick({
        config, now: now(), seen, listMeetings,
        battery: await readBatteryImpl().catch(() => null),
        disk: await readDiskImpl().catch(() => null),
        commandFails,
      });
      commandFails = [];
      for (const a of fired) {
        log('alert', { key: a.key, text: a.text });
        await speak(a.text);
      }
    } catch (e) {
      log('alert_error', { message: String(e?.message ?? e).slice(0, 160) });
    }
  };

  return {
    tick,
    /** A watched command just failed: queued for the next tick (or call tick now). */
    commandFailed(info) { commandFails.push({ ...info, at: now() }); },
    start() {
      if (timer) return;
      const loop = async () => {
        await tick();
        timer = setTimeout(loop, intervalMs);
        timer.unref?.();
      };
      timer = setTimeout(loop, Math.min(5_000, intervalMs));
      timer.unref?.();
    },
    stop() { if (timer) clearTimeout(timer); timer = null; },
    get seen() { return seen; },
  };
}
