// The act command against stand-ins for wmctrl, xprop, xdotool and the accessibility script: which window it goes to,
// and that it does nothing when that window isn't the one in front.
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::process::Command;

struct Desk(PathBuf);

impl Desk {
    /// `active`: the X11 window in front. `python`: what the accessibility script answers, a shell case body on $2.
    fn new(name: &str, active: &str, python: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("jarvis-act-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let log = dir.join("calls");
        let front = dir.join("front");
        std::fs::write(&front, active).unwrap();
        let tool = |n: &str, body: String| {
            let f = dir.join(n);
            std::fs::write(&f, format!("#!/bin/sh\n{body}\n")).unwrap();
            std::fs::set_permissions(&f, std::fs::Permissions::from_mode(0o755)).unwrap();
        };
        tool("wmctrl", format!("if [ \"$1\" = -lxG ]; then\necho '0x01000001  0 0 0 800 600 slack.Slack host Work chat'\necho '0x02000002  0 0 0 800 600 gedit.Gedit host Untitled'\necho '0x03000003  0 0 0 800 600 xterm.XTerm host shell'\nelse echo \"activate $3\" >> {}; [ -e {}/stuck ] || echo \"$3\" | sed 's/0x0*/0x/' > {}; fi", log.display(), dir.display(), front.display()));
        tool("xprop", format!("echo \"_NET_ACTIVE_WINDOW(WINDOW): window id # $(cat {})\"", front.display()));
        tool("xdotool", format!("echo \"xdotool $*\" >> {}", log.display()));
        tool("python3", format!("echo \"py $2 $3 $4 $5\" >> {}\ncase \"$2\" in\n{python}\n*) echo '{{\"ok\":true,\"done\":true}}';; esac", log.display()));
        Desk(dir)
    }
    fn stuck(self) -> Self {
        std::fs::write(self.0.join("stuck"), "").unwrap();
        self
    }
    fn act(&self, plan: &str, wayland: bool) -> (serde_json::Value, String) {
        let mut c = Command::new(env!("CARGO_BIN_EXE_jarvis-hands"));
        c.args(["act", plan]).env("PATH", format!("{}:/usr/bin:/bin", self.0.display())).env("XDG_RUNTIME_DIR", &self.0).env_remove("WAYLAND_DISPLAY");
        c.env("XDG_SESSION_TYPE", if wayland { "wayland" } else { "x11" }).env("JARVIS_HANDS_X11", "1");
        let o = c.output().unwrap();
        (serde_json::from_slice(&o.stdout).unwrap(), std::fs::read_to_string(self.0.join("calls")).unwrap_or_default())
    }
}
impl Drop for Desk {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn a_window_id_goes_to_that_window_however_it_is_written() {
    for (name, id) in [("num", "33554434"), ("hex", "\"0x02000002\""), ("short", "\"0x2000002\"")] {
        let d = Desk::new(name, "0x1000001", "");
        let (r, calls) = d.act(&format!("{{\"window\":{id},\"steps\":[{{\"do\":\"type\",\"text\":\"hello\"}}]}}"), false);
        assert_eq!(r["window"]["app"], "Gedit", "{id}: {r}");
        assert!(calls.contains("xdotool type --clearmodifiers -- hello"), "{calls}");
    }
}

#[test]
fn a_window_that_is_gone_or_unreadable_is_an_error_not_the_first_one() {
    let d = Desk::new("gone", "0x1000001", "");
    for id in ["\"0x0999999\"", "true", "\"wayland\""] {
        let (r, calls) = d.act(&format!("{{\"window\":{id},\"steps\":[{{\"do\":\"type\",\"text\":\"hello\"}}]}}"), false);
        assert_eq!(r["ok"], false, "{id}");
        assert!(!calls.contains("xdotool"), "{calls}");
    }
}

#[test]
fn nothing_is_typed_when_the_window_does_not_come_to_the_front() {
    let d = Desk::new("stuck", "0x1000001", "").stuck();
    let (r, calls) = d.act(r#"{"app":"Gedit","steps":[{"do":"type","text":"secret"}]}"#, false);
    assert!(r["error"].as_str().unwrap().contains("Slack is in front, not Gedit"), "{r}");
    assert!(!calls.contains("xdotool"), "{calls}");
}

#[test]
fn front_is_the_active_window_not_the_oldest() {
    let d = Desk::new("front", "0x2000002", "");
    let (r, _) = d.act(r#"{"app":"front","steps":[{"do":"type","text":"hi"}]}"#, false);
    assert_eq!(r["window"]["app"], "Gedit");
    let t = Desk::new("term", "0x3000003", "");
    let (r, calls) = t.act(r#"{"app":"front","steps":[{"do":"type","text":"rm -rf"}]}"#, false);
    assert!(r["error"].as_str().unwrap().contains("hands-off"), "{r}");
    assert!(!calls.contains("xdotool"));
}

#[test]
fn on_wayland_a_closed_app_is_never_the_app_that_has_the_keyboard() {
    // Ptyxis (a terminal) is the native window in use; Calendar isn't open.
    let d = Desk::new("closed", "0x0", "focused) echo '{\"app\":\"org.gnome.Ptyxis\",\"title\":\"shell\"}';;");
    let (r, calls) = d.act(r#"{"app":"Calendar","steps":[{"do":"type","text":"hello"}]}"#, true);
    assert!(r["error"].as_str().unwrap().contains("No matching window"), "{r}");
    assert!(!calls.contains("xdotool type"), "{calls}");
    let (r, calls) = d.act(r#"{"app":"front","steps":[{"do":"type","text":"hello"}]}"#, true);
    assert!(r["error"].as_str().unwrap().contains("hands-off"), "{r}");
    assert!(!calls.contains("xdotool type"), "{calls}");
}

#[test]
fn fill_goes_to_the_named_field() {
    let d = Desk::new("fill", "0x2000002", "");
    let (r, calls) = d.act(r#"{"app":"Gedit","steps":[{"do":"fill","field":"Email","text":"a@b.c"}]}"#, false);
    assert_eq!(r["done"][0], "filled \"Email\"", "{r}");
    assert!(calls.contains("py fill Gedit Email a@b.c") && !calls.contains("ctrl+a"), "{calls}");

    // Found but not editable that way, and it won't take the cursor: nothing is typed.
    let n = Desk::new("nofocus", "0x2000002", "fill|focus) echo '{\"ok\":true,\"done\":false}';;");
    let (r, calls) = n.act(r#"{"app":"Gedit","steps":[{"do":"fill","field":"Email","text":"a@b.c"}]}"#, false);
    assert!(r["error"].as_str().unwrap().contains("typed nothing"), "{r}");
    assert!(!calls.contains("xdotool"), "{calls}");
}

#[test]
fn choose_set_and_focus_work() {
    let d = Desk::new("steps", "0x2000002", "");
    let (r, calls) = d.act(r#"{"app":"Gedit","steps":[{"do":"choose","field":"Country","option":"India"},{"do":"set","field":"Wrap lines","text":"off"},{"do":"focus","field":"Name"}]}"#, false);
    assert_eq!(r["ok"], true, "{r}");
    for want in ["py choose Gedit Country India", "py set Gedit Wrap lines off", "py focus Gedit Name"] {
        assert!(calls.contains(want), "{want}: {calls}");
    }
}

/// GNOME on Wayland with the Jarvis extension: Files and Calculator are native windows only the shell knows.
#[test]
fn the_gnome_extension_gives_the_real_windows() {
    let d = Desk::new("shell", "0x0", "");
    let (gdbus, front) = (d.0.join("gdbus"), d.0.join("shellfront"));
    std::fs::write(&front, "7").unwrap();
    let row = |id: &str, title: &str, app: &str, x: i32| format!(r#"{{"id":"{id}","title":"{title}","app":"{app}","class":"org.gnome.{app}","x":{x},"y":50,"w":300,"h":500}}"#);
    let (one, two) = (row("7", "Home", "Files", 10), row("9", "Sums", "Calculator", 700));
    std::fs::write(d.0.join("a"), format!("('[{one},{two}]',)\n")).unwrap();
    std::fs::write(d.0.join("b"), format!("('[{two},{one}]',)\n")).unwrap();
    let dir = d.0.display();
    std::fs::write(&gdbus, format!("#!/bin/sh\ncase \"$*\" in *Activate*) for a; do :; done; [ -e {dir}/stuck ] || echo $a > {dir}/shellfront; echo '(true,)';;\n*) if [ $(cat {dir}/shellfront) = 9 ]; then cat {dir}/b; else cat {dir}/a; fi;; esac\n")).unwrap();
    std::fs::set_permissions(&gdbus, std::fs::Permissions::from_mode(0o755)).unwrap();
    let (r, calls) = d.act(r#"{"app":"Calculator","steps":[{"do":"type","text":"2+2"}]}"#, true);
    assert_eq!(r["window"]["app"], "Calculator", "{r}");
    assert_eq!(r["window"]["bounds"][0], 700.0, "its real place on the screen");
    assert!(calls.contains("xdotool type --clearmodifiers -- 2+2"), "{calls}");
    // By the id list_windows gave, and refused when it won't come forward.
    let (r, _) = d.act(r#"{"window":"shell-7","steps":[{"do":"type","text":"x"}]}"#, true);
    assert_eq!(r["window"]["app"], "Files", "{r}");
    let d = d.stuck();
    let (r, _) = d.act(r#"{"app":"Calculator","steps":[{"do":"type","text":"x"}]}"#, true);
    assert!(r["error"].as_str().unwrap().contains("Files is in front, not Calculator"), "{r}");
}
