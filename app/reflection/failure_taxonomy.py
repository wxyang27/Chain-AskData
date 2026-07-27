"""Standard failure taxonomy for AskData reflection.

The pipeline already emits many low-level error strings from safety gate,
execution, and result validation.  This module maps those raw signals into a
stable taxonomy that can be used by repair policy, eval reports, and interview
trace explanations.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.execution.objects import SqlExecutionResult
from app.reflection.result_validator import ResultValidationResult


class FailureType(StrEnum):
    """Stable failure types surfaced by the reflection layer."""

    MEMORY_BASE_ERROR = "memory_base_error"
    DELTA_PARSE_ERROR = "delta_parse_error"
    SEMANTIC_MAPPING_ERROR = "semantic_mapping_error"
    RETRIEVAL_RECALL_ERROR = "retrieval_recall_error"
    TEMPLATE_ROUTE_ERROR = "template_route_error"
    SQL_CONSTRAINT_MISSING = "sql_constraint_missing"
    SQL_SCHEMA_ERROR = "sql_schema_error"
    SQL_DIALECT_ERROR = "sql_dialect_error"
    EXECUTION_ERROR = "execution_error"
    RESULT_VALIDATION_GAP = "result_validation_gap"
    LLM_OVERRIDE_ERROR = "llm_override_error"
    FEISHU_ENTRY_ERROR = "feishu_entry_error"
    SAFETY_GATE_GAP = "safety_gate_gap"


@dataclass(frozen=True)
class FailureFinding:
    """One standardized reflection finding."""

    failure_type: FailureType
    source: str
    raw_signal: str
    owner_module: str
    severity: str = "medium"
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "failure_type": self.failure_type.value,
            "source": self.source,
            "raw_signal": self.raw_signal,
            "owner_module": self.owner_module,
            "severity": self.severity,
            "reason": self.reason,
        }


class FailureTaxonomy:
    """Map raw feedback strings to stable reflection failure types."""

    def classify(
        self,
        *,
        execution_result: SqlExecutionResult,
        result_validation: ResultValidationResult,
        safety_errors: list[str],
        sql_source: str = "",
    ) -> list[FailureFinding]:
        findings: list[FailureFinding] = []

        for signal in safety_errors:
            findings.extend(self._classify_signal(signal, source="safety_gate"))

        for signal in result_validation.errors:
            findings.extend(self._classify_signal(signal, source="result_validation"))

        if execution_result.error:
            findings.extend(self._classify_signal(execution_result.error, source="execution"))

        if execution_result.status not in {"success", "skipped"}:
            findings.append(
                FailureFinding(
                    failure_type=FailureType.EXECUTION_ERROR,
                    source="execution",
                    raw_signal=execution_result.error or execution_result.status,
                    owner_module="app.execution",
                    severity="high",
                    reason="SQL execution did not return success.",
                )
            )

        if self._llm_generated_issue(sql_source, findings):
            findings.append(
                FailureFinding(
                    failure_type=FailureType.LLM_OVERRIDE_ERROR,
                    source="sql_selection",
                    raw_signal=sql_source,
                    owner_module="app.sql_generation",
                    severity="medium",
                    reason="LLM-generated SQL introduced a failure after selection.",
                )
            )

        return self._dedupe(findings)

    def failure_types(
        self,
        *,
        execution_result: SqlExecutionResult,
        result_validation: ResultValidationResult,
        safety_errors: list[str],
        sql_source: str = "",
    ) -> list[str]:
        return [
            finding.failure_type.value
            for finding in self.classify(
                execution_result=execution_result,
                result_validation=result_validation,
                safety_errors=safety_errors,
                sql_source=sql_source,
            )
        ]

    def _classify_signal(self, signal: str, *, source: str) -> list[FailureFinding]:
        text = (signal or "").lower()
        findings: list[FailureFinding] = []

        if not text:
            return findings

        if any(term in text for term in ("unknown_field", "unknown_table", "unknown column", "no such column")):
            findings.append(
                self._finding(
                    FailureType.SQL_SCHEMA_ERROR,
                    source,
                    signal,
                    owner_module="app.schema_graph",
                    severity="high",
                    reason="SQL references a table or field outside trusted schema evidence.",
                )
            )

        if any(term in text for term in ("mc_syntax", "date_trunc", "dateadd", "date_sub_invalid_arity", "interval")):
            findings.append(
                self._finding(
                    FailureType.SQL_DIALECT_ERROR,
                    source,
                    signal,
                    owner_module="app.sql",
                    severity="high",
                    reason="SQL uses unsupported or invalid MaxCompute syntax.",
                )
            )

        if any(
            term in text
            for term in (
                "missing_question_filter",
                "missing_question_dimension",
                "missing_question_top_n",
                "top_n_mismatch",
                "top_n_semantics",
                "top_query_missing_order_by_limit",
                "order_by_without_limit",
                "missing_dimension",
                "missing_group_by_dimension",
                "missing_city_filter",
                "missing_item_filter",
                "missing_dp_filter",
                "missing_is_valid_filter",
                "missing_executed_date_filter",
                "division_without_nullif",
            )
        ):
            findings.append(
                self._finding(
                    FailureType.SQL_CONSTRAINT_MISSING,
                    source,
                    signal,
                    owner_module="app.sql",
                    severity="high",
                    reason="SQL dropped a required business, safety, or shape constraint.",
                )
            )

        if "business_semantics:" in text:
            findings.append(
                self._finding(
                    FailureType.SEMANTIC_MAPPING_ERROR,
                    source,
                    signal,
                    owner_module="app.cot_planning",
                    severity="high",
                    reason="SQL conflicts with the normalized business semantic contract.",
                )
            )

        if any(
            term in text
            for term in (
                "empty_result",
                "missing_expected_columns",
                "all_null_metric_columns",
            )
        ):
            findings.append(
                self._finding(
                    FailureType.RESULT_VALIDATION_GAP,
                    source,
                    signal,
                    owner_module="app.reflection",
                    severity="medium",
                    reason="Execution returned a suspicious result shape.",
                )
            )

        if any(term in text for term in ("execution_failed", "timeout", "odps", "sqlite_execution_failed")):
            findings.append(
                self._finding(
                    FailureType.EXECUTION_ERROR,
                    source,
                    signal,
                    owner_module="app.execution",
                    severity="high",
                    reason="The executor reported a runtime failure.",
                )
            )

        return findings

    def _finding(
        self,
        failure_type: FailureType,
        source: str,
        raw_signal: str,
        *,
        owner_module: str,
        severity: str,
        reason: str,
    ) -> FailureFinding:
        return FailureFinding(
            failure_type=failure_type,
            source=source,
            raw_signal=raw_signal,
            owner_module=owner_module,
            severity=severity,
            reason=reason,
        )

    def _llm_generated_issue(
        self,
        sql_source: str,
        findings: list[FailureFinding],
    ) -> bool:
        if not sql_source.startswith("llm"):
            return False
        return any(
            finding.failure_type
            in {
                FailureType.SQL_SCHEMA_ERROR,
                FailureType.SQL_DIALECT_ERROR,
                FailureType.SQL_CONSTRAINT_MISSING,
                FailureType.SEMANTIC_MAPPING_ERROR,
                FailureType.RESULT_VALIDATION_GAP,
            }
            for finding in findings
        )

    def _dedupe(self, findings: list[FailureFinding]) -> list[FailureFinding]:
        seen: set[tuple[str, str, str]] = set()
        result: list[FailureFinding] = []
        for finding in findings:
            key = (
                finding.failure_type.value,
                finding.source,
                finding.raw_signal,
            )
            if key in seen:
                continue
            seen.add(key)
            result.append(finding)
        return result
