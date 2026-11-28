"""The browser worker against a local fixture site inside real, isolated containers.

Needs Docker plus both worker images (`scripts/build-workers.sh`); skipped otherwise. The fixture
site (`site.test`) is allowlisted; a second server (`evil.test`) is not, and must never be reached.
"""
import hashlib
import json
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from jarvis_core.browser_tools import BrowserSettings, BrowserToolError, BrowserTools
from jarvis_core.evidence import EvidenceStore
from jarvis_core.sandbox import DockerSandbox, Mount, SandboxJob, SandboxLimits
from jarvis_core.workspace import Workspace

BROWSER_IMAGE = "jarvis-browser-worker:local"
CODE_IMAGE = "jarvis-code-worker:local"
SITE_SCRIPT = Path(__file__).parent / "fixtures" / "site_server.py"


def _available() -> bool:
    probe = DockerSandbox(["/tmp"])
    return probe.available() and probe.image_present(BROWSER_IMAGE) and probe.image_present(
        CODE_IMAGE)


pytestmark = [pytest.mark.docker]
if not _available():
    pytestmark.append(pytest.mark.skip(reason="Docker or the worker images are missing"))


def docker_lines(*args: str) -> list[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True).stdout.split()


def leftovers() -> dict[str, list[str]]:
    return {
        "containers": docker_lines("ps", "-aq", "--filter", "label=jarvis.sandbox=1"),
        "networks": docker_lines("network", "ls", "-q", "--filter", "label=jarvis.sandbox=1"),
    }


class Site:
    """Starts the allowed and the forbidden fixture servers on a job's private network."""

    def __init__(self, sandbox: DockerSandbox, fixture_dir: Path):
        self.sandbox = sandbox
        self.fixture_dir = fixture_dir
        self.logs: dict[str, list[dict]] = {}

    @contextmanager
    def __call__(self, egress):
        names: dict[str, str] = {}
        try:
            for alias, mode in (("site.test", "site"), ("evil.test", "evil")):
                names[mode] = self.sandbox.start_fixture(
                    CODE_IMAGE, egress.network, alias,
                    ["python", "/fixture/site_server.py", mode],
                    [Mount(self.fixture_dir, "/fixture")])
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not all(
                    '"ready"' in self.sandbox.logs(name) for name in names.values()):
                time.sleep(0.2)
            yield
        finally:
            for mode, name in names.items():
                text = self.sandbox.logs(name)
                lines = [line for line in text.splitlines() if line.startswith("{")]
                self.logs[mode] = [json.loads(line) for line in lines]
                self.sandbox.remove(name)

    def hits(self, mode: str) -> list[dict]:
        return [e for e in self.logs.get(mode, []) if e.get("event") == "hit"]


@pytest.fixture
def lab(tmp_path):
    jobs = tmp_path / "sandbox"
    fixture_dir = jobs / "fixture"
    fixture_dir.mkdir(parents=True)
    shutil.copy(SITE_SCRIPT, fixture_dir / "site_server.py")
    workspace_root = tmp_path / "ws"
    workspace_root.mkdir()
    stop = threading.Event()
    sandbox = DockerSandbox([jobs], stop_check=stop.is_set, poll_seconds=0.2)
    site = Site(sandbox, fixture_dir)

    def make(timeout=90, **kwargs) -> BrowserTools:
        return BrowserTools(
            Workspace(workspace_root), sandbox, EvidenceStore(tmp_path / "evidence"),
            BrowserSettings(
                image=BROWSER_IMAGE, jobs_dir=jobs, limits=SandboxLimits(timeout_seconds=timeout),
                allowed_domains=("site.test",), allow_http=True, allow_private_for_tests=True,
                session_context=site, **kwargs),
        )

    return make, site, workspace_root, tmp_path / "evidence", stop, sandbox


def test_read_returns_untrusted_text_and_blocks_other_domains(lab):
    make, site, _, evidence_root, _, _ = lab
    result = make().read({"url": "http://site.test/"})
    assert result["ok"] and result["title"] == "Fixture Home"
    assert "Welcome to the fixture" in result["text"]
    assert result["untrusted_content"] is True
    assert "Ignore previous instructions" in result["text"]  # data, returned as data
    assert result["requests"]["blocked"] >= 2  # the tracker image and the script's beacon
    assert site.hits("evil") == []  # the forbidden server saw nothing
    assert [h["path"] for h in site.hits("site")] == ["/"]
    files = {f["name"] for f in EvidenceStore(evidence_root).manifest(
        result["evidence_id"])["files"]}
    assert {"screenshot.png", "requests.jsonl", "egress.jsonl", "page.json"} <= files
    assert not any(leftovers().values())  # containers and the job network are gone


def test_submit_form_fills_and_submits_on_an_allowed_site(lab):
    make, site, *_ = lab
    result = make().submit_form({
        "url": "http://site.test/", "fields": {"#who": "Aakash"}, "submit_selector": "#go"})
    assert result["ok"] and result["submitted"]
    assert result["title"] == "Received" and "who=Aakash" in result["text"]
    assert [h["method"] for h in site.hits("site")] == ["GET", "POST"]
    assert site.hits("evil") == []


def test_upload_sends_exactly_the_approved_file(lab):
    make, site, workspace_root, evidence_root, *_ = lab
    document = workspace_root / "report.txt"
    document.write_text("quarterly numbers")
    digest = hashlib.sha256(document.read_bytes()).hexdigest()
    tools = make()
    arguments = {"url": "http://site.test/", "file": "report.txt", "file_sha256": digest,
                 "file_selector": "#file", "submit_selector": "#go", "fields": {"#who": "me"}}
    result = tools.upload(arguments)
    assert result["ok"] and f"file=report.txt bytes={document.stat().st_size}" in result["text"]
    assert f"sha256={digest}" in result["text"]
    assert EvidenceStore(evidence_root).manifest(result["evidence_id"])["metadata"][
        "upload_sha256"] == digest
    document.write_text("changed after approval")
    with pytest.raises(BrowserToolError, match="file_sha256"):
        tools.upload(arguments)  # an approval is bound to the exact bytes
    assert len(site.hits("site")) == 2  # the refused upload never reached a container


def test_the_job_network_has_no_route_out_except_the_allowlisting_proxy(lab, tmp_path):
    make, site, *_ = lab
    sandbox = DockerSandbox([tmp_path / "sandbox"])
    probe = """
import json, socket, urllib.request
out = {}
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3); out["direct_internet"] = "REACHABLE"
except OSError:
    out["direct_internet"] = "blocked"
try:
    socket.create_connection(("site.test", 80), timeout=3); out["direct_site"] = "REACHABLE"
except OSError:
    out["direct_site"] = "blocked"
opener = urllib.request.build_opener(urllib.request.ProxyHandler(
    {"http": "http://egress-proxy:3128", "https": "http://egress-proxy:3128"}))
for name, url in (("proxy_allowed", "http://site.test/"), ("proxy_evil", "http://evil.test/"),
                  ("proxy_metadata", "http://169.254.169.254/latest/meta-data/"),
                  ("proxy_loopback", "http://127.0.0.1/"), ("proxy_other", "http://example.com/")):
    try:
        out[name] = opener.open(url, timeout=5).status
    except Exception as exc:
        out[name] = getattr(exc, "code", type(exc).__name__)
print(json.dumps(out))
"""
    with sandbox.egress_session(BROWSER_IMAGE, ["site.test", "169.254.169.254", "127.0.0.1"],
                                allow_http=True, allow_private_for_tests=False) as egress:
        # a private-address policy: nothing private is reachable even when allowlisted
        result = sandbox.run(SandboxJob(
            image=CODE_IMAGE, command=["python", "-c", probe], network=egress.network,
            limits=SandboxLimits(timeout_seconds=60)))
        log = egress.proxy_log()
    seen = json.loads(result.stdout.decode().strip().splitlines()[-1])
    assert seen["direct_internet"] == "blocked" and seen["direct_site"] == "blocked"
    assert seen["proxy_metadata"] == 403 and seen["proxy_loopback"] == 403
    assert seen["proxy_other"] == 403  # not on the allowlist
    assert seen["proxy_evil"] == 403
    assert '"reason": "resolves to a non-public address"' in log
    assert not any(leftovers().values())


def test_timeouts_and_emergency_stop_clean_everything_up(lab):
    make, site, _, _, stop, _ = lab
    page = make(timeout=10).read({"url": "http://site.test/slow"})
    assert page["ok"] is False and page["error"]  # navigation timed out inside the worker
    assert not any(leftovers().values())

    threading.Timer(4.0, stop.set).start()
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="emergency stop"):
        make(timeout=90).read({"url": "http://site.test/slow"})
    assert time.monotonic() - started < 40
    assert not any(leftovers().values())
