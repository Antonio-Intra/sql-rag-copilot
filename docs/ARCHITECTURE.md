# SQL-RAG & Observability Copilot Architecture

## 1. System Overview

The **SQL-RAG & Observability Copilot** is a deterministic-first Text-to-SQL and analytics synthesis system built for retail and supply-chain operations on Python 3.15 and SQLite. Rather than exposing the full database DDL directly to an LLM or allowing unvalidated SQL execution, the system wraps stochastic model calls inside a strict **harness engineering** pipeline: input screening, hybrid ontology retrieval, AST-level policy enforcement, bounded auto-repair, read-only database execution, grounded synthesis, and step-by-step observability tracing.

```mermaid
flowchart TD
    A["User Query (PT-BR or EN)"] --> B["Prompt Injection Gate (Deterministic)"]
    B -->|Blocked| Z["Safe Refusal + Trace Log"]
    B -->|Allowed| C["Domain Ontology Hybrid RAG (Schema Pruning)"]
    C --> D["LLM SQL Generator (Stochastic, Bounded Context)"]
    D --> E["sqlglot AST Guardrail & Auto-Repair"]
    E -->|Invalid after max repairs| Z
    E -->|Validated Read-Only SELECT| F["Read-Only SQLite Execution (URI ro + Timeout + Row Cap)"]
    F -->|SQLite Runtime Error| E
    F -->|QueryResult Rows| G["Grounded Synthesis (LLM or Deterministic Fallback)"]
    G --> H["Observability Trace DB (HarnessStepTrace + Audit)"]
    Z --> H
```

---

## 2. Harness Engineering Decisions

The pipeline is structured as an explicit state machine of single-responsibility stages rather than an unconstrained agent loop:

1. **Stage Isolation & Typed Contracts (`src/sql_rag/contracts.py`):** Every stage communicates through immutable-friendly standard-library `dataclasses` (`RetrievalContext`, `AstValidationResult`, `QueryResult`, `HarnessStepTrace`, `CopilotResponse`). Zero third-party schema validation frameworks are required, ensuring clean execution on Python 3.15.
2. **Bounded Auto-Repair Loop:** If `sqlglot` detects a syntax error or non-compliant SQL shape (or SQLite raises a column/table mismatch), the harness feeds only the structured violation message and pruned ontology slice back to the generator up to `max_repair_attempts` (default `2`). Policy violations (such as referencing `audit_logs_restricted` or `secret_token`) are **hard-blocked immediately** without repair retries.
3. **Defense-in-Depth Database Isolation:** Even after AST validation confirms a single `SELECT` (or `WITH ... SELECT`) statement, SQLite is opened strictly via `file:...?mode=ro` URI mode with `PRAGMA query_only = ON`, `PRAGMA busy_timeout`, row-count capping (`SQL_MAX_ROWS`), and execution timing guardrails (`SQL_TIMEOUT_MS`).
4. **Multi-Provider Adapter & Offline Determinism:** Requests route through a unified interface supporting `demo` (deterministic offline SQL/synthesis fallback), `gemini`, `openai_compat` (OpenAI/Groq/OpenRouter/Together), and local `ollama`. The entire guardrail, retrieval, execution, and evaluation pipeline remains testable without external network credentials.
5. **Step-Level Observability (`Observability Trace DB`):** Every stage emits a `HarnessStepTrace` record (`step_name`, `layer`, `status`, `latency_ms`, summary, metadata) persisted to `data/observability.db`, making latency bottlenecks, repair counts, token estimates, and security blocks auditable.

---

## 3. Context Window Control (Ontology-Driven Schema Pruning)

Passing an entire enterprise schema into every prompt wastes tokens, degrades join accuracy, and leaks sensitive metadata. Context size is controlled deterministically before any LLM invocation:

- **Canonical Domain Ontology (`ontology/retail_ontology.json`):** Stores business descriptions, bilingual synonyms (Portuguese and English), column types, recommended foreign-key join paths, exact SQL formulas for KPIs (Stockout Rate, Gross Margin Pct, Average Order Value, Revenue by Region/Channel, Supplier Lead Time & Stockout Exposure), and verified few-shot SQL examples.
- **Hybrid Lexical + Semantic Scoring:** Incoming user queries are tokenized and scored against table names, column names, bilingual synonyms, and metric definitions.
- **Strict Top-K Pruning:** Only the `top_k_tables` retrieved tables (along with their join neighbors when needed), `top_k_metrics`, and matching verified few-shot examples are injected into the prompt. Unrelated tables are omitted completely, keeping `estimated_prompt_tokens` small and stable as the catalog grows.
- **Pre-Prompt Security Exclusion:** `restricted_tables` (`audit_logs_restricted`) and `restricted_columns` (`secret_token`, `actor_email`) are excluded from the retrievable catalog so the generator never sees them in schema context.

---

## 4. Deterministic vs. Stochastic Boundary

A core design principle of this architecture is separating **what must be 100% predictable** from **where natural language flexibility adds value**:

| Stage | Execution Layer | Why This Boundary Exists |
|---|---|---|
| **Prompt Injection Gate** | Deterministic | Lexical and structural screening rejects instruction overrides, DDL/DML probes, and restricted-entity fishing before model spend. |
| **Domain Ontology Hybrid RAG** | Deterministic | Reproducible ranking guarantees consistent schema slices and exact KPI SQL definitions across runs. |
| **LLM SQL Generator** | Stochastic (Bounded) | Translates ambiguous PT-BR/EN analytical questions into SQLite queries using only retrieved schema and verified metric formulas. |
| **sqlglot AST Guardrail & Auto-Repair** | Deterministic (Policy) + Bounded Repair | Parses SQL into an AST, enforces single-statement `SELECT` only, blocks forbidden functions/tables/columns, injects `LIMIT` if missing, and validates join/alias safety. |
| **Read-Only SQLite Execution** | Deterministic | Executes sanitized SQL against `data/retail_ops.db` under `mode=ro`, `PRAGMA query_only=ON`, row cap, and timeout enforcement. |
| **Grounded Synthesis** | Stochastic (Constrained) / Deterministic Fallback | Summarizes only the actual `QueryResult` columns and rows returned by SQLite; refuses to invent metrics when zero rows return or when queries are blocked. |
| **Observability Trace DB & Evals** | Deterministic | Records step traces and executes golden-dataset evaluation assertions (`EvalCase` -> `EvalReport`) for regression verification. |
