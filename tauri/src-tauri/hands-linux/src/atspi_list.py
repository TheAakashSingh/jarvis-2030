#!/usr/bin/env python3
# List one app's accessibility controls, or find a label. Freefall's Linux client turns org.a11y.Status.IsEnabled
# on first, then walks only the target app. Walking gnome-shell first filled the old 60-item cap with Wayland
# surface wrappers, so Chrome tabs and buttons never appeared. Window frames carry the page title, not a clickable
# control: matching them would click the middle of the window.
import json
import sys

SKIP_APPS = {"gnome-shell", "mutter-x11-frames", "gjs", "ibus-extension-gtk3"}
SKIP_ROLES = {"frame", "application", "window", "filler", "panel", "scroll pane", "viewport", "layered pane", "redundant object"}
KEEP_ROLES = {
    "push button", "toggle button", "button", "check box", "radio button", "text", "entry", "password text",
    "link", "menu item", "page tab", "tab", "combo box", "slider", "heading", "label", "static", "paragraph",
    "list item", "tree item", "table cell",
}


def norm(s):
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum())


def enable_a11y():
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties", "Set",
            GLib.Variant("(ssv)", ("org.a11y.Status", "IsEnabled", GLib.Variant("b", True))),
            None, Gio.DBusCallFlags.NONE, 1500, None,
        )
    except Exception:
        pass


def extents(node):
    try:
        c = node.get_component()
        if not c:
            return None
        import gi
        from gi.repository import Atspi
        ext = c.get_extents(Atspi.CoordType.SCREEN)
        if ext.width <= 0 or ext.height <= 0:
            return None
        if ext.x < -10000 or ext.y < -10000:
            return None
        return [int(ext.x), int(ext.y), int(ext.width), int(ext.height)]
    except Exception:
        return None


def app_matches(name, want):
    if not want:
        return True
    a, b = norm(name), norm(want)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    browsers = ("chrome", "chromium", "firefox", "brave", "edge", "opera", "vivaldi")
    if b in ("browser", "webbrowser", "mybrowser") or b.endswith("browser"):
        return any(x in a for x in browsers)
    return any(x in a and x in b for x in browsers)


def walk(node, out, depth=0, cap=160):
    if node is None or depth > 22 or len(out) >= cap:
        return
    try:
        role = (node.get_role_name() or "").lower()
        label = (node.get_name() or "").strip()
        if role == "password text":
            return
        if role not in SKIP_ROLES and (label or role in KEEP_ROLES):
            item = {"id": len(out) + 1, "role": role or "text", "label": label, "bounds": extents(node)}
            out.append(item)
        for j in range(min(node.get_child_count() or 0, 80)):
            walk(node.get_child_at_index(j), out, depth + 1, cap)
    except Exception:
        return


def desktop():
    enable_a11y()
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    Atspi.init()
    return Atspi.get_desktop(0)


def controls_for(want):
    desk = desktop()
    chosen = []
    fallback = []
    for i in range(desk.get_child_count()):
        app = desk.get_child_at_index(i)
        if not app:
            continue
        name = app.get_name() or ""
        if name.lower() in SKIP_APPS:
            continue
        bucket = chosen if app_matches(name, want) else fallback
        walk(app, bucket)
        if chosen and want:
            break
    rows = chosen or ([] if want else fallback)
    useful = [c for c in rows if c.get("label") and c.get("label") not in ("Wayland window", "Wayland surface", "Wayland surface container", "X11 window", "Window group")]
    return useful or rows


def matches_for(want, query):
    q = str(query or "").strip().lower()
    if not q:
        return []
    hits = []
    for c in controls_for(want):
        role = str(c.get("role") or "").lower()
        if role in SKIP_ROLES:
            continue
        label = str(c.get("label") or "")
        low = label.lower()
        b = c.get("bounds")
        if not low or not b:
            continue
        if b[2] > 900 and b[3] > 400:
            continue
        if low == q:
            kind = "exact"
        elif q in low:
            kind = "partial" if len(label) > max(40, len(q) * 3) else "exact"
        else:
            continue
        hits.append({
            "text": label,
            "match": kind,
            "role": c.get("role") or "text",
            "bounds": b,
        })
        if len(hits) >= 8:
            break
    hits.sort(key=lambda m: (0 if m["match"] == "exact" else 1, len(m["text"])))
    return hits


def focused_app():
    """The app that has keyboard focus, even when it is a native Wayland window wmctrl cannot see."""
    try:
        import gi
        from gi.repository import Atspi
        desk = desktop()
        for i in range(desk.get_child_count()):
            app = desk.get_child_at_index(i)
            if not app:
                continue
            name = app.get_name() or ""
            if name.lower() in SKIP_APPS:
                continue
            try:
                states = app.get_state_set()
                active = states.contains(Atspi.StateType.ACTIVE) if states else False
            except Exception:
                active = False
            title = ""
            try:
                if app.get_child_count():
                    child = app.get_child_at_index(0)
                    title = (child.get_name() or "") if child else ""
                    if not active and child:
                        cs = child.get_state_set()
                        active = bool(cs and (cs.contains(Atspi.StateType.ACTIVE) or cs.contains(Atspi.StateType.FOCUSED)))
            except Exception:
                pass
            if active:
                return {"app": name, "title": title}
        return {"app": "", "title": ""}
    except Exception as e:
        return {"app": "", "title": "", "error": str(e)}


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    want = sys.argv[2] if len(sys.argv) > 2 else ""
    if cmd == "find":
        query = sys.argv[3] if len(sys.argv) > 3 else ""
        print(json.dumps(matches_for(want, query)))
        return
    if cmd == "focused":
        print(json.dumps(focused_app()))
        return
    print(json.dumps(controls_for(want)[:120]))


if __name__ == "__main__":
    main()
