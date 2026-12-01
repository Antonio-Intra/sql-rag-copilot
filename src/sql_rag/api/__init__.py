"""HTTP API server package."""

from __future__ import annotations

from typing import Any

__all__ = ["create_server", "run_server"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from sql_rag.api import server

        return getattr(server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
