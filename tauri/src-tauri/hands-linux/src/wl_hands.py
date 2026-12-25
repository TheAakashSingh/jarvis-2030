#!/usr/bin/env python3
# Jarvis's hands on a Wayland desktop (GNOME, KDE): pointer and keyboard through the xdg-desktop-portal RemoteDesktop
# session, the one way Wayland lets an app drive input. hands-linux starts this on first use (it's built into that
# binary) and talks to it over a private socket, one JSON request and one JSON answer per line:
#   {"ops": [{"op": "move", "x": 10, "y": 20}, {"op": "click", "button": 1}, {"op": "key", "combo": "ctrl+a"},
#            {"op": "type", "text": "hi"}, {"op": "scroll", "axis": 0, "steps": 1}]}  ->  {"ok": true} | {"ok": false, "error": "..."}
# The desktop asks the user once ("Allow remote interaction?"); the portal's restore token (persist_mode 2) is kept so
# it isn't asked again. Closes itself after a quiet while; the next request starts it again.
import fcntl
import json
import os
import random
import socket
import string
import sys
import threading
import time

import gi

gi.require_version('Gio', '2.0')
from gi.repository import Gio, GLib  # noqa: E402

PORTAL, PATH = 'org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop'
RD, SC, REQ = 'org.freedesktop.portal.RemoteDesktop', 'org.freedesktop.portal.ScreenCast', 'org.freedesktop.portal.Request'
SOCK = sys.argv[1]
TOKEN_FILE = sys.argv[2]
IDLE_S = 15 * 60
BTN = {1: 0x110, 2: 0x112, 3: 0x111}  # evdev BTN_LEFT, BTN_MIDDLE, BTN_RIGHT (xdotool numbers them 1 left, 2 middle, 3 right)
MOD = {'ctrl': 0xffe3, 'control': 0xffe3, 'shift': 0xffe1, 'alt': 0xffe9, 'super': 0xffeb, 'meta': 0xffeb, 'win': 0xffeb, 'cmd': 0xffeb}
NAMED = {'return': 0xff0d, 'enter': 0xff0d, 'escape': 0xff1b, 'esc': 0xff1b, 'tab': 0xff09, 'backspace': 0xff08, 'delete': 0xffff,
         'home': 0xff50, 'end': 0xff57, 'page_up': 0xff55, 'prior': 0xff55, 'page_down': 0xff56, 'next': 0xff56, 'left': 0xff51,
         'up': 0xff52, 'right': 0xff53, 'down': 0xff54, 'space': 0x20, 'insert': 0xff63, 'menu': 0xff67, 'print': 0xff61}
NAMED.update({f'f{i}': 0xffbe + i - 1 for i in range(1, 13)})

bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
sender = bus.get_unique_name()[1:].replace('.', '_')
state = {'session': None, 'streams': [], 'last': time.time(), 'error': None}
lock = threading.Lock()


def token():
    return 'jarvis' + ''.join(random.choice(string.ascii_lowercase) for _ in range(10))


def request(iface, method, args_fmt, args, opts, timeout=120):
    """Calls a portal method that answers with a Request::Response signal; returns its results (or raises)."""
    t = token()
    path = f'{PATH}/request/{sender}/{t}'
    done = threading.Event()
    box = {}

    def on_response(_c, _s, _p, _i, _sig, params):
        box['code'], box['results'] = params.unpack()
        done.set()

    sub = bus.signal_subscribe(PORTAL, REQ, 'Response', path, None, Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)
    opts = dict(opts)
    opts['handle_token'] = GLib.Variant('s', t)
    try:
        bus.call_sync(PORTAL, PATH, iface, method, GLib.Variant(args_fmt, (*args, opts)), None, Gio.DBusCallFlags.NONE, -1, None)
        if not done.wait(timeout):
            raise RuntimeError(f'{method}: no answer from the desktop')
    finally:
        bus.signal_unsubscribe(sub)
    if box['code'] == 1:
        raise RuntimeError('remote control was not allowed on this desktop (the request was cancelled)')
    if box['code'] != 0:
        raise RuntimeError(f'{method} failed on this desktop')
    return box['results']


def start_session():
    res = request(RD, 'CreateSession', '(a{sv})', (), {'session_handle_token': GLib.Variant('s', token())})
    session = res['session_handle']
    sel = {'types': GLib.Variant('u', 3), 'persist_mode': GLib.Variant('u', 2)}
    try:
        with open(TOKEN_FILE) as f:
            saved = f.read().strip()
        if saved:
            sel['restore_token'] = GLib.Variant('s', saved)
    except OSError:
        pass
    request(RD, 'SelectDevices', '(oa{sv})', (session,), sel)
    # A screen-cast stream gives absolute pointer positions a frame of reference (each monitor's own space).
    try:
        request(SC, 'SelectSources', '(oa{sv})', (session,), {'types': GLib.Variant('u', 1), 'multiple': GLib.Variant('b', True)})
    except RuntimeError:
        pass
    res = request(RD, 'Start', '(osa{sv})', (session, ''), {}, timeout=300)
    if res.get('restore_token'):
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        with open(TOKEN_FILE, 'w') as f:
            f.write(res['restore_token'])
        os.chmod(TOKEN_FILE, 0o600)
    streams = []
    for node, props in res.get('streams', []):
        pos, size = props.get('position', (0, 0)), props.get('size', (0, 0))
        streams.append({'node': node, 'x': pos[0], 'y': pos[1], 'w': size[0], 'h': size[1]})
    state['session'], state['streams'] = session, streams


def call(method, fmt, *args):
    bus.call_sync(PORTAL, PATH, RD, method, GLib.Variant(fmt, (state['session'], {}, *args)), None, Gio.DBusCallFlags.NONE, 5000, None)


def keysym_of(name):
    n = name.strip()
    low = n.lower()
    if low in MOD:
        return MOD[low]
    if low in NAMED:
        return NAMED[low]
    if len(n) == 1:
        return char_keysym(n)
    try:
        gi.require_version('Gdk', '4.0')
        from gi.repository import Gdk
        k = Gdk.keyval_from_name(n)
        if k and k != 0xffffff:
            return k
    except (ValueError, ImportError):
        pass
    raise RuntimeError(f'unknown key "{name}"')


def char_keysym(c):
    if c == '\n':
        return 0xff0d
    if c == '\t':
        return 0xff09
    o = ord(c)
    return o if 0x20 <= o <= 0x7e or 0xa0 <= o <= 0xff else 0x01000000 + o


def key(sym, down):
    call('NotifyKeyboardKeysym', '(oa{sv}iu)', sym, 1 if down else 0)


def run_op(op):
    kind = op.get('op')
    if kind == 'move':
        x, y = float(op['x']), float(op['y'])
        s = next((s for s in state['streams'] if s['x'] <= x < s['x'] + s['w'] and s['y'] <= y < s['y'] + s['h']), None)
        if s is None and state['streams']:
            s = state['streams'][0]
        if s is None:
            raise RuntimeError('no screen to point at: the desktop shared no monitor')
        call('NotifyPointerMotionAbsolute', '(oa{sv}udd)', s['node'], x - s['x'], y - s['y'])
        time.sleep(0.03)
    elif kind == 'click':
        b = BTN.get(int(op.get('button', 1)), 0x110)
        for _ in range(int(op.get('repeat', 1))):
            call('NotifyPointerButton', '(oa{sv}iu)', b, 1)
            time.sleep(0.02)
            call('NotifyPointerButton', '(oa{sv}iu)', b, 0)
            time.sleep(0.04)
    elif kind == 'down':
        call('NotifyPointerButton', '(oa{sv}iu)', BTN.get(int(op.get('button', 1)), 0x110), 1)
    elif kind == 'up':
        call('NotifyPointerButton', '(oa{sv}iu)', BTN.get(int(op.get('button', 1)), 0x110), 0)
    elif kind == 'scroll':
        call('NotifyPointerAxisDiscrete', '(oa{sv}ui)', int(op.get('axis', 0)), int(op.get('steps', 1)))
    elif kind == 'key':
        syms = [keysym_of(p) for p in op['combo'].split('+') if p]
        for s in syms:
            key(s, True)
        for s in reversed(syms):
            key(s, False)
    elif kind == 'type':
        for c in op['text']:
            s = char_keysym(c)
            key(s, True)
            key(s, False)
            time.sleep(0.008)
    else:
        raise RuntimeError(f'unknown op {kind}')


def handle(line):
    with lock:
        state['last'] = time.time()
        try:
            req = json.loads(line)
            if state['session'] is None:
                start_session()
            if req.get('info'):
                return {'ok': True, 'streams': state['streams']}
            for op in req.get('ops', []):
                try:
                    run_op(op)
                except GLib.Error:
                    # The session ended (the user stopped sharing, or the desktop restarted it): start again once.
                    state['session'] = None
                    start_session()
                    run_op(op)
            return {'ok': True}
        except Exception as e:  # noqa: BLE001
            return {'ok': False, 'error': str(e)}


def serve():
    lock_path = SOCK + '.lock'
    lock_f = open(lock_path, 'w')
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os._exit(0)
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(SOCK)
    os.chmod(SOCK, 0o600)
    srv.listen(4)
    srv.settimeout(30)
    while True:
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            if time.time() - state['last'] > IDLE_S:
                break
            continue
        with conn:
            data = b''
            while not data.endswith(b'\n'):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
            if data.strip():
                conn.sendall((json.dumps(handle(data.decode())) + '\n').encode())
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    os._exit(0)


loop = GLib.MainLoop()
threading.Thread(target=serve, daemon=True).start()
loop.run()
