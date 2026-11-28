"""Contract gate for the /v1 HTTP surface (see docs/adr/0003)."""
import json
import os
from pathlib import Path

from jarvis_core.main import app

SNAPSHOT = Path(__file__).parent / "contracts" / "v1_operations.json"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def live_operations() -> list[str]:
    return sorted(
        f"{method.upper()} {path}"
        for path, item in app.openapi()["paths"].items()
        for method in item
        if method in HTTP_METHODS
    )


def test_v1_operations_match_the_committed_contract():
    live = live_operations()
    if os.getenv("UPDATE_API_CONTRACT") == "1":
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(json.dumps(live, indent=2) + "\n", encoding="utf-8")
    committed = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    removed = sorted(set(committed) - set(live))
    added = sorted(set(live) - set(committed))
    assert not removed, (
        f"Operations removed from /v1 (breaking, needs a /v2 migration): {removed}"
    )
    assert not added, (
        f"New operations not in the contract snapshot: {added}. "
        "Review them, then run UPDATE_API_CONTRACT=1 pytest tests/test_api_contract.py"
    )


def test_all_product_routes_are_versioned():
    for operation in live_operations():
        path = operation.split(" ", 1)[1]
        assert path in {"/health", "/metrics"} or path.startswith("/v1/"), operation


def test_api_version_has_a_single_source_of_truth():
    from importlib.metadata import version

    import jarvis_core

    assert app.openapi()["info"]["version"] == jarvis_core.__version__
    assert jarvis_core.__version__ == version("jarvis-2030")
