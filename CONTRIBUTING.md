# Contributing

## Principles
- Keep the control plane small and policy-driven.
- Add capabilities behind typed interfaces.
- Prefer small, reviewable changes.
- Include tests for success, invalid input, timeout and failure paths.
- Do not commit credentials, private user data, generated memory or local model files.
- Never add unrestricted shell or production-write access to the API.

## Local checks
```bash
pip install -e ".[dev]"
ruff check .
pytest
```

## Pull requests
Describe the problem, design, permission implications, data flows, test evidence, operational impact and rollback plan. New integrations must include an entry in `docs/INTEGRATIONS.md` and a license/security review.
