"""Map reflection failure types to repair/fallback advice."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.execution.objects import SqlExecutionResult
from app.reflection.failure_taxonomy import FailureTaxonomy
from app.reflection.result_validator import ResultValidationResult


class RepairStrategy(StrEnum):
    """Pipeline-level repair strategy selected from standard failure types."""

    NO_REPAIR = "no_repair"
    STATIC_REPAIR = "static_repair"
    STATIC_REPAIR_THEN_TEMPLATE_FALLBACK = "static_repair_then_template_fallback"
    SEMANTIC_REBUILD_THEN_TEMPLATE_FALLBACK = "semantic_rebuild_then_template_fallback"
    TEMPLATE_FALLBACK = "template_fallback"
    KEEP_CURRENT_WITH_REFLECTION = "keep_current_with_reflection"


@dataclass
class RepairAdvice:
    """Decision support for repair_attempt stage."""

    needed: bool
    reason: str = ""
    categories: list[str] = field(default_factory=list)
    failure_types: list[str] = field(default_factory=list)
    failure_findings: list[dict[str, Any]] = field(default_factory=list)
    repair_strategy: str = RepairStrategy.NO_REPAIR.value
    repair_steps: list[str] = field(default_factory=list)
    suggested_actions: list[str] = field(default_factory=list)
    fallback_to_template: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "needed": self.needed,
            "reason": self.reason,
            "categories": self.categories,
            "failure_types": self.failure_types,
            "failure_findings": self.failure_findings,
            "repair_strategy": self.repair_strategy,
            "repair_steps": self.repair_steps,
            "suggested_actions": self.suggested_actions,
            "fallback_to_template": self.fallback_to_template,
        }


class RepairPolicy:
    """Classify result/safety failures into deterministic repair actions."""

    def __init__(self, taxonomy: FailureTaxonomy | None = None):
        self.taxonomy = taxonomy or FailureTaxonomy()

    def advise(
        self,
        *,
        execution_result: SqlExecutionResult,
        result_validation: ResultValidationResult,
        safety_errors: list[str],
        sql_source: str,
    ) -> RepairAdvice:
        if result_validation.status == "skipped":
            return RepairAdvice(needed=False, reason="execution_skipped")

        findings = self.taxonomy.classify(
            execution_result=execution_result,
            result_validation=result_validation,
            safety_errors=safety_errors,
            sql_source=sql_source,
        )
        failure_types = [finding.failure_type.value for finding in findings]
        categories = self._categories(
            execution_result=execution_result,
            result_validation=result_validation,
            safety_errors=safety_errors,
        )
        if not categories and not findings:
            return RepairAdvice(needed=False, reason="no_feedback_issue")

        strategy = self._strategy_for(
            failure_types=failure_types,
            categories=categories,
            sql_source=sql_source,
        )
        actions: list[str] = []
        if "unknown_field" in categories:
            actions.append("run_static_repair_against_schema_graph")
        if "date_function_error" in categories:
            actions.append("rewrite_non_maxcompute_date_functions")
        if "empty_result" in categories:
            actions.append("fallback_to_template_or_relax_high_risk_filters")
        if "missing_columns" in categories:
            actions.append("fallback_to_template_with_expected_aliases")
        if "all_null_metric" in categories:
            actions.append("fallback_to_template_or_check_metric_formula")
        if "execution_failed" in categories:
            actions.append("retry_after_static_repair")
        if "sql_constraint_missing" in failure_types:
            actions.append("restore_missing_business_constraints")
        if "semantic_mapping_error" in failure_types:
            actions.append("rebuild_sql_from_semantic_contract")
        if "llm_override_error" in failure_types:
            actions.append("fallback_to_template_or_reprompt_with_constraints")

        return RepairAdvice(
            needed=True,
            reason=";".join(categories or failure_types),
            categories=categories,
            failure_types=list(dict.fromkeys(failure_types)),
            failure_findings=[finding.to_dict() for finding in findings],
            repair_strategy=strategy.value,
            repair_steps=self._steps_for(strategy),
            suggested_actions=list(dict.fromkeys(actions)),
            fallback_to_template=strategy
            in {
                RepairStrategy.STATIC_REPAIR_THEN_TEMPLATE_FALLBACK,
                RepairStrategy.SEMANTIC_REBUILD_THEN_TEMPLATE_FALLBACK,
                RepairStrategy.TEMPLATE_FALLBACK,
            },
        )

    def _strategy_for(
        self,
        *,
        failure_types: list[str],
        categories: list[str],
        sql_source: str,
    ) -> RepairStrategy:
        failure_set = set(failure_types)
        category_set = set(categories)
        is_llm_sql = sql_source.startswith("llm")

        if "semantic_mapping_error" in failure_set:
            return RepairStrategy.SEMANTIC_REBUILD_THEN_TEMPLATE_FALLBACK

        if "sql_constraint_missing" in failure_set:
            return RepairStrategy.STATIC_REPAIR_THEN_TEMPLATE_FALLBACK

        if "sql_schema_error" in failure_set or "unknown_field" in category_set:
            return RepairStrategy.STATIC_REPAIR_THEN_TEMPLATE_FALLBACK

        if "sql_dialect_error" in failure_set or "date_function_error" in category_set:
            return RepairStrategy.STATIC_REPAIR_THEN_TEMPLATE_FALLBACK

        if "execution_error" in failure_set or "execution_failed" in category_set:
            return RepairStrategy.STATIC_REPAIR_THEN_TEMPLATE_FALLBACK

        if "result_validation_gap" in failure_set:
            if is_llm_sql:
                return RepairStrategy.TEMPLATE_FALLBACK
            return RepairStrategy.KEEP_CURRENT_WITH_REFLECTION

        if "llm_override_error" in failure_set and is_llm_sql:
            return RepairStrategy.TEMPLATE_FALLBACK

        return RepairStrategy.STATIC_REPAIR

    def _steps_for(self, strategy: RepairStrategy) -> list[str]:
        if strategy == RepairStrategy.STATIC_REPAIR:
            return ["static_repair", "validate_repaired_sql", "execute_repaired_sql"]
        if strategy == RepairStrategy.STATIC_REPAIR_THEN_TEMPLATE_FALLBACK:
            return [
                "static_repair",
                "validate_repaired_sql",
                "execute_repaired_sql",
                "template_fallback_if_repair_fails",
            ]
        if strategy == RepairStrategy.SEMANTIC_REBUILD_THEN_TEMPLATE_FALLBACK:
            return [
                "rebuild_from_semantic_contract",
                "validate_rebuilt_sql",
                "execute_rebuilt_sql",
                "template_fallback_if_rebuild_fails",
            ]
        if strategy == RepairStrategy.TEMPLATE_FALLBACK:
            return ["template_fallback", "execute_template_sql", "validate_template_result"]
        if strategy == RepairStrategy.KEEP_CURRENT_WITH_REFLECTION:
            return ["record_failure_findings", "keep_current_sql"]
        return []

    def _categories(
        self,
        *,
        execution_result: SqlExecutionResult,
        result_validation: ResultValidationResult,
        safety_errors: list[str],
    ) -> list[str]:
        categories: list[str] = []
        joined = " | ".join(
            safety_errors + result_validation.errors + [execution_result.error or ""]
        ).lower()

        if execution_result.status not in {"success", "skipped"}:
            categories.append("execution_failed")
        if "unknown_field" in joined or "unknown column" in joined or "no such column" in joined:
            categories.append("unknown_field")
        if "date_trunc" in joined or "dateadd" in joined or "mc_syntax" in joined:
            categories.append("date_function_error")
        if "empty_result" in joined:
            categories.append("empty_result")
        if "missing_expected_columns" in joined:
            categories.append("missing_columns")
        if "all_null_metric_columns" in joined:
            categories.append("all_null_metric")
        if "top_query_missing_order_by_limit" in joined:
            categories.append("top_query_shape")

        return list(dict.fromkeys(categories))
