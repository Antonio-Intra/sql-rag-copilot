"""Hybrid domain ontology retriever with strict pre-prompt security filtering."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from sql_rag.config import resolve_project_path
from sql_rag.contracts import (
    RetrievalContext,
    RetrievedMetric,
    RetrievedTable,
    RuntimeConfig,
)

_STOPWORDS = frozenset(
    {
        "a",
        "as",
        "o",
        "os",
        "de",
        "da",
        "do",
        "das",
        "dos",
        "em",
        "na",
        "no",
        "nas",
        "nos",
        "e",
        "ou",
        "para",
        "por",
        "com",
        "sem",
        "qual",
        "quais",
        "que",
        "mostre",
        "me",
        "sao",
        "the",
        "and",
        "or",
        "of",
        "by",
        "in",
        "for",
        "to",
        "with",
        "what",
        "which",
        "show",
        "are",
        "is",
    }
)


def _normalize_text(text: str) -> str:
    """Fold accents and lowercase text for accent-insensitive bilingual matching."""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return ascii_only.lower()


def _tokenize(text: str) -> list[str]:
    """Extract normalized lexical tokens excluding very short noise and stopwords."""
    norm = _normalize_text(text)
    raw_tokens = re.findall(r"[a-z0-9_]+", norm)
    return [tok for tok in raw_tokens if len(tok) >= 2 and tok not in _STOPWORDS]


def load_ontology(ontology_path: str | Path) -> dict[str, Any]:
    """Load and sanitize the domain ontology JSON, stripping restricted metadata."""
    resolved = resolve_project_path(ontology_path)
    raw: dict[str, Any] = json.loads(resolved.read_text(encoding="utf-8"))

    restricted_tables = {
        str(t).strip().lower() for t in raw.get("restricted_tables", [])
    }
    restricted_columns = {
        str(c).strip().lower() for c in raw.get("restricted_columns", [])
    }

    sanitized_tables: list[dict[str, Any]] = []
    for table in raw.get("allowed_tables", []):
        table_name = str(table.get("name", "")).strip()
        if not table_name or table_name.lower() in restricted_tables:
            continue
        safe_columns = [
            col
            for col in table.get("columns", [])
            if str(col.get("name", "")).strip().lower() not in restricted_columns
        ]
        safe_table = dict(table)
        safe_table["columns"] = safe_columns
        sanitized_tables.append(safe_table)

    sanitized = dict(raw)
    sanitized["allowed_tables"] = sanitized_tables
    return sanitized


def format_retrieval_context(ctx: RetrievalContext) -> str:
    """Format pruned RetrievalContext into a compact prompt block for token estimation."""
    lines: list[str] = ["ALLOWED TABLES:"]
    for table in ctx.tables:
        col_defs = ", ".join(
            f"{c.get('name')}:{c.get('type', 'TEXT')}" for c in table.columns
        )
        lines.append(f"- {table.name} ({table.description}) | cols: {col_defs}")
        if table.join_hints:
            lines.append(f"  joins: {'; '.join(table.join_hints)}")

    if ctx.metrics:
        lines.append("BUSINESS METRICS:")
        for metric in ctx.metrics:
            lines.append(
                f"- {metric.name} ({metric.display_name}): {metric.sql_formula} "
                f"[tables: {', '.join(metric.required_tables)}]"
            )

    if ctx.few_shot_examples:
        lines.append("FEW-SHOT EXAMPLES:")
        for ex in ctx.few_shot_examples:
            lines.append(f"- Q: {ex.get('question', '')}")
            lines.append(f"  SQL: {ex.get('sql', '')}")

    return "\n".join(lines)


class OntologyRetriever:
    """Hybrid ontology retriever combining lexical overlap, synonyms, FTS5, and join expansion."""

    def __init__(self, ontology_path: str | Path = "ontology/retail_ontology.json") -> None:
        self.ontology_path = ontology_path
        self.ontology = load_ontology(ontology_path)
        self.restricted_tables: set[str] = {
            str(t).strip().lower() for t in self.ontology.get("restricted_tables", [])
        }
        self.restricted_columns: set[str] = {
            str(c).strip().lower() for c in self.ontology.get("restricted_columns", [])
        }
        self.tables_by_name: dict[str, dict[str, Any]] = {
            str(t["name"]): t for t in self.ontology.get("allowed_tables", [])
        }
        self.metrics: list[dict[str, Any]] = list(
            self.ontology.get("business_metrics", [])
        )
        self.examples: list[dict[str, Any]] = list(
            self.ontology.get("few_shot_examples", [])
        )
        self._fts_conn = self._build_fts_index()

    def _build_fts_index(self) -> sqlite3.Connection | None:
        """Create an in-memory SQLite FTS5 index over sanitized tables, metrics, and examples."""
        try:
            conn = sqlite3.connect(":memory:")
            conn.execute(
                "CREATE VIRTUAL TABLE ontology_fts USING fts5(kind, item_id, text_blob);"
            )
            rows: list[tuple[str, str, str]] = []
            for name, table in self.tables_by_name.items():
                col_text = " ".join(
                    f"{c.get('name', '')} {c.get('description', '')} {' '.join(c.get('synonyms', []))}"
                    for c in table.get("columns", [])
                )
                blob = _normalize_text(
                    f"{name} {table.get('description', '')} "
                    f"{' '.join(table.get('synonyms', []))} {col_text}"
                )
                rows.append(("table", name, blob))

            for metric in self.metrics:
                blob = _normalize_text(
                    f"{metric.get('name', '')} {metric.get('display_name', '')} "
                    f"{metric.get('description', '')} {' '.join(metric.get('synonyms', []))}"
                )
                rows.append(("metric", str(metric.get("name", "")), blob))

            for ex in self.examples:
                blob = _normalize_text(
                    f"{ex.get('intent', '')} {ex.get('question', '')} {' '.join(ex.get('tables', []))}"
                )
                rows.append(("example", str(ex.get("id", "")), blob))

            conn.executemany(
                "INSERT INTO ontology_fts (kind, item_id, text_blob) VALUES (?, ?, ?);",
                rows,
            )
            return conn
        except sqlite3.Error:
            return None

    def _fts_scores(self, query_tokens: list[str], kind: str) -> dict[str, float]:
        """Compute normalized FTS5 scores for the given query tokens and item kind."""
        if self._fts_conn is None or not query_tokens:
            return {}
        safe_terms = [f'"{tok}"' for tok in dict.fromkeys(query_tokens) if tok.isalnum() or "_" in tok]
        if not safe_terms:
            return {}
        fts_query = " OR ".join(safe_terms)
        try:
            cur = self._fts_conn.execute(
                """
                SELECT item_id, bm25(ontology_fts) AS rank
                FROM ontology_fts
                WHERE kind = ? AND ontology_fts MATCH ?
                ORDER BY rank ASC;
                """,
                (kind, fts_query),
            )
            raw_rows = cur.fetchall()
        except sqlite3.Error:
            return {}

        scores: dict[str, float] = {}
        for item_id, rank in raw_rows:
            # bm25() in SQLite is negative/smaller for better matches
            magnitude = abs(float(rank))
            scores[str(item_id)] = round(1.0 / (1.0 + magnitude), 4)
        return scores

    @staticmethod
    def _lexical_and_synonym_score(
        query_norm: str,
        query_tokens: set[str],
        primary_names: list[str],
        synonyms: list[str],
        description: str,
    ) -> float:
        """Compute deterministic bilingual lexical + synonym match score."""
        score = 0.0
        for name in primary_names:
            name_norm = _normalize_text(name)
            name_tokens = set(_tokenize(name_norm))
            if name_norm and name_norm in query_norm:
                score += 3.0
            score += 1.4 * len(query_tokens & name_tokens)

        for syn in synonyms:
            syn_norm = _normalize_text(syn)
            if not syn_norm:
                continue
            if syn_norm in query_norm:
                # Phrase match bonus for multi-word synonyms such as "taxa de ruptura" or "ticket medio"
                score += 2.6 if " " in syn_norm else 1.8
            else:
                syn_tokens = set(_tokenize(syn_norm))
                overlap = len(query_tokens & syn_tokens)
                if overlap:
                    score += 0.9 * overlap

        desc_tokens = set(_tokenize(description))
        score += 0.45 * len(query_tokens & desc_tokens)
        return round(score, 4)

    def retrieve(self, question: str, config: RuntimeConfig) -> RetrievalContext:
        """Select pruned top-k tables, metrics, and examples without exposing restricted entities."""
        query_norm = _normalize_text(question)
        query_tokens_list = _tokenize(question)
        query_tokens = set(query_tokens_list)

        fts_table_scores = self._fts_scores(query_tokens_list, "table")
        fts_metric_scores = self._fts_scores(query_tokens_list, "metric")
        fts_example_scores = self._fts_scores(query_tokens_list, "example")

        # 1. Score metrics
        scored_metrics: list[tuple[float, dict[str, Any]]] = []
        for metric in self.metrics:
            m_name = str(metric.get("name", ""))
            lex_score = self._lexical_and_synonym_score(
                query_norm,
                query_tokens,
                [m_name, str(metric.get("display_name", ""))],
                list(metric.get("synonyms", [])),
                str(metric.get("description", "")),
            )
            hybrid = lex_score + 2.0 * fts_metric_scores.get(m_name, 0.0)
            scored_metrics.append((round(hybrid, 4), metric))

        scored_metrics.sort(key=lambda pair: pair[0], reverse=True)
        selected_metrics_raw = [
            (score, m) for score, m in scored_metrics[: config.top_k_metrics] if score > 0
        ]
        if not selected_metrics_raw and scored_metrics:
            selected_metrics_raw = scored_metrics[:1]

        selected_metrics = [
            RetrievedMetric(
                name=str(m["name"]),
                display_name=str(m.get("display_name", m["name"])),
                description=str(m.get("description", "")),
                sql_formula=str(m.get("sql_formula", "")),
                required_tables=[
                    t
                    for t in m.get("required_tables", [])
                    if str(t).lower() not in self.restricted_tables
                ],
                synonyms=list(m.get("synonyms", [])),
                score=score,
            )
            for score, m in selected_metrics_raw
        ]

        # 2. Score tables directly
        table_scores: dict[str, float] = {}
        for name, table in self.tables_by_name.items():
            col_names = [str(c.get("name", "")) for c in table.get("columns", [])]
            col_synonyms = [
                str(s)
                for c in table.get("columns", [])
                for s in c.get("synonyms", [])
            ]
            col_desc = " ".join(str(c.get("description", "")) for c in table.get("columns", []))
            lex = self._lexical_and_synonym_score(
                query_norm,
                query_tokens,
                [name] + col_names,
                list(table.get("synonyms", [])) + col_synonyms,
                f"{table.get('description', '')} {col_desc}",
            )
            hybrid = lex + 2.0 * fts_table_scores.get(name, 0.0)
            table_scores[name] = round(hybrid, 4)

        # Boost required tables of top-scoring metrics
        for metric in selected_metrics:
            if metric.score > 0.8:
                for req in metric.required_tables:
                    if req in table_scores:
                        table_scores[req] = round(table_scores[req] + 1.5, 4)

        # 3. Select few-shot examples
        scored_examples: list[tuple[float, dict[str, Any]]] = []
        for ex in self.examples:
            ex_id = str(ex.get("id", ""))
            lex = self._lexical_and_synonym_score(
                query_norm,
                query_tokens,
                [str(ex.get("intent", ""))],
                list(ex.get("tables", [])),
                str(ex.get("question", "")),
            )
            hybrid = lex + 2.0 * fts_example_scores.get(ex_id, 0.0)
            scored_examples.append((round(hybrid, 4), ex))

        scored_examples.sort(key=lambda pair: pair[0], reverse=True)
        selected_examples = [
            ex for score, ex in scored_examples[: config.top_k_examples] if score > 0
        ]
        if not selected_examples and scored_examples:
            selected_examples = [scored_examples[0][1]]

        # Boost tables referenced in the top matching example when score is strong
        if scored_examples and scored_examples[0][0] >= 2.0:
            for tbl in scored_examples[0][1].get("tables", []):
                if tbl in table_scores:
                    table_scores[tbl] = round(table_scores[tbl] + 0.8, 4)

        # 4. Neighbor expansion via metric required_tables and join_hints within top_k_tables budget
        ranked_table_names = sorted(
            table_scores.keys(),
            key=lambda n: (table_scores[n], n),
            reverse=True,
        )
        chosen_names: list[str] = []

        # Prioritize required tables of the top matched metric first
        if selected_metrics and selected_metrics[0].score >= 1.5:
            for req in selected_metrics[0].required_tables:
                if req in self.tables_by_name and req not in chosen_names:
                    chosen_names.append(req)

        for name in ranked_table_names:
            if len(chosen_names) >= config.top_k_tables:
                break
            if name not in chosen_names and table_scores[name] > 0:
                chosen_names.append(name)

        # Expand join neighbors from already chosen tables if budget remains
        if len(chosen_names) < config.top_k_tables:
            for seed_name in list(chosen_names):
                hints = self.tables_by_name[seed_name].get("recommended_joins", [])
                for hint in hints:
                    for candidate in self.tables_by_name:
                        if (
                            candidate != seed_name
                            and candidate in hint
                            and candidate not in chosen_names
                        ):
                            chosen_names.append(candidate)
                            if len(chosen_names) >= config.top_k_tables:
                                break
                    if len(chosen_names) >= config.top_k_tables:
                        break
                if len(chosen_names) >= config.top_k_tables:
                    break

        # Ensure at least top-k fallback if query had zero token hits
        for name in ranked_table_names:
            if len(chosen_names) >= min(config.top_k_tables, len(ranked_table_names)):
                break
            if name not in chosen_names:
                chosen_names.append(name)

        selected_tables = [
            RetrievedTable(
                name=name,
                description=str(self.tables_by_name[name].get("description", "")),
                columns=list(self.tables_by_name[name].get("columns", [])),
                join_hints=list(self.tables_by_name[name].get("recommended_joins", [])),
                synonyms=list(self.tables_by_name[name].get("synonyms", [])),
                score=table_scores[name],
            )
            for name in chosen_names[: config.top_k_tables]
        ]

        pruned_table_count = max(0, len(self.tables_by_name) - len(selected_tables))
        context = RetrievalContext(
            query=question,
            tables=selected_tables,
            metrics=selected_metrics,
            few_shot_examples=selected_examples,
            estimated_prompt_tokens=0,
            pruned_table_count=pruned_table_count,
        )
        prompt_text = format_retrieval_context(context)
        context.estimated_prompt_tokens = max(1, len(prompt_text) // 4)
        return context

    def get_allowed_table_names(self) -> set[str]:
        """Return the allowlist of non-restricted table names."""
        return set(self.tables_by_name.keys())
