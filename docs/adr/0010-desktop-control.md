# ADR 0010: Desktop shell and permission-gated screen and input control

Status: accepted (backend runtime-tested; Tauri shell source written, not compiled here)

## Decision

Seeing or driving the user's desktop needs **two** independent permissions:

1. an exact one-time **approval** for the action (the normal registry gate), and
2. an active, admin-created, time-boxed **grant** for the scope (`screen` or `input`).

Grants are in memory only (a restart revokes all), last at most 15 minutes by default, are
rate limited per grant, and are revoked immediately by the emergency stop. Creating a grant is
refused while the stop is active. While any grant exists, `GET /v1/desktop/status` reports
`indicator: true`; the dashboard shows a red banner on every screen, and the Tauri shell mirrors
it onto the tray tooltip/title (the shell hides to the tray on close).

Tools: `desktop.screenshot` and `desktop.click` are Privileged, `desktop.type` and `desktop.key`
are Critical. Screenshots go into sealed evidence and are never returned inline. Typed text is
never written to the audit log (only the character count). Key combos must match a small
pattern (no `ctrl+alt+Delete`, no shell metacharacters); coordinates are bounds-checked.

## Backend

`LinuxBackend` uses `grim` (Wayland) or ImageMagick `import` (X11) for capture and `xdotool` for
input, with no shell and with timeouts. `xdotool` drives X11/XWayland windows only; native Wayland
windows cannot be driven without a compositor portal, and the status endpoint says so. Without
the tools every call fails closed.

## Tauri shell (`apps/desktop`)

A thin native frame (window, tray with *Open*, *Emergency stop…*, *Quit*, native notifications)
around the authenticated dashboard. It loads only a **loopback** `JARVIS_URL`
(`policy.rs`, tested), vetoes navigation away from that origin, and exposes IPC only to that
origin through a capability file. It holds no tokens: sign-in happens in the page. Notifications
carry fixed text only ("needs approval", "emergency stop"), never task content. Written from the
public Tauri v2 documentation; no third-party shell source is copied.

## Status and limits

- Runtime-tested: grants, expiry, revocation, emergency stop, rate limit, validation, audit,
  API/RBAC, dashboard indicator (Playwright), notification gating, Rust `policy.rs` unit tests.
- **Not compiled here**: the Tauri crate needs `libwebkit2gtk-4.1-dev` and friends (needs root);
  `cargo check` stops at `glib-sys` (no `pkg-config`/GTK headers). See `apps/desktop/README.md`.
- Real input injection was not exercised on this Wayland host (no X11 display).
