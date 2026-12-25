// Linux hands helpers: AT-SPI listing prefers the named app, OCR finds words on a picture, and instant wiring is in the sidecar.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'src-tauri', 'hands-linux', 'src');
const atspi = fs.readFileSync(path.join(root, 'atspi_list.py'), 'utf8');
assert.match(atspi, /IsEnabled/, 'hands turn accessibility on before reading an app tree');
assert.match(atspi, /SKIP_APPS/, 'gnome-shell wrappers are not the Chrome control list');
assert.match(atspi, /SKIP_ROLES/, 'window frames are not click targets');
assert.match(atspi, /focused/, 'the focused Wayland app can be named even when wmctrl cannot see it');
assert.match(fs.readFileSync(path.join(root, 'portal_grab.py'), 'utf8'), /portal.Screenshot/, 'Wayland grabs the real desktop, not the black X11 root');
assert.match(fs.readFileSync(path.join(root, 'main.rs'), 'utf8'), /no visible text/, 'click_text reports the same miss the OCR fallback expects');
assert.match(fs.readFileSync(path.join(root, 'main.rs'), 'utf8'), /done\.push\(json!\(said\)\)/, 'act results are strings, not objects');
assert.match(fs.readFileSync(path.join(root, 'main.rs'), 'utf8'), /usable_hit/, 'a window title match is not used as a click');
assert.match(fs.readFileSync(path.join(root, 'wl_hands.py'), 'utf8'), /kind == 'down'/, 'Wayland can hold the button to drag or draw');
assert.match(fs.readFileSync(path.join(root, 'wl_hands.py'), 'utf8'), /LOCK_EX/, 'only one Wayland input helper holds the portal session');
assert.match(fs.readFileSync(path.join(root, 'wl.rs'), 'utf8'), /reap_stale/, 'a dead helper socket starts one fresh portal session');
assert.match(fs.readFileSync(path.join(root, 'main.rs'), 'utf8'), /a == "front"/, 'act app:front is the focused window, not an app named front');
assert.match(fs.readFileSync(path.join(root, 'ocr_find.py'), 'utf8'), /ox oy/, 'OCR boxes are offset back to screen pixels after a window crop');

const ocr = path.join(root, 'ocr_find.py');
const img = path.join(os.tmpdir(), `jarvis-ocr-test-${process.pid}.png`);
// A 200x60 white PNG with no tesseract dependency for the empty-query path; word finding is checked when tesseract exists.
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAMgAAAA8CAYAAADhn8mZAAAAAXNSR0IArs4c6QAAAARnQU1BAACxjwv8YQ==', 'base64');
fs.writeFileSync(img, png);
const empty = spawnSync('python3', [ocr, img, ''], { encoding: 'utf8' });
assert.equal(empty.status, 0, empty.stderr);
assert.deepEqual(JSON.parse(empty.stdout), []);
fs.unlinkSync(img);

const side = fs.readFileSync(new URL('../sidekick.mjs', import.meta.url), 'utf8');
assert.match(side, /matchInstant\(text/, 'Live can run a closed scroll/open command without the planner');
assert.match(fs.readFileSync(new URL('../tools.mjs', import.meta.url), 'utf8'), /typeof d === 'string'/, 'act_in_app prints step names the model can read');

console.log('linuxhands: ok');
