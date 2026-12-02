#!/usr/bin/env python3
# Ask About an Area on Linux: fullscreen overlay, drag a rectangle, save a PNG crop.
# Runs under X11 / XWayland (GDK_BACKEND=x11). Esc or empty drag cancels (exit 2).
# Usage: select_area.py <out.png>
import os
import sys

# Must be X11 so we can grab the root window the user sees through XWayland.
os.environ["GDK_BACKEND"] = "x11"

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk, Gdk  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: select_area.py <out.png>", file=sys.stderr)
        return 1
    out = sys.argv[1]
    try:
        os.remove(out)
    except FileNotFoundError:
        pass

    Gtk.init([])
    display = Gdk.Display.get_default()
    if display is None:
        print("no display", file=sys.stderr)
        return 1
    root = Gdk.get_default_root_window()
    geo = root.get_geometry()
    rx, ry, rw, rh = int(geo.x), int(geo.y), int(geo.width), int(geo.height)
    if rw < 2 or rh < 2:
        print("bad root size", file=sys.stderr)
        return 1

    # Freeze what the user sees, then dim it and let them drag.
    shot = Gdk.pixbuf_get_from_window(root, 0, 0, rw, rh)
    if shot is None:
        print("could not grab the screen", file=sys.stderr)
        return 1

    state = {"x0": None, "y0": None, "x1": None, "y1": None, "done": None}

    win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
    win.set_decorated(False)
    win.set_app_paintable(True)
    win.set_keep_above(True)
    win.set_skip_taskbar_hint(True)
    win.set_skip_pager_hint(True)
    win.set_type_hint(Gdk.WindowTypeHint.DOCK)
    win.fullscreen()
    win.move(rx, ry)
    win.resize(rw, rh)
    win.set_events(
        Gdk.EventMask.BUTTON_PRESS_MASK
        | Gdk.EventMask.BUTTON_RELEASE_MASK
        | Gdk.EventMask.POINTER_MOTION_MASK
        | Gdk.EventMask.KEY_PRESS_MASK
    )
    win.set_accept_focus(True)
    win.set_can_focus(True)

    area = Gtk.DrawingArea()
    area.set_can_focus(True)
    win.add(area)

    def draw(_w, cr):
        Gdk.cairo_set_source_pixbuf(cr, shot, 0, 0)
        cr.paint()
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.rectangle(0, 0, rw, rh)
        cr.fill()
        if state["x0"] is not None and state["x1"] is not None:
            x = min(state["x0"], state["x1"])
            y = min(state["y0"], state["y1"])
            w = abs(state["x1"] - state["x0"])
            h = abs(state["y1"] - state["y0"])
            if w >= 1 and h >= 1:
                Gdk.cairo_set_source_pixbuf(cr, shot, 0, 0)
                cr.rectangle(x, y, w, h)
                cr.fill()
                cr.set_source_rgb(0.2, 0.75, 1.0)
                cr.set_line_width(2)
                cr.rectangle(x + 0.5, y + 0.5, w, h)
                cr.stroke()
        return False

    def on_press(_w, e):
        if e.button != 1:
            return False
        state["x0"] = state["x1"] = e.x
        state["y0"] = state["y1"] = e.y
        area.queue_draw()
        return True

    def on_motion(_w, e):
        if state["x0"] is None:
            return False
        state["x1"], state["y1"] = e.x, e.y
        area.queue_draw()
        return True

    def finish(ok: bool):
        state["done"] = ok
        Gtk.main_quit()

    def on_release(_w, e):
        if e.button != 1 or state["x0"] is None:
            return False
        state["x1"], state["y1"] = e.x, e.y
        finish(True)
        return True

    def on_key(_w, e):
        if e.keyval == Gdk.KEY_Escape:
            finish(False)
            return True
        return False

    area.connect("draw", draw)
    win.connect("button-press-event", on_press)
    win.connect("motion-notify-event", on_motion)
    win.connect("button-release-event", on_release)
    win.connect("key-press-event", on_key)
    win.connect("destroy", lambda *_: finish(False))

    win.show_all()
    win.present()
    gdk_win = win.get_window()
    # Crosshair + sit above Jarvis's always-on-top overlay (XWayland).
    try:
        if gdk_win is not None:
            gdk_win.set_cursor(Gdk.Cursor.new_from_name(display, "crosshair"))
            gdk_win.set_override_redirect(True)
            gdk_win.raise_()
            gdk_win.focus(Gdk.CURRENT_TIME)
    except Exception:
        pass

    # Keep winning the z-order against Jarvis while the user drags.
    def keep_front():
        if state["done"] is not None:
            return False
        try:
            win.present()
            gw = win.get_window()
            if gw is not None:
                gw.raise_()
        except Exception:
            pass
        return True

    from gi.repository import GLib

    GLib.timeout_add(200, keep_front)

    Gtk.main()

    if not state["done"] or state["x0"] is None or state["x1"] is None:
        return 2
    x = int(min(state["x0"], state["x1"]))
    y = int(min(state["y0"], state["y1"]))
    w = int(abs(state["x1"] - state["x0"]))
    h = int(abs(state["y1"] - state["y0"]))
    if w < 4 or h < 4:
        return 2
    x = max(0, min(x, rw - 1))
    y = max(0, min(y, rh - 1))
    w = max(1, min(w, rw - x))
    h = max(1, min(h, rh - y))
    crop = shot.new_subpixbuf(x, y, w, h)
    if crop is None:
        print("crop failed", file=sys.stderr)
        return 1
    crop.savev(out, "png", [], [])
    return 0 if os.path.isfile(out) and os.path.getsize(out) > 64 else 1


if __name__ == "__main__":
    sys.exit(main())
