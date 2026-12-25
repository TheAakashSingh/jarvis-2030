#!/usr/bin/env python3
# Whole-desktop screenshot through the xdg-desktop-portal. On GNOME Wayland the X11 root is black, which is why
# import/scrot cannot feed OCR or a click_text fallback.
import os
import sys
import time
import urllib.parse
import urllib.request

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

PORTAL, PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
REQ = "org.freedesktop.portal.Request"


def grab(dest):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    sender = bus.get_unique_name()[1:].replace(".", "_")
    token = "jarvisgrab" + str(os.getpid())
    path = f"{PATH}/request/{sender}/{token}"
    done = {}

    def on_response(_c, _s, _p, _i, _sig, params):
        done["code"], done["results"] = params.unpack()

    sub = bus.signal_subscribe(PORTAL, REQ, "Response", path, None, Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)
    opts = {"handle_token": GLib.Variant("s", token), "interactive": GLib.Variant("b", False)}
    try:
        bus.call_sync(PORTAL, PATH, "org.freedesktop.portal.Screenshot", "Screenshot", GLib.Variant("(sa{sv})", ("", opts)), None, Gio.DBusCallFlags.NONE, -1, None)
        ctx = GLib.MainContext.default()
        t0 = time.time()
        while "code" not in done and time.time() - t0 < 12:
            ctx.iteration(False)
            time.sleep(0.02)
    finally:
        bus.signal_unsubscribe(sub)
    if done.get("code") != 0:
        raise RuntimeError("the desktop screenshot was not allowed")
    uri = (done.get("results") or {}).get("uri") or ""
    src = urllib.parse.unquote(urllib.parse.urlparse(uri).path)
    if not src or not os.path.isfile(src):
        raise RuntimeError("the desktop screenshot file is missing")
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    with open(src, "rb") as f, open(dest, "wb") as o:
        o.write(f.read())
    try:
        os.remove(src)
    except OSError:
        pass
    return dest


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: portal_grab.py <out.png>")
    grab(sys.argv[1])
    print(sys.argv[1])
