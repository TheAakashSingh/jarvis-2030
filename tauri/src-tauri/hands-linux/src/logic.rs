//! Pure logic for the Linux hands helper: HANDS_OFF apps and fuzzy matching. Shared with `--self-test`.

/// Fuzzy app match: "browser" finds a known browser; otherwise a case-insensitive match on the app or class name.
pub fn app_matches(app: &str, class: &str, want: &str) -> bool {
    let w = want.trim().to_lowercase();
    if w.is_empty() {
        return false;
    }
    if ["browser", "web browser", "my browser"].contains(&w.as_str()) {
        return is_browser(app) || is_browser(class);
    }
    [app.to_lowercase(), class.to_lowercase()]
        .iter()
        .any(|a| !a.is_empty() && (a == &w || a.contains(&w) || w.contains(a.as_str())))
}

pub fn is_browser(name: &str) -> bool {
    let n = name.to_lowercase();
    [
        "firefox", "chrome", "chromium", "brave", "opera", "vivaldi", "edge", "microsoft-edge", "epiphany", "gnome-web",
    ]
    .iter()
    .any(|b| n.contains(b))
}

/// Apps Sidekick may point at but never type or click in (by WM_CLASS / process name): terminals and password apps.
pub fn hands_off(name: &str) -> Option<&'static str> {
    let n = name.to_lowercase();
    let key = n.rsplit('/').next().unwrap_or(&n);
    Some(match key {
        "gnome-terminal" | "gnome-terminal-server" | "kgx" | "console" => "Terminal",
        "kitty" => "Kitty",
        "alacritty" => "Alacritty",
        "wezterm" | "org.wezfurlong.wezterm" => "WezTerm",
        "xterm" | "uxterm" => "xterm",
        "konsole" => "Konsole",
        "tilix" => "Tilix",
        "terminator" => "Terminator",
        "xfce4-terminal" => "XFCE Terminal",
        "ptyxis" => "Ptyxis",
        "foot" | "footclient" => "foot",
        "hyper" => "Hyper",
        "tabby" => "Tabby",
        "warp" | "dev.warp.warp-terminal" => "Warp",
        "ssh" | "ssh-askpass" | "lxqt-openssh-askpass" => "SSH",
        "1password" => "1Password",
        "bitwarden" => "Bitwarden",
        "keepassxc" | "keepass" => "KeePassXC",
        "gnome-keyring-prompt" | "polkit-gnome-authentication-agent-1" => "Authentication",
        "gparted" | "gpartedbin" => "GParted",
        _ => return None,
    })
}

/// An xdotool command line as Wayland portal steps (wl_hands.py): mousemove, click (1-3 buttons, 4-7 scroll), key, type.
pub fn xdotool_ops(args: &[&str]) -> Result<Vec<serde_json::Value>, String> {
    use serde_json::json;
    let mut ops = Vec::new();
    let mut i = 0;
    let skip_flags = |i: &mut usize| {
        while *i < args.len() && args[*i].starts_with("--") {
            let done = args[*i] == "--";
            *i += 1;
            if done {
                break;
            }
        }
    };
    while i < args.len() {
        match args[i] {
            "mousemove" => {
                i += 1;
                skip_flags(&mut i);
                let x: f64 = args.get(i).and_then(|v| v.parse().ok()).ok_or("mousemove needs x")?;
                let y: f64 = args.get(i + 1).and_then(|v| v.parse().ok()).ok_or("mousemove needs y")?;
                ops.push(json!({ "op": "move", "x": x, "y": y }));
                i += 2;
            }
            "click" => {
                i += 1;
                skip_flags(&mut i);
                let b: i64 = args.get(i).and_then(|v| v.parse().ok()).ok_or("click needs a button")?;
                ops.push(match b {
                    4 => json!({ "op": "scroll", "axis": 0, "steps": -1 }),
                    5 => json!({ "op": "scroll", "axis": 0, "steps": 1 }),
                    6 => json!({ "op": "scroll", "axis": 1, "steps": -1 }),
                    7 => json!({ "op": "scroll", "axis": 1, "steps": 1 }),
                    b => json!({ "op": "click", "button": b }),
                });
                i += 1;
            }
            "key" => {
                i += 1;
                skip_flags(&mut i);
                let combo = args.get(i).ok_or("key needs a key")?;
                ops.push(json!({ "op": "key", "combo": combo }));
                i += 1;
            }
            "type" => {
                i += 1;
                skip_flags(&mut i);
                let text = args.get(i).ok_or("type needs text")?;
                ops.push(json!({ "op": "type", "text": text }));
                i += 1;
            }
            "mousedown" => {
                i += 1;
                skip_flags(&mut i);
                let b: i64 = args.get(i).and_then(|v| v.parse().ok()).unwrap_or(1);
                ops.push(json!({ "op": "down", "button": b }));
                i += 1;
            }
            "mouseup" => {
                i += 1;
                skip_flags(&mut i);
                let b: i64 = args.get(i).and_then(|v| v.parse().ok()).unwrap_or(1);
                ops.push(json!({ "op": "up", "button": b }));
                i += 1;
            }
            other => return Err(format!("no Wayland way to do xdotool {other}")),
        }
    }
    Ok(ops)
}

pub fn self_test() -> Vec<(&'static str, bool)> {
    vec![
        ("browser match finds firefox", app_matches("Firefox", "Navigator", "browser")),
        ("app name match", app_matches("Text Editor", "gedit", "gedit")),
        ("empty want is no match", !app_matches("Firefox", "Navigator", "")),
        ("terminals are hands-off", hands_off("gnome-terminal").is_some() && hands_off("kitty").is_some()),
        ("password apps are hands-off", hands_off("keepassxc").is_some() && hands_off("1password").is_some()),
        ("normal apps are not hands-off", hands_off("gedit").is_none() && hands_off("firefox").is_none()),
        ("wayland: move and click", xdotool_ops(&["mousemove", "--", "10", "20", "click", "1"]).map(|o| o.len() == 2 && o[0]["op"] == "move" && o[1]["button"] == 1).unwrap_or(false)),
        ("wayland: scroll down", xdotool_ops(&["click", "5"]).map(|o| o[0]["op"] == "scroll" && o[0]["steps"] == 1).unwrap_or(false)),
        ("wayland: key combo", xdotool_ops(&["key", "--clearmodifiers", "ctrl+a"]).map(|o| o[0]["combo"] == "ctrl+a").unwrap_or(false)),
        ("wayland: type keeps dashes", xdotool_ops(&["type", "--clearmodifiers", "--", "--help me"]).map(|o| o[0]["text"] == "--help me").unwrap_or(false)),
        ("wayland: drag press and release", xdotool_ops(&["mousedown", "1", "mousemove", "--", "40", "50", "mouseup", "1"]).map(|o| o.len() == 3 && o[0]["op"] == "down" && o[2]["op"] == "up").unwrap_or(false)),
        ("wayland: unknown is an error", xdotool_ops(&["windowactivate", "1"]).is_err()),
        ("label contains the spoken words", label_matches("10 Hours Spa Music - Relaxing", "10 Hours Spa Music")),
        ("empty label is no match", !label_matches("", "Save")),
    ]
}

/// True when a control or OCR line is the words the user asked to click.
pub fn label_matches(label: &str, want: &str) -> bool {
    let a = label.trim().to_lowercase();
    let b = want.trim().to_lowercase();
    !a.is_empty() && !b.is_empty() && (a == b || a.contains(&b))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn logic_ok() {
        for (name, ok) in self_test() {
            assert!(ok, "{name}");
        }
    }
}
