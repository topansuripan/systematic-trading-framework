"""Live-executor configuration: loads `.env` for exchange keys and the
hard real-money gate flag `LIVE_ALLOW_REAL` (default false).

No secrets are committed; `.env` is gitignored and `.env.example` documents
the variable names only. `reload()` re-reads the environment (used by tests
that monkeypatch env vars).
"""

from __future__ import annotations

import os

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv is a declared dependency
    def load_dotenv(*args, **kwargs):  # type: ignore
        return False

# Load .env once on import (real env vars / monkeypatch always take precedence
# because load_dotenv does not override already-set variables by default).
load_dotenv()


def reload() -> None:
    """Re-load `.env` without overriding existing process env vars.

    Tests monkeypatch os.environ then call reload() to re-evaluate flags.
    Since values are read live from os.environ by the accessors below, this is
    mostly a hook for symmetry / future caching.
    """
    load_dotenv(override=False)


def _truthy(val: str | None) -> bool:
    if val is None:
        return False
    return val.strip().lower() in ("1", "true", "yes", "on")


def allow_real() -> bool:
    """The env-level real-money gate. Default False. Never auto-enabled."""
    return _truthy(os.environ.get("LIVE_ALLOW_REAL"))


def testnet_keys() -> tuple[str | None, str | None]:
    return (
        os.environ.get("BYBIT_TESTNET_API_KEY"),
        os.environ.get("BYBIT_TESTNET_SECRET"),
    )


def real_keys() -> tuple[str | None, str | None]:
    return (
        os.environ.get("BYBIT_API_KEY"),
        os.environ.get("BYBIT_SECRET"),
    )


def has_testnet_keys() -> bool:
    k, s = testnet_keys()
    return bool(k) and bool(s)


def has_real_keys() -> bool:
    k, s = real_keys()
    return bool(k) and bool(s)
