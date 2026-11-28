"""Worker host logic that needs no Docker: sandbox command hardening, evidence, the egress policy
and proxy, workspace snapshots and diffs, applying changes, git tools and tool registration."""
import asyncio
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from jarvis_core import egress_proxy
from jarvis_core.browser_tools import BrowserSettings, BrowserToolError, BrowserTools
from jarvis_core.capabilities import build_core_registry
from jarvis_core.code_tools import (
    CodeSettings,
    CodeToolError,
    CodeTools,
    diff_trees,
    snapshot_tree,
)
from jarvis_core.config import Settings
from jarvis_core.evidence import EvidenceError, EvidenceStore
from jarvis_core.memory import SQLiteMemoryStore
from jarvis_core.sandbox import (
    DockerSandbox,
    Mount,
    SandboxError,
    SandboxJob,
    SandboxLimits,
    SandboxResult,
    directory_size,
)
from jarvis_core.worker_tools import install_worker_tools
from jarvis_core.workspace import Workspace, WorkspaceError

# --------------------------------------------------------------------------- sandbox command


def test_container_command_is_hardened(tmp_path):
    sandbox = DockerSandbox([tmp_path])
    work = tmp_path / "work"
    work.mkdir()
    args = sandbox.build_args(
        SandboxJob(image="jarvis-code-worker:local", command=["python", "-V"],
                   mounts=[Mount(work, "/work", read_only=False)], env={"A_B": "1"}),
        "jarvis-job-test",
    )
    joined = " ".join(args)
    for required in ("--read-only", "--cap-drop ALL", "--security-opt no-new-privileges",
                     "--network none", "--pids-limit", "--memory", "--memory-swap", "--rm",
                     "--tmpfs /tmp:rw,nosuid,size=64m,noexec",
                     f"--user {os.getuid()}:{os.getgid()}"):
        assert required in joined, required
    assert "--privileged" not in joined and "docker.sock" not in joined
    assert f"type=bind,source={work.resolve()},target=/work" in joined
    assert args[-3:] == ["jarvis-code-worker:local", "python", "-V"]


def test_mounts_outside_the_sandbox_directory_are_refused(tmp_path):
    root = tmp_path / "jobs"
    root.mkdir()
    outside = tmp_path / "secret"
    outside.mkdir()
    link = root / "escape"
    link.symlink_to(outside)
    sandbox = DockerSandbox([root])
    for host in (outside, link, Path("/"), Path("/var/run"), root / "missing"):
        with pytest.raises(SandboxError):
            sandbox.build_args(SandboxJob(image="x", command=[], mounts=[Mount(host, "/w")]), "n")
    with pytest.raises(SandboxError):
        sandbox.build_args(SandboxJob(image="x", command=[],
                                      mounts=[Mount(root, "/w,target=/etc")]), "n")


@pytest.mark.parametrize("job", [
    SandboxJob(image="Bad Image", command=[]),
    SandboxJob(image="ok", command=["a\x00b"]),
    SandboxJob(image="ok", command=[], network="host net"),
    SandboxJob(image="ok", command=[], env={"lower": "x"}),
    SandboxJob(image="ok", command=[], env={"OK": "a\x00"}),
    SandboxJob(image="ok", command=[], workdir="relative"),
])
def test_invalid_jobs_are_rejected(tmp_path, job):
    with pytest.raises(SandboxError):
        DockerSandbox([tmp_path]).build_args(job, "n")


def test_browser_jobs_get_an_executable_tmp_and_shared_memory(tmp_path):
    args = DockerSandbox([tmp_path]).build_args(
        SandboxJob(image="b", command=[], network="jarvis-net-1", tmpfs_exec=True, shm_mb=256),
        "n")
    assert "--tmpfs" in args and "/tmp:rw,nosuid,size=64m" in args
    assert "--shm-size" in args and "jarvis-net-1" in args


def test_missing_docker_is_reported_cleanly(tmp_path):
    sandbox = DockerSandbox([tmp_path], docker_bin="/nonexistent/docker")
    assert sandbox.available() is False
    with pytest.raises(SandboxError, match="not available"):
        sandbox.require_image("jarvis-code-worker:local")


def test_directory_size_ignores_symlinks(tmp_path):
    (tmp_path / "a").write_bytes(b"x" * 100)
    (tmp_path / "link").symlink_to("/etc/hostname")
    assert directory_size(tmp_path) == 100
    assert directory_size(tmp_path, limit=10) >= 100


# --------------------------------------------------------------------------- evidence


def test_evidence_is_sealed_verified_and_tamper_evident(tmp_path):
    store = EvidenceStore(tmp_path / "ev")
    evidence_id, directory = store.create()
    (directory / "a.txt").write_text("hello")
    (directory / "sub").mkdir()
    (directory / "sub" / "b.txt").write_text("world")
    (directory / "link").symlink_to("/etc/hostname")
    manifest = store.seal(evidence_id, {"kind": "t", "summary": "s"})
    assert [f["name"] for f in manifest["files"]] == ["a.txt", "sub/b.txt"]
    assert manifest["dropped"] == [{"name": "link", "reason": "not a regular file"}]
    assert store.verify(evidence_id)
    assert store.file_path(evidence_id, "sub/b.txt").read_text() == "world"
    assert store.recent()[0]["id"] == evidence_id
    with pytest.raises(EvidenceError, match="already sealed"):
        store.seal(evidence_id, {})
    (directory / "a.txt").write_text("tampered")
    assert store.verify(evidence_id) is False


@pytest.mark.parametrize("name", ["../x", "a/../../x", "/etc/passwd", "manifest.json2", "",
                                  "a b", "x" * 300])
def test_evidence_file_names_are_validated(tmp_path, name):
    store = EvidenceStore(tmp_path)
    evidence_id, directory = store.create()
    (directory / "ok.txt").write_text("x")
    store.seal(evidence_id, {})
    with pytest.raises(EvidenceError):
        store.file_path(evidence_id, name)


def test_evidence_ids_and_limits(tmp_path):
    store = EvidenceStore(tmp_path, max_file_bytes=10, max_total_bytes=15, max_files=3)
    for bad in ("../x", "abc", "", 5):
        with pytest.raises(EvidenceError):
            store.directory(bad)  # type: ignore[arg-type]
    with pytest.raises(EvidenceError, match="not found"):
        store.directory("0" * 32)
    evidence_id, directory = store.create()
    (directory / "big").write_bytes(b"x" * 11)
    (directory / "a").write_bytes(b"x" * 9)
    (directory / "b").write_bytes(b"x" * 9)
    manifest = store.seal(evidence_id, {})
    assert [f["name"] for f in manifest["files"]] == ["a"]
    assert {d["name"] for d in manifest["dropped"]} == {"big", "b"}
    with pytest.raises(EvidenceError, match="not sealed"):
        other, _ = store.create()
        store.manifest(other)


# --------------------------------------------------------------------------- egress policy


def test_egress_policy_allowlist_ports_and_addresses():
    policy = egress_proxy.Policy(["example.com", "*.example.org"])
    for host, port, reason in (
        ("evil.com", 443, "allowlist"), ("example.com", 22, "port"),
        ("example.com", 80, "port"), ("notexample.com", 443, "allowlist"),
        ("localhost", 443, "allowlist"),
    ):
        with pytest.raises(egress_proxy.Denied, match=reason):
            policy.check(host, port)
    assert egress_proxy.host_allowed("a.example.org", ["*.example.org"])
    assert not egress_proxy.host_allowed("example.org", ["*.example.org"])
    assert egress_proxy.host_allowed("EXAMPLE.com.", ["example.com"])


def test_egress_policy_blocks_ssrf_targets_even_if_allowlisted():
    policy = egress_proxy.Policy(["localhost", "127.0.0.1", "169.254.169.254", "10.0.0.5"])
    for host in ("localhost", "127.0.0.1", "169.254.169.254", "10.0.0.5"):
        with pytest.raises(egress_proxy.Denied, match="non-public"):
            policy.check(host, 443)
    open_policy = egress_proxy.Policy(["localhost"], allow_private=True)
    assert open_policy.check("localhost", 443) in {"127.0.0.1", "::1"}
    assert egress_proxy.Policy(["x.test"], allow_http=True, allow_private=True).allow_http
    with pytest.raises(egress_proxy.Denied, match="resolve"):
        egress_proxy.Policy(["nonexistent.invalid"]).check("nonexistent.invalid", 443)


class _Origin(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"origin says hi"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _proxy_roundtrip(proxy_port: int, payload: bytes) -> bytes:
    async def go() -> bytes:
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        writer.write(payload)
        await writer.drain()
        data = await asyncio.wait_for(reader.read(), 10)
        writer.close()
        return data

    return asyncio.run(go())


@pytest.fixture
def running_proxy():
    origin = HTTPServer(("127.0.0.1", 0), _Origin)
    threading.Thread(target=origin.serve_forever, daemon=True).start()
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    box = {}

    def run():
        asyncio.set_event_loop(loop)
        policy = egress_proxy.Policy(["localhost"], allow_http=True, allow_private=True)

        async def start():
            server = await asyncio.start_server(egress_proxy.Proxy(policy).handle,
                                                "127.0.0.1", 0)
            box["server"] = server
            box["port"] = server.sockets[0].getsockname()[1]
            ready.set()
            async with server:
                await server.serve_forever()

        try:
            loop.run_until_complete(start())
        except asyncio.CancelledError:
            pass

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    ready.wait(5)
    yield box["port"], origin.server_port
    loop.call_soon_threadsafe(box["server"].close)
    origin.shutdown()


def test_proxy_forwards_allowed_http_and_refuses_everything_else(running_proxy):
    proxy_port, origin_port = running_proxy
    allowed = _proxy_roundtrip(
        proxy_port,
        f"GET http://localhost:{origin_port}/x HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    # port 80 and 443 only: the fixture origin's random port must be refused
    assert allowed.startswith(b"HTTP/1.1 403")
    denied_host = _proxy_roundtrip(
        proxy_port, b"CONNECT evil.example:443 HTTP/1.1\r\nHost: evil.example\r\n\r\n")
    assert denied_host.startswith(b"HTTP/1.1 403")
    bad = _proxy_roundtrip(proxy_port, b"GET /relative HTTP/1.1\r\n\r\n")
    assert bad.startswith(b"HTTP/1.1 400")


def test_proxy_tunnels_connect_to_an_allowed_destination():
    origin = HTTPServer(("127.0.0.1", 0), _Origin)
    threading.Thread(target=origin.serve_forever, daemon=True).start()

    async def scenario() -> bytes:
        # An allowlisted name on the permitted port, redirected to the fixture by resolution.
        policy = egress_proxy.Policy(["localhost"], allow_private=True)
        policy.check = lambda host, port: "127.0.0.1"  # type: ignore[method-assign]
        proxy = egress_proxy.Proxy(policy)
        server = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(f"CONNECT localhost:{origin.server_port} HTTP/1.1\r\n\r\n".encode())
        await writer.drain()
        established = await reader.readuntil(b"\r\n\r\n")
        writer.write(b"GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
        await writer.drain()
        body = await asyncio.wait_for(reader.read(), 10)
        writer.close()
        server.close()
        return established + body

    data = asyncio.run(scenario())
    origin.shutdown()
    assert data.startswith(b"HTTP/1.1 200 Connection Established") and b"origin says hi" in data


# --------------------------------------------------------------------------- workspace copies


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "ws"
    (root / "pkg" / "tests").mkdir(parents=True)
    (root / "pkg" / "mod.py").write_text("def f():\n    return 1\n")
    (root / "pkg" / "tests" / "test_mod.py").write_text("def test_f():\n    assert True\n")
    (root / "pkg" / ".env").write_text("SECRET=1\n")
    (root / "pkg" / "__pycache__").mkdir()
    (root / "pkg" / "__pycache__" / "x.pyc").write_bytes(b"x")
    (root / "pkg" / "link").symlink_to("/etc/hostname")
    (root / "data").mkdir()
    (root / "data" / "jarvis.db").write_text("db")
    return Workspace(root, denied_paths=[root / "data"])


def test_snapshot_excludes_secrets_symlinks_caches_and_private_data(repo, tmp_path):
    dest = tmp_path / "copy"
    count = snapshot_tree(repo, repo.resolve("."), dest, 10_000_000)
    names = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    assert names == ["pkg/mod.py", "pkg/tests/test_mod.py"]
    assert count == 2
    with pytest.raises(CodeToolError, match="too large"):
        snapshot_tree(repo, repo.resolve("."), tmp_path / "copy2", 5)


def test_diff_reports_adds_modifies_deletes_and_refuses_protected_paths(repo, tmp_path):
    base, work = tmp_path / "base", tmp_path / "work"
    snapshot_tree(repo, repo.resolve("pkg"), base, 10**7)
    import shutil

    shutil.copytree(base, work)
    (work / "mod.py").write_text("def f():\n    return 2\n")
    (work / "new.py").write_text("x = 1\n")
    (work / "tests" / "test_mod.py").unlink()
    (work / ".env").write_text("STOLEN=1\n")  # protected name, must never come back
    (work / "evil").symlink_to("/etc/passwd")
    (work / "huge.bin").write_bytes(b"\x00" * 2_000_000)
    outcome = diff_trees(repo, base, work, repo.resolve("pkg"))
    ops = {c["path"]: c["op"] for c in outcome["changes"]}
    assert ops == {"mod.py": "modify", "new.py": "add", "tests/test_mod.py": "delete"}
    reasons = {s["path"]: s["reason"] for s in outcome["skipped"]}
    assert reasons["evil"] == "not a regular file"
    assert reasons["huge.bin"].startswith("file is too large")
    assert "-    return 1" in outcome["patch"] and "+    return 2" in outcome["patch"]


# --------------------------------------------------------------------------- code.run flow


class FakeSandbox:
    """Stands in for a container: edits the mounted work tree like a command would."""

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.jobs: list[SandboxJob] = []

    def run(self, job, watch_dirs=(), should_cancel=None):
        self.jobs.append(job)
        mounts = {m.container: m.host for m in job.mounts}
        return self.behaviour(mounts)


def make_code_tools(repo, tmp_path, behaviour, remotes=()):
    evidence = EvidenceStore(tmp_path / "evidence")
    settings = CodeSettings(image="img", jobs_dir=tmp_path / "jobs", limits=SandboxLimits(),
                            push_remotes=tuple(remotes))
    return CodeTools(repo, FakeSandbox(behaviour), evidence, settings), evidence  # type: ignore[arg-type]


def passing_run(mounts):
    (mounts["/work"] / "mod.py").write_text("def f():\n    return 2\n")
    (mounts["/work"] / "added.py").write_text("y = 2\n")
    (mounts["/out"] / "junit.xml").write_text(
        '<?xml version="1.0"?><testsuites><testsuite name="pytest" errors="0" failures="1" '
        'skipped="2" tests="9" time="0.1"></testsuite></testsuites>')
    return SandboxResult(0, b"9 passed\n", b"", 0.5)


def test_code_run_returns_sealed_evidence_and_leaves_the_workspace_alone(repo, tmp_path):
    tools, evidence = make_code_tools(repo, tmp_path, passing_run)
    result = tools.run({"path": "pkg", "runner": "pytest", "args": ["-k", "f"]})
    assert result["passed"] and result["report"] == {
        "tests": 9, "failures": 1, "errors": 0, "skipped": 2}
    assert {(c["path"], c["op"]) for c in result["changes"]} == {
        ("mod.py", "modify"), ("added.py", "add")}
    assert evidence.verify(result["evidence_id"])
    names = {f["name"] for f in evidence.manifest(result["evidence_id"])["files"]}
    assert {"stdout.txt", "diff.patch", "junit.xml", "result.json", "changed/mod.py",
            "changed/added.py"} <= names
    assert (repo.resolve("pkg/mod.py")).read_text() == "def f():\n    return 1\n"  # untouched
    assert not (repo.root / "pkg" / "added.py").exists()
    job = tools.sandbox.jobs[0]  # type: ignore[attr-defined]
    assert job.network == "none"
    assert job.command[:3] == ["python", "-m", "pytest"] and job.command[-2:] == ["-k", "f"]
    assert not list((tmp_path / "jobs").iterdir())  # job directory removed


def test_code_run_validates_arguments_and_reports_timeouts(repo, tmp_path):
    tools, _ = make_code_tools(repo, tmp_path, lambda m: SandboxResult(
        None, b"", b"", 120.0, timed_out=True))
    for bad in ({"runner": "bash"}, {"args": "x"}, {"args": ["a"] * 21}, {"args": [""]},
                {"args": [5]}, {"bogus": 1}, {"path": "pkg/mod.py"}):
        with pytest.raises((CodeToolError, ValueError)):
            tools.run(bad)
    with pytest.raises(ValueError):
        tools.run({"path": "../outside"})
    timed = tools.run({"path": "pkg"})
    assert timed["timed_out"] and timed["passed"] is False


def test_code_run_aborts_when_the_emergency_stop_kills_the_job(repo, tmp_path):
    tools, evidence = make_code_tools(
        repo, tmp_path, lambda m: SandboxResult(137, b"", b"", 1.0, stopped=True))
    with pytest.raises(RuntimeError, match="emergency stop"):
        tools.run({"path": "pkg"})
    assert evidence.recent()  # evidence of the stopped job is still sealed


def test_apply_diff_writes_only_verified_changes_and_detects_conflicts(repo, tmp_path):
    tools, evidence = make_code_tools(repo, tmp_path, passing_run)
    run = tools.run({"path": "pkg"})
    args = {"evidence_id": run["evidence_id"], "diff_sha256": run["diff_sha256"]}
    with pytest.raises(CodeToolError, match="does not match"):
        tools.apply_diff({**args, "diff_sha256": "0" * 64})
    with pytest.raises(CodeToolError):
        tools.apply_diff({"evidence_id": run["evidence_id"]})
    (repo.root / "pkg" / "mod.py").write_text("def f():\n    return 99\n")  # user edited meanwhile
    with pytest.raises(CodeToolError, match="changed since"):
        tools.apply_diff(args)
    assert not (repo.root / "pkg" / "added.py").exists()  # nothing was applied
    (repo.root / "pkg" / "mod.py").write_text("def f():\n    return 1\n")
    applied = tools.apply_diff(args)
    assert {a["path"] for a in applied["applied"]} == {"mod.py", "added.py"}
    assert (repo.root / "pkg" / "mod.py").read_text() == "def f():\n    return 2\n"
    assert (repo.root / "pkg" / "added.py").read_text() == "y = 2\n"
    with pytest.raises(CodeToolError):
        tools.apply_diff(args)  # a second application would clobber; refused
    # tampering with sealed evidence is detected before anything is written
    (evidence.directory(run["evidence_id"]) / "changed" / "mod.py").write_text("evil")
    (repo.root / "pkg" / "mod.py").write_text("def f():\n    return 1\n")
    with pytest.raises(CodeToolError, match="modified since it was sealed"):
        tools.apply_diff(args)


def test_apply_diff_refuses_protected_destinations(repo, tmp_path):
    def sneaky(mounts):
        (mounts["/work"] / "ok.txt").write_text("fine")
        return SandboxResult(0, b"", b"", 0.1)

    tools, evidence = make_code_tools(repo, tmp_path, sneaky)
    run = tools.run({"path": "pkg"})
    directory = evidence.directory(run["evidence_id"])
    manifest = evidence.manifest(run["evidence_id"])
    # forge a manifest that targets .env: re-seal is impossible, so simulate a hostile change set
    manifest["metadata"]["changes"] = [{"path": ".env", "op": "add", "base_sha256": None,
                                        "new_sha256": "0" * 64, "mode": 0o644}]
    (directory / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(WorkspaceError, match="not permitted"):
        tools.apply_diff({"evidence_id": run["evidence_id"],
                          "diff_sha256": manifest["metadata"]["diff_sha256"]})


# --------------------------------------------------------------------------- git


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


@pytest.fixture
def git_repo(repo, tmp_path):
    top = repo.root / "pkg"
    git(top, "init", "-q", "-b", "main")
    git(top, "add", "mod.py")
    git(top, "commit", "-q", "-m", "init")
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    git(top, "remote", "add", "origin", str(bare))
    return repo, top, bare


def test_commit_and_push_are_confined_and_never_forced(git_repo, tmp_path):
    repo, top, bare = git_repo
    tools, _ = make_code_tools(repo, tmp_path, passing_run, remotes=("origin",))
    (top / "mod.py").write_text("def f():\n    return 3\n")
    (top / "secret-note.txt").write_text("not staged")
    commit = {"path": "pkg", "branch": "jarvis/fix-1", "message": "Change f",
              "files": ["pkg/mod.py"]}
    done = tools.git_commit(commit)
    assert done["branch"] == "jarvis/fix-1" and done["files"] == ["mod.py"]
    tracked = subprocess.run(["git", "-C", str(top), "show", "--name-only", "--format=", "HEAD"],
                             capture_output=True, text=True).stdout.split()
    assert tracked == ["mod.py"]  # the untracked note was not swept in
    pushed = tools.git_push({"path": "pkg", "remote": "origin", "branch": "jarvis/fix-1"})
    assert pushed["branch"] == "jarvis/fix-1"
    heads = subprocess.run(["git", "-C", str(bare), "branch", "--list"], capture_output=True,
                           text=True).stdout
    assert "jarvis/fix-1" in heads and "main" not in heads


@pytest.mark.parametrize("override", [
    {"branch": "main"}, {"branch": "jarvis/../main"}, {"branch": "jarvis/a b"},
    {"message": ""}, {"message": "x" * 501}, {"files": []}, {"files": ["pkg/../../etc/passwd"]},
    {"files": ["pkg/.env"]}, {"files": ["data/jarvis.db"]}, {"path": "pkg/tests"},
])
def test_commit_rejects_unsafe_arguments(git_repo, tmp_path, override):
    repo, top, _ = git_repo
    tools, _ = make_code_tools(repo, tmp_path, passing_run)
    arguments = {"path": "pkg", "branch": "jarvis/x", "message": "m", "files": ["pkg/mod.py"],
                 **override}
    with pytest.raises((CodeToolError, ValueError)):
        tools.git_commit(arguments)


def test_push_requires_allowlisted_remote_and_branch(git_repo, tmp_path):
    repo, top, _ = git_repo
    tools, _ = make_code_tools(repo, tmp_path, passing_run, remotes=("origin",))
    for override in ({"remote": "upstream"}, {"remote": "origin; rm -rf /"},
                     {"branch": "main"}, {"branch": "jarvis/--force"}):
        with pytest.raises(CodeToolError):
            tools.git_push({"path": "pkg", "remote": "origin", "branch": "jarvis/x", **override})
    closed, _ = make_code_tools(repo, tmp_path, passing_run)
    with pytest.raises(CodeToolError, match="JARVIS_GIT_PUSH_REMOTES"):
        closed.git_push({"path": "pkg", "remote": "origin", "branch": "jarvis/x"})


def test_commit_refuses_a_repository_that_is_not_the_given_directory(git_repo, tmp_path):
    repo, top, _ = git_repo
    tools, _ = make_code_tools(repo, tmp_path, passing_run)
    (repo.root / "pkg" / "tests").mkdir(exist_ok=True)
    with pytest.raises(CodeToolError, match="root of a git repository"):
        tools.git_commit({"path": "pkg/tests", "branch": "jarvis/x", "message": "m",
                          "files": ["pkg/tests/test_mod.py"]})


# --------------------------------------------------------------------------- browser validation


def make_browser(tmp_path, **kwargs):
    repo = Workspace(tmp_path)
    settings = BrowserSettings(image="b", jobs_dir=tmp_path / "jobs", limits=SandboxLimits(),
                               allowed_domains=("example.com", "*.docs.example.org"), **kwargs)
    return BrowserTools(repo, FakeSandbox(None), EvidenceStore(tmp_path / "ev"), settings)  # type: ignore[arg-type]


@pytest.mark.parametrize("url", [
    "http://example.com/", "https://evil.com/", "https://example.com.evil.com/",
    "https://user:pw@example.com/", "ftp://example.com/", "https://example.com/a b",
    "file:///etc/passwd", "javascript:alert(1)", "https://127.0.0.1/", "", 5, "https://",
    "https://docs.example.org/",
])
def test_browser_urls_must_be_https_allowlisted_and_clean(tmp_path, url):
    with pytest.raises(BrowserToolError):
        make_browser(tmp_path).validate_url(url)


def test_browser_accepts_allowlisted_urls(tmp_path):
    tools = make_browser(tmp_path)
    assert tools.validate_url("https://example.com/path?q=1")
    assert tools.validate_url("https://a.docs.example.org/x")
    assert make_browser(tmp_path, allow_http=True).validate_url("http://example.com/")


def test_browser_arguments_are_strictly_validated(tmp_path):
    tools = make_browser(tmp_path)
    (tmp_path / "f.txt").write_text("hi")
    url = "https://example.com/"
    bad_calls = [
        (tools.read, {}), (tools.read, {"url": url, "x": 1}),
        (tools.submit_form, {"url": url, "fields": [], "submit_selector": "b"}),
        (tools.submit_form, {"url": url, "fields": {"a": 5}, "submit_selector": "b"}),
        (tools.submit_form, {"url": url, "fields": {"": "v"}, "submit_selector": "b"}),
        (tools.submit_form, {"url": url, "fields": {"a": "v"}, "submit_selector": "x" * 201}),
        (tools.upload, {"url": url, "file": "f.txt", "file_sha256": "0" * 64,
                        "file_selector": "i", "submit_selector": "b"}),
        (tools.upload, {"url": url, "file": "../x", "file_sha256": "0" * 64,
                        "file_selector": "i", "submit_selector": "b"}),
    ]
    for call, arguments in bad_calls:
        with pytest.raises(ValueError):
            call(arguments)


# --------------------------------------------------------------------------- registration


def worker_settings(tmp_path, **overrides):
    return Settings(
        api_token="t" * 40, workspace=str(tmp_path), sandbox_enabled=True,
        sandbox_dir=str(tmp_path / "sandbox"), evidence_dir=str(tmp_path / "evidence"),
        **overrides,
    )


def names(registry):
    return {item["name"]: item["permission_tier"] for item in registry.describe()}


def test_worker_tools_are_off_by_default_and_fail_closed(tmp_path):
    base = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m.db")))
    install_worker_tools(base, Settings(api_token="t" * 40), Workspace(tmp_path))
    assert not [n for n in names(base) if n.startswith(("code.", "git.", "browser."))]

    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m2.db")))
    install_worker_tools(registry, worker_settings(tmp_path), Workspace(tmp_path))
    assert {n: t for n, t in names(registry).items() if "." in n and n.split(".")[0] in
            {"code", "git", "browser"}} == {
        "code.run": "T1", "code.apply_diff": "T2", "git.commit": "T3"}  # no browser, no push


def test_browser_and_push_tools_need_explicit_configuration_and_have_graded_tiers(tmp_path):
    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m.db")))
    install_worker_tools(
        registry,
        worker_settings(tmp_path, browser_allowed_domains="example.com",
                        git_push_remotes="origin"),
        Workspace(tmp_path),
    )
    tiers = names(registry)
    assert tiers["browser.read"] == "T1" and tiers["browser.submit_form"] == "T2"
    assert tiers["browser.upload"] == "T3" and tiers["git.push"] == "T4"
    for tool in ("code.run", "code.apply_diff", "git.commit", "git.push", "browser.read",
                 "browser.submit_form", "browser.upload"):
        with pytest.raises(PermissionError):  # every one needs an exact approval
            registry.invoke(tool, {})


def test_emergency_stop_runs_the_kill_hook(tmp_path):
    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m.db")),
                                   emergency_stop_path=str(tmp_path / "STOP"))
    calls = []
    registry.add_emergency_stop_hook(lambda: calls.append("kill"))
    registry.add_emergency_stop_hook(lambda: 1 / 0)  # a failing hook must not block the stop
    registry.set_emergency_stop(True, actor="admin")
    assert registry.emergency_stopped and calls == ["kill"]
    registry.set_emergency_stop(False, actor="admin")
    assert calls == ["kill"]


def test_settings_validation_for_sandbox_limits():
    with pytest.raises(ValueError):
        Settings(api_token="t" * 40, sandbox_timeout_seconds=0)
    with pytest.raises(ValueError):
        Settings(api_token="t" * 40, sandbox_cpus=0)


def test_rule_based_planner_plans_sandboxed_work_only_when_the_tools_exist(tmp_path):
    from jarvis_core.planning import RuleBasedPlanner

    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m.db")))
    install_worker_tools(
        registry,
        worker_settings(tmp_path, browser_allowed_domains="example.com"),
        Workspace(tmp_path),
    )
    planner = RuleBasedPlanner(registry)
    plan = planner.plan("run the tests in pkg then read the page https://example.com/docs.", [])
    assert [(s.tool_name, s.arguments) for s in plan.steps] == [
        ("code.run", {"path": "pkg", "runner": "pytest"}),
        ("browser.read", {"url": "https://example.com/docs"})]
    assert all(s.max_attempts == 1 for s in plan.steps)
    assert planner.plan("run ruff", []).steps[0].arguments == {"path": ".", "runner": "ruff"}
    bare = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m2.db")))
    assert not RuleBasedPlanner(bare).plan("run the tests", []).steps
