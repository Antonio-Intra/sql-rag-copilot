"""Database schema and deterministic seeding utilities for retail_ops.db."""

from __future__ import annotations

from typing import Any

__all__ = ["DEFAULT_DB_PATH", "DEFAULT_SCHEMA_PATH", "seed_database"]


def __getattr__(name: str) -> Any:
    """Lazily expose seeding helpers without triggering runpy warnings on -m execution."""
    if name in __all__:
        from sql_rag.db import seed

        return getattr(seed, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
