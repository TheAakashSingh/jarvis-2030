// Hands helper for Jarvis on Linux (X11 / XWayland): twin of hands-win and hands/main.swift.
// Same commands, same JSON: one command per run, one JSON object on stdout, live progress as "@"-prefixed
// JSON lines on stderr. Relies on wmctrl + xdotool (and python3 + AT-SPI for ui). On a Wayland session the pointer
// and keyboard go through the desktop's RemoteDesktop portal instead (wl.rs), which asks the user once.
//
//   jarvis-hands windows | front | locate <target> | capture <out.jpg> <target>
//   jarvis-hands ui <target> [controls] | act <json> | select <out.png>
//   jarvis-hands find-text <target> <text> | ocr-find <target> <text> [all]
//   jarvis-hands --self-test | --smoke
use serde_json::{json, Value};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

mod logic;
mod wl;

fn out(v: Value) -> ! {
    let mut o = std::io::stdout().lock();
    let _ = writeln!(o, "{v}");
    let _ = o.flush();
    std::process::exit(0)
}

fn fail(msg: &str) -> ! {
    out(json!({ "ok": false, "error": msg }))
}

fn progress(v: Value) {
    let mut e = std::io::stderr().lock();
    let _ = writeln!(e, "@{v}");
    let _ = e.flush();
}

fn run(cmd: &str, args: &[&str]) -> Result<String, String> {
    let o = Command::new(cmd).args(args).stdout(Stdio::piped()).stderr(Stdio::piped()).output().map_err(|e| format!("{cmd}: {e}"))?;
    if !o.status.success() {
        let err = String::from_utf8_lossy(&o.stderr);
        return Err(format!("{cmd} failed: {}", err.trim()).into());
    }
    Ok(String::from_utf8_lossy(&o.stdout).into_owned())
}

#[derive(Clone, Debug)]
struct Win {
    id: String,
    title: String,
    app: String,
    class: String,
    bounds: [f64; 4],
}

fn parse_wmctrl_list() -> Result<Vec<Win>, String> {
    // wmctrl -lxG: id desktop x y w h class host title
    let text = run("wmctrl", &["-lxG"])?;
    let mut wins = Vec::new();
    for line in text.lines() {
        let parts: Vec<&str> = line.split_whitespace().collect();
        if parts.len() < 9 {
            continue;
        }
        let id = parts[0].to_string();
        let x: f64 = parts[2].parse().unwrap_or(0.0);
        let y: f64 = parts[3].parse().unwrap_or(0.0);
        let w: f64 = parts[4].parse().unwrap_or(0.0);
        let h: f64 = parts[5].parse().unwrap_or(0.0);
        let class = parts[6].rsplit('.').next().unwrap_or(parts[6]).to_string();
        let app = class.clone();
        let title = parts[8..].join(" ");
        if title.is_empty() || w < 2.0 || h < 2.0 {
            continue;
        }
        wins.push(Win { id, title, app, class, bounds: [x, y, w, h] });
    }
    Ok(wins)
}

/// The Jarvis extension in GNOME Shell (tauri/gnome-extension): every window, native Wayland ones too, with its real
/// place on the screen, the one in front first. None when it isn't installed.
fn shell_windows() -> Option<Vec<Win>> {
    if !wayland_session() {
        return None;
    }
    let rows: Vec<Value> = serde_json::from_str(&shell_call("List", &[])?).ok()?;
    let num = |v: &Value, k: &str| v[k].as_f64().unwrap_or(0.0);
    let s = |v: &Value, k: &str| v[k].as_str().unwrap_or("").to_string();
    Some(rows.iter().map(|v| Win {
        id: format!("shell-{}", s(v, "id")),
        title: s(v, "title"),
        app: s(v, "app"),
        class: if s(v, "class").is_empty() { s(v, "appId") } else { s(v, "class") },
        bounds: [num(v, "x"), num(v, "y"), num(v, "w"), num(v, "h")],
    }).collect())
}

/// Calls the extension; its one answer as plain text.
fn shell_call(method: &str, args: &[&str]) -> Option<String> {
    let full = format!("com.singhjitech.Jarvis.Windows.{method}");
    let mut a = vec!["call", "--session", "--timeout", "2", "--dest", "com.singhjitech.Jarvis.Windows", "--object-path", "/com/singhjitech/Jarvis/Windows", "--method", &full];
    a.extend_from_slice(args);
    logic::gdbus_text(&run("gdbus", &a).ok()?)
}

/// The open windows: from GNOME Shell when its extension is there, else the X11 ones.
fn windows() -> Result<Vec<Win>, String> {
    match shell_windows() {
        Some(w) => Ok(w),
        None => parse_wmctrl_list(),
    }
}

fn win_json(w: &Win) -> Value {
    json!({
        "id": w.id,
        "title": w.title,
        "app": w.app,
        "bundle": w.class,
        "bounds": w.bounds,
    })
}

fn active_window_id() -> Option<String> {
    let text = run("xprop", &["-root", "_NET_ACTIVE_WINDOW"]).ok()?;
    let id = text.split('#').nth(1)?.trim();
    if id.is_empty() || id == "0x0" { None } else { Some(id.to_string()) }
}


fn screen_bounds() -> [f64; 4] {
    if let Ok(text) = run("xdotool", &["getdisplaygeometry"]) {
        let mut it = text.split_whitespace();
        if let (Some(w), Some(h)) = (it.next().and_then(|v| v.parse().ok()), it.next().and_then(|v| v.parse().ok())) {
            return [0.0, 0.0, w, h];
        }
    }
    [0.0, 0.0, 1366.0, 768.0]
}

fn focused_app() -> Option<(String, String)> {
    if !wayland_session() {
        return None;
    }
    const SCRIPT: &str = include_str!("atspi_list.py");
    let v = py_json("atspi_list.py", SCRIPT, &["focused"]).ok()?;
    let app = v.get("app").and_then(|a| a.as_str()).unwrap_or("").trim().to_string();
    if app.is_empty() { None } else { Some((app, v.get("title").and_then(|t| t.as_str()).unwrap_or("").to_string())) }
}

fn resolve(target: &str, wins: &[Win]) -> Result<Win, String> {
    if target == "front" || target == "screen" {
        if let Some(w) = wins.first().filter(|w| w.id.starts_with("shell-")) {
            return Ok(w.clone()); // the shell lists the one in front first
        }
        // Native Wayland apps (Cursor, some GNOME apps) are missing from wmctrl, so X11's active window
        // can still be Chrome while the user is looking at Cursor. AT-SPI reports the real focused app.
        if let Some((name, title)) = focused_app() {
            let norm = |s: &str| s.to_lowercase().chars().filter(|c| c.is_alphanumeric()).collect::<String>();
            let want = norm(&name);
            if let Some(w) = wins.iter().find(|w| {
                logic::app_matches(&w.app, &w.class, &name)
                    || (!want.is_empty() && (norm(&w.app).contains(&want) || want.contains(&norm(&w.app)) || norm(&w.class).contains(&want) || norm(&w.title).contains(&want)))
            }) {
                return Ok(w.clone());
            }
            return Ok(Win { id: "wayland".into(), title, app: name.clone(), class: name, bounds: screen_bounds() });
        }
        if let Some(id) = active_window_id() {
            if let Some(w) = wins.iter().find(|w| logic::same_id(&w.id, &id)) {
                return Ok(w.clone());
            }
        }
        return wins.first().cloned().ok_or_else(|| "No windows are open.".into());
    }
    if let Some(id) = target.strip_prefix("window:") {
        return wins.iter().find(|w| w.id == id || logic::same_id(&w.id, id))
            .cloned()
            .ok_or_else(|| format!("No matching window: {id} was closed. List the windows again."));
    }
    if let Some(name) = target.strip_prefix("app:") {
        return wins.iter().find(|w| logic::app_matches(&w.app, &w.class, name) || w.title.to_lowercase().contains(&name.to_lowercase()))
            .cloned()
            .or_else(|| focused_native(name))
            .ok_or_else(|| format!("No matching window for {name}: it isn't open, or it isn't the one in front."));
    }
    wins.iter().find(|w| logic::app_matches(&w.app, &w.class, target) || w.title.to_lowercase().contains(&target.to_lowercase()))
        .cloned()
        .or_else(|| focused_native(target))
        .ok_or_else(|| format!("No matching window for {target}: it isn't open, or it isn't the one in front."))
}

/// A native Wayland window (wmctrl can't see those), only while it's the one being used.
fn focused_native(want: &str) -> Option<Win> {
    let (name, title) = focused_app()?;
    if !logic::app_matches(&name, &name, want) && !logic::same_app(&name, want) {
        return None;
    }
    Some(Win { id: "wayland".into(), title, app: name.clone(), class: name, bounds: screen_bounds() })
}

/// Right before anything is typed or clicked in `w`: it must be the window in front. Waits a moment for it to get
/// there, and otherwise says which app has the keyboard instead of typing into that one.
fn in_front(w: &Win) -> Result<(), String> {
    let mut other = String::new();
    for i in 0..8 {
        if i > 0 {
            std::thread::sleep(std::time::Duration::from_millis(120));
        }
        if w.id.starts_with("shell-") {
            let Some(f) = shell_windows().and_then(|v| v.into_iter().next()) else { continue };
            if f.id == w.id || f.class == w.class {
                return refuse_hands_off(&f);
            }
            other = f.app;
            continue;
        }
        // A focused native Wayland app is the answer when there is one: X11 may still name the window used before it.
        if let Some((name, _)) = focused_app() {
            if logic::same_app(&name, &w.app) || logic::same_app(&name, &w.class) {
                return logic::hands_off(&name).map_or(Ok(()), |l| Err(format!("{l} is hands-off: I won't type or click there.")));
            }
            other = name;
            continue;
        }
        if let Some(id) = active_window_id() {
            if logic::same_id(&id, &w.id) {
                return Ok(());
            }
            // A dialog the app just opened is its own window.
            if let Some(a) = parse_wmctrl_list().unwrap_or_default().into_iter().find(|a| logic::same_id(&a.id, &id)) {
                if a.class == w.class {
                    return Ok(());
                }
                other = a.app;
            }
        }
    }
    let what = if w.app.is_empty() { "the window you mean".to_string() } else { w.app.clone() };
    Err(if other.is_empty() { format!("I can't tell whether {what} is in front, so I did nothing there. Click it once and ask again.") } else { format!("{other} is in front, not {what}, so I did nothing there.") })
}

/// A control in the app, by name or "#id", through its accessibility actions. Ok(true): done and checked.
fn atspi_act(cmd: &str, app: &str, query: &str, value: &str) -> Result<bool, String> {
    const SCRIPT: &str = include_str!("atspi_list.py");
    let v = py_json("atspi_list.py", SCRIPT, &[cmd, app, query, value]).map_err(|e| format!("This needs python3 with AT-SPI: {}", e.lines().last().unwrap_or("")))?;
    if v["ok"].as_bool() != Some(true) {
        return Err(v["error"].as_str().unwrap_or("That control couldn't be used.").to_string());
    }
    Ok(v["done"].as_bool() == Some(true))
}

fn atspi_value(app: &str, query: &str) -> Option<String> {
    const SCRIPT: &str = include_str!("atspi_list.py");
    py_json("atspi_list.py", SCRIPT, &["value", app, query]).ok()?.get("value")?.as_str().map(str::to_string)
}

fn refuse_hands_off(w: &Win) -> Result<(), String> {
    if let Some(label) = logic::hands_off(&w.class).or_else(|| logic::hands_off(&w.app)) {
        return Err(format!("{label} is hands-off: I won't type or click there."));
    }
    Ok(())
}

fn activate(w: &Win) -> Result<(), String> {
    if let Some(id) = w.id.strip_prefix("shell-") {
        return match shell_call("Activate", &[id]) {
            Some(ok) if ok == "true" => Ok(()),
            _ => Err(format!("{} couldn't be brought to the front.", w.app)),
        };
    }
    run("wmctrl", &["-i", "-a", &w.id]).map(|_| ())
}

fn xdotool(args: &[&str]) -> Result<String, String> {
    if wl::native() {
        return wl::xdotool(args);
    }
    run("xdotool", args)
}

fn runtime_dir() -> PathBuf {
    std::env::var_os("XDG_RUNTIME_DIR").map(PathBuf::from).unwrap_or_else(std::env::temp_dir)
}

fn script_file(name: &str, src: &str) -> Result<PathBuf, String> {
    let dir = runtime_dir().join("jarvis-hands");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let path = dir.join(name);
    std::fs::write(&path, src).map_err(|e| e.to_string())?;
    Ok(path)
}

fn py_json(name: &str, src: &str, args: &[&str]) -> Result<Value, String> {
    let path = script_file(name, src)?;
    let o = Command::new("python3")
        .arg(&path)
        .args(args)
        .env_remove("PYTHONHOME")
        .env_remove("PYTHONPATH")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| format!("python3: {e}"))?;
    if !o.status.success() {
        return Err(String::from_utf8_lossy(&o.stderr).trim().to_string());
    }
    serde_json::from_slice(&o.stdout).or_else(|_| {
        let text = String::from_utf8_lossy(&o.stdout);
        serde_json::from_str(text.trim()).map_err(|e| format!("bad python answer: {e}"))
    })
}

fn wayland_session() -> bool {
    std::env::var("XDG_SESSION_TYPE").map(|t| t.eq_ignore_ascii_case("wayland")).unwrap_or(false)
        || std::env::var_os("WAYLAND_DISPLAY").is_some()
}

fn portal_grab(path: &str) -> Result<(), String> {
    const SCRIPT: &str = include_str!("portal_grab.py");
    let script = script_file("portal_grab.py", SCRIPT)?;
    let png = format!("{path}.portal.png");
    let o = Command::new("python3")
        .arg(&script)
        .arg(&png)
        .env_remove("PYTHONHOME")
        .env_remove("PYTHONPATH")
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| format!("python3: {e}"))?;
    if !o.status.success() {
        let _ = std::fs::remove_file(&png);
        return Err(String::from_utf8_lossy(&o.stderr).trim().to_string());
    }
    let converted = run("magick", &[&png, "-quality", "80", path]).or_else(|_| run("convert", &[&png, "-quality", "80", path]));
    if converted.is_ok() {
        let _ = std::fs::remove_file(&png);
        return Ok(());
    }
    let copied = std::fs::copy(&png, path).map(|_| ()).map_err(|e| e.to_string());
    let _ = std::fs::remove_file(&png);
    copied
}

fn desktop_shot() -> Result<PathBuf, String> {
    let path = runtime_dir().join("jarvis-desktop.jpg");
    if let Ok(meta) = std::fs::metadata(&path) {
        if let Ok(age) = meta.modified().and_then(|t| t.elapsed().map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))) {
            if age.as_millis() < 1200 {
                return Ok(path);
            }
        }
    }
    capture_jpeg(&path.to_string_lossy(), None)?;
    Ok(path)
}

fn crop_shot(src: &Path, dest: &str, w: &Win) -> (f64, f64) {
    let [x, y, ww, hh] = w.bounds;
    if ww < 2.0 || hh < 2.0 {
        let _ = std::fs::copy(src, dest);
        return (0.0, 0.0);
    }
    let crop = format!("{ww:.0}x{hh:.0}+{x:.0}+{y:.0}");
    let src_s = src.to_string_lossy();
    if run("magick", &[&src_s, "-crop", &crop, "+repage", dest]).or_else(|_| run("convert", &[&src_s, "-crop", &crop, "+repage", dest])).is_ok() {
        (x, y)
    } else {
        let _ = std::fs::copy(src, dest);
        (0.0, 0.0)
    }
}

fn capture_jpeg(path: &str, w: Option<&Win>) -> Result<(), String> {
    // Wayland: the X11 root is black, so the portal reads the real desktop (same as linux.rs).
    if wayland_session() {
        portal_grab(path)?;
        if let Some(w) = w {
            let [x, y, ww, hh] = w.bounds;
            if ww >= 2.0 && hh >= 2.0 {
                let crop = format!("{ww:.0}x{hh:.0}+{x:.0}+{y:.0}");
                let _ = run("magick", &[path, "-crop", &crop, "+repage", path])
                    .or_else(|_| run("convert", &[path, "-crop", &crop, "+repage", path]));
            }
        }
        return Ok(());
    }
    if let Some(w) = w {
        let [x, y, ww, hh] = w.bounds;
        let geo = format!("{ww}x{hh}+{x}+{y}");
        if run("import", &["-window", "root", "-crop", &geo, path]).is_ok() {
            return Ok(());
        }
        let _ = run("scrot", &["-a", &format!("{x},{y},{ww},{hh}"), path])?;
        return Ok(());
    }
    if run("import", &["-window", "root", path]).is_ok() {
        return Ok(());
    }
    run("scrot", &[path]).map(|_| ())
}

fn atspi_controls(app: &str) -> Vec<Value> {
    const SCRIPT: &str = include_str!("atspi_list.py");
    match py_json("atspi_list.py", SCRIPT, &["list", app]) {
        Ok(Value::Array(rows)) => rows,
        _ => vec![],
    }
}

fn atspi_find(app: &str, query: &str) -> Vec<Value> {
    const SCRIPT: &str = include_str!("atspi_list.py");
    match py_json("atspi_list.py", SCRIPT, &["find", app, query]) {
        Ok(Value::Array(rows)) => rows,
        _ => vec![],
    }
}

fn usable_hit(h: &Value) -> bool {
    let role = h.get("role").and_then(|r| r.as_str()).unwrap_or("").to_lowercase();
    if matches!(role.as_str(), "frame" | "application" | "window" | "filler" | "panel") {
        return false;
    }
    if let Some(b) = h.get("bounds").and_then(|b| b.as_array()) {
        let ww = b.get(2).and_then(|v| v.as_f64()).unwrap_or(0.0);
        let hh = b.get(3).and_then(|v| v.as_f64()).unwrap_or(0.0);
        if ww > 900.0 && hh > 400.0 {
            return false;
        }
    }
    true
}

fn ocr_on(query: &str, mode: &str, w: Option<&Win>) -> Value {
    let shot = match desktop_shot() {
        Ok(p) => p,
        Err(_) => return Value::Array(vec![]),
    };
    let work = runtime_dir().join(format!("jarvis-ocr-{}.jpg", std::process::id()));
    let work_s = work.to_string_lossy().to_string();
    let (ox, oy) = if let Some(w) = w { crop_shot(&shot, &work_s, w) } else {
        let _ = std::fs::copy(&shot, &work);
        (0.0, 0.0)
    };
    const SCRIPT: &str = include_str!("ocr_find.py");
    let oxs = format!("{ox:.0}");
    let oys = format!("{oy:.0}");
    let found = py_json("ocr_find.py", SCRIPT, &[&work_s, query, mode, &oxs, &oys]).unwrap_or(Value::Array(vec![]));
    let _ = std::fs::remove_file(&work);
    found
}

fn ocr_matches(query: &str, all: bool, w: Option<&Win>) -> Vec<Value> {
    let mode = if all { "all" } else { "" };
    ocr_on(query, mode, w).as_array().cloned().unwrap_or_default().into_iter().filter(usable_hit).collect()
}

fn ocr_lines(w: Option<&Win>) -> Vec<String> {
    ocr_on(".", "lines", w).as_array().map(|a| a.iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect()).unwrap_or_default()
}

fn find_places(app: &str, query: &str, w: Option<&Win>) -> Vec<Value> {
    let mut hits: Vec<Value> = atspi_find(app, query).into_iter().filter(usable_hit).collect();
    if hits.is_empty() {
        hits = ocr_matches(query, true, w);
    }
    hits
}

fn click_xy(x: f64, y: f64) -> Result<(), String> {
    xdotool(&["mousemove", "--", &format!("{x:.0}"), &format!("{y:.0}"), "click", "1"]).map(|_| ())
}

fn bounds_center(b: &[Value]) -> Option<(f64, f64)> {
    if b.len() != 4 { return None; }
    Some((b[0].as_f64()? + b[2].as_f64()? / 2.0, b[1].as_f64()? + b[3].as_f64()? / 2.0))
}

/// The control a step means: "#id" from read_window, or its label.
fn control_name(step: &Value) -> Option<String> {
    if let Some(id) = step.get("id").and_then(|v| v.as_u64()) {
        return Some(format!("#{id}"));
    }
    step.get("field").and_then(|f| f.as_str()).map(str::trim).filter(|f| !f.is_empty()).map(str::to_string)
}

fn do_act(plan: &Value) -> Result<Value, String> {
    let wayland = wl::native();
    let wins = match windows() {
        Ok(w) => w,
        Err(_) if wayland => Vec::new(),
        Err(e) => return Err(e),
    };
    let window = match plan.get("window") {
        None | Some(Value::Null) => None,
        Some(Value::String(s)) => Some(s.clone()),
        Some(Value::Number(n)) if n.as_u64().is_some() => Some(format!("0x{:x}", n.as_u64().unwrap_or(0))),
        Some(other) => return Err(format!("{other} isn't a window id.")),
    };
    let target = window.map(|id| format!("window:{id}"))
        .or_else(|| plan.get("app").and_then(|v| v.as_str()).map(|a| {
            if a == "front" || a == "screen" { a.to_string() } else { format!("app:{a}") }
        }))
        .unwrap_or_else(|| "front".into());
    // Native Wayland windows are invisible to wmctrl. "Front" with nothing to say which window that is stays unknown:
    // the pointer still works there, but nothing is typed. A named app that isn't found is an error, never "whatever
    // has the keyboard".
    let w = if target == "front" && wayland && !wins.first().is_some_and(|w| w.id.starts_with("shell-")) && focused_app().is_none() && active_window_id().is_none() {
        Win { id: "wayland".into(), title: String::new(), app: String::new(), class: String::new(), bounds: [0.0; 4] }
    } else {
        resolve(&target, &wins)?
    };
    refuse_hands_off(&w)?;
    let native = w.id == "wayland";
    if !native {
        activate(&w)?;
    }
    let steps = plan.get("steps").and_then(|s| s.as_array()).ok_or("act needs steps")?;
    let mut done = Vec::new();
    for (i, step) in steps.iter().enumerate() {
        let action = step.get("do").and_then(|d| d.as_str()).unwrap_or("");
        progress(json!({ "ev": "step", "bounds": w.bounds, "i": i }));
        let mut said = action.to_string();
        match action {
            "wait" => {
                let ms = step.get("ms").and_then(|m| m.as_u64()).unwrap_or_else(|| {
                    (step.get("seconds").and_then(|s| s.as_f64()).unwrap_or(0.3) * 1000.0) as u64
                });
                std::thread::sleep(std::time::Duration::from_millis(ms.min(10_000)));
            }
            "move" | "click_at" => {
                let x = step.get("x").and_then(|v| v.as_f64()).ok_or("click_at needs x")?;
                let y = step.get("y").and_then(|v| v.as_f64()).ok_or("click_at needs y")?;
                let (sx, sy) = if step.get("global").and_then(|g| g.as_bool()).unwrap_or(false) {
                    (x, y)
                } else {
                    (w.bounds[0] + x, w.bounds[1] + y)
                };
                progress(json!({ "ev": "borrow" }));
                if action == "move" {
                    xdotool(&["mousemove", "--", &format!("{sx:.0}"), &format!("{sy:.0}")])?;
                    said = format!("moved to {:.0},{:.0}", sx, sy);
                } else {
                    click_xy(sx, sy)?;
                    said = format!("click_at {:.0},{:.0}", sx, sy);
                }
            }
            "click" | "press_button" | "click_text" => {
                if let Some(text) = step.get("text").and_then(|t| t.as_str()).or_else(|| step.get("field").and_then(|t| t.as_str())) {
                    in_front(&w)?;
                    if native && atspi_act("press", &w.app, text, "").unwrap_or(false) {
                        done.push(json!(format!("clicked \"{text}\"")));
                        continue;
                    }
                    // A native window's own positions aren't screen positions: there only what's seen on the screen counts.
                    // The shell knows where the window is, so words are looked for inside it only.
                    let shell = w.id.starts_with("shell-");
                    if shell && atspi_act("press", &w.app, text, "").unwrap_or(false) {
                        done.push(json!(format!("clicked \"{text}\"")));
                        continue;
                    }
                    let found = if native { ocr_matches(text, true, None) } else if shell { ocr_matches(text, true, Some(&w)) } else { find_places(&w.app, text, Some(&w)) };
                    let exact: Vec<Value> = found.iter().filter(|h| {
                        h.get("match").and_then(|m| m.as_str()) == Some("exact")
                            || h.get("text").and_then(|t| t.as_str()).map(|t| t.eq_ignore_ascii_case(text)).unwrap_or(false)
                    }).cloned().collect();
                    let hits = if exact.is_empty() { found } else { exact };
                    if hits.is_empty() {
                        return Err(format!("Step {}: no visible text \"{text}\" in {}.", i + 1, w.app));
                    }
                    if hits.len() > 1 {
                        return Err(format!("Step {}: \"{text}\" appears {} times on screen, so I didn't guess which.", i + 1, hits.len()));
                    }
                    let b = hits[0].get("bounds").and_then(|b| b.as_array()).ok_or("That match has no screen bounds.")?;
                    let (x, y) = bounds_center(b).ok_or("That match has no screen bounds.")?;
                    progress(json!({ "ev": "borrow", "bounds": b }));
                    click_xy(x, y)?;
                    said = format!("clicked \"{text}\"");
                } else if let Some(id) = step.get("id").and_then(|v| v.as_u64()) {
                    in_front(&w)?;
                    if native || w.id.starts_with("shell-") {
                        if !atspi_act("press", &w.app, &format!("#{id}"), "")? {
                            return Err(format!("Control {id} can't be pressed that way. Use click_text with its words."));
                        }
                        done.push(json!(format!("clicked id {id}")));
                        continue;
                    }
                    let controls = atspi_controls(&w.app);
                    let c = controls.iter().find(|c| c.get("id").and_then(|i| i.as_u64()) == Some(id))
                        .ok_or_else(|| format!("No control id {id}."))?;
                    let b = c.get("bounds").and_then(|b| b.as_array()).ok_or("That control has no screen bounds.")?;
                    let (x, y) = bounds_center(b).ok_or("That control has no screen bounds.")?;
                    progress(json!({ "ev": "borrow", "bounds": b }));
                    click_xy(x, y)?;
                    said = format!("clicked id {id}");
                } else {
                    let btn = step.get("button").and_then(|b| b.as_u64()).unwrap_or(1).clamp(1, 3);
                    let n = step.get("count").and_then(|c| c.as_u64()).unwrap_or(1).clamp(1, 3);
                    let b = btn.to_string();
                    for _ in 0..n {
                        xdotool(&["click", &b])?;
                    }
                    said = if btn == 3 { "right-clicked".into() } else if n > 1 { "double-clicked".into() } else { "clicked".into() };
                }
            }
            "type" | "fill" => {
                let text = step.get("text").and_then(|t| t.as_str()).unwrap_or("");
                if action == "fill" {
                    // The named field, never "wherever the cursor is".
                    let field = control_name(step).ok_or("fill needs field or id")?;
                    if !atspi_act("fill", &w.app, &field, text)? {
                        // Found, but the app doesn't take text that way: put the cursor in it and type.
                        in_front(&w)?;
                        if !atspi_act("focus", &w.app, &field, "")? {
                            return Err(format!("I found \"{field}\" but couldn't put the cursor in it, so I typed nothing."));
                        }
                        xdotool(&["key", "--clearmodifiers", "ctrl+a"])?;
                        if text.is_empty() { xdotool(&["key", "--clearmodifiers", "BackSpace"])?; } else { xdotool(&["type", "--clearmodifiers", "--", text])?; }
                        std::thread::sleep(std::time::Duration::from_millis(150));
                        match atspi_value(&w.app, &field) {
                            Some(v) if v.trim() == text.trim() => {}
                            Some(_) => return Err(format!("\"{field}\" didn't take the text.")),
                            None => { done.push(json!(format!("filled \"{field}\", but couldn't confirm the field took it"))); continue; }
                        }
                    }
                    said = format!("filled \"{field}\"");
                } else if !text.is_empty() {
                    in_front(&w)?;
                    xdotool(&["type", "--clearmodifiers", "--", text])?;
                    said = "typed".into();
                }
            }
            "focus" | "choose" | "set" => {
                let field = control_name(step).ok_or_else(|| format!("{action} needs field or id"))?;
                let value = step.get(if action == "choose" { "option" } else { "text" }).and_then(|t| t.as_str()).unwrap_or("on");
                in_front(&w)?;
                if !atspi_act(action, &w.app, &field, value)? {
                    return Err(format!("{} doesn't let me {action} \"{field}\".", w.app));
                }
                said = if action == "choose" { format!("chose \"{value}\" in \"{field}\"") } else { format!("{action} \"{field}\"") };
            }
            "key" => {
                let key = step.get("key").and_then(|k| k.as_str()).ok_or("key needs key")?;
                let mapped = key.replace("cmd+", "ctrl+").replace("command+", "ctrl+");
                in_front(&w)?;
                xdotool(&["key", "--clearmodifiers", &mapped])?;
                said = format!("pressed {mapped}");
            }
            "scroll" => {
                let dir = step.get("direction").and_then(|d| d.as_str()).unwrap_or("");
                let amount = step.get("amount").and_then(|v| v.as_i64()).or_else(|| step.get("dy").and_then(|v| v.as_i64()).map(|d| d.abs())).unwrap_or(3).unsigned_abs().min(20);
                let btn = match dir {
                    "up" => "4",
                    "left" => "6",
                    "right" => "7",
                    "down" => "5",
                    _ => if step.get("dy").and_then(|v| v.as_i64()).unwrap_or(1) < 0 { "4" } else { "5" },
                };
                if w.bounds[2] > 2.0 && w.bounds[3] > 2.0 {
                    let cx = w.bounds[0] + w.bounds[2] / 2.0;
                    let cy = w.bounds[1] + w.bounds[3] / 2.0;
                    let _ = xdotool(&["mousemove", "--", &format!("{cx:.0}"), &format!("{cy:.0}")]);
                }
                for _ in 0..amount.max(1) {
                    xdotool(&["click", btn])?;
                }
                said = format!("scrolled {}", if dir.is_empty() { "down" } else { dir });
            }
            "drag" => {
                let x = step.get("x").and_then(|v| v.as_f64()).ok_or("drag needs x")?;
                let y = step.get("y").and_then(|v| v.as_f64()).ok_or("drag needs y")?;
                let x2 = step.get("x2").and_then(|v| v.as_f64()).ok_or("drag needs x2")?;
                let y2 = step.get("y2").and_then(|v| v.as_f64()).ok_or("drag needs y2")?;
                let (sx, sy, ex, ey) = if step.get("global").and_then(|g| g.as_bool()).unwrap_or(false) {
                    (x, y, x2, y2)
                } else {
                    (w.bounds[0] + x, w.bounds[1] + y, w.bounds[0] + x2, w.bounds[1] + y2)
                };
                progress(json!({ "ev": "borrow" }));
                xdotool(&["mousemove", "--", &format!("{sx:.0}"), &format!("{sy:.0}"), "mousedown", "1"])?;
                let steps_n = 8;
                for i in 1..=steps_n {
                    let t = i as f64 / steps_n as f64;
                    let mx = sx + (ex - sx) * t;
                    let my = sy + (ey - sy) * t;
                    xdotool(&["mousemove", "--", &format!("{mx:.0}"), &format!("{my:.0}")])?;
                }
                xdotool(&["mouseup", "1"])?;
                said = format!("drew to {ex:.0},{ey:.0}");
            }
            other => return Err(format!("Unknown step: {other}")),
        }
        done.push(json!(said));
    }
    Ok(json!({ "ok": true, "done": done, "window": win_json(&w) }))
}

fn self_test() -> ! {
    let mut bad = 0;
    for (name, ok) in logic::self_test() {
        println!("{} {name}", if ok { "ok" } else { "FAIL" });
        bad += usize::from(!ok);
    }
    std::process::exit(i32::from(bad > 0))
}

fn smoke() -> ! {
    // X11 smoke: list windows, locate front, refuse a terminal if one is open.
    let wins = match parse_wmctrl_list() {
        Ok(w) => w,
        Err(e) => {
            eprintln!("smoke skip: {e} (need wmctrl on an X11 / XWayland session)");
            std::process::exit(0);
        }
    };
    let mut bad = 0;
    if !wins.is_empty() { println!("ok windows listed ({})", wins.len()); } else { println!("FAIL no windows"); bad += 1; }
    if let Ok(w) = resolve("front", &wins) {
        println!("ok front is {}", w.title);
        if let Some(term) = wins.iter().find(|w| logic::hands_off(&w.class).is_some()) {
            match refuse_hands_off(term) {
                Err(_) => println!("ok refuses hands-off {}", term.class),
                Ok(()) => { println!("FAIL did not refuse {}", term.class); bad += 1; }
            }
        } else {
            println!("ok no terminal open to refuse (skipped)");
        }
    } else {
        println!("FAIL resolve front");
        bad += 1;
    }
    std::process::exit(i32::from(bad > 0))
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let Some(cmd) = args.first().cloned() else { fail("no command") };
    match cmd.as_str() {
        "--self-test" => self_test(),
        "--smoke" => smoke(),
        "trusted" | "guide" | "screencheck" => out(json!({ "ok": false, "unsupported": true, "error": "Not needed on Linux." })),
        "ready" => {
            if wl::native() {
                match wl::ready() {
                    Ok(()) => out(json!({ "ok": true, "ready": true })),
                    Err(e) => fail(&e),
                }
            }
            out(json!({ "ok": true, "ready": true }));
        }
        "windows" => match windows() {
            Ok(wins) => out(json!({ "ok": true, "windows": wins.iter().take(30).map(win_json).collect::<Vec<_>>() })),
            Err(e) => fail(&e),
        },
        "front" => {
            let wins = windows().unwrap_or_default();
            match resolve("front", &wins) {
                Ok(w) => out(json!({ "ok": true, "app": w.app, "title": w.title, "window": win_json(&w) })),
                Err(e) => fail(&e),
            }
        }
        "locate" => {
            let target = args.get(1).map(String::as_str).unwrap_or("front");
            if target == "screen" {
                out(json!({ "ok": true, "what": "screen" }));
            }
            match resolve(target, &windows().unwrap_or_default()) {
                Ok(w) => out(json!({ "ok": true, "window": win_json(&w) })),
                Err(e) => fail(&e),
            }
        }
        "capture" => {
            let file = args.get(1).map(String::as_str).unwrap_or("");
            if file.is_empty() { fail("usage: capture <out.jpg> front|app:<name>|window:<id>|screen"); }
            let target = args.get(2).map(String::as_str).unwrap_or("front");
            if target == "screen" {
                if let Err(e) = capture_jpeg(file, None) { fail(&e); }
                out(json!({ "ok": true, "file": file, "what": "screen" }));
            }
            match resolve(target, &windows().unwrap_or_default()) {
                Ok(w) => {
                    if let Err(e) = capture_jpeg(file, Some(&w)) { fail(&e); }
                    out(json!({ "ok": true, "file": file, "window": win_json(&w) }));
                }
                Err(e) => fail(&e),
            }
        }
        "ui" => {
            let target = args.get(1).map(String::as_str).unwrap_or("front");
            match resolve(target, &windows().unwrap_or_default()) {
                Ok(w) => {
                    let mut controls = atspi_controls(&w.app);
                    let page = ["push button", "button", "link", "page tab", "tab", "entry", "text", "menu item", "check box"];
                    let texts = if controls.iter().any(|c| page.contains(&c.get("role").and_then(|r| r.as_str()).unwrap_or(""))) {
                        vec![]
                    } else {
                        ocr_lines(Some(&w))
                    };
                    if controls.is_empty() {
                        for (i, line) in texts.iter().enumerate() {
                            controls.push(json!({ "id": i + 1, "role": "text", "label": line, "bounds": Value::Null }));
                        }
                    }
                    out(json!({ "ok": true, "window": win_json(&w), "controls": controls, "texts": texts, "elsewhere": [] }));
                }
                Err(e) => fail(&e),
            }
        }
        "act" => {
            let raw = args.get(1).map(String::as_str).unwrap_or("");
            let plan: Value = match serde_json::from_str(raw) {
                Ok(v) => v,
                Err(_) => fail("usage: act '<json>'"),
            };
            match do_act(&plan) {
                Ok(v) => out(v),
                Err(e) => out(json!({ "ok": false, "error": e })),
            }
        }
        "select" => {
            let Some(file) = args.get(1).map(String::as_str) else { fail("usage: select <out.png>") };
            match select_area(file) {
                Ok(true) => out(json!({ "ok": true, "file": file })),
                Ok(false) => out(json!({ "ok": false, "cancelled": true })),
                Err(e) => fail(&e),
            }
        }
        "find-text" => {
            let target = args.get(1).map(String::as_str).unwrap_or("front");
            let query = args.get(2).map(String::as_str).unwrap_or("");
            if query.is_empty() { fail("usage: find-text <target> <text>"); }
            let wins = windows().unwrap_or_default();
            let w = resolve(if target == "screen" { "front" } else { target }, &wins).ok();
            let app = w.as_ref().map(|w| w.app.as_str()).unwrap_or(target);
            let crop = if target == "screen" { None } else { w.as_ref() };
            let mut matches = find_places(app, query, crop);
            if let Some(w) = w.as_ref() {
                for m in &mut matches {
                    if let Some(obj) = m.as_object_mut() {
                        obj.insert("window".into(), win_json(w));
                    }
                }
            }
            out(json!({ "ok": true, "matches": matches }));
        }
        "ocr-find" => {
            let target = args.get(1).map(String::as_str).unwrap_or("front");
            let query = args.get(2).map(String::as_str).unwrap_or("");
            if query.is_empty() { fail("usage: ocr-find <target> <text> [all]"); }
            let all = args.get(3).map(String::as_str) == Some("all");
            let wins = windows().unwrap_or_default();
            let w = if target == "screen" { None } else { resolve(target, &wins).ok() };
            out(json!({ "ok": true, "matches": ocr_matches(query, all, w.as_ref()) }));
        }
        "locate-control" | "refine" => {
            out(json!({ "ok": false, "unsupported": true, "error": format!("{cmd} is not available in the Linux hands helper yet.") }));
        }
        other => fail(&format!("{other}: unknown command")),
    }
}

/// Drag an area of the screen into `file` (PNG). Ok(true) saved, Ok(false) cancelled (Esc / close).
///
/// Built-in GTK overlay first (works on Wayland via XWayland): GNOME's own area UI is often denied, and
/// flameshot/gnome-screenshot can open an invisible or broken picker when Jarvis has forced GDK_BACKEND=x11.
fn select_area(file: &str) -> Result<bool, String> {
    let _ = std::fs::remove_file(file);
    match select_area_gtk(file) {
        Ok(v) => return Ok(v),
        Err(e) => eprintln!("gtk area select: {e}"),
    }

    let have = |c: &str| Command::new("which").arg(c).stdout(Stdio::null()).stderr(Stdio::null()).status().map(|s| s.success()).unwrap_or(false);
    let scrub = |cmd: &mut Command| {
        cmd.env_remove("GDK_BACKEND");
    };

    if have("flameshot") {
        let mut cmd = Command::new("flameshot");
        scrub(&mut cmd);
        let o = cmd.args(["gui", "-r"]).stdout(Stdio::piped()).stderr(Stdio::piped()).output().map_err(|e| format!("flameshot: {e}"))?;
        if o.status.success() && o.stdout.len() > 64 {
            std::fs::write(file, &o.stdout).map_err(|e| e.to_string())?;
            return Ok(true);
        }
        if o.stdout.is_empty() {
            return Ok(false);
        }
    }

    if have("gnome-screenshot") {
        let mut cmd = Command::new("gnome-screenshot");
        scrub(&mut cmd);
        let st = cmd.args(["-a", "-f", file]).status().map_err(|e| format!("gnome-screenshot: {e}"))?;
        if area_file_ok(file) {
            return Ok(true);
        }
        if !st.success() {
            return Ok(false);
        }
    }

    if have("import") {
        let mut cmd = Command::new("import");
        scrub(&mut cmd);
        let st = cmd.arg(file).status().map_err(|e| format!("import: {e}"))?;
        if area_file_ok(file) {
            return Ok(true);
        }
        if !st.success() {
            return Ok(false);
        }
    }

    Err("Ask About an Area couldn't open a region picker (needs Python3 + GTK3, or flameshot).".into())
}

/// Writes the bundled select_area.py to a temp file and runs it under X11.
fn select_area_gtk(file: &str) -> Result<bool, String> {
    const SCRIPT: &str = include_str!("../select_area.py");
    let dir = std::env::temp_dir().join(format!("jarvis-select-{}", std::process::id()));
    let _ = std::fs::create_dir_all(&dir);
    let script = dir.join("select_area.py");
    std::fs::write(&script, SCRIPT).map_err(|e| e.to_string())?;
    let o = Command::new("python3")
        .arg(&script)
        .arg(file)
        .env("GDK_BACKEND", "x11")
        .env_remove("PYTHONHOME")
        .env_remove("PYTHONPATH")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .map_err(|e| format!("python3: {e}"))?;
    let _ = std::fs::remove_dir_all(&dir);
    if o.status.success() && area_file_ok(file) {
        return Ok(true);
    }
    // Exit 2 = cancelled (Esc / tiny drag).
    if o.status.code() == Some(2) {
        return Ok(false);
    }
    let err = String::from_utf8_lossy(&o.stderr);
    Err(if err.trim().is_empty() {
        format!("select overlay failed (exit {:?})", o.status.code())
    } else {
        err.trim().to_string()
    })
}

fn area_file_ok(file: &str) -> bool {
    Path::new(file).is_file() && std::fs::metadata(file).map(|m| m.len() > 64).unwrap_or(false)
}
