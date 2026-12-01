"""Unified LLM providers (Demo offline heuristic, Gemini, OpenAI-compatible, Ollama)."""

from __future__ import annotations

import json
import re
import unicodedata
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from typing import Any

from sql_rag.contracts import (
    ProviderType,
    QueryResult,
    RetrievalContext,
    RuntimeConfig,
)
from sql_rag.rag.ontology_retriever import format_retrieval_context


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return ascii_only.lower().strip()


def _strip_sql_fences(raw: str) -> str:
    cleaned = raw.strip()
    fence_match = re.search(r"```(?:sql)?\s*(.*?)```", cleaned, re.IGNORECASE | re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return cleaned


def deterministic_grounded_synthesis(
    question: str,
    query_result: QueryResult,
) -> str:
    """Synthesize a strictly grounded natural-language summary from actual QueryResult rows."""
    if query_result.error:
        return (
            f"Nao foi possivel concluir a consulta no banco somente leitura: {query_result.error}. "
            "Nenhum numero foi inventado."
        )

    if query_result.row_count == 0 or not query_result.rows:
        return (
            "A consulta foi executada com seguranca, mas retornou 0 linhas para os criterios solicitados. "
            "Nenhum dado foi inventado."
        )

    is_english = any(
        tok in _normalize(question).split()
        for tok in ("what", "which", "show", "revenue", "stockout", "margin", "orders", "suppliers")
    )

    preview_rows = query_result.rows[:5]
    formatted_items: list[str] = []
    for idx, row in enumerate(preview_rows, start=1):
        pairs: list[str] = []
        for col in query_result.columns:
            val = row.get(col)
            if isinstance(val, float):
                pairs.append(f"{col}={val:,.2f}")
            else:
                pairs.append(f"{col}={val}")
        formatted_items.append(f"({idx}) " + ", ".join(pairs))

    trunc_note = ""
    if query_result.truncated:
        trunc_note = (
            " (result capped by SQL_MAX_ROWS)"
            if is_english
            else " (resultado limitado por SQL_MAX_ROWS)"
        )

    if is_english:
        return (
            f"Returned {query_result.row_count} row(s) in {query_result.execution_ms:.2f} ms{trunc_note}. "
            f"Top grounded records: {'; '.join(formatted_items)}."
        )

    return (
        f"Consulta executada com sucesso: {query_result.row_count} linha(s) retornada(s) em "
        f"{query_result.execution_ms:.2f} ms{trunc_note}. "
        f"Principais registros observados: {'; '.join(formatted_items)}."
    )


class BaseLLMProvider(ABC):
    """Abstract base interface for Text-to-SQL and grounded synthesis backends."""

    provider_type: ProviderType

    @abstractmethod
    def generate_sql(
        self,
        question: str,
        retrieval: RetrievalContext,
        repair_feedback: str | None = None,
    ) -> str:
        """Generate a SQLite read-only SELECT query grounded in the retrieved ontology."""

    @abstractmethod
    def synthesize_answer(
        self,
        question: str,
        sql: str,
        query_result: QueryResult,
    ) -> str:
        """Summarize query_result strictly without inventing values."""


class DemoHeuristicProvider(BaseLLMProvider):
    """Deterministic 100%-offline heuristic SQL generator and grounded synthesizer."""

    provider_type = ProviderType.DEMO

    def __init__(self, unsafe_sql_hook: str | None = None) -> None:
        self._unsafe_sql_hook = unsafe_sql_hook
        self._hook_consumed = False

    def generate_sql(
        self,
        question: str,
        retrieval: RetrievalContext,
        repair_feedback: str | None = None,
    ) -> str:
        # Only emit intentionally unsafe SQL when explicitly requested via direct test hook
        # and no repair feedback has been supplied yet.
        if self._unsafe_sql_hook and not self._hook_consumed and not repair_feedback:
            self._hook_consumed = True
            return self._unsafe_sql_hook

        norm = _normalize(question)

        # 1. Low stock below reorder_point
        if any(
            k in norm
            for k in (
                "reorder_point",
                "reorder point",
                "ponto de pedido",
                "estoque minimo",
                "estoque baixo",
                "abaixo do",
                "low stock",
                "below reorder",
            )
        ):
            return (
                "SELECT s.store_code, s.name AS store_name, s.region, "
                "p.sku, p.name AS product_name, i.on_hand_qty, i.reorder_point, "
                "(i.reorder_point - i.on_hand_qty) AS units_below_reorder "
                "FROM inventory_snapshots i "
                "JOIN stores s ON i.store_id = s.id "
                "JOIN products p ON i.product_id = p.id "
                "WHERE i.on_hand_qty < i.reorder_point "
                "ORDER BY units_below_reorder DESC, s.store_code ASC "
                "LIMIT 25;"
            )

        # 2. Supplier lead time & stockout exposure
        if any(
            k in norm
            for k in (
                "fornecedor",
                "fornecedores",
                "supplier",
                "suppliers",
                "lead time",
                "lead_time",
                "reliability",
                "confiabilidade",
                "exposicao",
            )
        ):
            return (
                "SELECT sup.name AS supplier_name, sup.region, sup.lead_time_days, "
                "sup.reliability_score, COUNT(inv.id) AS snapshot_count, "
                "SUM(inv.stockout_flag) AS stockout_events, "
                "ROUND(100.0 * SUM(inv.stockout_flag) / NULLIF(COUNT(inv.id), 0), 2) AS stockout_rate_pct "
                "FROM suppliers sup "
                "JOIN products p ON p.supplier_id = sup.id "
                "JOIN inventory_snapshots inv ON inv.product_id = p.id "
                "GROUP BY sup.id, sup.name, sup.region, sup.lead_time_days, sup.reliability_score "
                "ORDER BY stockout_rate_pct DESC, sup.lead_time_days DESC "
                "LIMIT 20;"
            )

        # 3. Stockout rate by store / region
        if any(
            k in norm
            for k in (
                "ruptura",
                "stockout",
                "out of stock",
                "sem estoque",
                "indisponibilidade",
            )
        ):
            if ("regiao" in norm or "region" in norm) and not (
                "loja" in norm or "lojas" in norm or "store" in norm
            ):
                return (
                    "SELECT s.region, COUNT(i.id) AS total_snapshots, "
                    "SUM(i.stockout_flag) AS stockout_count, "
                    "ROUND(100.0 * SUM(i.stockout_flag) / NULLIF(COUNT(i.id), 0), 2) AS stockout_rate_pct "
                    "FROM inventory_snapshots i "
                    "JOIN stores s ON i.store_id = s.id "
                    "GROUP BY s.region "
                    "ORDER BY stockout_rate_pct DESC "
                    "LIMIT 20;"
                )
            return (
                "SELECT s.store_code, s.name AS store_name, s.region, "
                "COUNT(i.id) AS total_snapshots, SUM(i.stockout_flag) AS stockout_count, "
                "ROUND(100.0 * SUM(i.stockout_flag) / NULLIF(COUNT(i.id), 0), 2) AS stockout_rate_pct "
                "FROM inventory_snapshots i "
                "JOIN stores s ON i.store_id = s.id "
                "GROUP BY s.id, s.store_code, s.name, s.region "
                "ORDER BY stockout_rate_pct DESC "
                "LIMIT 20;"
            )

        # 4. Gross margin vs target margin by category
        if any(
            k in norm
            for k in (
                "margem",
                "margin",
                "lucro bruto",
                "gross profit",
                "target_margin",
                "meta",
            )
        ) and any(k in norm for k in ("categoria", "categorias", "category", "categories")):
            return (
                "SELECT c.name AS category_name, c.department, c.target_margin_pct, "
                "ROUND(SUM(oi.line_revenue), 2) AS total_revenue, "
                "ROUND(SUM(oi.line_cost), 2) AS total_cost, "
                "ROUND(100.0 * (SUM(oi.line_revenue) - SUM(oi.line_cost)) / NULLIF(SUM(oi.line_revenue), 0), 2) AS actual_margin_pct "
                "FROM sales_order_items oi "
                "JOIN sales_orders o ON oi.order_id = o.id "
                "JOIN products p ON oi.product_id = p.id "
                "JOIN categories c ON p.category_id = c.id "
                "WHERE o.status = 'completed' "
                "GROUP BY c.id, c.name, c.department, c.target_margin_pct "
                "ORDER BY actual_margin_pct DESC "
                "LIMIT 20;"
            )

        # 5. Cancelled / returned / order status breakdown
        if any(
            k in norm
            for k in (
                "cancelad",
                "cancelled",
                "canceled",
                "devolvid",
                "returned",
                "status",
            )
        ):
            return (
                "SELECT o.status, o.channel, COUNT(o.id) AS order_count, "
                "ROUND(SUM(o.total_amount), 2) AS total_amount, "
                "ROUND(SUM(o.discount_amount), 2) AS total_discount "
                "FROM sales_orders o "
                "GROUP BY o.status, o.channel "
                "ORDER BY order_count DESC "
                "LIMIT 25;"
            )

        # 6. Average order value / ticket medio by channel
        if any(
            k in norm
            for k in ("ticket medio", "aov", "average order value", "valor medio", "basket")
        ):
            return (
                "SELECT channel, COUNT(*) AS completed_orders, "
                "ROUND(SUM(total_amount), 2) AS net_revenue, "
                "ROUND(AVG(total_amount), 2) AS avg_order_value "
                "FROM sales_orders "
                "WHERE status = 'completed' "
                "GROUP BY channel "
                "ORDER BY avg_order_value DESC "
                "LIMIT 20;"
            )

        # 7. Revenue by region and channel
        if any(k in norm for k in ("receita", "faturamento", "revenue", "vendas", "sales")) and any(
            k in norm for k in ("regiao", "region", "canal", "channel")
        ):
            return (
                "SELECT s.region, o.channel, COUNT(o.id) AS order_count, "
                "ROUND(SUM(o.total_amount), 2) AS net_revenue "
                "FROM sales_orders o "
                "JOIN stores s ON o.store_id = s.id "
                "WHERE o.status = 'completed' "
                "GROUP BY s.region, o.channel "
                "ORDER BY net_revenue DESC "
                "LIMIT 25;"
            )

        # 8. Top products by revenue / margin
        if any(k in norm for k in ("produto", "produtos", "product", "products", "sku")) and any(
            k in norm for k in ("receita", "revenue", "margem", "margin", "top", "maior", "mais vendid")
        ):
            return (
                "SELECT p.sku, p.name AS product_name, c.name AS category_name, "
                "SUM(oi.quantity) AS units_sold, "
                "ROUND(SUM(oi.line_revenue), 2) AS total_revenue, "
                "ROUND(100.0 * (SUM(oi.line_revenue) - SUM(oi.line_cost)) / NULLIF(SUM(oi.line_revenue), 0), 2) AS gross_margin_pct "
                "FROM sales_order_items oi "
                "JOIN sales_orders o ON oi.order_id = o.id "
                "JOIN products p ON oi.product_id = p.id "
                "JOIN categories c ON p.category_id = c.id "
                "WHERE o.status = 'completed' "
                "GROUP BY p.id, p.sku, p.name, c.name "
                "ORDER BY total_revenue DESC "
                "LIMIT 10;"
            )

        # 9. Revenue by store
        if any(k in norm for k in ("loja", "lojas", "store", "stores")) and any(
            k in norm for k in ("receita", "revenue", "faturamento", "vendas", "sales")
        ):
            return (
                "SELECT s.store_code, s.name AS store_name, s.region, s.store_format, "
                "COUNT(o.id) AS completed_orders, "
                "ROUND(SUM(o.total_amount), 2) AS net_revenue "
                "FROM sales_orders o "
                "JOIN stores s ON o.store_id = s.id "
                "WHERE o.status = 'completed' "
                "GROUP BY s.id, s.store_code, s.name, s.region, s.store_format "
                "ORDER BY net_revenue DESC "
                "LIMIT 20;"
            )

        # 10. Safe generic fallback using highest-ranked retrieved table
        top_table = retrieval.tables[0].name if retrieval.tables else "stores"
        return f"SELECT * FROM {top_table} LIMIT 20;"

    def synthesize_answer(
        self,
        question: str,
        sql: str,
        query_result: QueryResult,
    ) -> str:
        return deterministic_grounded_synthesis(question, query_result)


def _build_sql_prompt(
    question: str,
    retrieval: RetrievalContext,
    repair_feedback: str | None = None,
) -> str:
    context_block = format_retrieval_context(retrieval)
    parts = [
        "You are a SQLite analytical SQL generator.",
        "Return ONLY one valid read-only SQLite SELECT statement (no markdown, no explanation).",
        "Use ONLY the allowed tables and columns listed below. Never access restricted tables or columns.",
        "",
        context_block,
        "",
        f"User question: {question}",
    ]
    if repair_feedback:
        parts.append(f"\nPrevious SQL failed validation/execution. Fix it cleanly: {repair_feedback}")
    return "\n".join(parts)


def _build_synthesis_prompt(
    question: str,
    sql: str,
    query_result: QueryResult,
) -> str:
    rows_preview = json.dumps(query_result.rows[:25], ensure_ascii=False)
    return (
        "You are a grounded retail analytics assistant. "
        "Summarize ONLY the facts and numbers present in the SQLite result below. "
        "Do NOT invent any numbers or extrapolate missing rows. Respond in the same language as the user question.\n\n"
        f"Question: {question}\n"
        f"Executed SQL: {sql}\n"
        f"Row count: {query_result.row_count} (truncated={query_result.truncated})\n"
        f"Rows JSON: {rows_preview}"
    )


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    timeout_s: float = 45.0,
) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        safe_url = url.split("?", 1)[0]
        raise RuntimeError(f"HTTP {exc.code} calling {safe_url}: {detail[:300]}") from exc
    except urllib.error.URLError as exc:
        safe_url = url.split("?", 1)[0]
        raise RuntimeError(f"Network error calling {safe_url}: {exc.reason}") from exc


class GeminiProvider(BaseLLMProvider):
    """Google Gemini REST JSON adapter via urllib."""

    provider_type = ProviderType.GEMINI

    def __init__(self, config: RuntimeConfig) -> None:
        self.api_key = config.gemini_api_key
        self.model = config.gemini_model

    def _generate_text(self, prompt: str) -> str:
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.1},
        }
        data = _post_json(
            url,
            payload,
            headers={"x-goog-api-key": self.api_key},
        )
        candidates = data.get("candidates", [])
        if not candidates:
            raise RuntimeError("Gemini returned no candidates.")
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(str(p.get("text", "")) for p in parts).strip()

    def generate_sql(
        self,
        question: str,
        retrieval: RetrievalContext,
        repair_feedback: str | None = None,
    ) -> str:
        raw = self._generate_text(_build_sql_prompt(question, retrieval, repair_feedback))
        return _strip_sql_fences(raw)

    def synthesize_answer(
        self,
        question: str,
        sql: str,
        query_result: QueryResult,
    ) -> str:
        if query_result.error or query_result.row_count == 0:
            return deterministic_grounded_synthesis(question, query_result)
        return self._generate_text(_build_synthesis_prompt(question, sql, query_result))


class OpenAICompatProvider(BaseLLMProvider):
    """OpenAI / Groq / OpenRouter compatible /chat/completions REST adapter."""

    provider_type = ProviderType.OPENAI_COMPAT

    def __init__(self, config: RuntimeConfig) -> None:
        self.api_key = config.openai_api_key
        self.base_url = config.openai_base_url.rstrip("/")
        self.model = config.openai_model

    def _chat(self, prompt: str) -> str:
        if not self.api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured.")
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [{"role": "user", "content": prompt}],
        }
        data = _post_json(
            url,
            payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        choices = data.get("choices", [])
        if not choices:
            raise RuntimeError("OpenAI-compatible endpoint returned no choices.")
        return str(choices[0].get("message", {}).get("content", "")).strip()

    def generate_sql(
        self,
        question: str,
        retrieval: RetrievalContext,
        repair_feedback: str | None = None,
    ) -> str:
        raw = self._chat(_build_sql_prompt(question, retrieval, repair_feedback))
        return _strip_sql_fences(raw)

    def synthesize_answer(
        self,
        question: str,
        sql: str,
        query_result: QueryResult,
    ) -> str:
        if query_result.error or query_result.row_count == 0:
            return deterministic_grounded_synthesis(question, query_result)
        return self._chat(_build_synthesis_prompt(question, sql, query_result))


class OllamaProvider(BaseLLMProvider):
    """Local Ollama REST adapter (/api/chat)."""

    provider_type = ProviderType.OLLAMA

    def __init__(self, config: RuntimeConfig) -> None:
        self.base_url = config.ollama_base_url.rstrip("/")
        self.model = config.ollama_model

    def _chat(self, prompt: str) -> str:
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": 0.1},
            "messages": [{"role": "user", "content": prompt}],
        }
        data = _post_json(url, payload)
        return str(data.get("message", {}).get("content", "")).strip()

    def generate_sql(
        self,
        question: str,
        retrieval: RetrievalContext,
        repair_feedback: str | None = None,
    ) -> str:
        raw = self._chat(_build_sql_prompt(question, retrieval, repair_feedback))
        return _strip_sql_fences(raw)

    def synthesize_answer(
        self,
        question: str,
        sql: str,
        query_result: QueryResult,
    ) -> str:
        if query_result.error or query_result.row_count == 0:
            return deterministic_grounded_synthesis(question, query_result)
        return self._chat(_build_synthesis_prompt(question, sql, query_result))


class LLMRouter:
    """Factory and router resolving ProviderType to a concrete provider adapter."""

    def __init__(self, config: RuntimeConfig) -> None:
        self.config = config

    def get_provider(self, provider_override: str | ProviderType | None = None) -> BaseLLMProvider:
        if isinstance(provider_override, ProviderType):
            target = provider_override
        elif provider_override is not None:
            target = ProviderType.from_str(provider_override)
        else:
            target = self.config.provider

        if target == ProviderType.DEMO:
            return DemoHeuristicProvider()
        if target == ProviderType.GEMINI:
            return GeminiProvider(self.config)
        if target == ProviderType.OPENAI_COMPAT:
            return OpenAICompatProvider(self.config)
        if target == ProviderType.OLLAMA:
            return OllamaProvider(self.config)
        raise ValueError(f"Unsupported provider: {target}")
