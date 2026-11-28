import auth_helpers  # noqa: F401  (must run before jarvis_core is imported)
import pytest


@pytest.fixture(autouse=True)
def _fresh_rate_limiters():
    from jarvis_core import auth

    auth.reset_limiters()
    yield
    auth.reset_limiters()
