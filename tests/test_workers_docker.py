"""Real containers: proves the isolation properties rather than assuming them.

Needs Docker and the code worker image (`scripts/build-workers.sh code`); skipped otherwise.
"""
import json
import subprocess
import threading
import time

import pytest

from jarvis_core.approvals import ApprovalStore
from jarvis_core.capabilities import build_core_registry
from jarvis_core.code_tools import CodeSettings, CodeTools
from jarvis_core.config import Settings
from jarvis_core.evidence import EvidenceStore
from jarvis_core.memory import SQLiteMemoryStore
from jarvis_core.sandbox import DockerSandbox, Mount, SandboxJob, SandboxLimits
from jarvis_core.security import ActionProposal, PermissionTier
from jarvis_core.worker_tools import install_worker_tools
from jarvis_core.workspace import Workspace

IMAGE = "jarvis-code-worker:local"
pytestmark = pytest.mark.docker


def _available() -> bool:
    probe = DockerSandbox(["/tmp"])
    return probe.available() and probe.image_present(IMAGE)


if not _available():
    pytestmark = [pytest.mark.docker,
                  pytest.mark.skip(reason="Docker or the worker image is missing")]


def leftovers() -> list[str]:
    out = subprocess.run(["docker", "ps", "-aq", "--filter", "label=jarvis.sandbox=1"],
                         capture_output=True, text=True).stdout
    return out.split()


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "ws"
    (root / "proj" / "tests").mkdir(parents=True)
    (root / "proj" / "mod.py").write_text("def double(x):\n    return x * 2\n")
    (root / "proj" / "tests" / "test_mod.py").write_text(
        "import sys\nsys.path.insert(0, '.')\nfrom mod import double\n\n"
        "def test_double():\n    assert double(2) == 4\n")
    return root


def make_tools(project, tmp_path, stop=lambda: False, **limits):
    jobs = tmp_path / "sandbox"
    workspace = Workspace(project)
    sandbox = DockerSandbox([jobs], stop_check=stop)
    settings = CodeSettings(image=IMAGE, jobs_dir=jobs,
                            limits=SandboxLimits(timeout_seconds=60, memory_mb=256, **limits))
    return CodeTools(workspace, sandbox, EvidenceStore(tmp_path / "evidence"), settings)


def test_real_pytest_run_reports_results_and_changes_only_the_copy(project, tmp_path):
    tools = make_tools(project, tmp_path)
    ok = tools.run({"path": "proj", "runner": "pytest"})
    assert ok["passed"] and ok["report"]["tests"] == 1 and ok["report"]["failures"] == 0
    assert not ok["changes"]  # a clean test run leaves no diff

    (project / "proj" / "tests" / "test_mod.py").write_text(
        "import sys\nsys.path.insert(0, '.')\nfrom mod import double\n\n"
        "def test_double():\n    assert double(2) == 5\n")
    bad = tools.run({"path": "proj", "runner": "pytest"})
    assert bad["passed"] is False and bad["exit_code"] == 1 and bad["report"]["failures"] == 1
    assert "assert 4 == 5" in bad["stdout_tail"]
    assert not leftovers()


def test_container_is_isolated_unprivileged_offline_and_read_only(project, tmp_path):
    (project / "proj" / "probe.py").write_text("""
import json, os, socket
checks = {}
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3)
    checks["network"] = "REACHABLE"
except OSError:
    checks["network"] = "blocked"
try:
    open("/etc/jarvis-write-test", "w")
    checks["root_fs"] = "WRITABLE"
except OSError:
    checks["root_fs"] = "read-only"
checks["uid"] = os.getuid()
def status(key):
    return [l for l in open("/proc/self/status") if l.startswith(key)][0].split()[1]
checks["cap_eff"] = status("CapEff")
checks["no_new_privs"] = status("NoNewPrivs")
checks["host_home"] = os.path.exists("/home/ubuntu")
checks["docker_sock"] = os.path.exists("/var/run/docker.sock")
checks["secret_env"] = [k for k in os.environ if "TOKEN" in k or "JARVIS" in k]
checks["pids_limit"] = open("/sys/fs/cgroup/pids.max").read().strip()
open("/work/probe-result.json", "w").write(json.dumps(checks))
""")
    tools = make_tools(project, tmp_path)
    result = tools.run({"path": "proj", "runner": "python", "args": ["probe.py"]})
    evidence = tools.evidence
    probe = json.loads((evidence.directory(result["evidence_id"]) / "changed"
                        / "probe-result.json").read_text())
    assert probe["network"] == "blocked"
    assert probe["root_fs"] == "read-only"
    assert probe["uid"] != 0
    assert int(probe["cap_eff"], 16) == 0
    assert probe["no_new_privs"] == "1"
    assert probe["host_home"] is False and probe["docker_sock"] is False
    assert probe["secret_env"] == []
    assert probe["pids_limit"] == "512"


def test_runaway_jobs_are_killed_and_cleaned_up(project, tmp_path):
    (project / "proj" / "spin.py").write_text("while True:\n    pass\n")
    sandbox = DockerSandbox([tmp_path / "sandbox"])
    work = tmp_path / "sandbox" / "w"
    work.mkdir(parents=True)
    started = time.monotonic()
    result = sandbox.run(SandboxJob(
        image=IMAGE, command=["python", "-c", "while True: pass"],
        mounts=[Mount(work, "/work", read_only=False)],
        limits=SandboxLimits(timeout_seconds=3)))
    assert result.timed_out and not result.succeeded
    assert time.monotonic() - started < 25
    assert not leftovers()


def test_memory_disk_and_output_limits_hold(tmp_path):
    jobs = tmp_path / "sandbox"
    work = jobs / "w"
    work.mkdir(parents=True)
    mount = [Mount(work, "/work", read_only=False)]
    sandbox = DockerSandbox([jobs])
    oom = sandbox.run(SandboxJob(
        image=IMAGE, command=["python", "-c", "x = bytearray(600*1024*1024); print('alive')"],
        mounts=mount, limits=SandboxLimits(memory_mb=128, timeout_seconds=30)))
    assert oom.exit_code == 137 and b"alive" not in oom.stdout
    disk = sandbox.run(SandboxJob(
        image=IMAGE,
        command=["python", "-c",
                 "import time\nf = open('/work/big', 'wb')\n"
                 "while True:\n    f.write(b'x' * 2000000); f.flush(); time.sleep(0.05)"],
        mounts=mount, limits=SandboxLimits(max_disk_bytes=10_000_000, timeout_seconds=60),
    ), watch_dirs=[work])
    assert disk.disk_exceeded and not disk.succeeded
    chatty = sandbox.run(SandboxJob(
        image=IMAGE, command=["python", "-c", "print('y' * 5_000_000)"], mounts=mount,
        limits=SandboxLimits(max_output_bytes=10_000, timeout_seconds=30)))
    assert chatty.output_truncated and len(chatty.stdout) == 10_000
    assert not leftovers()


def test_emergency_stop_kills_a_running_container_quickly(tmp_path):
    jobs = tmp_path / "sandbox"
    jobs.mkdir()
    flag = threading.Event()
    sandbox = DockerSandbox([jobs], stop_check=flag.is_set, poll_seconds=0.1)
    threading.Timer(2.0, flag.set).start()
    started = time.monotonic()
    result = sandbox.run(SandboxJob(image=IMAGE, command=["sleep", "60"],
                                    limits=SandboxLimits(timeout_seconds=90)))
    assert result.stopped and not result.succeeded
    assert time.monotonic() - started < 20
    assert not leftovers()


def test_kill_all_stops_every_sandbox_container(tmp_path):
    jobs = tmp_path / "sandbox"
    jobs.mkdir()
    sandbox = DockerSandbox([jobs])
    results = []
    thread = threading.Thread(target=lambda: results.append(sandbox.run(SandboxJob(
        image=IMAGE, command=["sleep", "60"], limits=SandboxLimits(timeout_seconds=90)))))
    thread.start()
    deadline = time.monotonic() + 20
    while not leftovers() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert sandbox.kill_all() >= 1
    thread.join(30)
    assert results and results[0].exit_code != 0
    assert not leftovers()


def test_full_flow_through_the_registry_needs_exact_approvals(project, tmp_path):
    (project / "proj" / "fix.py").write_text(
        "p = 'mod.py'\ns = open(p).read().replace('x * 2', 'x + x')\nopen(p, 'w').write(s)\n")
    settings = Settings(
        api_token="t" * 40, workspace=str(project), sandbox_enabled=True,
        sandbox_dir=str(tmp_path / "sandbox"), evidence_dir=str(tmp_path / "evidence"),
        sandbox_timeout_seconds=60, sandbox_memory_mb=256,
    )
    approvals = ApprovalStore(str(tmp_path / "approvals.db"))
    registry = build_core_registry(
        SQLiteMemoryStore(str(tmp_path / "m.db")), approval_store=approvals,
        emergency_stop_path=str(tmp_path / "STOP"))
    install_worker_tools(registry, settings, Workspace(project))

    def invoke(tool, tier, arguments):
        proposal = ActionProposal(
            tool_name=tool, tier=tier, target="jarvis-local-runtime", arguments=arguments,
            rationale="Invocation requested through the JARVIS capability registry")
        with pytest.raises(PermissionError):  # first without approval
            registry.invoke(tool, arguments, actor="alice")
        record = approvals.issue(proposal, approved_by="admin")
        return registry.invoke(tool, arguments, approval_id=record.id, actor="alice")["result"]

    run = invoke("code.run", PermissionTier.OPERATE,
                 {"path": "proj", "runner": "python", "args": ["fix.py"]})
    assert [c["path"] for c in run["changes"]] == ["mod.py"]
    assert (project / "proj" / "mod.py").read_text().endswith("x * 2\n")  # real file untouched
    patch = (tmp_path / "evidence" / run["evidence_id"] / "diff.patch").read_text()
    assert "-    return x * 2" in patch and "+    return x + x" in patch

    applied = invoke("code.apply_diff", PermissionTier.MODIFY,
                     {"evidence_id": run["evidence_id"], "diff_sha256": run["diff_sha256"]})
    assert applied["applied"] == [{"path": "mod.py", "op": "modify"}]
    assert (project / "proj" / "mod.py").read_text().endswith("x + x\n")

    # an approval for one diff cannot be replayed for another digest
    proposal = ActionProposal(
        tool_name="code.apply_diff", tier=PermissionTier.MODIFY, target="jarvis-local-runtime",
        arguments={"evidence_id": run["evidence_id"], "diff_sha256": run["diff_sha256"]},
        rationale="Invocation requested through the JARVIS capability registry")
    record = approvals.issue(proposal, approved_by="admin")
    with pytest.raises(PermissionError):
        registry.invoke("code.apply_diff", {"evidence_id": run["evidence_id"],
                                            "diff_sha256": "0" * 64}, approval_id=record.id)
    registry.set_emergency_stop(True, actor="admin")
    with pytest.raises(PermissionError, match="emergency stop"):
        registry.invoke("code.run", {"path": "proj"})
