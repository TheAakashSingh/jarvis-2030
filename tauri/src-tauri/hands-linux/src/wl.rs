//! Pointer and keyboard on a Wayland session: the RemoteDesktop portal, through wl_hands.py (built into this binary,
//! started on first use, then kept running for a while so the session and its one-time permission carry over).
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::Mutex;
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
    BufReader::new(s).read_line(&mut answer).map_err(|_| "The desktop hasn't let Jarvis use the mouse and keyboard yet. Look for its \"Allow remote interaction\" question, turn that on and press Share.".to_string())?;
    Ok(answer)
}

static STARTING: Mutex<()> = Mutex::new(());

/// One RemoteDesktop session only. Extra helpers keep answering "ok" on a stolen socket name while the
/// compositor still sends the real pointer to an older session, so the cursor never moves.
fn reap_stale(sock: &PathBuf) {
    let sock_s = sock.to_string_lossy().into_owned();
    if let Ok(dir) = std::fs::read_dir("/proc") {
        for ent in dir.flatten() {
            let pid = ent.file_name();
            let Some(pid) = pid.to_str() else { continue };
            if !pid.chars().all(|c| c.is_ascii_digit()) {
                continue;
            }
            let cmd = std::fs::read(ent.path().join("cmdline")).unwrap_or_default();
            let cmd = String::from_utf8_lossy(&cmd).replace('\0', " ");
            if cmd.contains("jarvis-wl-hands.py") && cmd.contains(&sock_s) {
                let _ = Command::new("kill").arg(pid).stdout(Stdio::null()).stderr(Stdio::null()).status();
            }
        }
    }
    let _ = std::fs::remove_file(sock);
}

fn ask_ops(line: String) -> Result<String, String> {
    let sock = runtime_dir().join("jarvis-wl-hands.sock");
    // Only the warm-up waits for the desktop's "Allow remote interaction?" question. An action that finds it still
    // unanswered says so soon, instead of looking stuck for minutes.
    let wait = Duration::from_secs(if line.contains("\"ops\":[]") { 300 } else { 12 });
    let answer = match ask(&sock, &line, wait) {
        Ok(a) => a,
        // It is there and waiting for that answer: starting another would only ask again.
        Err(e) if e.contains("Allow remote interaction") => return Err(e),
        Err(_) => {
            let _guard = STARTING.lock().unwrap_or_else(|e| e.into_inner());
            if let Ok(a) = ask(&sock, &line, wait) {
                a
            } else {
                reap_stale(&sock);
                let script = runtime_dir().join("jarvis-wl-hands.py");
                std::fs::write(&script, SCRIPT).map_err(|e| format!("Wayland helper: {e}"))?;
                Command::new("python3")
                    .arg(&script)
                    .arg(&sock)
                    .arg(token_file())
                    .env_remove("PYTHONHOME")
                    .env_remove("PYTHONPATH")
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
        }
    };
    let v: serde_json::Value = serde_json::from_str(answer.trim()).map_err(|_| "bad answer from the Wayland helper".to_string())?;
    if v["ok"].as_bool() == Some(true) {
        Ok(String::new())
    } else {
        Err(v["error"].as_str().unwrap_or("Wayland input failed").to_string())
    }
}

/// Starts the RemoteDesktop helper (and asks once if needed) without moving the pointer.
pub fn ready() -> Result<(), String> {
    ask_ops(serde_json::json!({ "ops": [] }).to_string()).map(|_| ())
}

pub fn xdotool(args: &[&str]) -> Result<String, String> {
    let ops = crate::logic::xdotool_ops(args)?;
    let line = serde_json::json!({ "ops": ops }).to_string();
    ask_ops(line)
}
