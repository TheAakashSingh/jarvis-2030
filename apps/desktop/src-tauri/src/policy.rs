//! Pure, dependency-free rules for which origin the shell may load and navigate to.
//!
//! The shell is a thin native frame around the authenticated local API. It must never load or
//! stay on a third-party page, because that page would inherit the notification and tray IPC.

/// Loopback hosts only: the shell talks to the JARVIS core on this machine.
const LOOPBACK_HOSTS: [&str; 3] = ["127.0.0.1", "localhost", "[::1]"];

#[derive(Debug, PartialEq, Eq)]
pub enum PolicyError {
    BadScheme,
    NotLoopback,
    Credentials,
    BadPort,
    ExtraComponents,
}

/// Validates a configured base URL and returns its canonical origin (scheme://host:port).
pub fn validate_origin(raw: &str) -> Result<String, PolicyError> {
    let (scheme, rest) = if let Some(rest) = raw.strip_prefix("http://") {
        ("http", rest)
    } else if let Some(rest) = raw.strip_prefix("https://") {
        ("https", rest)
    } else {
        return Err(PolicyError::BadScheme);
    };
    let rest = rest.strip_suffix('/').unwrap_or(rest);
    if rest.contains('@') {
        return Err(PolicyError::Credentials);
    }
    if rest.contains('/') || rest.contains('?') || rest.contains('#') || rest.contains('\\') {
        return Err(PolicyError::ExtraComponents);
    }
    let (host, port) = split_host_port(rest)?;
    if !LOOPBACK_HOSTS.contains(&host.as_str()) {
        return Err(PolicyError::NotLoopback);
    }
    let default_port = if scheme == "http" { 80 } else { 443 };
    Ok(format!("{scheme}://{host}:{}", port.unwrap_or(default_port)))
}

fn split_host_port(authority: &str) -> Result<(String, Option<u16>), PolicyError> {
    let (host, port) = if let Some(end) = authority.find(']') {
        let host = &authority[..=end];
        let tail = &authority[end + 1..];
        match tail.strip_prefix(':') {
            Some(p) => (host, Some(p)),
            None if tail.is_empty() => (host, None),
            None => return Err(PolicyError::ExtraComponents),
        }
    } else {
        match authority.split_once(':') {
            Some((h, p)) => (h, Some(p)),
            None => (authority, None),
        }
    };
    let port = match port {
        None => None,
        Some(p) if !p.is_empty() && p.len() <= 5 && p.bytes().all(|b| b.is_ascii_digit()) => {
            match p.parse::<u16>() {
                Ok(n) if n > 0 => Some(n),
                _ => return Err(PolicyError::BadPort),
            }
        }
        Some(_) => return Err(PolicyError::BadPort),
    };
    Ok((host.to_ascii_lowercase(), port))
}

/// True when `target` stays on the trusted origin (used to veto navigation and new windows).
pub fn is_same_origin(origin: &str, target: &str) -> bool {
    let prefix = format!("{origin}/");
    target == origin || target.starts_with(&prefix)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_loopback_origins_and_canonicalises() {
        assert_eq!(validate_origin("http://127.0.0.1:8000").unwrap(), "http://127.0.0.1:8000");
        assert_eq!(validate_origin("http://LOCALHOST:8000/").unwrap(), "http://localhost:8000");
        assert_eq!(validate_origin("http://[::1]:9000").unwrap(), "http://[::1]:9000");
        assert_eq!(validate_origin("https://localhost").unwrap(), "https://localhost:443");
    }

    #[test]
    fn rejects_remote_hosts_and_lookalikes() {
        for bad in [
            "http://example.com:8000",
            "http://127.0.0.1.evil.com:8000",
            "http://localhost.evil.com",
            "http://10.0.0.5:8000",
            "http://0.0.0.0:8000",
        ] {
            assert_eq!(validate_origin(bad), Err(PolicyError::NotLoopback), "{bad}");
        }
    }

    #[test]
    fn rejects_malformed_urls() {
        assert_eq!(validate_origin("file:///etc/passwd"), Err(PolicyError::BadScheme));
        assert_eq!(validate_origin("javascript:alert(1)"), Err(PolicyError::BadScheme));
        assert_eq!(validate_origin("http://user:pw@127.0.0.1:8000"), Err(PolicyError::Credentials));
        assert_eq!(validate_origin("http://127.0.0.1@evil.com"), Err(PolicyError::Credentials));
        assert_eq!(validate_origin("http://127.0.0.1:8000/app"), Err(PolicyError::ExtraComponents));
        assert_eq!(validate_origin("http://127.0.0.1:8000?x=1"), Err(PolicyError::ExtraComponents));
        assert_eq!(validate_origin("http://127.0.0.1:0"), Err(PolicyError::BadPort));
        assert_eq!(validate_origin("http://127.0.0.1:99999"), Err(PolicyError::BadPort));
        assert_eq!(validate_origin("http://127.0.0.1:80a"), Err(PolicyError::BadPort));
        assert_eq!(validate_origin("http://[::1]x:80"), Err(PolicyError::ExtraComponents));
    }

    #[test]
    fn navigation_must_stay_on_the_origin() {
        let origin = "http://127.0.0.1:8000";
        assert!(is_same_origin(origin, "http://127.0.0.1:8000"));
        assert!(is_same_origin(origin, "http://127.0.0.1:8000/#emergency"));
        assert!(is_same_origin(origin, "http://127.0.0.1:8000/app.js"));
        assert!(!is_same_origin(origin, "http://127.0.0.1:80001/"));
        assert!(!is_same_origin(origin, "http://127.0.0.1:8000.evil.com/"));
        assert!(!is_same_origin(origin, "https://evil.com/"));
        assert!(!is_same_origin(origin, "http://127.0.0.1:8000@evil.com/"));
    }
}
