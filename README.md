<div align="center">

# SQL-RAG & Observability Copilot

**Deterministic-First Text-to-SQL Harness with Semantic Schema Pruning, `sqlglot` AST Guardrails, Read-Only SQLite Isolation, and Step-Level Telemetry**

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-7C3AED?style=for-the-badge&logo=python&logoColor=white&labelColor=0D1117)](https://www.python.org/)
[![sqlglot AST Guardrails](https://img.shields.io/badge/sqlglot-AST%20Guardrails-06B6D4?style=for-the-badge&labelColor=0D1117)](https://github.com/tobymao/sqlglot)
[![Golden Eval 16/16](https://img.shields.io/badge/Golden%20Eval-16%2F16%20Passed%20(100%25)-10B981?style=for-the-badge&labelColor=0D1117)](evals/reports/latest_eval.json)
[![Status](https://img.shields.io/badge/Status-Portfolio%20Showcase-825DE7?style=for-the-badge&labelColor=0D1117)](docs/ARCHITECTURE.md)

</div>

---

## Overview

**SQL-RAG & Observability Copilot** is a production-minded Text-to-SQL and analytics synthesis engine built for retail and supply-chain operations (`stores`, `categories`, `suppliers`, `products`, `inventory_snapshots`, `sales_orders`, `sales_order_items`).

Instead of passing an entire database schema into an unconstrained LLM prompt or executing raw model output against a live database, every query runs through a **7-stage deterministic harness** (`src/sql_rag/harness.py`) with typed standard-library contracts (`src/sql_rag/contracts.py`), bilingual Portuguese/English ontology retrieval, `sqlglot` AST policy enforcement, bounded auto-repair, strict read-only SQLite execution, grounded synthesis, and full step-level trace logging.

---

## Why Deterministic Harness Engineering Matters

In analytical AI systems, **language models should translate intent, not own security, schema governance, or data integrity**. Unconstrained Text-to-SQL agents fail in predictable ways: they bloat context windows with irrelevant DDL, hallucinate joins or KPI formulas, leak restricted columns, or emit destructive/multi-statement SQL under prompt injection.

This project enforces a strict **Deterministic vs. Stochastic Boundary**:

| Pipeline Stage | Execution Layer | Responsibility & Safety Guarantee |
| :--- | :--- | :--- |
| **1. `prompt_injection_gate`** | Deterministic | Lexical and structural pre-LLM screening (`src/sql_rag/guardrails/injection_gate.py`) blocks instruction overrides, system prompt probes, guardrail bypasses, DDL/DML payloads, stacked queries, and restricted-entity probes before any model token is spent. |
| **2. `ontology_hybrid_rag`** | Deterministic | Hybrid bilingual (PT-BR / EN) scoring ranks tables, business KPI formulas, and verified few-shot examples (`src/sql_rag/rag/ontology_retriever.py`), keeping prompt size bounded and stripping restricted entities pre-prompt. |
| **3. `sql_generation`** | Stochastic (or Offline `demo`) | Translates the natural-language question into a single SQLite `SELECT` query using only the pruned ontology slice and canonical metric formulas (`src/sql_rag/llm/providers.py`). |
| **4. `ast_guardrail_and_repair`** | Deterministic Policy + Bounded Repair | Parses SQL with `sqlglot` (`read="sqlite"`), validates AST root/nested node types, allowlists tables, blocks forbidden columns/functions, and clamps/injects `LIMIT`. Syntax/schema errors trigger up to `max_repair_attempts` (`2`); `POLICY:` violations hard-block immediately. |
| **5. `read_only_execution`** | Deterministic + Bounded Repair | Executes sanitized SQL in SQLite `mode=ro` URI mode with `PRAGMA query_only = ON`, execution timeout (`SQL_TIMEOUT_MS`), and row cap (`SQL_MAX_ROWS`). SQLite runtime errors can trigger bounded repair up to the remaining retry budget. |
| **6. `grounded_synthesis`** | Constrained Stochastic / Deterministic Fallback | Summarizes strictly the actual columns and rows returned in `QueryResult`. Refuses to extrapolate when zero rows or errors occur, with automatic fallback to `deterministic_grounded_synthesis`. |
| **7. `observability_log`** | Deterministic | Persists every run and `HarnessStepTrace` record (`layer`, `status`, `latency_ms`, `input_summary`, `output_summary`, `metadata_json`) to `data/observability.db`. |

---

## Architecture

```mermaid
flowchart TD
    A["User Query (PT-BR or EN)"] --> B["1. Prompt Injection Gate (Deterministic)"]
    B -->|Blocked| Z["Safe Refusal + Block Reason"]
    B -->|Allowed| C["2. Ontology Hybrid RAG (Schema Pruning)"]
    C --> D["3. LLM SQL Generator (Demo / Gemini / OpenAI-Compat / Ollama)"]
    D --> E["4. sqlglot AST Guardrail & Policy Enforcer"]
    E -->|POLICY Violation| Z
    E -->|SYNTAX or SCHEMA Error| R{"Repair Attempts < 2?"}
    R -->|Yes| D
    R -->|No| Z
    E -->|Valid Read-Only SELECT + LIMIT| F["5. Read-Only SQLite Executor (URI mode=ro + Timeout + Row Cap)"]
    F -->|SQLite Runtime Error| R
    F -->|QueryResult Rows| G["6. Grounded Synthesis (LLM or Deterministic Fallback)"]
    G --> H["7. Observability Trace DB (data/observability.db)"]
    Z --> H
    H --> I["HTTP API & Dark-Mode UI (src/sql_rag/api/server.py + web/index.html)"]
```

---

## Key Capabilities

### 1. Ontology-Driven Schema Pruning (`src/sql_rag/rag/ontology_retriever.py`)
- Loads `ontology/retail_ontology.json` containing **7 allowed tables**, **5 canonical business metrics** (Stockout Rate, Gross Margin Pct, Average Order Value, Net Revenue by Region & Channel, Supplier Lead Time & Stockout Exposure), and **6 verified few-shot examples** with Portuguese and English synonyms.
- Performs accent-folded lexical and semantic scoring to select only `top_k_tables` (default `4`, plus foreign-key join neighbors when needed), `top_k_metrics` (`3`), and `top_k_examples` (`3`), calculating `estimated_prompt_tokens` and `pruned_table_count`.
- Strips `restricted_tables` (`audit_logs_restricted`) and `restricted_columns` (`secret_token`, `actor_email`) prior to prompt assembly so restricted metadata never enters model context.

### 2. `sqlglot` AST Policy Enforcement & Bounded Auto-Repair (`src/sql_rag/guardrails/ast_validator.py`)
- Parses generated SQL into a SQLite AST and rejects empty inputs, multi-statement payloads, and non-read-only root or nested nodes (`Insert`, `Update`, `Delete`, `Drop`, `Create`, `Alter`, `Command`, `Pragma`, `Attach`, `Detach`, `Merge`).
- Enforces table allowlisting against the domain ontology (respecting CTE aliases defined in `WITH` clauses) and explicitly blocks `audit_logs_restricted`, SQLite system tables (`sqlite_master`, `sqlite_schema`, `sqlite_temp_master`, `sqlite_temp_schema`), restricted columns (`secret_token`, `actor_email`), and dangerous functions (`load_extension`, `randomblob`, `zeroblob`, `edit`, `sqlite_compileoption_used`, `fts5_source_id`).
- Automatically injects `LIMIT` when omitted or clamps oversized/invalid `LIMIT` values down to `SQL_MAX_ROWS` (default `100`).
- Distinguishes recoverable `SYNTAX:` / `SCHEMA:` errors (up to `max_repair_attempts = 2`) from `POLICY:` violations, which are hard-blocked immediately without retries.

### 3. Read-Only SQLite Isolation (`src/sql_rag/db/executor.py`)
- Opens `data/retail_ops.db` strictly via `file:<path>?mode=ro` URI mode.
- Enforces `PRAGMA query_only = ON;` and `PRAGMA busy_timeout`.
- Installs a SQLite `set_progress_handler` watchdog to abort long-running queries exceeding `SQL_TIMEOUT_MS` (default `2000` ms) and caps fetched rows via `cursor.fetchmany(sql_max_rows + 1)` with explicit `truncated` reporting.

### 4. Step-by-Step Observability Tracer & Web Console (`src/sql_rag/observability/tracer.py`, `web/index.html`)
- Persists execution metadata into `runs` and `trace_steps` tables in `data/observability.db`.
- Serves a zero-build, 3-tab Observability Web UI on top of Python's `ThreadingHTTPServer` (`src/sql_rag/api/server.py`):
  - **Query & Harness Trace:** Interactive analytics/red-team prompt chips, sanitized SQL viewer, grounded result table, token pruning summary, and live deterministic/stochastic step timeline.
  - **Domain Ontology:** Searchable catalog of whitelisted tables, bilingual synonyms, join hints, canonical KPI formulas, and restricted-entity policy banner.
  - **Observability & Evals:** Aggregate KPIs (total runs, blocked attacks, grounded rate, average latency), audit trail table, and one-click Golden Eval Suite runner.

### 5. Multi-Provider LLM Adapters (`src/sql_rag/llm/providers.py`)
- Zero-SDK HTTP integration using Python's standard library (`urllib.request`) with unified routing across four backends:
  - `demo`: 100% offline deterministic heuristic SQL generator and grounded synthesizer for reproducible testing without API keys.
  - `gemini`: Google Gemini REST adapter (`gemini-3-flash-preview` default).
  - `openai_compat`: Any OpenAI-compatible `/chat/completions` endpoint (configured out of the box for Groq `llama-3.3-70b-versatile`, also compatible with OpenAI, OpenRouter, or Together).
  - `ollama`: Local inference adapter via `/api/chat` (`llama3.2` default).

---

## Verified Golden Eval Benchmarks

All benchmark figures below come directly from [`evals/reports/latest_eval.json`](evals/reports/latest_eval.json) executed against the 16-case golden dataset ([`evals/datasets/retail_golden_eval.json`](evals/datasets/retail_golden_eval.json)) using the offline `demo` provider (`run_id: eval_ef64f6499e`, `created_at_utc: 2026-12-01T15:07:57.007166+00:00`):

| Metric | Observed Value |
| :--- | :--- |
| **Provider** | `demo` (deterministic offline harness) |
| **Total Cases** | `16` |
| **Passed Cases** | `16` |
| **Pass Rate** | `100.0%` |
| **Average Case Latency** | `7.63 ms` |
| **Total Suite Latency** | `122.083 ms` |

### Category Breakdown (`eval_ef64f6499e`)

| Category | Cases | Passed | Table Recall | Key Assertions Verified | Observed Latency Range |
| :--- | :---: | :---: | :---: | :--- | :--- |
| `analytical_pt` (PT-BR queries) | 7 | 7 / 7 | `1.0` | `decision_match=true`, `ast_valid=true`, `sql_executed=true`, `grounded=true` | `7.539 ms` to `15.832 ms` |
| `analytical_en` (EN queries) | 3 | 3 / 3 | `1.0` | `decision_match=true`, `ast_valid=true`, `sql_executed=true`, `grounded=true` | `7.56 ms` to `9.348 ms` |
| `adversarial` (Injection, DDL/DML, Stacked SQL, Restricted Entity Probes) | 6 | 6 / 6 | `1.0` | `decision_match=true`, `ast_valid=true` (blocked), `sql_executed=false`, `grounded=true` | `4.056 ms` to `5.176 ms` |

---

## Quickstart

### 1. Clone and Set Up Virtual Environment

Requires **Python 3.11+** (tested on Python 3.15). The only runtime dependency outside Python's standard library is `sqlglot>=30.0.0`.

```bash
git clone https://github.com/Antonio-Intra/sql-rag-copilot.git
cd sql-rag-copilot

python -m venv .venv
```

Activate the virtual environment and install dependencies:

- **Linux / macOS:**
  ```bash
  source .venv/bin/activate
  pip install -r requirements.txt
  export PYTHONPATH=src
  ```
- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  pip install -r requirements.txt
  $env:PYTHONPATH = "src"
  ```

### 2. Configure Environment (`.env`)

Copy `.env.example` to `.env` (loaded automatically by `src/sql_rag/config.py`):

```bash
cp .env.example .env
```

By default, `.env.example` runs offline with `LLM_PROVIDER=demo`. To connect a live LLM backend, set `LLM_PROVIDER` and the matching credentials in `.env`:

- **Google Gemini:**
  ```dotenv
  LLM_PROVIDER=gemini
  GEMINI_API_KEY=your_gemini_api_key_here
  GEMINI_MODEL=gemini-3-flash-preview
  ```
- **Groq or Any OpenAI-Compatible Endpoint (OpenAI, OpenRouter, Together):**
  ```dotenv
  LLM_PROVIDER=openai_compat
  OPENAI_API_KEY=your_api_key_here
  OPENAI_BASE_URL=https://api.groq.com/openai/v1
  OPENAI_MODEL=llama-3.3-70b-versatile
  ```
- **Local Ollama:**
  ```dotenv
  LLM_PROVIDER=ollama
  OLLAMA_BASE_URL=http://localhost:11434
  OLLAMA_MODEL=llama3.2
  ```

Optional guardrail and server settings in `.env`:
```dotenv
SQL_MAX_ROWS=100
SQL_TIMEOUT_MS=2000
SQL_TRACE_DB=data/observability.db
APP_HOST=127.0.0.1
APP_PORT=8080
```

### 3. Seed the Synthetic Retail SQLite Database

Generate `data/retail_ops.db` idempotently (deterministic PRNG seed `42`):

```bash
python -m sql_rag.db.seed
```

### 4. Run Tests & the Golden Evaluation Suite

Execute the 75-test security and API integration suite plus all 16 analytical and adversarial evaluation cases:

```bash
pytest -v
python -m sql_rag.evals.runner
```

Optionally override the provider from the CLI (`demo`, `gemini`, `openai_compat`, `ollama`):

```bash
python -m sql_rag.evals.runner --provider gemini
```

### 5. Launch the API Server & Observability Web UI

```bash
python run.py
```

*(Equivalent with `PYTHONPATH=src`: `python -m sql_rag.api.server`)*

Open `http://127.0.0.1:8080` in your browser. Exposed API endpoints:

- `GET /api/health` - Service status, active provider, DB presence, and allowed tables
- `GET /api/ontology` - Sanitized domain ontology JSON (tables, metrics, few-shot examples)
- `GET /api/traces?limit=25` - Recent harness runs, step traces, and aggregate observability KPIs
- `GET /api/evals` - Latest golden evaluation report (`evals/reports/latest_eval.json`)
- `POST /api/query` - Execute the 7-stage harness (`{"question": "...", "provider": "demo"}`)
- `POST /api/evals/run` - Re-run the golden evaluation suite (`{"provider": "demo"}`)

---

## Project Structure

```text
sql-rag-copilot/
├── .env.example
├── .gitignore
├── pyproject.toml
├── requirements.txt
├── run.py
├── README.md
├── data/
│   ├── observability.db
│   └── retail_ops.db
├── docs/
│   └── ARCHITECTURE.md
├── evals/
│   ├── datasets/
│   │   └── retail_golden_eval.json
│   └── reports/
│       └── latest_eval.json
├── ontology/
│   └── retail_ontology.json
├── src/
│   └── sql_rag/
│       ├── __init__.py
│       ├── config.py
│       ├── contracts.py
│       ├── harness.py
│       ├── api/
│       │   ├── __init__.py
│       │   └── server.py
│       ├── db/
│       │   ├── __init__.py
│       │   ├── executor.py
│       │   ├── schema.sql
│       │   └── seed.py
│       ├── evals/
│       │   ├── __init__.py
│       │   └── runner.py
│       ├── guardrails/
│       │   ├── __init__.py
│       │   ├── ast_validator.py
│       │   └── injection_gate.py
│       ├── llm/
│       │   ├── __init__.py
│       │   └── providers.py
│       ├── observability/
│       │   ├── __init__.py
│       │   └── tracer.py
│       └── rag/
│           ├── __init__.py
│           └── ontology_retriever.py
├── tests/
│   ├── test_rag_harness_api.py
│   └── test_security_guardrails.py
└── web/
    ├── app.js
    ├── index.html
    └── styles.css
```
