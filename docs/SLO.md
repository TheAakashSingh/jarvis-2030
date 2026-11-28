# Service level objectives

Measured from `/metrics` (see `ops/alerts.yml` recording rules). JARVIS is a personal, single-host
control plane, so the targets are modest and honest rather than five-nines.

| SLI | Objective (30 days) | Source |
|---|---|---|
| API availability (non-5xx share of requests) | 99.5% | `jarvis:http_availability:ratio_rate5m` |
| API latency, p95 (excluding voice/transcription) | < 500 ms; alert at 1 s | `jarvis:http_latency_p95:seconds_rate5m` |
| Task dispatch delay | oldest queued task < 60 s (alert at 600 s) | `jarvis_task_queue_oldest_age_seconds` |
| Audit integrity | 100%: `jarvis_audit_chain_valid` is 1 | `jarvis_audit_chain_valid` |
| Emergency stop effect | no new dispatch or tool run after the call returns (tested) | `tests/test_failure_modes.py`, `test_remote_workers.py` |
| Recovery objectives | RPO 24 h (daily backup), RTO 15 min | `scripts/dr_drill.py` measures restore time |

**Error budget.** 0.5% of a 30-day month is about 3.6 hours. When more than half is spent, stop
shipping features and fix reliability; a broken audit chain is a stop-everything event regardless
of budget.

**What is not measured yet:** end-to-end voice latency in production (see `scripts/voice_bench.py`
for the local figure), per-tool success rates, and external synthetic probes (needs a second host).
