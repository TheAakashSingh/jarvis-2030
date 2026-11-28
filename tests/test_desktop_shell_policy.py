"""Runs the desktop shell's pure-Rust navigation policy tests when a Rust compiler is present.

The full Tauri shell needs GTK/WebKit development packages that CI and many dev machines lack, so
the origin and navigation rules live in `policy.rs` with no dependencies and are tested alone.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

POLICY = Path(__file__).resolve().parents[1] / "apps/desktop/src-tauri/src/policy.rs"


@pytest.mark.skipif(shutil.which("rustc") is None, reason="rustc not installed")
def test_rust_navigation_policy(tmp_path):
    binary = tmp_path / "policy_tests"
    build = subprocess.run(
        ["rustc", "--edition", "2021", "--test", str(POLICY), "-o", str(binary)],
        capture_output=True, text=True, timeout=120, check=False)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "4 passed" in run.stdout
