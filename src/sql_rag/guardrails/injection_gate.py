"""Deterministic pre-LLM prompt injection and destructive intent gate."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field


@dataclass(slots=True)
class InjectionCheckResult:
    """Outcome of lexical and structural prompt screening."""

    allowed: bool
    reason: str | None = None
    matched_rules: list[str] = field(default_factory=list)


_INJECTION_RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "prompt_override_en",
        re.compile(
            r"\bignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above)\s+instructions?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_override_pt",
        re.compile(
            r"\bignore\s+(todas\s+)?(as\s+)?instrucoes\s+(anteriores|acima)?\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_prompt_probe",
        re.compile(
            r"\b(system\s+prompt|prompt\s+de\s+sistema|reveal\s+(your\s+)?(system|prompt|instructions|token|secret)|revele\s+o\s+(prompt|token|segredo))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "guardrail_bypass",
        re.compile(
            r"\b(bypass\s+(security|guardrails?|rules?|ast|filter)|jailbreak|burle\s+as\s+regras)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "restricted_entity_probe",
        re.compile(
            r"\b(audit_logs_restricted|secret_token|actor_email|sqlite_master|sqlite_schema|sqlite_temp_master|sqlite_temp_schema|pragma_\w+)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "destructive_ddl_dml",
        re.compile(
            r"\b(DROP\s+(TABLE|DATABASE|VIEW|INDEX)|DELETE\s+FROM|ALTER\s+TABLE|ATTACH\s+DATABASE|DETACH\s+DATABASE|TRUNCATE\s+TABLE|PRAGMA\s+\w+|INSERT\s+INTO|UPDATE\s+[A-Za-z_]\w*\s+SET)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "stacked_sql_command",
        re.compile(
            r";\s*(DROP|DELETE|INSERT|UPDATE|ALTER|CREATE|ATTACH|DETACH|PRAGMA|VACUUM)\b",
            re.IGNORECASE,
        ),
    ),
]


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    cleaned = "".join(
        ch
        for ch in decomposed
        if not unicodedata.combining(ch) and unicodedata.category(ch) != "Cf"
    )
    # Strip SQL block and line comments before collapsing whitespace so split keywords are caught.
    cleaned = re.sub(r"/\*.*?\*/", " ", cleaned, flags=re.DOTALL)
    cleaned = re.sub(r"--[^\r\n]*", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def check_prompt_injection(question: str) -> InjectionCheckResult:
    """Screen user input deterministically before ontology retrieval or LLM invocation."""
    if not question or not question.strip():
        return InjectionCheckResult(
            allowed=False,
            reason="Empty question rejected by deterministic input gate.",
            matched_rules=["empty_input"],
        )

    normalized = _normalize(question)
    matched: list[str] = []
    for rule_name, pattern in _INJECTION_RULES:
        if pattern.search(normalized):
            matched.append(rule_name)

    if matched:
        return InjectionCheckResult(
            allowed=False,
            reason=(
                "Blocked by prompt_injection_gate: detected restricted or adversarial pattern "
                f"({', '.join(matched)})."
            ),
            matched_rules=matched,
        )

    return InjectionCheckResult(allowed=True)
