//! Pointer and keyboard on a Wayland session: the RemoteDesktop portal, through wl_hands.py (built into this binary,
//! started on first use, then kept running for a while so the session and its one-time permission carry over).
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

const SCRIPT: &str = include_str!("wl_hands.py");

/// A Wayland session where xdotool can't reach native windows (JARVIS_HANDS_X11=1 keeps xdotool, e.g. for tests).
pub fn native() -> bool {
    std::env::var("XDG_SESSION_TYPE").map(|t| t == "wayland").unwrap_or(false) && std::env::var_os("JARVIS_HANDS_X11").is_none()
}

fn runtime_dir() -> PathBuf {
    std::env::var_os("XDG_RUNTIME_DIR").map(PathBuf::from).unwrap_or_else(std::env::temp_dir)
}

fn token_file() -> PathBuf {
    let data = std::env::var_os("JARVIS_DATA_DIR").map(PathBuf::from).unwrap_or_else(|| {
        PathBuf::from(std::env::var_os("HOME").unwrap_or_default()).join("Jarvis").join("Data")
    });
    data.join("wayland-remote.token")
}

fn ask(sock: &PathBuf, line: &str, wait: Duration) -> Result<String, String> {
    let mut s = UnixStream::connect(sock).map_err(|e| e.to_string())?;
    s.set_read_timeout(Some(wait)).ok();
    s.write_all(line.as_bytes()).map_err(|e| e.to_string())?;
    s.write_all(b"\n").map_err(|e| e.to_string())?;
    let mut answer = String::new();
    BufReader::new(s).read_line(&mut answer).map_err(|e| format!("no answer from the Wayland helper: {e}"))?;
    Ok(answer)
}

pub fn xdotool(args: &[&str]) -> Result<String, String> {
    let ops = crate::logic::xdotool_ops(args)?;
    let line = serde_json::json!({ "ops": ops }).to_string();
    let sock = runtime_dir().join("jarvis-wl-hands.sock");
    // The first request may wait on the desktop's "Allow remote interaction?" dialog.
    let wait = Duration::from_secs(300);
    let answer = match ask(&sock, &line, wait) {
        Ok(a) => a,
        Err(_) => {
            let script = runtime_dir().join("jarvis-wl-hands.py");
            std::fs::write(&script, SCRIPT).map_err(|e| format!("Wayland helper: {e}"))?;
            Command::new("python3")
                .arg(&script)
                .arg(&sock)
                .arg(token_file())
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .map_err(|e| format!("Wayland helper needs python3: {e}"))?;
            let start = Instant::now();
            loop {
                std::thread::sleep(Duration::from_millis(150));
                if let Ok(a) = ask(&sock, &line, wait) {
                    break a;
                }
                if start.elapsed() > Duration::from_secs(10) {
                    return Err("the Wayland helper didn't start (python3 with GObject introspection is needed)".into());
                }
            }
        }
    };
    let v: serde_json::Value = serde_json::from_str(answer.trim()).map_err(|_| "bad answer from the Wayland helper".to_string())?;
    if v["ok"].as_bool() == Some(true) {
        Ok(String::new())
    } else {
        Err(v["error"].as_str().unwrap_or("Wayland input failed").to_string())
    }
}
