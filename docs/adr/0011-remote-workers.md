# ADR 0011: Remote workers: mTLS identity, signed envelopes, leases and revocation

Status: accepted (protocol and trust layer runtime-tested over real TLS; no remote tool runtime)

## Decision

Remote workers talk to a **separate listener** (`JARVIS_REMOTE_PORT`) that requires mutual TLS
and serves only `/v1/remote/*`. They never hold the admin token and never reach the admin API.

- **Identity.** An admin enrolls a worker (`POST /v1/remote/workers`) with its client-certificate
  SHA-256 fingerprint, an Ed25519 public key and a region. The TLS layer verifies the client
  certificate against `JARVIS_REMOTE_CLIENT_CA`; the fingerprint is recorded in the ASGI scope by
  the protocol (never from headers) and selects the worker. Unknown or revoked fingerprints get
  403 and an audit event.
- **Signed envelopes.** Jobs are signed by the core (Ed25519 over canonical JSON) with the worker
  id, region, a one-time nonce and an expiry. Results are signed by the worker and bound to the
  task, worker and nonce. The nonce is consumed atomically before the result is applied, so a
  result cannot be replayed, forged, tampered with, or submitted over another worker's identity.
  A new lease supersedes older unused nonces.
- **Leases and loss.** Workers use the existing task leases. A silent worker's lease expires and
  the next claim recovers the task (counted; repeated loss dead-letters it). Late heartbeats and
  results from the old worker get 409. Worker state is `online`, `lost` (no call within
  `JARVIS_REMOTE_STALE_SECONDS`), `never_seen` or `revoked`.
- **Revocation.** `DELETE /v1/remote/workers/{id}` revokes at once, releases the worker's leases
  back to the queue and locks it out. Short-lived client certificates (default 1 day in
  `pki.py`) bound the exposure of a stolen key; expired certificates fail the handshake.
- **Region routing.** A task constraint `region:<name>` is offered only to workers in that region.
- **Emergency stop.** The stop releases all remote leases immediately; `claim` and `heartbeat`
  return `stop: true` (the reference client raises `StopRequested`), and nothing is dispatched.

## Limits

- The dev CA (`pki.py`, `scripts/dev_pki.py`) is for tests and local use. Production needs a real
  CA; certificate revocation is by fingerprint in the registry, not a CRL/OCSP.
- The reference client implements the protocol only. Remote workers do not yet run tools or
  sandboxes themselves; a handler callback is the extension point.
- Job goals are visible to the assigned worker; the core trusts nothing the worker returns beyond
  the signed status. A single core process owns the queue (no HA).
