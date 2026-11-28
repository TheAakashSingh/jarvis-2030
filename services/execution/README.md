# Execution

No host command execution is implemented in the core API. Future execution workers must use typed, allowlisted tools in isolated containers/workspaces. Every invocation must be task-scoped, deadline-bounded, resource-limited, auditable and cancellable. No arbitrary shell endpoint and no host-root execution.
