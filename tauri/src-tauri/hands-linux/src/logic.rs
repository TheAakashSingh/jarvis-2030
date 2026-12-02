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

pub fn self_test() -> Vec<(&'static str, bool)> {
    vec![
        ("browser match finds firefox", app_matches("Firefox", "Navigator", "browser")),
        ("app name match", app_matches("Text Editor", "gedit", "gedit")),
        ("empty want is no match", !app_matches("Firefox", "Navigator", "")),
        ("terminals are hands-off", hands_off("gnome-terminal").is_some() && hands_off("kitty").is_some()),
        ("password apps are hands-off", hands_off("keepassxc").is_some() && hands_off("1password").is_some()),
        ("normal apps are not hands-off", hands_off("gedit").is_none() && hands_off("firefox").is_none()),
    ]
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
