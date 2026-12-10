// Hands helper for Jarvis on Linux (X11 / XWayland): twin of hands-win and hands/main.swift.
// Same commands, same JSON: one command per run, one JSON object on stdout, live progress as "@"-prefixed
// JSON lines on stderr. Relies on wmctrl + xdotool (and python3 + AT-SPI for ui). On a Wayland session the pointer
// and keyboard go through the desktop's RemoteDesktop portal instead (wl.rs), which asks the user once.
//
//   jarvis-hands windows | front | locate <target> | capture <out.jpg> <target>
//   jarvis-hands ui <target> [controls] | act <json> | select <out.png>
//   jarvis-hands --self-test | --smoke
use serde_json::{json, Value};
use std::io::Write;
use std::path::Path;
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

fn win_json(w: &Win) -> Value {
    json!({
        "id": w.id,
        "title": w.title,
        "app": w.app,
        "bundle": w.class,
        "bounds": w.bounds,
    })
}

fn resolve(target: &str, wins: &[Win]) -> Result<Win, String> {
    if target == "front" || target == "screen" {
        return wins.first().cloned().ok_or_else(|| "No windows are open.".into());
    }
    if let Some(id) = target.strip_prefix("window:") {
        return wins.iter().find(|w| w.id.eq_ignore_ascii_case(id) || w.id.trim_start_matches("0x").eq_ignore_ascii_case(id.trim_start_matches("0x")))
            .cloned()
            .ok_or_else(|| format!("No window {id}."));
    }
    if let Some(name) = target.strip_prefix("app:") {
        return wins.iter().find(|w| logic::app_matches(&w.app, &w.class, name) || w.title.to_lowercase().contains(&name.to_lowercase()))
            .cloned()
            .ok_or_else(|| format!("No open window for {name}."));
    }
    wins.iter().find(|w| logic::app_matches(&w.app, &w.class, target) || w.title.to_lowercase().contains(&target.to_lowercase()))
        .cloned()
        .ok_or_else(|| format!("No open window for {target}."))
}

fn refuse_hands_off(w: &Win) -> Result<(), String> {
    if let Some(label) = logic::hands_off(&w.class).or_else(|| logic::hands_off(&w.app)) {
        return Err(format!("{label} is hands-off: I won't type or click there."));
    }
    Ok(())
}

fn activate(w: &Win) -> Result<(), String> {
    run("wmctrl", &["-i", "-a", &w.id]).map(|_| ())
}

fn xdotool(args: &[&str]) -> Result<String, String> {
    if wl::native() {
        return wl::xdotool(args);
    }
    run("xdotool", args)
}

fn capture_jpeg(path: &str, w: Option<&Win>) -> Result<(), String> {
    if let Some(w) = w {
        let [x, y, ww, hh] = w.bounds;
        let geo = format!("{ww}x{hh}+{x}+{y}");
        // ImageMagick import; falls back to scrot with geometry.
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
    // Best-effort AT-SPI listing through python3 (gi / Atspi). Empty when AT-SPI isn't usable.
    let script = r#"
import json, sys
try:
    import gi
    gi.require_version('Atspi', '2.0')
    from gi.repository import Atspi
except Exception:
    print('[]'); raise SystemExit(0)
Atspi.init()
want = sys.argv[1].lower()
out = []
desk = Atspi.get_desktop(0)
for i in range(desk.get_child_count()):
    app = desk.get_child_at_index(i)
    if not app: continue
    name = (app.get_name() or '').lower()
    if want and want not in name and want not in (app.get_role_name() or '').lower():
        # still search children of every app; role Application name varies
        pass
    def walk(n, depth=0):
        if n is None or depth > 8 or len(out) >= 80: return
        try:
            role = n.get_role_name() or ''
            label = n.get_name() or ''
            if role in ('push button','button','check box','radio button','text','entry','password text','link','menu item','tab','combo box','slider') or label:
                try:
                    c = n.get_component()
                    if c:
                        ext = c.get_extents(Atspi.CoordType.SCREEN)
                        bounds = [ext.x, ext.y, ext.width, ext.height]
                    else:
                        bounds = None
                except Exception:
                    bounds = None
                if label or role:
                    out.append({'id': len(out)+1, 'role': role, 'label': label, 'bounds': bounds})
            for j in range(n.get_child_count() or 0):
                walk(n.get_child_at_index(j), depth+1)
        except Exception:
            return
    walk(app)
print(json.dumps(out[:60]))
"#;
    let o = Command::new("python3").args(["-c", script, app]).stdout(Stdio::piped()).stderr(Stdio::null()).output();
    match o {
        Ok(o) if o.status.success() => serde_json::from_slice(&o.stdout).unwrap_or_else(|_| vec![]),
        _ => vec![],
    }
}

fn do_act(plan: &Value) -> Result<Value, String> {
    let wayland = wl::native();
    let wins = match parse_wmctrl_list() {
        Ok(w) => w,
        Err(_) if wayland => Vec::new(),
        Err(e) => return Err(e),
    };
    let target = plan.get("window").and_then(|v| v.as_str()).map(|id| format!("window:{id}"))
        .or_else(|| plan.get("app").and_then(|v| v.as_str()).map(|a| format!("app:{a}")))
        .unwrap_or_else(|| "front".into());
    // Wayland: native windows are invisible to wmctrl, so a target it can't find is the window that has focus now
    // (the one the user is looking at, or the one just opened); clicks are then screen coordinates.
    let (w, focused) = match resolve(&target, &wins) {
        Ok(w) => (w, false),
        Err(_) if wayland => {
            let name = target.split_once(':').map(|(_, n)| n).unwrap_or(&target).to_string();
            (Win { id: "wayland".into(), title: String::new(), app: name.clone(), class: name, bounds: [0.0, 0.0, 0.0, 0.0] }, true)
        }
        Err(e) => return Err(e),
    };
    refuse_hands_off(&w)?;
    if !focused {
        activate(&w)?;
    }
    let steps = plan.get("steps").and_then(|s| s.as_array()).ok_or("act needs steps")?;
    let mut done = Vec::new();
    for (i, step) in steps.iter().enumerate() {
        let action = step.get("do").and_then(|d| d.as_str()).unwrap_or("");
        progress(json!({ "ev": "step", "bounds": w.bounds, "i": i }));
        match action {
            "wait" => {
                let ms = step.get("ms").and_then(|m| m.as_u64()).unwrap_or(300);
                std::thread::sleep(std::time::Duration::from_millis(ms.min(10_000)));
            }
            "click_at" => {
                let x = step.get("x").and_then(|v| v.as_f64()).ok_or("click_at needs x")?;
                let y = step.get("y").and_then(|v| v.as_f64()).ok_or("click_at needs y")?;
                let (sx, sy) = if step.get("global").and_then(|g| g.as_bool()).unwrap_or(false) {
                    (x, y)
                } else {
                    (w.bounds[0] + x, w.bounds[1] + y)
                };
                progress(json!({ "ev": "borrow" }));
                xdotool(&["mousemove", "--", &format!("{sx:.0}"), &format!("{sy:.0}"), "click", "1"])?;
            }
            "click" | "press_button" | "click_text" => {
                // Prefer a control match from AT-SPI; otherwise click_text falls back to xdotool search.
                if let Some(text) = step.get("text").and_then(|t| t.as_str()).or_else(|| step.get("field").and_then(|t| t.as_str())) {
                    let controls = atspi_controls(&w.app);
                    if let Some(c) = controls.iter().find(|c| {
                        c.get("label").and_then(|l| l.as_str()).unwrap_or("").eq_ignore_ascii_case(text)
                    }) {
                        if let Some(b) = c.get("bounds").and_then(|b| b.as_array()) {
                            let x = b[0].as_f64().unwrap_or(0.0) + b[2].as_f64().unwrap_or(0.0) / 2.0;
                            let y = b[1].as_f64().unwrap_or(0.0) + b[3].as_f64().unwrap_or(0.0) / 2.0;
                            progress(json!({ "ev": "borrow" }));
                            xdotool(&["mousemove", "--", &format!("{x:.0}"), &format!("{y:.0}"), "click", "1"])?;
                        }
                    } else {
                        // xdotool can't always find by name; report clearly.
                        return Err(format!("No control labeled \"{text}\" was found."));
                    }
                } else if let Some(id) = step.get("id").and_then(|v| v.as_u64()) {
                    let controls = atspi_controls(&w.app);
                    let c = controls.iter().find(|c| c.get("id").and_then(|i| i.as_u64()) == Some(id))
                        .ok_or_else(|| format!("No control id {id}."))?;
                    let b = c.get("bounds").and_then(|b| b.as_array()).ok_or("That control has no screen bounds.")?;
                    let x = b[0].as_f64().unwrap_or(0.0) + b[2].as_f64().unwrap_or(0.0) / 2.0;
                    let y = b[1].as_f64().unwrap_or(0.0) + b[3].as_f64().unwrap_or(0.0) / 2.0;
                    progress(json!({ "ev": "borrow" }));
                    xdotool(&["mousemove", "--", &format!("{x:.0}"), &format!("{y:.0}"), "click", "1"])?;
                } else {
                    return Err("click needs text or id".into());
                }
            }
            "type" | "fill" => {
                let text = step.get("text").and_then(|t| t.as_str()).unwrap_or("");
                if action == "fill" {
                    // Select-all then type (Ctrl+A).
                    xdotool(&["key", "ctrl+a"])?;
                }
                if !text.is_empty() {
                    xdotool(&["type", "--clearmodifiers", "--", text])?;
                }
            }
            "key" => {
                let key = step.get("key").and_then(|k| k.as_str()).ok_or("key needs key")?;
                let mapped = key.replace("cmd+", "ctrl+").replace("command+", "ctrl+").replace('+', "+");
                xdotool(&["key", "--clearmodifiers", &mapped])?;
            }
            "scroll" => {
                let dy = step.get("dy").and_then(|v| v.as_i64()).unwrap_or(-3);
                let btn = if dy < 0 { "4" } else { "5" };
                for _ in 0..dy.unsigned_abs().min(20) {
                    xdotool(&["click", btn])?;
                }
            }
            other => return Err(format!("Unknown step: {other}")),
        }
        done.push(json!({ "i": i, "do": action }));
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
        "windows" => match parse_wmctrl_list() {
            Ok(wins) => out(json!({ "ok": true, "windows": wins.iter().take(30).map(win_json).collect::<Vec<_>>() })),
            Err(e) => fail(&e),
        },
        "front" => match parse_wmctrl_list().and_then(|w| resolve("front", &w)) {
            Ok(w) => out(json!({ "ok": true, "app": w.app, "title": w.title, "window": win_json(&w) })),
            Err(e) => fail(&e),
        },
        "locate" => {
            let target = args.get(1).map(String::as_str).unwrap_or("front");
            if target == "screen" {
                out(json!({ "ok": true, "what": "screen" }));
            }
            match parse_wmctrl_list().and_then(|w| resolve(target, &w)) {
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
            match parse_wmctrl_list().and_then(|wins| resolve(target, &wins)) {
                Ok(w) => {
                    if let Err(e) = capture_jpeg(file, Some(&w)) { fail(&e); }
                    out(json!({ "ok": true, "file": file, "window": win_json(&w) }));
                }
                Err(e) => fail(&e),
            }
        }
        "ui" => {
            let target = args.get(1).map(String::as_str).unwrap_or("front");
            match parse_wmctrl_list().and_then(|wins| resolve(target, &wins)) {
                Ok(w) => {
                    let controls = atspi_controls(&w.app);
                    out(json!({ "ok": true, "window": win_json(&w), "controls": controls, "texts": [], "elsewhere": [], "note": "Linux AT-SPI listing; Wayland apps may be incomplete." }));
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
        "locate-control" | "find-text" | "ocr-find" | "refine" => {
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
