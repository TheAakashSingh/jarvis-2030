# Architecture

## System boundary
JARVIS is the control plane. Models generate candidate reasoning; agents perform bounded work; tools expose explicitly scoped capabilities. JARVIS validates inputs, routes tasks, applies permissions, records evidence and verifies outcomes.

## Cognitive lifecycle
1. PERCEIVE — receive text, voice, screen or event input.
2. UNDERSTAND — resolve intent, context, constraints and risk.
3. REASON — choose a model and construct a plan.
4. DELEGATE — select agent capabilities and dependencies.
5. EXECUTE — invoke tools under least privilege.
6. VERIFY — compare observable evidence against acceptance criteria.
7. LEARN — record outcomes and propose evaluated improvements.

A task must not be marked successful merely because a model says it succeeded.

## Logical layers
- Experience: desktop, voice, web dashboard and API.
- Perception: speech, screen, documents and events.
- Cognition: planning, reasoning, routing and evaluation.
- Memory: working, episodic, semantic, procedural and preference records.
- Agent orchestration: task graph, capability registry, retries and cancellation.
- Execution: MCP and typed internal tools in isolated workers.
- Infrastructure: local runtime, cloud services and remote nodes.
- Governance: identity, permissions, audit, budgets and approval gates.

## Deployment topology
- Local node: voice, local inference, private memory cache and user-facing control.
- Cloud services: optional advanced inference and heavy workloads, subject to data policy.
- Remote workers: isolated coding, research and browser agents with registered identities.

Communication should use authenticated HTTPS/WebSocket APIs. Remote nodes need mTLS, heartbeats, leases, bounded retries, cancellation, capability versioning and an audit trail. Redis Streams or another durable queue may be introduced when asynchronous workers are implemented.

## Data architecture
PostgreSQL is the proposed system of record for users, tasks, events, approvals, agent registry and memory metadata. pgvector is an optional retrieval index, not a replacement for provenance or structured data. Redis is optional for ephemeral coordination. No database is included in the initial runtime until migrations and retention rules are ready.

## Model routing
The router will consider capability, task complexity, privacy classification, latency, cost, availability and user policy. Local Ollama is the preferred baseline for low-risk/private tasks where quality is adequate. Cloud providers are opt-in per policy. Never silently send secrets, credentials or raw sensitive documents to third parties.

## Contracts
Agents declare identity, version, capabilities, input/output schema, required permission tier, execution location and health. Tool calls carry task ID, actor, correlation ID, deadline, budget and approval context. Outputs include structured result, evidence references, errors and verification state.

## Non-goals
This architecture does not claim AGI, unrestricted autonomy or guaranteed self-improvement. Capabilities are introduced through measurable evaluations and reviewed releases.
