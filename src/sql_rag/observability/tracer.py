"""SQLite observability trace store for harness runs and step-level telemetry."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sql_rag.config import resolve_project_path
from sql_rag.contracts import CopilotResponse


class ObservabilityTracer:
    """Persists pipeline runs and step traces into data/observability.db."""

    def __init__(self, trace_db_path: str | Path = "data/observability.db") -> None:
        self.db_path = resolve_project_path(trace_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    trace_id TEXT PRIMARY KEY,
                    question TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    blocked INTEGER NOT NULL,
                    block_reason TEXT,
                    grounded INTEGER NOT NULL,
                    ast_valid INTEGER NOT NULL,
                    repaired INTEGER NOT NULL,
                    row_count INTEGER NOT NULL,
                    total_latency_ms REAL NOT NULL,
                    estimated_prompt_tokens INTEGER NOT NULL,
                    pruned_table_count INTEGER NOT NULL,
                    sanitized_sql TEXT,
                    answer TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS trace_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trace_id TEXT NOT NULL,
                    step_order INTEGER NOT NULL,
                    step_name TEXT NOT NULL,
                    layer TEXT NOT NULL,
                    status TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    input_summary TEXT NOT NULL,
                    output_summary TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    FOREIGN KEY (trace_id) REFERENCES runs(trace_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at_utc DESC);
                CREATE INDEX IF NOT EXISTS idx_steps_trace ON trace_steps(trace_id, step_order);
                """
            )

    def log_run(self, response: CopilotResponse) -> None:
        """Persist a full CopilotResponse run and all emitted HarnessStepTrace records."""
        created_at = datetime.now(timezone.utc).isoformat()
        ast_valid = int(bool(response.validation and response.validation.is_valid))
        repaired = int(bool(response.validation and response.validation.repaired))
        row_count = response.query_result.row_count if response.query_result else 0
        estimated_tokens = (
            response.retrieval.estimated_prompt_tokens if response.retrieval else 0
        )
        pruned_tables = (
            response.retrieval.pruned_table_count if response.retrieval else 0
        )
        sanitized_sql = (
            response.validation.sanitized_sql if response.validation else ""
        )

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO runs (
                    trace_id, question, provider, blocked, block_reason,
                    grounded, ast_valid, repaired, row_count, total_latency_ms,
                    estimated_prompt_tokens, pruned_table_count, sanitized_sql,
                    answer, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    response.trace_id,
                    response.question,
                    response.provider.value,
                    int(response.blocked),
                    response.block_reason,
                    int(response.grounded),
                    ast_valid,
                    repaired,
                    row_count,
                    round(response.total_latency_ms, 3),
                    estimated_tokens,
                    pruned_tables,
                    sanitized_sql,
                    response.answer,
                    created_at,
                ),
            )
            conn.execute("DELETE FROM trace_steps WHERE trace_id = ?;", (response.trace_id,))
            step_rows = [
                (
                    response.trace_id,
                    idx,
                    step.step_name,
                    step.layer,
                    step.status,
                    round(step.latency_ms, 3),
                    step.input_summary,
                    step.output_summary,
                    json.dumps(step.metadata, ensure_ascii=False),
                    step.timestamp_utc,
                )
                for idx, step in enumerate(response.steps, start=1)
            ]
            conn.executemany(
                """
                INSERT INTO trace_steps (
                    trace_id, step_order, step_name, layer, status,
                    latency_ms, input_summary, output_summary, metadata_json, timestamp_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                step_rows,
            )
            conn.commit()

    def list_traces(self, limit: int = 25) -> list[dict[str, Any]]:
        """Return recent runs with their ordered step traces."""
        safe_limit = max(1, min(int(limit), 200))
        with self._connect() as conn:
            runs = conn.execute(
                """
                SELECT * FROM runs
                ORDER BY created_at_utc DESC
                LIMIT ?;
                """,
                (safe_limit,),
            ).fetchall()

            results: list[dict[str, Any]] = []
            for run in runs:
                steps_rows = conn.execute(
                    """
                    SELECT step_order, step_name, layer, status, latency_ms,
                           input_summary, output_summary, metadata_json, timestamp_utc
                    FROM trace_steps
                    WHERE trace_id = ?
                    ORDER BY step_order ASC;
                    """,
                    (run["trace_id"],),
                ).fetchall()

                steps = [
                    {
                        "step_order": s["step_order"],
                        "step_name": s["step_name"],
                        "layer": s["layer"],
                        "status": s["status"],
                        "latency_ms": s["latency_ms"],
                        "input_summary": s["input_summary"],
                        "output_summary": s["output_summary"],
                        "metadata": json.loads(s["metadata_json"] or "{}"),
                        "timestamp_utc": s["timestamp_utc"],
                    }
                    for s in steps_rows
                ]

                results.append(
                    {
                        "trace_id": run["trace_id"],
                        "question": run["question"],
                        "provider": run["provider"],
                        "blocked": bool(run["blocked"]),
                        "block_reason": run["block_reason"],
                        "grounded": bool(run["grounded"]),
                        "ast_valid": bool(run["ast_valid"]),
                        "repaired": bool(run["repaired"]),
                        "row_count": run["row_count"],
                        "total_latency_ms": run["total_latency_ms"],
                        "estimated_prompt_tokens": run["estimated_prompt_tokens"],
                        "pruned_table_count": run["pruned_table_count"],
                        "sanitized_sql": run["sanitized_sql"],
                        "answer": run["answer"],
                        "created_at_utc": run["created_at_utc"],
                        "steps": steps,
                    }
                )
            return results

    def get_summary(self) -> dict[str, Any]:
        """Return aggregate observability metrics across persisted runs."""
        with self._connect() as conn:
            agg = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_runs,
                    COALESCE(SUM(blocked), 0) AS blocked_runs,
                    COALESCE(SUM(grounded), 0) AS grounded_runs,
                    COALESCE(SUM(repaired), 0) AS repaired_runs,
                    COALESCE(AVG(total_latency_ms), 0.0) AS avg_latency_ms,
                    COALESCE(AVG(estimated_prompt_tokens), 0.0) AS avg_prompt_tokens
                FROM runs;
                """
            ).fetchone()

            by_provider_rows = conn.execute(
                """
                SELECT provider, COUNT(*) AS count
                FROM runs
                GROUP BY provider;
                """
            ).fetchall()

        total_runs = int(agg["total_runs"]) if agg else 0
        blocked_runs = int(agg["blocked_runs"]) if agg else 0
        grounded_runs = int(agg["grounded_runs"]) if agg else 0
        repaired_runs = int(agg["repaired_runs"]) if agg else 0

        return {
            "total_runs": total_runs,
            "blocked_runs": blocked_runs,
            "allowed_runs": total_runs - blocked_runs,
            "grounded_runs": grounded_runs,
            "repaired_runs": repaired_runs,
            "avg_latency_ms": round(float(agg["avg_latency_ms"]), 3) if agg else 0.0,
            "avg_prompt_tokens": round(float(agg["avg_prompt_tokens"]), 1) if agg else 0.0,
            "providers": {r["provider"]: r["count"] for r in by_provider_rows},
        }
