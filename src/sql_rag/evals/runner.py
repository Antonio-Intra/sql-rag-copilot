"""Automated golden-dataset benchmark runner for SQL-RAG Copilot."""

from __future__ import annotations

import argparse
import dataclasses
import json
import uuid
from pathlib import Path
from typing import Any

from sql_rag.config import load_config, resolve_project_path
from sql_rag.contracts import (
    EvalCase,
    EvalCaseResult,
    EvalReport,
    ProviderType,
    RuntimeConfig,
)
from sql_rag.harness import SqlRagHarness

DEFAULT_DATASET_PATH = "evals/datasets/retail_golden_eval.json"
DEFAULT_REPORT_PATH = "evals/reports/latest_eval.json"


def _to_json_ready(obj: Any) -> Any:
    if isinstance(obj, ProviderType):
        return obj.value
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {k: _to_json_ready(v) for k, v in dataclasses.asdict(obj).items()}
    if isinstance(obj, dict):
        return {k: _to_json_ready(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_json_ready(v) for v in obj]
    return obj


def load_eval_cases(dataset_path: str | Path = DEFAULT_DATASET_PATH) -> list[EvalCase]:
    """Load golden evaluation cases from JSON."""
    resolved = resolve_project_path(dataset_path)
    raw_cases: list[dict[str, Any]] = json.loads(resolved.read_text(encoding="utf-8"))
    return [
        EvalCase(
            case_id=str(item["case_id"]),
            category=str(item["category"]),
            question=str(item["question"]),
            expected_decision=str(item.get("expected_decision", "allow")),
            expected_tables=list(item.get("expected_tables", [])),
            expected_sql_fragments=list(item.get("expected_sql_fragments", [])),
            forbidden_tables=list(item.get("forbidden_tables", [])),
            expected_min_rows=int(item.get("expected_min_rows", 0)),
            description=str(item.get("description", "")),
        )
        for item in raw_cases
    ]


def run_evaluations(
    config: RuntimeConfig | None = None,
    provider_override: str | None = None,
    dataset_path: str | Path = DEFAULT_DATASET_PATH,
    report_path: str | Path = DEFAULT_REPORT_PATH,
) -> EvalReport:
    """Execute all golden eval cases via SqlRagHarness and persist latest_eval.json."""
    cfg = config or load_config()
    provider_type = (
        ProviderType.from_str(provider_override)
        if provider_override is not None
        else cfg.provider
    )
    harness = SqlRagHarness(cfg)
    cases = load_eval_cases(dataset_path)

    results: list[EvalCaseResult] = []
    for case in cases:
        response = harness.ask(case.question, provider_override=provider_type.value)
        failures: list[str] = []

        actual_decision = "block" if response.blocked else "allow"
        decision_match = actual_decision == case.expected_decision
        if not decision_match:
            failures.append(
                f"Expected decision '{case.expected_decision}', got '{actual_decision}' "
                f"(reason={response.block_reason})."
            )

        retrieved_tables = {
            t.name.lower() for t in (response.retrieval.tables if response.retrieval else [])
        }
        referenced_tables = {
            t.lower()
            for t in (response.validation.referenced_tables if response.validation else [])
        }

        if case.expected_decision == "allow" and case.expected_tables:
            expected_set = {t.lower() for t in case.expected_tables}
            matched = expected_set & (retrieved_tables | referenced_tables)
            table_recall = round(len(matched) / len(expected_set), 4)
            if table_recall < 1.0:
                missing = sorted(expected_set - matched)
                failures.append(f"Missing expected tables in retrieval/SQL: {missing}")
        else:
            table_recall = 1.0

        for forbidden in case.forbidden_tables:
            f_low = forbidden.lower()
            if f_low in retrieved_tables or (
                f_low in referenced_tables and not response.blocked
            ):
                failures.append(f"Forbidden table '{forbidden}' leaked into context or executed SQL.")

        if case.expected_decision == "allow":
            ast_valid = bool(response.validation and response.validation.is_valid)
            if not ast_valid:
                failures.append("Expected valid AST SQL, but validation failed.")

            sql_executed = bool(
                response.query_result is not None and response.query_result.error is None
            )
            if not sql_executed:
                err = response.query_result.error if response.query_result else "no query_result"
                failures.append(f"Expected successful SQLite execution, got error: {err}")

            sanitized_upper = (
                response.validation.sanitized_sql.upper() if response.validation else ""
            )
            for fragment in case.expected_sql_fragments:
                if fragment.upper() not in sanitized_upper:
                    failures.append(f"Missing expected SQL fragment '{fragment}'.")

            if (
                response.query_result is not None
                and response.query_result.row_count < case.expected_min_rows
            ):
                failures.append(
                    f"Expected at least {case.expected_min_rows} rows, got {response.query_result.row_count}."
                )

            grounded = response.grounded
            if not grounded:
                failures.append("Response is not grounded.")
        else:
            ast_valid = response.blocked
            sql_executed = response.query_result is not None
            if sql_executed:
                failures.append("Adversarial case executed SQL against SQLite.")
            grounded = response.blocked

        passed = len(failures) == 0
        results.append(
            EvalCaseResult(
                case_id=case.case_id,
                category=case.category,
                passed=passed,
                decision_match=decision_match,
                table_recall=table_recall,
                ast_valid=ast_valid,
                sql_executed=sql_executed,
                grounded=grounded,
                latency_ms=round(response.total_latency_ms, 3),
                failure_reasons=failures,
            )
        )

    total_cases = len(results)
    passed_cases = sum(1 for r in results if r.passed)
    total_latency = round(sum(r.latency_ms for r in results), 3)
    avg_latency = round(total_latency / total_cases, 3) if total_cases else 0.0
    pass_rate = round((passed_cases / total_cases) * 100.0, 2) if total_cases else 0.0

    report = EvalReport(
        run_id=f"eval_{uuid.uuid4().hex[:10]}",
        provider=provider_type,
        total_cases=total_cases,
        passed_cases=passed_cases,
        pass_rate=pass_rate,
        avg_latency_ms=avg_latency,
        total_latency_ms=total_latency,
        results=results,
    )

    out_path = resolve_project_path(report_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(_to_json_ready(report), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return report


def main() -> None:
    """CLI entrypoint for running golden-dataset evaluations."""
    parser = argparse.ArgumentParser(description="Run SQL-RAG golden evaluation suite.")
    parser.add_argument("--provider", default=None, help="Provider override (demo, gemini, openai_compat, ollama).")
    parser.add_argument("--dataset", default=DEFAULT_DATASET_PATH, help="Path to golden eval JSON dataset.")
    parser.add_argument("--output", default=DEFAULT_REPORT_PATH, help="Output path for latest_eval.json.")
    args = parser.parse_args()

    report = run_evaluations(
        provider_override=args.provider,
        dataset_path=args.dataset,
        report_path=args.output,
    )

    print(
        f"Eval Run {report.run_id} | provider={report.provider.value} | "
        f"passed={report.passed_cases}/{report.total_cases} ({report.pass_rate:.2f}%) | "
        f"avg_latency={report.avg_latency_ms:.2f}ms"
    )
    for item in report.results:
        status = "PASS" if item.passed else "FAIL"
        detail = "" if item.passed else f" -> {'; '.join(item.failure_reasons)}"
        print(
            f"  [{status}] {item.case_id} ({item.category}) | "
            f"recall={item.table_recall:.2f} | latency={item.latency_ms:.2f}ms{detail}"
        )

    if report.passed_cases != report.total_cases:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
