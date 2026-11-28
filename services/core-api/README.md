# Core API

FastAPI control plane for task acceptance, policy evaluation and provider adapters.

Current routes:
- `GET /health`
- `GET /v1/system`
- `POST /v1/tasks` — accepts a goal for planning; does not execute it.
- `POST /v1/policy/evaluate` — evaluates the initial permission tier policy.
- `POST /v1/models/ollama/generate` — sends a prompt to a local Ollama endpoint.

The Ollama route is intended for trusted local development only. Add authentication, rate limiting, request-size limits and explicit network controls before exposing any API outside loopback.
