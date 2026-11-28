# JARVIS desktop shell (Tauri v2, Linux)

A thin native frame around the authenticated local dashboard: window, tray (*Open*,
*Emergency stop…*, *Quit*), native notifications, and a tray indicator while desktop control is
granted. It holds no credentials; sign in inside the page.

**Status: source written, navigation policy unit-tested, not compiled on the development host.**
`cargo check` stops at `glib-sys`: the host lacks `pkg-config` and the GTK/WebKit development
packages, and installing them needs root.

## Build

```bash
sudo apt install libwebkit2gtk-4.1-dev build-essential curl wget file libxdo-dev \
  libssl-dev libayatana-appindicator3-dev librsvg2-dev pkg-config
cargo install tauri-cli --version '^2'
cd apps/desktop/src-tauri && cargo tauri icon icons/icon.png   # generate the full icon set
JARVIS_URL=http://127.0.0.1:8000 cargo tauri dev
```

`JARVIS_URL` must be a loopback origin (`policy.rs` refuses anything else and exits). If you use
a port other than 8000, edit `remote.urls` in `src-tauri/capabilities/default.json` to match.

## What is tested without GTK

`rustc --test src-tauri/src/policy.rs` (also run by `tests/test_desktop_shell_policy.py`)
covers origin validation and the same-origin navigation veto. The notification bridge and tray
indicator hook live in `apps/web/desktop-bridge.js` and are covered by the Playwright tests.
