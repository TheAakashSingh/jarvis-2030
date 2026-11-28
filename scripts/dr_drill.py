#!/usr/bin/env python3
"""Run the disaster-recovery drill in a throwaway directory and print a JSON report."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/core-api/src"))

from jarvis_core.drill import run_drill  # noqa: E402


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="jarvis-drill-") as work:
        report = run_drill(Path(work) / "w")
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
