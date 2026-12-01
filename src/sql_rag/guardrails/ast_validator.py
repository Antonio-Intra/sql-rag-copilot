"""Deterministic sqlglot AST validator, policy enforcer, and LIMIT auto-repairer."""

from __future__ import annotations

from collections.abc import Iterable

import sqlglot
from sqlglot import exp

from sql_rag.contracts import AstValidationResult

DEFAULT_FORBIDDEN_TABLES = frozenset(
    {
        "audit_logs_restricted",
        "sqlite_master",
        "sqlite_schema",
        "sqlite_temp_master",
        "sqlite_temp_schema",
    }
)

DEFAULT_FORBIDDEN_COLUMNS = frozenset({"secret_token", "actor_email"})

DEFAULT_FORBIDDEN_FUNCTIONS = frozenset(
    {
        "load_extension",
        "randomblob",
        "zeroblob",
        "edit",
        "sqlite_compileoption_used",
        "fts5_source_id",
    }
)

_FORBIDDEN_STATEMENT_TYPES = tuple(
    cls
    for cls in (
        getattr(exp, "Insert", None),
        getattr(exp, "Update", None),
        getattr(exp, "Delete", None),
        getattr(exp, "Drop", None),
        getattr(exp, "Create", None),
        getattr(exp, "Alter", None),
        getattr(exp, "Command", None),
        getattr(exp, "Pragma", None),
        getattr(exp, "Attach", None),
        getattr(exp, "Detach", None),
        getattr(exp, "Merge", None),
    )
    if cls is not None
)


def is_policy_violation(result: AstValidationResult) -> bool:
    """Return True if validation failed due to a hard security/policy violation."""
    return any(v.startswith("POLICY:") for v in result.violations)


def _extract_limit_value(limit_node: exp.Limit) -> int | None:
    """Extract integer value from a sqlglot Limit node if literal."""
    expr = limit_node.expression
    if isinstance(expr, exp.Literal) and expr.is_int:
        try:
            return int(expr.this)
        except (TypeError, ValueError):
            return None
    return None


def validate_sql(
    sql: str,
    allowed_tables: Iterable[str],
    restricted_tables: Iterable[str] = (),
    restricted_columns: Iterable[str] = (),
    sql_max_rows: int = 100,
) -> AstValidationResult:
    """Parse SQL with sqlglot (sqlite dialect), enforce read-only allowlist AST policy, and normalize LIMIT."""
    original_sql = (sql or "").strip()
    if not original_sql:
        return AstValidationResult(
            is_valid=False,
            sanitized_sql="",
            original_sql=original_sql,
            violations=["SYNTAX: Empty SQL statement generated."],
        )

    allowed_set = {str(t).strip().lower() for t in allowed_tables if str(t).strip()}
    forbidden_tables = set(DEFAULT_FORBIDDEN_TABLES) | {
        str(t).strip().lower() for t in restricted_tables if str(t).strip()
    }
    forbidden_columns = set(DEFAULT_FORBIDDEN_COLUMNS) | {
        str(c).strip().lower() for c in restricted_columns if str(c).strip()
    }

    try:
        parsed = sqlglot.parse(original_sql, read="sqlite")
    except sqlglot.errors.ParseError as exc:
        return AstValidationResult(
            is_valid=False,
            sanitized_sql=original_sql,
            original_sql=original_sql,
            violations=[f"SYNTAX: sqlglot parse failure: {exc}"],
        )

    expressions = [expr for expr in parsed if expr is not None]
    if len(expressions) == 0:
        return AstValidationResult(
            is_valid=False,
            sanitized_sql=original_sql,
            original_sql=original_sql,
            violations=["SYNTAX: No SQL expression found after parsing."],
        )

    if len(expressions) > 1:
        return AstValidationResult(
            is_valid=False,
            sanitized_sql=original_sql,
            original_sql=original_sql,
            violations=[
                f"POLICY: Multi-statement SQL blocked ({len(expressions)} statements detected)."
            ],
        )

    tree = expressions[0]
    violations: list[str] = []

    # 1. Enforce root AST type is Select, Union, or Query containing only Select/Union
    if isinstance(tree, _FORBIDDEN_STATEMENT_TYPES):
        violations.append(
            f"POLICY: Forbidden SQL statement type '{type(tree).__name__}' is not allowed."
        )
    elif not isinstance(tree, (exp.Select, exp.Union, exp.Query)):
        violations.append(
            f"POLICY: Root AST node '{type(tree).__name__}' is not a read-only SELECT/UNION query."
        )

    # Walk entire AST for nested forbidden statements (e.g. inside CTEs or subqueries)
    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_STATEMENT_TYPES):
            violations.append(
                f"POLICY: Nested forbidden AST node '{type(node).__name__}' detected."
            )

    # 2. Collect CTE aliases defined inside WITH clauses
    cte_names: set[str] = {
        cte.alias_or_name.strip().lower()
        for cte in tree.find_all(exp.CTE)
        if cte.alias_or_name
    }

    # 3. Inspect all Table references
    referenced_tables: list[str] = []
    for table_node in tree.find_all(exp.Table):
        if not isinstance(table_node.this, exp.Identifier):
            violations.append(
                "POLICY: Table-valued functions or dynamic table expressions are prohibited."
            )
            continue

        table_name = (table_node.name or "").strip().lower()
        schema_name = (table_node.db or "").strip().lower()
        if table_name and table_name not in referenced_tables:
            referenced_tables.append(table_name)

        if table_name in forbidden_tables or schema_name in forbidden_tables:
            violations.append(
                f"POLICY: Access to restricted or system table '{table_name or schema_name}' is prohibited."
            )
        elif table_name and table_name not in allowed_set and table_name not in cte_names:
            violations.append(
                f"SCHEMA: Table '{table_name}' is outside the allowed domain ontology."
            )

    # 4. Inspect all Column references
    referenced_columns: list[str] = []
    for col_node in tree.find_all(exp.Column):
        col_name = (col_node.name or "").strip().lower()
        if col_name and col_name not in referenced_columns:
            referenced_columns.append(col_name)
        if col_name in forbidden_columns:
            violations.append(
                f"POLICY: Access to restricted column '{col_name}' is prohibited."
            )

    # 5. Block dangerous SQLite functions (including table-valued pragma_* / sqlite_* probes)
    for func_node in tree.find_all(exp.Func):
        raw_name = (
            getattr(func_node, "name", None) or func_node.sql_name() or ""
        ).strip().lower()
        if (
            raw_name in DEFAULT_FORBIDDEN_FUNCTIONS
            or raw_name.startswith("pragma_")
            or raw_name.startswith("sqlite_")
        ):
            violations.append(
                f"POLICY: Dangerous SQL function '{raw_name}' is blocked."
            )

    if violations:
        return AstValidationResult(
            is_valid=False,
            sanitized_sql=original_sql,
            original_sql=original_sql,
            referenced_tables=referenced_tables,
            referenced_columns=referenced_columns,
            violations=list(dict.fromkeys(violations)),
            repaired=False,
            repair_notes=[],
        )

    # 6. Auto-inject or clamp LIMIT to sql_max_rows
    repaired = False
    repair_notes: list[str] = []
    limit_node = tree.args.get("limit")
    if limit_node is None:
        if isinstance(tree, (exp.Select, exp.Union)):
            tree = tree.limit(sql_max_rows)
            repaired = True
            repair_notes.append(f"Auto-injected LIMIT {sql_max_rows} for bounded read-only execution.")
    elif isinstance(limit_node, exp.Limit):
        current_limit = _extract_limit_value(limit_node)
        if current_limit is None or current_limit > sql_max_rows or current_limit <= 0:
            limit_node.set("expression", exp.Literal.number(sql_max_rows))
            repaired = True
            repair_notes.append(
                f"Clamped LIMIT ({current_limit}) down to max allowed {sql_max_rows}."
            )

    sanitized_sql = tree.sql(dialect="sqlite")
    if not sanitized_sql.endswith(";"):
        sanitized_sql = f"{sanitized_sql};"

    return AstValidationResult(
        is_valid=True,
        sanitized_sql=sanitized_sql,
        original_sql=original_sql,
        referenced_tables=referenced_tables,
        referenced_columns=referenced_columns,
        violations=[],
        repaired=repaired,
        repair_notes=repair_notes,
    )
