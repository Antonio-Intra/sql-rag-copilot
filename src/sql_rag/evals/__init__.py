"""Golden-dataset evaluation runner package."""

from __future__ import annotations

from typing import Any

__all__ = [
    "DEFAULT_DATASET_PATH",
    "DEFAULT_REPORT_PATH",
    "load_eval_cases",
    "run_evaluations",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from sql_rag.evals import runner

        return getattr(runner, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
