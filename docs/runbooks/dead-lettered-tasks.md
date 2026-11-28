# Runbook: tasks need attention (JarvisTasksNeedAttention)

1. Open the task on the dashboard: the note and event history say why (lost lease too many times, a step with possible side effects after a crash, failed acceptance check).
2. Fix the cause. If safe to retry, `POST /v1/tasks/{id}/requeue` (admin) gives it a fresh recovery budget; otherwise cancel it.
3. Never requeue a task whose side-effecting step may already have run without checking the evidence.
