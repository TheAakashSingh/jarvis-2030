"""Shared credentials for API tests.

Import this module before any ``jarvis_core`` module: it sets the environment that
``jarvis_core.config.settings`` reads at import time.
"""
import os

API_TOKEN = "test-api-token-" + "a" * 32
ADMIN_TOKEN = "test-admin-token-" + "b" * 32
API_PRINCIPAL = "test-api-principal"
ADMIN_PRINCIPAL = "test-admin-principal"

os.environ["JARVIS_API_TOKEN"] = API_TOKEN
os.environ["JARVIS_ADMIN_TOKEN"] = ADMIN_TOKEN
os.environ["JARVIS_API_PRINCIPAL"] = API_PRINCIPAL
os.environ["JARVIS_ADMIN_PRINCIPAL"] = ADMIN_PRINCIPAL
# Generous by default so ordinary tests never trip throttling; limit tests lower it.
os.environ["JARVIS_RATE_LIMIT_REQUESTS"] = "100000"

API_HEADERS = {"Authorization": f"Bearer {API_TOKEN}"}
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
