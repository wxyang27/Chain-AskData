from app.execution.objects import SqlExecutionResult
from app.reflection.failure_taxonomy import FailureTaxonomy, FailureType
from app.reflection.repair_policy import RepairPolicy
from app.reflection.result_validator import ResultValidationResult


def _types(findings):
    return [finding.failure_type.value for finding in findings]


def test_failure_taxonomy_maps_unknown_field_to_schema_error():
    findings = FailureTaxonomy().classify(
        execution_result=SqlExecutionResult(
            enabled=True,
            mode="sqlite",
            status="failed",
            error="sqlite_execution_failed: no such column: bad_field",
            dry_run=False,
        ),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=["execution_failed:sqlite_execution_failed: no such column: bad_field"],
        ),
        safety_errors=[],
        sql_source="llm",
    )

    assert FailureType.SQL_SCHEMA_ERROR.value in _types(findings)
    assert FailureType.EXECUTION_ERROR.value in _types(findings)
    assert FailureType.LLM_OVERRIDE_ERROR.value in _types(findings)


def test_failure_taxonomy_maps_missing_question_constraints():
    findings = FailureTaxonomy().classify(
        execution_result=SqlExecutionResult(
            enabled=True,
            mode="maxcompute",
            status="success",
            columns=["total_income"],
            row_count=1,
        ),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=[
                "missing_question_filter:city_name",
                "missing_question_dimension:store:sy_hospital_name",
                "missing_question_top_n:limit_5",
            ],
        ),
        safety_errors=[],
        sql_source="llm",
    )

    assert FailureType.SQL_CONSTRAINT_MISSING.value in _types(findings)
    assert FailureType.LLM_OVERRIDE_ERROR.value in _types(findings)


def test_failure_taxonomy_maps_business_semantics_to_semantic_error():
    findings = FailureTaxonomy().classify(
        execution_result=SqlExecutionResult(
            enabled=True,
            mode="maxcompute",
            status="success",
            columns=["pay_gmv"],
            row_count=1,
        ),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=["business_semantics:payment_must_use_order_info"],
        ),
        safety_errors=[],
        sql_source="template",
    )

    assert _types(findings) == [FailureType.SEMANTIC_MAPPING_ERROR.value]


def test_repair_policy_exposes_standard_failure_types_in_advice():
    advice = RepairPolicy().advise(
        execution_result=SqlExecutionResult(
            enabled=True,
            mode="maxcompute",
            status="success",
            columns=["total_income"],
            row_count=1,
        ),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=["missing_question_filter:city_name"],
        ),
        safety_errors=[],
        sql_source="llm",
    )

    assert advice.needed is True
    assert FailureType.SQL_CONSTRAINT_MISSING.value in advice.failure_types
    assert FailureType.LLM_OVERRIDE_ERROR.value in advice.failure_types
    assert "restore_missing_business_constraints" in advice.suggested_actions
    assert advice.to_dict()["failure_findings"]
