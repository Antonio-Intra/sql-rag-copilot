"""Read-only SQLite execution engine with URI mode=ro, timeout, and row-cap safety."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from sql_rag.config import resolve_project_path
from sql_rag.contracts import QueryResult, RuntimeConfig
from sql_rag.db.seed import seed_database


class ReadOnlyExecutor:
    """Executes validated read-only SQL queries against data/retail_ops.db."""

    def __init__(self, config: RuntimeConfig) -> None:
        self.config = config
        self.db_path = resolve_project_path(config.db_path)

    def ensure_database(self) -> None:
        """Seed retail_ops.db deterministically if it does not exist yet."""
        if not self.db_path.is_file():
            seed_database(db_path=self.db_path)

    def execute(self, sql: str) -> QueryResult:
        """Execute a validated SQL query in strict read-only URI mode."""
        self.ensure_database()
        started = time.perf_counter()
        timeout_s = max(0.1, self.config.sql_timeout_ms / 1000.0)
        uri = f"file:{self.db_path.as_posix()}?mode=ro"

        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=timeout_s)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON;")
            conn.execute(f"PRAGMA busy_timeout = {int(self.config.sql_timeout_ms)};")

            def _progress_handler() -> int:
                if (time.perf_counter() - started) > timeout_s:
                    return 1
                return 0

            conn.set_progress_handler(_progress_handler, 1000)

            cursor = conn.execute(sql)
            columns = [desc[0] for desc in (cursor.description or [])]
            fetched = cursor.fetchmany(self.config.sql_max_rows + 1)
            truncated = len(fetched) > self.config.sql_max_rows
            bounded = fetched[: self.config.sql_max_rows]

            rows: list[dict[str, Any]] = [
                {col: row[idx] for idx, col in enumerate(columns)}
                for row in bounded
            ]
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)

            return QueryResult(
                sql=sql,
                columns=columns,
                rows=rows,
                row_count=len(rows),
                truncated=truncated,
                execution_ms=elapsed_ms,
                error=None,
            )
        except sqlite3.OperationalError as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
            message = str(exc)
            if "interrupted" in message.lower():
                message = f"Query aborted after exceeding SQL_TIMEOUT_MS ({self.config.sql_timeout_ms} ms)."
            return QueryResult(
                sql=sql,
                columns=[],
                rows=[],
                row_count=0,
                truncated=False,
                execution_ms=elapsed_ms,
                error=message,
            )
        except sqlite3.Error as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return QueryResult(
                sql=sql,
                columns=[],
                rows=[],
                row_count=0,
                truncated=False,
                execution_ms=elapsed_ms,
                error=str(exc),
            )
        finally:
            if conn is not None:
                conn.close()
