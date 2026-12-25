// Linux system control: each action is a fixed command line, and the risky ones ask. Run: npm test
import assert from 'node:assert/strict';
import { SYSTEM_ACTIONS, batteryWords, bluetoothWords, connectionsWords, findDevice, mprisPlayers, systemPlan, volumeWords } from '../linuxsys.mjs';

for (const a of SYSTEM_ACTIONS) {
  const p = systemPlan(a, a.endsWith('_set') ? 50 : a.endsWith('connect') ? 'Home' : a === 'notify' ? 'hi' : undefined, { backlight: 'intel_backlight', maxBrightness: 1000 });
  assert.ok(!p.error, `${a}: ${p.error}`);
  assert.ok(['read', 'free', 'ask'].includes(p.level), a);
  for (const st of p.steps) assert.ok(Array.isArray(st) && st.every((x) => typeof x === 'string'), `${a}: argv only, never a shell string`);
}
// What asks
for (const a of ['wifi_off', 'bluetooth_off', 'lock', 'suspend', 'wifi_connect', 'bluetooth_disconnect']) assert.equal(systemPlan(a, 'x').level, 'ask', a);
for (const a of ['volume_up', 'mute', 'media_play_pause', 'wifi_on']) assert.equal(systemPlan(a).level, 'free', a);
// Values are checked and clamped
assert.deepEqual(systemPlan('volume_set', 250).steps[1], ['wpctl', 'set-volume', '@DEFAULT_AUDIO_SINK@', '100%']);
assert.match(systemPlan('volume_set').error, /percent/);
assert.equal(systemPlan('brightness_set', 0, { backlight: 'b', maxBrightness: 1000 }).steps[0].at(-1), '10', 'never fully dark');
assert.match(systemPlan('brightness_set', 50).error, /backlight/);
assert.match(systemPlan('wifi_connect', '--help').error, /network name/, 'no option injection');
assert.match(systemPlan('bluetooth_connect', 'a\nb').error, /device/);
assert.deepEqual(systemPlan('notify', 'line1\nline2').steps[0].slice(-2), ['Jarvis', 'line1 line2']);
assert.match(systemPlan('rm_rf').error, /Unknown action/);

// Reading the outputs
assert.equal(volumeWords('Volume: 0.46'), '46%');
assert.equal(volumeWords('Volume: 0.30 [MUTED]'), '30%, muted');
assert.equal(batteryWords('  percentage:          73%\n  state:               discharging\n  time to empty:       2.1 hours'), '73%, discharging, 2.1 hours left');
assert.equal(batteryWords(''), 'No battery found.');
assert.deepEqual(mprisPlayers("(['org.freedesktop.DBus', 'org.mpris.MediaPlayer2.spotify', ':1.2', 'org.mpris.MediaPlayer2.firefox.instance_1_9'],)"), ['org.mpris.MediaPlayer2.spotify', 'org.mpris.MediaPlayer2.firefox.instance_1_9']);
const devs = 'Device AA:BB:CC:DD:EE:FF WH-1000XM4\nDevice 11:22:33:44:55:66 Keychron K2';
assert.equal(findDevice(devs, 'keychron').mac, '11:22:33:44:55:66');
assert.equal(findDevice(devs, 'aa:bb:cc:dd:ee:ff').name, 'WH-1000XM4');
assert.equal(findDevice(devs, 'mouse'), null);
assert.equal(connectionsWords('Wired connection 1:802-3-ethernet\ntailscale0:tun\nbr-58a2:bridge\nlo:loopback\nHome\\:5G:802-11-wireless'), 'Wired connection 1 (wired), tailscale0 (VPN), Home:5G (Wi-Fi)');
assert.equal(bluetoothWords('Controller X\n\tPowered: yes', 'Device AA:BB:CC:DD:EE:FF WH-1000XM4'), 'on; connected: WH-1000XM4');
assert.equal(bluetoothWords('Controller X\n\tPowered: no'), 'off');

console.log('linuxsys tests: passed');
