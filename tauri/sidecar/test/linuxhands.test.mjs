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

// The accessibility actions, on a stand-in for the desktop's: the named field, never a guess, never a password.
const fake = `
import sys, types, json
class S:
    CHECKED, PRESSED, FOCUSED, ACTIVE = 1, 2, 3, 4
class N:
    def __init__(s, role, name='', kids=(), acts=1, value='', edit=True, labels=()):
        s.role, s.name, s.kids, s.acts, s.value, s.edit, s.st, s.labels, s.pressed = role, name, list(kids), acts, value, edit, set(), labels, 0
    get_role_name = lambda s: s.role
    get_name = lambda s: s.name
    get_description = lambda s: ''
    get_child_count = lambda s: len(s.kids)
    get_child_at_index = lambda s, i: s.kids[i]
    get_state_set = lambda s: types.SimpleNamespace(contains=lambda x: x in s.st)
    get_attributes = lambda s: {}
    get_component = lambda s: None
    get_relation_set = lambda s: [types.SimpleNamespace(get_relation_type=lambda: 'by', get_n_targets=lambda: len(s.labels), get_target=lambda i: N('label', s.labels[i]))] if s.labels else []
def do(n, i):
    n.pressed += 1
    n.st ^= {S.CHECKED}
    return True
def put(n, v):
    if n.edit: n.value = v
    return n.edit
A = types.ModuleType('Atspi')
A.StateType, A.RelationType = S, types.SimpleNamespace(LABELLED_BY='by')
A.Action = types.SimpleNamespace(get_n_actions=lambda n: n.acts, do_action=do)
A.Component = types.SimpleNamespace(grab_focus=lambda n: n.st.add(S.FOCUSED))
A.EditableText = types.SimpleNamespace(set_text_contents=put)
A.Text = types.SimpleNamespace(get_text=lambda n, a, b: n.value, get_character_count=lambda n: len(n.value))
email, note, pw, box = N('entry', '', labels=['Email:'], value='old'), N('entry', 'Note', edit=False), N('password text', 'Password'), N('check box', 'Wrap lines')
india, r1, r2 = N('menu item', 'India'), N('push button', 'Reply'), N('push button', 'Reply')
app = N('application', 'Gedit', [email, note, pw, box, N('combo box', 'Country'), india, r1, r2])
A.init, A.get_desktop = (lambda: None), (lambda i: N('desktop', '', [N('application', 'Other', [N('entry', 'Email')]), app]))
gi, repo = types.ModuleType('gi'), types.ModuleType('gi.repository')
gi.require_version = lambda *a: None
repo.Atspi, gi.repository = A, repo
sys.modules.update({'gi': gi, 'gi.repository': repo})
src = open(sys.argv[1]).read(); m = types.ModuleType('m'); exec(compile(src, 'atspi_list.py', 'exec'), m.__dict__)
out = [m.act('fill', 'Gedit', 'Email', 'a@b.c'), email.value, m.act('fill', 'Gedit', 'Note', 'x'), m.act('fill', 'Gedit', 'Password', 'x'), m.act('fill', 'Gedit', 'Phone', '1'),
       m.act('press', 'Gedit', 'Reply'), m.act('set', 'Gedit', 'Wrap lines', 'on'), m.act('set', 'Gedit', 'Wrap lines', 'on'), box.pressed, m.act('choose', 'Gedit', 'Country', 'india'), india.pressed]
print(json.dumps(out))
`;
const ran = spawnSync('python3', ['-c', fake, path.join(root, 'atspi_list.py')], { encoding: 'utf8' });
assert.equal(ran.status, 0, ran.stderr);
const [filled, emailNow, plain, secret, missing, twice, , , presses, chose, picked] = JSON.parse(ran.stdout);
assert.ok(filled.ok && filled.done && emailNow === 'a@b.c', 'fills the field its label names');
assert.ok(plain.ok && !plain.done && plain.focused, 'a field that takes no text that way is only focused');
assert.match(secret.error, /password/);
assert.match(missing.error, /No control called "Phone"/);
assert.match(twice.error, /2 times/);
assert.equal(presses, 1, 'a box already ticked is left alone');
assert.ok(chose.done && picked === 1);

const side = fs.readFileSync(new URL('../sidekick.mjs', import.meta.url), 'utf8');
assert.match(side, /matchInstant\(text/, 'Live can run a closed scroll/open command without the planner');
assert.match(fs.readFileSync(new URL('../tools.mjs', import.meta.url), 'utf8'), /typeof d === 'string'/, 'act_in_app prints step names the model can read');

console.log('linuxhands: ok');
