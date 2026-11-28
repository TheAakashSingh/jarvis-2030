#!/usr/bin/env python3
"""Readiness check for a local JARVIS install. Prints PASS/FAIL per item and the next step.

Never prints secret values. Run from the repo root:  .venv/bin/python scripts/doctor.py
"""

from __future__ import annotations

import stat
import subprocess
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, next_step: str = "") -> bool:
    results.append((ok, name, "" if ok else next_step))
    return ok


def load_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def main() -> int:
    env = load_env(ENV_PATH)

    if check(ENV_PATH.is_file(), ".env exists", "run scripts/setup.sh"):
        mode = stat.S_IMODE(ENV_PATH.stat().st_mode)
        check(mode & 0o077 == 0, ".env is private (mode 600)", "chmod 600 .env")

    for key in ("JARVIS_API_TOKEN", "JARVIS_ADMIN_TOKEN"):
        check(len(env.get(key, "")) >= 32, f"{key} is set (32+ chars)", f"set {key} in .env")
    check(
        bool(env.get("JARVIS_MEMORY_ENCRYPTION_KEY")),
        "memory encryption key is set",
        "run scripts/setup.sh or set JARVIS_MEMORY_ENCRYPTION_KEY",
    )
    check(
        env.get("JARVIS_LOCAL_WORKER_ENABLED", "").lower() == "true",
        "local worker enabled",
        "set JARVIS_LOCAL_WORKER_ENABLED=true",
    )

    provider = env.get("JARVIS_MODEL_PROVIDER", "ollama")
    check(
        provider in {"gemini", "ollama"},
        f"chat provider is '{provider}'",
        "set JARVIS_MODEL_PROVIDER to gemini or ollama",
    )

    if provider == "gemini":
        key = env.get("JARVIS_GEMINI_API_KEY", "")
        check(bool(key), "Gemini API key is set in .env", "add JARVIS_GEMINI_API_KEY to .env")
        model = env.get("JARVIS_GEMINI_MODEL", "gemini-2.5-flash")
        if key:
            try:
                response = httpx.post(
                    GEMINI_URL.format(model=model),
                    headers={"x-goog-api-key": key},
                    json={
                        "contents": [{"role": "user", "parts": [{"text": "ping"}]}],
                        "generationConfig": {"maxOutputTokens": 1},
                    },
                    timeout=20,
                )
                status = response.status_code
            except httpx.HTTPError as exc:
                status = -1
                detail = type(exc).__name__
            else:
                detail = response.text if status == 429 else ""
            if status == 200:
                check(True, f"Gemini answers ({model})")
            elif status == 402:
                check(False, "Gemini has credit", "add credit in https://ai.studio/projects")
            elif status in (400, 401, 403):
                check(False, "Gemini key accepted", "create a new key in AI Studio and update .env")
            elif status == 429 and "quota" in detail.lower():
                check(False, "Gemini daily free quota is used up",
                      "wait for the daily reset or enable billing in AI Studio")
            elif status in (429, 503):
                check(False, f"Gemini is busy right now (status {status}, temporary)",
                      "wait a minute and run this check again")
            elif status == 404:
                check(
                    False,
                    f"Gemini model '{model}' exists",
                    "set JARVIS_GEMINI_MODEL to a model your key lists",
                )
            else:
                check(
                    False,
                    f"Gemini reachable (status {status} {detail})".strip(),
                    "check your internet connection and try again",
                )

    try:
        health = httpx.get(f"http://127.0.0.1:{env.get('JARVIS_PORT', '8000')}/health", timeout=3)
        running = health.status_code == 200
    except httpx.HTTPError:
        running = False
    check(running, "JARVIS server is running", "run scripts/start.sh")

    app_running = (
        subprocess.run(
            ["pgrep", "-f", "Jarvis.AppImage"], capture_output=True, check=False
        ).returncode
        == 0
    )
    check(
        app_running, "EricTechPro app is running (optional)", "run ~/Applications/Jarvis.AppImage"
    )

    width = max(len(name) for _, name, _ in results)
    for ok, name, next_step in results:
        mark = "PASS" if ok else "FAIL"
        suffix = "" if ok or not next_step else f"  -> {next_step}"
        print(f"{mark}  {name.ljust(width)}{suffix}")

    required_failures = [r for r in results if not r[0] and "optional" not in r[1]]
    print()
    if required_failures:
        print(f"{len(required_failures)} item(s) need attention before JARVIS can answer.")
        return 1
    print("All required checks pass. JARVIS is ready to use.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
