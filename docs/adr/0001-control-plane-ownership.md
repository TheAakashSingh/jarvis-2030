# ADR 0001: JARVIS owns the control plane

- Status: Accepted
- Date: 2026-11-28

## Context
The project combines capabilities from independent open-source systems. Allowing one upstream project to own identity, memory, task state and permissions would couple JARVIS to its assumptions and release lifecycle.

## Decision
JARVIS owns identity, task lifecycle, policy, memory provenance, agent registry, audit and verification contracts. External projects are replaceable adapters or isolated workers.

## Consequences
- More integration work initially.
- Clearer security and data boundaries.
- Upstream tools can be upgraded or replaced independently.
- Each adapter requires contract and failure-mode tests.
