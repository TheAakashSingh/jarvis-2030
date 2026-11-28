# ADR 0009: Sandboxed browser and coding workers

Status: accepted

## Decisions

- **Docker as the isolation boundary**, driven through the CLI without a shell. Each job is a
  fresh container: non-root, read-only root filesystem, `--cap-drop ALL`, `no-new-privileges`,
  CPU/memory/PIDs limits, a wall-clock deadline, capped output, and bind mounts only from
  `JARVIS_SANDBOX_DIR`. Jobs are killed on timeout, disk breach and emergency stop.
- **The sandbox sees a copy.** `code.run` snapshots a workspace directory (no secrets, symlinks,
  caches or JARVIS data), runs `pytest`, `ruff` or a python script offline, and returns a diff,
  logs, a test report (counters read by regex, since the XML is untrusted) and changed files.
- **Writing back is a separate approved step.** `code.apply_diff` is bound to the diff digest,
  re-verifies sealed evidence, refuses protected paths, and applies nothing unless every file is
  still exactly as copied. `git.commit` names exact files on a `jarvis/*` branch with hooks
  disabled; `git.push` goes only to allowlisted remotes, never forced.
- **Browser egress.** Chromium runs on a job-private `--internal` Docker network. The only route
  out is an allowlisting proxy sidecar that checks domain, port and that every resolved address
  is globally routable, then connects to that address (no DNS rebinding). The page also filters
  requests itself as defence in depth. Reading is Operate, submit Modify, upload Privileged
  (bound to the file's SHA-256).
- **Evidence.** Every job writes files into a directory sealed with a manifest of SHA-256 hashes;
  reads re-verify, and files are served as inert text/images.
- **Everything is opt-in.** Sandbox off by default; browser tools exist only with allowed
  domains; push only with allowed remotes.

## Limits and what is not done

- Disk usage is polled every 250 ms, so a very fast writer can briefly overshoot; use a
  quota-limited filesystem for a hard cap. Containers share the host kernel (no gVisor/Kata).
- HTTPS to allowlisted sites relies on the proxy's CONNECT policy; TLS is end to end.
- Repo-local git config is trusted. Secrets typed into form fields appear in plans and approvals.
- OpenHands and Browser Use agent loops are not integrated; this layer is what they would run in.
