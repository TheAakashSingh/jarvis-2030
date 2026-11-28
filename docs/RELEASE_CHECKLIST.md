# Signed release checklist

Every release is gated, scanned, checksummed and signed. Nothing here needs GitHub; it works with a
local tag. The signing key (an OpenSSH ed25519 key) lives off the build host.

## Before building
- [ ] `PYTHON=... scripts/verify.sh` is green (ruff, mypy, tests, coverage floor, pip-audit).
- [ ] `python scripts/dr_drill.py` reports `"ok": true` (backup, restore, tamper refusal, RTO).
- [ ] `scripts/build-workers.sh` then `scripts/supply_chain.sh` has no HIGH/CRITICAL with a fix
      (trivy runs from its Docker image; last run: code worker clean after the libzstd1 fix).
- [ ] `pytest -m docker` and the Playwright suite pass (they run in the gate when available).
- [ ] CHANGELOG-style notes written; `docs/TRACEABILITY.md` and `docs/INTEGRATION_STATUS.md` match reality.
- [ ] `UPDATE_API_CONTRACT` diff reviewed: no removed `/v1` operations.
- [ ] Tokens, signing keys and `.env` are not in the tree (`git status`, `git diff --stat`).

## Build and sign
```bash
python scripts/release.py build ./release --key ~/.ssh/jarvis_release
```
Produces the wheel, `sbom.cdx.json`, `SHA256SUMS` and `SHA256SUMS.sig` (namespace `jarvis-release`).

## Verify (anyone, before installing)
```bash
echo "release@jarvis namespaces=\"jarvis-release\" $(cat jarvis_release.pub)" > allowed_signers
python scripts/release.py verify ./release --allowed-signers allowed_signers
```
Verification fails on a bad signature, a changed or unlisted file, or a missing checksum.

## After
- [ ] `git tag -s` (or `git tag -a`) the commit; keep `release/` with the tag.
- [ ] Deploy, then check `/metrics` (`jarvis_up`, `jarvis_audit_chain_valid`) and the alerts in `ops/alerts.yml`.
- [ ] Take a fresh backup (`scripts/backup.py create`) and note its path.
- [ ] Rollback plan: previous wheel + the backup from before the upgrade.

## Known gaps
- No container image publishing or image signing (no registry in scope); worker images are built
  locally and scanned, not signed.
- The browser worker image was patched (`apt-get upgrade`) but not re-scanned (about 2 GB).
