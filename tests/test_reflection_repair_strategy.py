from app.execution.objects import SqlExecutionResult
from app.reflection.repair_policy import RepairPolicy, RepairStrategy
from app.reflection.result_validator import ResultValidationResult


def _execution(status: str = "success") -> SqlExecutionResult:
    return SqlExecutionResult(
        enabled=True,
        mode="maxcompute",
        status=status,
        columns=["total_income"],
        row_count=1,
    )


def test_sql_constraint_missing_uses_static_repair_then_fallback():
    advice = RepairPolicy().advise(
        execution_result=_execution(),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=["missing_question_filter:city_name"],
        ),
        safety_errors=[],
        sql_source="llm",
    )

    assert advice.repair_strategy == RepairStrategy.STATIC_REPAIR_THEN_TEMPLATE_FALLBACK.value
    assert advice.fallback_to_template is True
    assert advice.repair_steps == [
        "static_repair",
        "validate_repaired_sql",
        "execute_repaired_sql",
        "template_fallback_if_repair_fails",
    ]


def test_semantic_mapping_error_uses_semantic_rebuild_then_fallback():
    advice = RepairPolicy().advise(
        execution_result=_execution(),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=["business_semantics:payment_must_use_order_info"],
        ),
        safety_errors=[],
        sql_source="llm",
    )

    assert advice.repair_strategy == RepairStrategy.SEMANTIC_REBUILD_THEN_TEMPLATE_FALLBACK.value
    assert "rebuild_from_semantic_contract" in advice.repair_steps
    assert "rebuild_sql_from_semantic_contract" in advice.suggested_actions


def test_llm_result_validation_gap_uses_template_fallback():
    advice = RepairPolicy().advise(
        execution_result=_execution(),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=["empty_result"],
        ),
        safety_errors=[],
        sql_source="llm",
    )

    assert advice.repair_strategy == RepairStrategy.TEMPLATE_FALLBACK.value
    assert advice.repair_steps == [
        "template_fallback",
        "execute_template_sql",
        "validate_template_result",
    ]


def test_template_result_validation_gap_keeps_current_with_reflection():
    advice = RepairPolicy().advise(
        execution_result=_execution(),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=["all_null_metric_columns:核销收入"],
        ),
        safety_errors=[],
        sql_source="template",
    )

    assert advice.repair_strategy == RepairStrategy.KEEP_CURRENT_WITH_REFLECTION.value
    assert advice.fallback_to_template is False
    assert advice.repair_steps == ["record_failure_findings", "keep_current_sql"]

