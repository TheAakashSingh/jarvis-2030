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
            item = {"id": len(out) + 1, "role": role or "text", "label": label, "bounds": extents(node), "_node": node}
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
            # Every window of the app: the one being used is often not its first.
            try:
                for j in range(min(app.get_child_count() or 0, 40)):
                    child = app.get_child_at_index(j)
                    if not child:
                        continue
                    cs = child.get_state_set()
                    if cs and (cs.contains(Atspi.StateType.ACTIVE) or cs.contains(Atspi.StateType.FOCUSED)):
                        active, title = True, child.get_name() or ""
                        break
                    title = title or child.get_name() or ""
            except Exception:
                pass
            if active:
                return {"app": name, "title": title}
        return {"app": "", "title": ""}
    except Exception as e:
        return {"app": "", "title": "", "error": str(e)}


# ---------- acting on a control by name ----------
# Through the app's own accessibility actions, not screen positions: a native Wayland window doesn't tell anyone where
# it is on the screen, so a click worked out from its positions lands in the wrong place.
FIELD_ROLES = {"text", "entry", "combo box", "spin button", "password text", "search box", "editbar"}
PRESS_ROLES = {"push button", "toggle button", "button", "check box", "radio button", "link", "menu item", "check menu item",
               "radio menu item", "page tab", "tab", "combo box", "list item", "tree item", "table cell"}


def names_of(node):
    names = [node.get_name() or "", node.get_description() or ""]
    try:
        from gi.repository import Atspi
        for rel in node.get_relation_set() or []:
            if rel.get_relation_type() == Atspi.RelationType.LABELLED_BY:
                names += [rel.get_target(i).get_name() or "" for i in range(rel.get_n_targets())]
    except Exception:
        pass
    try:
        names.append((node.get_attributes() or {}).get("placeholder-text", ""))
    except Exception:
        pass
    return [n.strip().rstrip(":*").strip() for n in names if n and n.strip()]


def rank(names, want):
    w = want.strip().rstrip(":*").strip().lower()
    best = 0
    for n in names:
        n = n.lower()
        best = max(best, 3 if n == w else 2 if n.startswith(w) else 1 if w and w in n else 0)
    return best


def app_nodes(want):
    """(role, node) for every control in the app, password fields too (so they can be refused by name)."""
    desk, out = desktop(), []

    def go(node, depth):
        if node is None or depth > 24 or len(out) >= 600:
            return
        try:
            out.append(((node.get_role_name() or "").lower(), node))
            for j in range(min(node.get_child_count() or 0, 120)):
                go(node.get_child_at_index(j), depth + 1)
        except Exception:
            return

    for i in range(desk.get_child_count()):
        app = desk.get_child_at_index(i)
        if app and (app.get_name() or "").lower() not in SKIP_APPS and app_matches(app.get_name() or "", want):
            go(app, 0)
            if out:
                break
    return out


def one(want, query, roles):
    """The single control meant, or an error: it never guesses between two."""
    if query.startswith("#") and query[1:].isdigit():
        hit = next((c for c in controls_for(want) if c["id"] == int(query[1:])), None)
        if not hit:
            raise LookupError(f"No control id {query[1:]}. Read the window again.")
        return hit["_node"]
    scored = [(rank(names_of(n), query), n) for r, n in app_nodes(want) if r in roles]
    top = max([s for s, _ in scored], default=0)
    hits = [n for s, n in scored if s == top and s]
    if not hits:
        raise LookupError(f'No control called "{query}" in {want}.')
    if len(hits) > 1:
        raise LookupError(f'"{query}" is in {want} {len(hits)} times, so I didn\'t guess which.')
    return hits[0]


def has(node, state):
    s = node.get_state_set()
    return bool(s and s.contains(state))


def value_of(node):
    from gi.repository import Atspi
    try:
        return Atspi.Text.get_text(node, 0, Atspi.Text.get_character_count(node))
    except Exception:
        return None


def press(node):
    from gi.repository import Atspi
    try:
        return (Atspi.Action.get_n_actions(node) or 0) > 0 and bool(Atspi.Action.do_action(node, 0))
    except Exception:
        return False


def act(cmd, want, query, value=""):
    """{"ok": true, "done": bool}: done false means the control was found but the app offers no way to do it here."""
    import time
    try:
        roles = FIELD_ROLES if cmd in ("fill", "focus", "choose", "value") else PRESS_ROLES
        node = one(want, query, roles)
        from gi.repository import Atspi
        role = (node.get_role_name() or "").lower()
        if role == "password text":
            return {"ok": False, "error": "That is a password field: only the user types in it."}
        if cmd == "value":
            return {"ok": True, "done": True, "value": value_of(node)}
        if cmd == "press":
            return {"ok": True, "done": press(node)}
        if cmd == "set":
            on = value.strip().lower() not in ("off", "false", "no", "0", "unchecked")
            is_on = lambda: has(node, Atspi.StateType.CHECKED) or has(node, Atspi.StateType.PRESSED)
            if is_on() != on:
                if not press(node):
                    return {"ok": True, "done": False}
                time.sleep(0.2)
            return {"ok": True, "done": True} if is_on() == on else {"ok": False, "error": f'"{query}" didn\'t change.'}
        if cmd == "choose":
            press(node)
            time.sleep(0.3)
            items = [(r, n) for r, n in app_nodes(want) if r in ("menu item", "list item", "option", "radio menu item", "check menu item", "table cell")]
            scored = [(rank(names_of(n), value), n) for _, n in items]
            top = max([s for s, _ in scored], default=0)
            hits = [n for s, n in scored if s == top and s]
            if len(hits) != 1:
                return {"ok": False, "error": f'"{query}" has {"no" if not hits else "more than one"} option called "{value}".'}
            if press(hits[0]):
                return {"ok": True, "done": True}
            try:
                parent = hits[0].get_parent()
                return {"ok": True, "done": bool(Atspi.Selection.select_child(parent, hits[0].get_index_in_parent()))}
            except Exception:
                return {"ok": True, "done": False}
        try:
            Atspi.Component.grab_focus(node)
        except Exception:
            pass
        time.sleep(0.1)
        focused = has(node, Atspi.StateType.FOCUSED)
        if cmd == "focus":
            return {"ok": True, "done": focused}
        try:
            if Atspi.EditableText.set_text_contents(node, value):
                time.sleep(0.1)
                if (value_of(node) or "").strip() == value.strip():
                    return {"ok": True, "done": True, "focused": focused}
        except Exception:
            pass
        return {"ok": True, "done": False, "focused": focused}
    except LookupError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"accessibility: {e}"}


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
    if cmd in ("fill", "focus", "choose", "set", "press", "value"):
        print(json.dumps(act(cmd, want, sys.argv[3] if len(sys.argv) > 3 else "", sys.argv[4] if len(sys.argv) > 4 else "")))
        return
    print(json.dumps([{k: v for k, v in c.items() if k != "_node"} for c in controls_for(want)[:120]]))


if __name__ == "__main__":
    main()
