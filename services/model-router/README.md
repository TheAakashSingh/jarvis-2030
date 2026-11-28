# Model Router

Current: a minimal Ollama provider adapter is implemented in `jarvis_core.providers`. The API reads the base URL and default model from environment configuration.

Planned: provider capability registry, privacy classification, complexity-aware routing, cost/latency budgets, health checks, fallbacks and cloud provider adapters. Never log prompts or secrets by default. Cloud routing must be opt-in under explicit data policy.
