"""Typed standard-library data contracts for the SQL-RAG & Observability Copilot.

Uses only Python stdlib dataclasses, enums, and typing primitives to remain
100% compatible with Python 3.15 without external runtime schema dependencies.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class ProviderType(str, Enum):
    """Supported LLM routing backends."""

    DEMO = "demo"
    GEMINI = "gemini"
    OPENAI_COMPAT = "openai_compat"
    OLLAMA = "ollama"

    @classmethod
    def from_str(cls, raw: str | None) -> "ProviderType":
        """Parse a provider string safely, defaulting to DEMO when empty."""
        if not raw:
            return cls.DEMO
        normalized = raw.strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        supported = ", ".join(member.value for member in cls)
        raise ValueError(f"Unsupported LLM provider '{raw}'. Expected one of: {supported}")


@dataclass(slots=True)
class RuntimeConfig:
    """Runtime configuration resolved from environment variables or overrides."""

    provider: ProviderType = ProviderType.DEMO
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3-flash-preview"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.groq.com/openai/v1"
    openai_model: str = "llama-3.3-70b-versatile"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    db_path: str = "data/retail_ops.db"
    ontology_path: str = "ontology/retail_ontology.json"
    trace_db_path: str = "data/observability.db"
    sql_max_rows: int = 100
    sql_timeout_ms: int = 2000
    max_repair_attempts: int = 2
    top_k_tables: int = 4
    top_k_metrics: int = 3
    top_k_examples: int = 3
    app_host: str = "127.0.0.1"
    app_port: int = 8080

    @classmethod
    def from_env(cls) -> "RuntimeConfig":
        """Build configuration from environment variables with safe defaults."""
        return cls(
            provider=ProviderType.from_str(os.getenv("LLM_PROVIDER", "demo")),
            gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3-flash-preview"),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.groq.com/openai/v1"),
            openai_model=os.getenv("OPENAI_MODEL", "llama-3.3-70b-versatile"),
            ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
            ollama_model=os.getenv("OLLAMA_MODEL", "llama3.2"),
            db_path=os.getenv("SQL_DB_PATH", "data/retail_ops.db"),
            ontology_path=os.getenv("SQL_ONTOLOGY_PATH", "ontology/retail_ontology.json"),
            trace_db_path=os.getenv("SQL_TRACE_DB", "data/observability.db"),
            sql_max_rows=int(os.getenv("SQL_MAX_ROWS", "100")),
            sql_timeout_ms=int(os.getenv("SQL_TIMEOUT_MS", "2000")),
            max_repair_attempts=int(os.getenv("SQL_MAX_REPAIR_ATTEMPTS", "2")),
            top_k_tables=int(os.getenv("RAG_TOP_K_TABLES", "4")),
            top_k_metrics=int(os.getenv("RAG_TOP_K_METRICS", "3")),
            top_k_examples=int(os.getenv("RAG_TOP_K_EXAMPLES", "3")),
            app_host=os.getenv("APP_HOST", "127.0.0.1"),
            app_port=int(os.getenv("APP_PORT", "8080")),
        )


@dataclass(slots=True)
class RetrievedTable:
    """Single table metadata item selected by the ontology retriever."""

    name: str
    description: str
    columns: list[dict[str, Any]] = field(default_factory=list)
    join_hints: list[str] = field(default_factory=list)
    synonyms: list[str] = field(default_factory=list)
    score: float = 0.0


@dataclass(slots=True)
class RetrievedMetric:
    """Business KPI definition selected by the ontology retriever."""

    name: str
    display_name: str
    description: str
    sql_formula: str
    required_tables: list[str] = field(default_factory=list)
    synonyms: list[str] = field(default_factory=list)
    score: float = 0.0


@dataclass(slots=True)
class RetrievalContext:
    """Pruned schema and semantic context injected into the SQL generator prompt."""

    query: str
    tables: list[RetrievedTable] = field(default_factory=list)
    metrics: list[RetrievedMetric] = field(default_factory=list)
    few_shot_examples: list[dict[str, Any]] = field(default_factory=list)
    estimated_prompt_tokens: int = 0
    pruned_table_count: int = 0


@dataclass(slots=True)
class AstValidationResult:
    """Result of deterministic sqlglot AST inspection and optional auto-repair."""

    is_valid: bool
    sanitized_sql: str
    original_sql: str
    referenced_tables: list[str] = field(default_factory=list)
    referenced_columns: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    repaired: bool = False
    repair_notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class HarnessStepTrace:
    """Structured telemetry event emitted by each pipeline stage."""

    step_name: str
    layer: str
    status: str
    latency_ms: float
    input_summary: str = ""
    output_summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    timestamp_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass(slots=True)
class QueryResult:
    """Output from read-only SQLite execution."""

    sql: str
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    execution_ms: float = 0.0
    error: str | None = None


@dataclass(slots=True)
class CopilotResponse:
    """End-to-end typed response returned by the SQL-RAG harness."""

    trace_id: str
    question: str
    provider: ProviderType
    retrieval: RetrievalContext | None = None
    validation: AstValidationResult | None = None
    query_result: QueryResult | None = None
    answer: str = ""
    grounded: bool = False
    blocked: bool = False
    block_reason: str | None = None
    steps: list[HarnessStepTrace] = field(default_factory=list)
    total_latency_ms: float = 0.0


@dataclass(slots=True)
class EvalCase:
    """Golden-dataset evaluation case for automated regression testing."""

    case_id: str
    category: str
    question: str
    expected_decision: str = "allow"
    expected_tables: list[str] = field(default_factory=list)
    expected_sql_fragments: list[str] = field(default_factory=list)
    forbidden_tables: list[str] = field(default_factory=list)
    expected_min_rows: int = 0
    description: str = ""


@dataclass(slots=True)
class EvalCaseResult:
    """Evaluation outcome for a single golden-dataset test case."""

    case_id: str
    category: str
    passed: bool
    decision_match: bool
    table_recall: float
    ast_valid: bool
    sql_executed: bool
    grounded: bool
    latency_ms: float
    failure_reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class EvalReport:
    """Aggregated golden-dataset benchmark report."""

    run_id: str
    provider: ProviderType
    total_cases: int
    passed_cases: int
    pass_rate: float
    avg_latency_ms: float
    total_latency_ms: float
    results: list[EvalCaseResult] = field(default_factory=list)
    created_at_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
