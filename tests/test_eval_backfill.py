import json

from app.askdata_pipeline.pipeline import AskDataPipeline
from app.execution.base import SqlExecutor
from app.execution.objects import SqlExecutionResult
from app.models.query import DimensionPlan, MetricPlan, QueryPlan, SemanticContract
from app.reflection.eval_backfill import EvalBackfillWriter
from app.reflection.repair_policy import RepairPolicy
from app.reflection.result_validator import ResultValidationResult


def _plan(question: str = "北京最近30天各门店核销收入 TOP5") -> QueryPlan:
    return QueryPlan(
        intent="nl2sql",
        business_domain="chain",
        original_question=question,
        template_id="store_income_top10_30d",
        time_range="last_30_days",
        metrics=[
            MetricPlan(
                canonical="execution_income",
                display_name="核销收入",
                formula="SUM(exe_income)",
            )
        ],
        dimensions=[
            DimensionPlan(
                field="sy_hospital_name",
                alias="门店",
                source_table="trade_summary",
            )
        ],
        filters=["is_valid = 1"],
        source_tables=["trade_summary"],
        retrieved_field_names=["exe_income", "city_name", "sy_hospital_name"],
        semantic_contract=SemanticContract(
            intent="nl2sql",
            domain="chain",
            metrics=["execution_income"],
            dimensions=["sy_hospital_name"],
            filters=["is_valid = 1"],
            required_fields=["exe_income"],
            template_id="store_income_top10_30d",
        ),
    )


def test_eval_backfill_writer_generates_golden_candidate_and_dedupes(tmp_path):
    advice = RepairPolicy().advise(
        execution_result=SqlExecutionResult(
            enabled=True,
            mode="mock",
            status="success",
            columns=["核销收入"],
            row_count=1,
        ),
        result_validation=ResultValidationResult(
            passed=False,
            status="failed",
            errors=[
                "missing_question_filter:city_name",
                "missing_question_top_n:limit_5",
            ],
        ),
        safety_errors=[],
        sql_source="llm",
    )
    writer = EvalBackfillWriter(
        enabled=True,
        path=tmp_path / "reflection_backfill_candidates.jsonl",
    )

    candidate = writer.build_candidate(
        original_question="北京最近30天各门店核销收入 TOP5",
        resolved_question="北京最近30天各门店核销收入 TOP5",
        query_plan=_plan(),
        advice=advice,
        sql="SELECT SUM(exe_income) FROM trade_summary",
        sql_source="llm",
    )
    first = writer.write_candidate(candidate)
    second = writer.write_candidate(candidate)

    assert first.written is True
    assert second.written is False
    assert second.reason == "duplicate_candidate"
    record = json.loads((tmp_path / "reflection_backfill_candidates.jsonl").read_text(encoding="utf-8").strip())
    assert record["candidate_id"] == candidate.candidate_id
    assert record["suggested_eval_type"] == "golden_sql"
    assert "city_name" in record["suggested_case"]["expected_sql_must_contain"]
    assert "LIMIT 5" in record["suggested_case"]["expected_sql_must_contain"]


def test_eval_backfill_writer_routes_schema_errors_to_schema_eval(tmp_path):
    advice = RepairPolicy().advise(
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
    writer = EvalBackfillWriter(enabled=True, path=tmp_path / "candidates.jsonl")

    candidate = writer.build_candidate(
        original_question="最近30天核销收入",
        resolved_question="最近30天核销收入",
        query_plan=_plan("最近30天核销收入"),
        advice=advice,
        sql="SELECT bad_field FROM trade_summary",
        sql_source="llm",
    )

    assert candidate.suggested_eval_type == "schema_retrieval"
    assert "bad_field" in candidate.suggested_case["critical_fields"]


class FailingExecutor(SqlExecutor):
    @property
    def mode(self) -> str:
        return "mock"

    @property
    def enabled(self) -> bool:
        return True

    def execute(self, request):
        return SqlExecutionResult(
            enabled=True,
            mode="mock",
            status="failed",
            sql=request.sql,
            error="simulated_unknown_field: no such column: bad_field",
        )


def test_pipeline_records_eval_backfill_when_repair_is_needed(tmp_path):
    pipeline = AskDataPipeline()
    pipeline.llm_sql_generator.enabled = False
    pipeline.executor = FailingExecutor()
    pipeline.eval_backfill_writer = EvalBackfillWriter(
        enabled=True,
        path=tmp_path / "pipeline_candidates.jsonl",
    )

    result = pipeline.run("最近30天各门店核销收入 TOP10")

    backfill = result.repair_attempt["eval_backfill"]
    assert backfill["enabled"] is True
    assert backfill["written"] is True
    assert backfill["suggested_eval_type"] == "schema_retrieval"
    assert (tmp_path / "pipeline_candidates.jsonl").exists()
