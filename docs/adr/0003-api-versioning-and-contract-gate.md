# ADR 0003: API versioning and a contract gate

- Status: Accepted
- Date: 2026-11-28

## Context
Clients (dashboard, desktop shell, voice client, remote workers, MCP server) will
depend on the HTTP surface. Silent removals or renames would break them.

## Decision
- All product routes live under `/v1`. `/health` is unversioned liveness.
- Within `/v1` only additive, backward-compatible changes are allowed: new routes,
  new optional request fields, new response fields. Removing or renaming an operation,
  tightening validation of existing fields, or changing a status-code meaning requires
  `/v2` alongside `/v1`.
- Deprecated operations are kept for at least one minor release and marked with
  `deprecated=True` in OpenAPI plus `Deprecation`/`Sunset` response headers.
- The package version has a single source: `[project].version` in `pyproject.toml`,
  read at runtime through `importlib.metadata` (`jarvis_core.__version__`).
  Pre-1.0, a minor bump marks a breaking operational change (for example mandatory auth).
- `tests/contracts/v1_operations.json` snapshots every method+path pair.
  `tests/test_api_contract.py` fails when the live schema differs from the snapshot.
  Additions require a deliberate snapshot update (`UPDATE_API_CONTRACT=1 pytest
  tests/test_api_contract.py`); removals are rejected unless the change is a documented
  `/v2` migration.

## Consequences
Small review cost for every new route, in exchange for a hard stop on accidental
breaking changes.
