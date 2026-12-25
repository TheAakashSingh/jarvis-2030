// The window list Wayland keeps from apps, for Jarvis: on the session bus as com.singhjitech.Jarvis.Windows.
// List() → JSON [{ id, title, app, class, x, y, w, h, focused, minimized, wayland }], the one in front first.
// Activate(id) → brings it forward. Nothing here reads what is inside a window.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const NAME = 'com.singhjitech.Jarvis.Windows';
const PATH = '/com/singhjitech/Jarvis/Windows';
const IFACE = `<node><interface name="${NAME}">
  <method name="List"><arg type="s" direction="out" name="windows"/></method>
  <method name="Activate"><arg type="s" direction="in" name="id"/><arg type="b" direction="out" name="ok"/></method>
</interface></node>`;
const KINDS = [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG, Meta.WindowType.UTILITY];

export default class JarvisWindows extends Extension {
  enable() {
    this._bus = Gio.DBusExportedObject.wrapJSObject(IFACE, this);
    this._bus.export(Gio.DBus.session, PATH);
    this._name = Gio.bus_own_name_on_connection(Gio.DBus.session, NAME, Gio.BusNameOwnerFlags.NONE, null, null);
  }

  disable() {
    if (this._name) Gio.bus_unown_name(this._name);
    this._bus?.unexport();
    this._bus = this._name = null;
  }

  _windows() {
    const tracker = Shell.WindowTracker.get_default();
    // Most recently used first; the overlay Jarvis draws on is left out.
    return global.display.get_tab_list(Meta.TabList.NORMAL_ALL, null)
      .filter(w => KINDS.includes(w.get_window_type()) && !/^jarvis$/i.test(w.get_wm_class() ?? ''))
      .map(w => ({w, app: tracker.get_window_app(w)}));
  }

  List() {
    const focus = global.display.focus_window;
    const rows = this._windows().map(({w, app}) => {
      const r = w.get_frame_rect();
      return {
        id: String(w.get_id()), title: w.get_title() ?? '', app: app?.get_name() ?? w.get_wm_class() ?? '', class: w.get_wm_class() ?? '',
        appId: (app?.get_id() ?? '').replace(/\.desktop$/, ''), x: r.x, y: r.y, w: r.width, h: r.height,
        focused: w === focus, minimized: w.minimized, wayland: w.get_client_type() === Meta.WindowClientType.WAYLAND,
      };
    });
    return JSON.stringify(rows.sort((a, b) => b.focused - a.focused));
  }

  Activate(id) {
    const hit = this._windows().find(({w}) => String(w.get_id()) === id);
    if (!hit) return false;
    Main.activateWindow(hit.w, global.get_current_time() || GLib.get_monotonic_time() / 1000);
    return true;
  }
}
