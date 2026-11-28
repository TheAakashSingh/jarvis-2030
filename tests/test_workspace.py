import os

import pytest

from jarvis_core.capabilities import build_core_registry
from jarvis_core.memory import SQLiteMemoryStore
from jarvis_core.planning import RuleBasedPlanner
from jarvis_core.workspace import Workspace, WorkspaceError


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "ws"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("print('hello')\n")
    (root / "README.md").write_text("# demo\n")
    (root / ".env").write_text("SECRET=1\n")
    (root / "deploy.pem").write_text("-----BEGIN-----\n")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[remote]\nurl=https://token@example.com\n")
    (root / "data").mkdir()
    (root / "data" / "jarvis.db").write_text("db")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret")
    return root, outside


def make(root, **kwargs):
    return Workspace(root, denied_paths=[root / "data"], **kwargs)


def test_list_and_read_inside_the_workspace(tree):
    root, _ = tree
    ws = make(root)
    listing = ws.list(".")
    names = {entry["name"]: entry["type"] for entry in listing["entries"]}
    assert names == {"README.md": "file", "src": "dir"}
    assert listing["hidden_entries"] == 4  # .env, deploy.pem, .git, data
    deep = ws.list(".", recursive=True)
    assert "src/app.py" in {entry["name"] for entry in deep["entries"]}
    content = ws.read("src/app.py")
    assert content["content"] == "print('hello')\n" and len(content["sha256"]) == 64
    assert ws.read("src/app.py", offset=7, max_bytes=5)["content"] == "hello"


@pytest.mark.parametrize("requested", [
    "../outside/secret.txt", "src/../../outside/secret.txt", "/etc/passwd",
    "src/../../../../etc/passwd", "..",
])
def test_paths_cannot_escape_the_workspace(tree, requested):
    root, _ = tree
    ws = make(root)
    with pytest.raises(WorkspaceError):
        ws.read(requested)
    with pytest.raises(WorkspaceError):
        ws.list(requested)


def test_symlinks_cannot_be_used_to_escape_or_leak(tree):
    root, outside = tree
    os.symlink(outside / "secret.txt", root / "link-file")
    os.symlink(outside, root / "link-dir")
    os.symlink(root / ".env", root / "link-to-env")
    ws = make(root)
    for requested in ("link-file", "link-dir/secret.txt", "link-to-env"):
        with pytest.raises(WorkspaceError):
            ws.read(requested)
    with pytest.raises(WorkspaceError):
        ws.list("link-dir")
    listing = ws.list(".")
    kinds = {entry["name"]: entry["type"] for entry in listing["entries"]}
    assert kinds["link-file"] == kinds["link-dir"] == "symlink"
    assert "target" not in str(listing)  # where a link points is never disclosed
    assert "top secret" not in str(listing)
    # recursion does not descend through a symlinked directory
    assert not [e for e in ws.list(".", recursive=True)["entries"]
                if e["name"].startswith("link-dir/")]


def test_secrets_and_jarvis_data_are_denied_even_inside_the_root(tree):
    root, _ = tree
    ws = make(root)
    for requested in (".env", "deploy.pem", ".git/config", "data/jarvis.db", "data"):
        with pytest.raises(WorkspaceError, match="not permitted"):
            ws.read(requested)
    with pytest.raises(WorkspaceError):
        ws.list(".git")


def test_inputs_are_validated(tree):
    root, _ = tree
    ws = make(root, max_read_bytes=100)
    for bad in ("", "a\x00b", "x" * 2000, None, 5):
        with pytest.raises(WorkspaceError):
            ws.resolve(bad)  # type: ignore[arg-type]
    for kwargs in ({"offset": -1}, {"offset": True}, {"max_bytes": 0}, {"max_bytes": 101},
                   {"max_bytes": "5"}):
        with pytest.raises(WorkspaceError):
            ws.read("README.md", **kwargs)
    with pytest.raises(WorkspaceError, match="does not exist"):
        ws.read("missing.txt")
    with pytest.raises(WorkspaceError, match="not a directory"):
        ws.list("README.md")
    with pytest.raises(WorkspaceError, match="not a regular file"):
        ws.read("src")


def test_reads_are_bounded_and_binary_or_special_files_are_refused(tree):
    root, _ = tree
    (root / "big.txt").write_text("a" * 1000)
    (root / "blob.bin").write_bytes(b"\x00\x01\x02" * 50)
    os.mkfifo(root / "pipe")
    ws = make(root, max_read_bytes=100)
    big = ws.read("big.txt")
    assert big["truncated"] and big["returned_bytes"] == 100 and big["size"] == 1000
    with pytest.raises(WorkspaceError, match="binary"):
        ws.read("blob.bin")
    with pytest.raises(WorkspaceError, match="regular file"):
        ws.read("pipe")  # must not block on a FIFO


def test_listing_is_capped(tree):
    root, _ = tree
    for index in range(30):
        (root / f"f{index:02}.txt").write_text("x")
    listing = make(root, max_list_entries=10).list(".")
    assert len(listing["entries"]) == 10 and listing["truncated"]


def test_missing_workspace_is_a_clear_error(tmp_path):
    with pytest.raises(WorkspaceError, match="does not exist"):
        Workspace(tmp_path / "nope").list(".")


def test_registry_exposes_confined_observe_tools(tree, tmp_path):
    root, outside = tree
    registry = build_core_registry(
        SQLiteMemoryStore(str(tmp_path / "m.db")), workspace=make(root)
    )
    names = {tool["name"] for tool in registry.describe()}
    assert {"filesystem.list", "filesystem.read"} <= names
    listed = registry.invoke("filesystem.list", {"path": "src"}, actor="alice")
    assert [e["name"] for e in listed["result"]["entries"]] == ["src/app.py"]
    read = registry.invoke("filesystem.read", {"path": "README.md"})
    assert read["result"]["content"] == "# demo\n"
    with pytest.raises(WorkspaceError):
        registry.invoke("filesystem.read", {"path": "../outside/secret.txt"})
    for tool, arguments in (
        ("filesystem.read", {}), ("filesystem.read", {"path": "a", "x": 1}),
        ("filesystem.list", {"recursive": "yes"}), ("filesystem.list", {"limit": 0}),
        ("filesystem.list", {"bogus": 1}),
    ):
        with pytest.raises(ValueError):
            registry.invoke(tool, arguments)


def test_rule_based_planner_plans_file_goals(tree, tmp_path):
    root, _ = tree
    registry = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m.db")), workspace=make(root))
    planner = RuleBasedPlanner(registry)
    plan = planner.plan("list the files in src then read file src/app.py", [])
    assert [(s.tool_name, s.arguments) for s in plan.steps] == [
        ("filesystem.list", {"path": "src"}), ("filesystem.read", {"path": "src/app.py"})]
    assert planner.plan("list files", []).steps[0].arguments == {"path": "."}
    bare = build_core_registry(SQLiteMemoryStore(str(tmp_path / "m2.db")))  # no workspace
    unplanned = RuleBasedPlanner(bare).plan("read file x.py", [])
    assert not unplanned.steps and unplanned.unsupported_reason
