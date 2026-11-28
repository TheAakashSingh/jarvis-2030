// JARVIS 2030 desktop shell: a native frame (window, tray, notifications) around the
// authenticated local API. All policy lives in the core; this shell only displays it.
// Written from the public Tauri v2 documentation; no third-party shell source is copied.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod policy;

use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    AppHandle, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent,
};

const TRAY_ID: &str = "jarvis";
const DEFAULT_URL: &str = "http://127.0.0.1:8000";

fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

/// Called by the dashboard when desktop control is granted or revoked, so the tray shows
/// the indicator even while the window is hidden.
#[tauri::command]
fn set_desktop_indicator(app: AppHandle, active: bool) {
    if let Some(tray) = app.tray_by_id(TRAY_ID) {
        let _ = tray.set_tooltip(Some(if active {
            "JARVIS: DESKTOP CONTROL ACTIVE"
        } else {
            "JARVIS"
        }));
        let _ = tray.set_title(if active { Some("● CONTROL") } else { None::<&str> });
    }
}

fn main() {
    let configured = std::env::var("JARVIS_URL").unwrap_or_else(|_| DEFAULT_URL.to_string());
    let origin = match policy::validate_origin(&configured) {
        Ok(origin) => origin,
        Err(error) => {
            eprintln!("JARVIS_URL must be a loopback http(s) origin ({error:?}); refusing to start");
            std::process::exit(2);
        }
    };

    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .invoke_handler(tauri::generate_handler![set_desktop_indicator])
        .setup(move |app| {
            let url = origin.parse().expect("validated origin is a URL");
            let allowed = origin.clone();
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title("JARVIS 2030")
                .inner_size(1200.0, 820.0)
                // Never leave the trusted origin: external links are refused, not opened.
                .on_navigation(move |target| policy::is_same_origin(&allowed, target.as_str()))
                .build()?;
            let hide_target = window.clone();
            window.on_window_event(move |event| {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    let _ = hide_target.hide();
                }
            });

            let open = MenuItem::with_id(app, "open", "Open JARVIS", true, None::<&str>)?;
            let stop = MenuItem::with_id(app, "estop", "Emergency stop…", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &stop, &quit])?;
            TrayIconBuilder::with_id(TRAY_ID)
                .icon(app.default_window_icon().expect("bundled icon").clone())
                .tooltip("JARVIS")
                .menu(&menu)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => show_main(app),
                    "estop" => {
                        // Opens the dashboard's emergency screen; the admin still has to confirm there.
                        if let Some(window) = app.get_webview_window("main") {
                            let _ = window.eval("location.hash = '#emergency'");
                        }
                        show_main(app);
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running the JARVIS shell");
}
