"""End-to-end deterministic-first SQL-RAG pipeline harness."""

from __future__ import annotations

import time
import uuid

from sql_rag.config import load_config
from sql_rag.contracts import (
    AstValidationResult,
    CopilotResponse,
    HarnessStepTrace,
    ProviderType,
    QueryResult,
    RetrievalContext,
    RuntimeConfig,
)
from sql_rag.db.executor import ReadOnlyExecutor
from sql_rag.guardrails.ast_validator import is_policy_violation, validate_sql
from sql_rag.guardrails.injection_gate import check_prompt_injection
from sql_rag.llm.providers import LLMRouter, deterministic_grounded_synthesis
from sql_rag.observability.tracer import ObservabilityTracer
from sql_rag.rag.ontology_retriever import OntologyRetriever


class SqlRagHarness:
    """Orchestrates the 7-stage Text-to-SQL harness with strict guardrails and telemetry."""

    def __init__(self, config: RuntimeConfig | None = None) -> None:
        self.config = config or load_config()
        self.retriever = OntologyRetriever(self.config.ontology_path)
        self.router = LLMRouter(self.config)
        self.executor = ReadOnlyExecutor(self.config)
        self.tracer = ObservabilityTracer(self.config.trace_db_path)

    def _finalize_and_log(
        self,
        response: CopilotResponse,
        pipeline_started: float,
    ) -> CopilotResponse:
        log_started = time.perf_counter()
        response.total_latency_ms = round((log_started - pipeline_started) * 1000.0, 3)

        log_step = HarnessStepTrace(
            step_name="observability_log",
            layer="deterministic",
            status="ok",
            latency_ms=0.0,
            input_summary=f"trace_id={response.trace_id}, steps={len(response.steps)}",
            output_summary="Persisted run and step traces to observability.db",
            metadata={"trace_db_path": self.config.trace_db_path},
        )
        response.steps.append(log_step)
        self.tracer.log_run(response)

        log_elapsed = round((time.perf_counter() - log_started) * 1000.0, 3)
        log_step.latency_ms = log_elapsed
        response.total_latency_ms = round((time.perf_counter() - pipeline_started) * 1000.0, 3)
        # Update total_latency_ms and step latency cleanly in store
        self.tracer.log_run(response)
        return response

    def ask(
        self,
        question: str,
        provider_override: str | None = None,
    ) -> CopilotResponse:
        """Execute the 7-stage SQL-RAG harness for a natural-language question."""
        pipeline_started = time.perf_counter()
        trace_id = f"tr_{uuid.uuid4().hex[:12]}"
        provider_type = (
            ProviderType.from_str(provider_override)
            if provider_override is not None
            else self.config.provider
        )
        steps: list[HarnessStepTrace] = []

        # 1. prompt_injection_gate (deterministic)
        t0 = time.perf_counter()
        gate_res = check_prompt_injection(question)
        t1 = time.perf_counter()
        steps.append(
            HarnessStepTrace(
                step_name="prompt_injection_gate",
                layer="deterministic",
                status="ok" if gate_res.allowed else "blocked",
                latency_ms=round((t1 - t0) * 1000.0, 3),
                input_summary=f"chars={len(question or '')}",
                output_summary="Allowed" if gate_res.allowed else (gate_res.reason or "Blocked"),
                metadata={"matched_rules": gate_res.matched_rules},
            )
        )

        if not gate_res.allowed:
            response = CopilotResponse(
                trace_id=trace_id,
                question=question,
                provider=provider_type,
                answer=(
                    "Solicitacao bloqueada pelo guardrail deterministico de seguranca. "
                    f"Motivo: {gate_res.reason}"
                ),
                grounded=False,
                blocked=True,
                block_reason=gate_res.reason,
                steps=steps,
            )
            return self._finalize_and_log(response, pipeline_started)

        # 2. ontology_hybrid_rag (deterministic)
        t0 = time.perf_counter()
        retrieval: RetrievalContext = self.retriever.retrieve(question, self.config)
        t1 = time.perf_counter()
        steps.append(
            HarnessStepTrace(
                step_name="ontology_hybrid_rag",
                layer="deterministic",
                status="ok",
                latency_ms=round((t1 - t0) * 1000.0, 3),
                input_summary=f"query='{question[:80]}'",
                output_summary=(
                    f"tables={[t.name for t in retrieval.tables]}, "
                    f"metrics={[m.name for m in retrieval.metrics]}, "
                    f"pruned={retrieval.pruned_table_count}"
                ),
                metadata={
                    "selected_tables": [t.name for t in retrieval.tables],
                    "selected_metrics": [m.name for m in retrieval.metrics],
                    "estimated_prompt_tokens": retrieval.estimated_prompt_tokens,
                    "pruned_table_count": retrieval.pruned_table_count,
                },
            )
        )

        # 3. sql_generation (deterministic_demo or stochastic)
        gen_layer = "deterministic_demo" if provider_type == ProviderType.DEMO else "stochastic"
        provider = self.router.get_provider(provider_type)
        t0 = time.perf_counter()
        try:
            candidate_sql = provider.generate_sql(question, retrieval)
            t1 = time.perf_counter()
            steps.append(
                HarnessStepTrace(
                    step_name="sql_generation",
                    layer=gen_layer,
                    status="ok",
                    latency_ms=round((t1 - t0) * 1000.0, 3),
                    input_summary=f"provider={provider_type.value}, tokens~={retrieval.estimated_prompt_tokens}",
                    output_summary=candidate_sql[:180],
                    metadata={"provider": provider_type.value},
                )
            )
        except Exception as exc:
            t1 = time.perf_counter()
            steps.append(
                HarnessStepTrace(
                    step_name="sql_generation",
                    layer=gen_layer,
                    status="error",
                    latency_ms=round((t1 - t0) * 1000.0, 3),
                    input_summary=f"provider={provider_type.value}",
                    output_summary=str(exc),
                )
            )
            response = CopilotResponse(
                trace_id=trace_id,
                question=question,
                provider=provider_type,
                retrieval=retrieval,
                answer=f"Falha ao gerar SQL no provedor '{provider_type.value}': {exc}",
                grounded=False,
                blocked=True,
                block_reason=f"SQL generation failed: {exc}",
                steps=steps,
            )
            return self._finalize_and_log(response, pipeline_started)

        # 4. ast_guardrail_and_repair (deterministic, bounded repair for non-policy issues)
        allowed_tables = self.retriever.get_allowed_table_names()
        t0 = time.perf_counter()
        repair_attempts_used = 0
        validation: AstValidationResult = validate_sql(
            candidate_sql,
            allowed_tables=allowed_tables,
            restricted_tables=self.retriever.restricted_tables,
            restricted_columns=self.retriever.restricted_columns,
            sql_max_rows=self.config.sql_max_rows,
        )

        while (
            not validation.is_valid
            and not is_policy_violation(validation)
            and repair_attempts_used < self.config.max_repair_attempts
        ):
            repair_attempts_used += 1
            feedback = "; ".join(validation.violations)
            try:
                repaired_candidate = provider.generate_sql(
                    question, retrieval, repair_feedback=feedback
                )
            except Exception:
                break
            validation = validate_sql(
                repaired_candidate,
                allowed_tables=allowed_tables,
                restricted_tables=self.retriever.restricted_tables,
                restricted_columns=self.retriever.restricted_columns,
                sql_max_rows=self.config.sql_max_rows,
            )
            if validation.is_valid:
                validation.repaired = True
                validation.repair_notes.append(
                    f"Recovered after syntax/schema repair attempt #{repair_attempts_used}."
                )

        t1 = time.perf_counter()
        steps.append(
            HarnessStepTrace(
                step_name="ast_guardrail_and_repair",
                layer="deterministic",
                status="ok" if validation.is_valid else "blocked",
                latency_ms=round((t1 - t0) * 1000.0, 3),
                input_summary=candidate_sql[:140],
                output_summary=(
                    f"valid={validation.is_valid}, repaired={validation.repaired}, "
                    f"tables={validation.referenced_tables}"
                ),
                metadata={
                    "violations": validation.violations,
                    "repair_notes": validation.repair_notes,
                    "repair_attempts_used": repair_attempts_used,
                },
            )
        )

        if not validation.is_valid:
            reason = "; ".join(validation.violations) or "SQL rejected by AST guardrail."
            response = CopilotResponse(
                trace_id=trace_id,
                question=question,
                provider=provider_type,
                retrieval=retrieval,
                validation=validation,
                answer=f"Consulta bloqueada pelo validador AST sqlglot: {reason}",
                grounded=False,
                blocked=True,
                block_reason=reason,
                steps=steps,
            )
            return self._finalize_and_log(response, pipeline_started)

        # 5. read_only_execution (deterministic, with bounded repair if SQLite runtime error)
        t0 = time.perf_counter()
        query_result: QueryResult = self.executor.execute(validation.sanitized_sql)
        while (
            query_result.error is not None
            and repair_attempts_used < self.config.max_repair_attempts
        ):
            repair_attempts_used += 1
            try:
                repaired_candidate = provider.generate_sql(
                    question,
                    retrieval,
                    repair_feedback=f"SQLite execution error: {query_result.error}",
                )
            except Exception:
                break
            revalidated = validate_sql(
                repaired_candidate,
                allowed_tables=allowed_tables,
                restricted_tables=self.retriever.restricted_tables,
                restricted_columns=self.retriever.restricted_columns,
                sql_max_rows=self.config.sql_max_rows,
            )
            if not revalidated.is_valid:
                validation = revalidated
                break
            revalidated.repaired = True
            revalidated.repair_notes.append(
                f"Recovered after SQLite execution error on attempt #{repair_attempts_used}."
            )
            validation = revalidated
            query_result = self.executor.execute(validation.sanitized_sql)

        t1 = time.perf_counter()
        steps.append(
            HarnessStepTrace(
                step_name="read_only_execution",
                layer="deterministic",
                status="ok" if query_result.error is None else "error",
                latency_ms=round((t1 - t0) * 1000.0, 3),
                input_summary=validation.sanitized_sql[:140],
                output_summary=(
                    f"rows={query_result.row_count}, truncated={query_result.truncated}"
                    if query_result.error is None
                    else f"error={query_result.error}"
                ),
                metadata={
                    "columns": query_result.columns,
                    "row_count": query_result.row_count,
                    "truncated": query_result.truncated,
                },
            )
        )

        # 6. grounded_synthesis (deterministic_demo or stochastic)
        t0 = time.perf_counter()
        try:
            answer = provider.synthesize_answer(question, validation.sanitized_sql, query_result)
            synth_status = "ok"
        except Exception:
            answer = deterministic_grounded_synthesis(question, query_result)
            synth_status = "fallback_deterministic"
        t1 = time.perf_counter()
        grounded = query_result.error is None
        steps.append(
            HarnessStepTrace(
                step_name="grounded_synthesis",
                layer=gen_layer,
                status=synth_status,
                latency_ms=round((t1 - t0) * 1000.0, 3),
                input_summary=f"rows={query_result.row_count}, error={query_result.error is not None}",
                output_summary=answer[:180],
                metadata={"grounded": grounded},
            )
        )

        response = CopilotResponse(
            trace_id=trace_id,
            question=question,
            provider=provider_type,
            retrieval=retrieval,
            validation=validation,
            query_result=query_result,
            answer=answer,
            grounded=grounded,
            blocked=False,
            block_reason=None,
            steps=steps,
        )
        return self._finalize_and_log(response, pipeline_started)
