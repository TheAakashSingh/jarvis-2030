"""JARVIS Core API package."""
from importlib.metadata import PackageNotFoundError, version

try:
    # Single source of truth: [project].version in pyproject.toml.
    __version__ = version("jarvis-2030")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0.0.0+unknown"
