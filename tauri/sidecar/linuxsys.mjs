// Linux system control, typed: volume, mic, media, Wi-Fi, Bluetooth, brightness, battery, lock, sleep, notifications.
// Each action is a fixed command line (never a shell string), so nothing the model writes can become a command.
// level: 'read' (just looks), 'free' (harmless and undoable: volume, brightness, media), 'ask' (disruptive: radios
// off, lock, sleep; the tool confirms first). Works on GNOME and KDE, X11 and Wayland: PipeWire (wpctl), NetworkManager
// (nmcli), BlueZ (bluetoothctl), MPRIS over D-Bus (gdbus) and logind (busctl) are the same everywhere.

export const SYSTEM_ACTIONS = [
  'status', 'volume_get', 'volume_set', 'volume_up', 'volume_down', 'mute', 'unmute', 'mic_mute', 'mic_unmute',
  'media_play_pause', 'media_next', 'media_previous', 'media_status',
  'wifi_status', 'wifi_list', 'wifi_on', 'wifi_off', 'wifi_connect',
  'bluetooth_status', 'bluetooth_on', 'bluetooth_off', 'bluetooth_connect', 'bluetooth_disconnect',
  'brightness_get', 'brightness_set', 'battery', 'lock', 'suspend', 'notify',
];

const clampPct = (n) => Math.max(0, Math.min(100, Math.round(Number(n))));
const isPct = (n) => n !== undefined && n !== null && n !== '' && Number.isFinite(Number(n));
// A Wi-Fi network or Bluetooth device as typed: printable, no leading dash (it would read as an option).
const safeName = (s) => { const t = String(s ?? '').trim(); return t && t.length <= 64 && !t.startsWith('-') && !/[\x00-\x1f]/.test(t) ? t : null; };
const MAC = /^[0-9A-F]{2}(?::[0-9A-F]{2}){5}$/i;

/**
 * The plan for an action: { level, steps: [[bin, ...args]], what } or { error }.
 * steps run in order; the output of the last is the answer (status runs several and joins them).
 * value: a number (percent) or text (network, device, message), depending on the action.
 */
export function systemPlan(action, value, { backlight = null, maxBrightness = null } = {}) {
  const sink = '@DEFAULT_AUDIO_SINK@', source = '@DEFAULT_AUDIO_SOURCE@';
  switch (action) {
    case 'status': return { level: 'read', what: 'system status', steps: [['wpctl', 'get-volume', sink], ['nmcli', '-t', '-f', 'WIFI', 'radio'], ['nmcli', '-t', '-f', 'NAME,TYPE', 'connection', 'show', '--active'], ['bluetoothctl', 'show']], all: true };
    case 'volume_get': return { level: 'read', what: 'volume', steps: [['wpctl', 'get-volume', sink]] };
    case 'volume_set':
      if (!isPct(value)) return { error: 'volume_set needs value: a percent from 0 to 100.' };
      return { level: 'free', what: `volume to ${clampPct(value)}%`, steps: [['wpctl', 'set-mute', sink, '0'], ['wpctl', 'set-volume', sink, `${clampPct(value)}%`], ['wpctl', 'get-volume', sink]] };
    case 'volume_up': return { level: 'free', what: 'volume up', steps: [['wpctl', 'set-volume', '-l', '1.0', sink, `${isPct(value) ? clampPct(value) : 10}%+`], ['wpctl', 'get-volume', sink]] };
    case 'volume_down': return { level: 'free', what: 'volume down', steps: [['wpctl', 'set-volume', sink, `${isPct(value) ? clampPct(value) : 10}%-`], ['wpctl', 'get-volume', sink]] };
    case 'mute': return { level: 'free', what: 'mute', steps: [['wpctl', 'set-mute', sink, '1'], ['wpctl', 'get-volume', sink]] };
    case 'unmute': return { level: 'free', what: 'unmute', steps: [['wpctl', 'set-mute', sink, '0'], ['wpctl', 'get-volume', sink]] };
    case 'mic_mute': return { level: 'free', what: 'mute the microphone', steps: [['wpctl', 'set-mute', source, '1'], ['wpctl', 'get-volume', source]] };
    case 'mic_unmute': return { level: 'free', what: 'unmute the microphone', steps: [['wpctl', 'set-mute', source, '0'], ['wpctl', 'get-volume', source]] };
    case 'media_play_pause': case 'media_next': case 'media_previous': case 'media_status':
      return { level: action === 'media_status' ? 'read' : 'free', what: action.replace('_', ' '), mpris: { media_play_pause: 'PlayPause', media_next: 'Next', media_previous: 'Previous', media_status: null }[action], steps: [] };
    case 'wifi_status': return { level: 'read', what: 'Wi-Fi', steps: [['nmcli', '-t', '-f', 'WIFI', 'radio'], ['nmcli', '-t', '-f', 'ACTIVE,SSID,SIGNAL', 'device', 'wifi', 'list', '--rescan', 'no']], all: true };
    case 'wifi_list': return { level: 'read', what: 'Wi-Fi networks', steps: [['nmcli', '-t', '-f', 'IN-USE,SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list']] };
    case 'wifi_on': return { level: 'free', what: 'turn Wi-Fi on', steps: [['nmcli', 'radio', 'wifi', 'on']] };
    case 'wifi_off': return { level: 'ask', what: 'turn Wi-Fi off (this cuts the internet, and the AI with it)', steps: [['nmcli', 'radio', 'wifi', 'off']] };
    case 'wifi_connect': {
      const n = safeName(value);
      if (!n) return { error: 'wifi_connect needs value: the network name (a saved network; passwords are never typed here).' };
      return { level: 'ask', what: `connect to the Wi-Fi network "${n}"`, steps: [['nmcli', 'connection', 'up', 'id', n]] };
    }
    case 'bluetooth_status': return { level: 'read', what: 'Bluetooth', steps: [['bluetoothctl', 'show'], ['bluetoothctl', 'devices', 'Connected']], all: true };
    case 'bluetooth_on': return { level: 'free', what: 'turn Bluetooth on', steps: [['bluetoothctl', 'power', 'on']] };
    case 'bluetooth_off': return { level: 'ask', what: 'turn Bluetooth off (headphones and keyboards on it disconnect)', steps: [['bluetoothctl', 'power', 'off']] };
    case 'bluetooth_connect': case 'bluetooth_disconnect': {
      const n = safeName(value);
      if (!n) return { error: `${action} needs value: the device name or address (see bluetooth_status).` };
      return { level: action === 'bluetooth_connect' ? 'free' : 'ask', what: `${action === 'bluetooth_connect' ? 'connect' : 'disconnect'} ${n}`, device: n, verb: action.split('_')[1], steps: [] };
    }
    case 'brightness_get':
      if (!backlight) return { error: 'No screen backlight found (a desktop monitor sets its own brightness).' };
      return { level: 'read', what: 'brightness', steps: [['cat', `/sys/class/backlight/${backlight}/brightness`]], brightness: true };
    case 'brightness_set': {
      if (!backlight || !maxBrightness) return { error: 'No screen backlight found (a desktop monitor sets its own brightness).' };
      if (!isPct(value)) return { error: 'brightness_set needs value: a percent from 1 to 100.' };
      const raw = Math.max(1, Math.round((Math.max(1, clampPct(value)) / 100) * maxBrightness));
      // logind sets the backlight for the user at the screen, no root needed.
      return { level: 'free', what: `brightness to ${Math.max(1, clampPct(value))}%`, steps: [['busctl', 'call', 'org.freedesktop.login1', '/org/freedesktop/login1/session/auto', 'org.freedesktop.login1.Session', 'SetBrightness', 'ssu', 'backlight', backlight, String(raw)]] };
    }
    case 'battery': return { level: 'read', what: 'battery', steps: [['upower', '-i', '/org/freedesktop/UPower/devices/DisplayDevice']] };
    case 'lock': return { level: 'ask', what: 'lock the screen', steps: [['loginctl', 'lock-session']] };
    case 'suspend': return { level: 'ask', what: 'put the computer to sleep', steps: [['systemctl', 'suspend']] };
    case 'notify': {
      const t = String(value ?? '').replace(/[\x00-\x1f]/g, ' ').trim().slice(0, 300);
      if (!t) return { error: 'notify needs value: the message.' };
      return { level: 'free', what: 'show a notification', steps: [['notify-send', '--app-name=Jarvis', '--', 'Jarvis', t]] };
    }
    default: return { error: `Unknown action "${action}". One of: ${SYSTEM_ACTIONS.join(', ')}.` };
  }
}

/** "Volume: 0.45 [MUTED]" → "45%, muted". */
export function volumeWords(out) {
  const m = /Volume:\s*([\d.]+)(\s*\[MUTED\])?/.exec(String(out));
  return m ? `${Math.round(Number(m[1]) * 100)}%${m[2] ? ', muted' : ''}` : String(out).trim();
}

/** upower's report → "73%, discharging, 2.1 hours left". */
export function batteryWords(out) {
  const get = (k) => new RegExp(`^\\s*${k}:\\s*(.+)$`, 'mi').exec(String(out))?.[1]?.trim();
  const pct = get('percentage'), state = get('state'), left = get('time to empty') || get('time to full');
  if (!pct) return 'No battery found.';
  return [pct, state, left ? `${left} ${get('time to empty') ? 'left' : 'to full'}` : ''].filter(Boolean).join(', ');
}

/** The MPRIS players on the session bus, from DBus ListNames output. */
export const mprisPlayers = (out) => [...String(out).matchAll(/'(org\.mpris\.MediaPlayer2\.[^']+)'/g)].map((m) => m[1]);

/** A Bluetooth device by name or address, from `bluetoothctl devices` lines ("Device AA:BB:.. Name"). */
export function findDevice(out, want) {
  const list = String(out).split('\n').map((l) => /^Device\s+([0-9A-F:]{17})\s+(.+)$/i.exec(l.trim())).filter(Boolean).map((m) => ({ mac: m[1], name: m[2] }));
  if (MAC.test(want)) return list.find((d) => d.mac.toUpperCase() === want.toUpperCase()) ?? { mac: want, name: want };
  const w = want.toLowerCase();
  return list.find((d) => d.name.toLowerCase() === w) ?? list.find((d) => d.name.toLowerCase().includes(w)) ?? null;
}

/** nmcli "NAME:TYPE" lines → the connections a person cares about (Docker bridges and loopback left out). */
export function connectionsWords(out) {
  const KIND = { '802-11-wireless': 'Wi-Fi', '802-3-ethernet': 'wired', vpn: 'VPN', wireguard: 'VPN', tun: 'VPN', gsm: 'mobile' };
  const list = String(out).split('\n').map((l) => { const i = l.lastIndexOf(':'); return i > 0 ? [l.slice(0, i).replace(/\\:/g, ':'), l.slice(i + 1)] : null; })
    .filter((x) => x && KIND[x[1]]).map(([name, type]) => `${name} (${KIND[type]})`);
  return list.length ? list.join(', ') : 'none';
}

/** bluetoothctl show + connected devices → "on; connected: WH-1000XM4" or "off". */
export function bluetoothWords(show, connected = '') {
  if (!/Powered:\s*yes/.test(String(show))) return /Controller/.test(String(show)) ? 'off' : 'no Bluetooth adapter';
  const devs = String(connected).split('\n').map((l) => /^Device\s+[0-9A-F:]{17}\s+(.+)$/i.exec(l.trim())?.[1]).filter(Boolean);
  return `on; ${devs.length ? `connected: ${devs.join(', ')}` : 'nothing connected'}`;
}
