# Agent Contract (proposed v1)

Every agent adapter must expose a versioned manifest:

- agent_id: stable identifier.
- version: semantic version.
- capabilities: explicit operation identifiers.
- input_schema / output_schema: versioned JSON Schema.
- permission_tier: highest tier required.
- execution_location: local, isolated-container or remote.
- data_classes: permitted sensitivity classes.
- timeout_seconds and resource_budget.
- health and cancellation support.

Every invocation carries task_id, correlation_id, actor, capability_id, validated arguments, deadline, budget and approval reference. Every result carries status, structured output, evidence references, timestamps, error classification and verifier outcome.

Agents cannot self-register privileged capabilities, elevate their own permission tier, rewrite policy or mark a task successful without evidence. Unknown capabilities fail closed.
