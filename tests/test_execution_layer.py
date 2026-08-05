from app.askdata_pipeline.objects import PipelineTrace
from app.askdata_pipeline.pipeline import AskDataPipeline
from app.execution.factory import create_mcp_router, create_sql_executor
from app.execution.maxcompute_executor import MaxComputeSqlExecutor
from app.execution.objects import MCPExecutionRequest, SqlExecutionRequest
from app.execution.sqlite_executor import SQLiteSqlExecutor
from app.sql.safety_gate import SqlSafetyResult


def test_disabled_executor_skips_sql():
    executor = create_sql_executor("disabled")

    result = executor.execute(SqlExecutionRequest(sql="SELECT 1"))

    assert result.enabled is False
    assert result.mode == "disabled"
    assert result.status == "skipped"
    assert result.row_count == 0
    assert result.error == "execution_disabled"


def test_mock_executor_returns_sample_rows():
    executor = create_sql_executor("mock")

    result = executor.execute(
        SqlExecutionRequest(
            sql="SELECT sy_hospital_name AS 门店, SUM(exe_income) AS 核销收入 FROM t LIMIT 2",
            max_rows=100,
        )
    )

    assert result.enabled is True
    assert result.mode == "mock"
    assert result.status == "success"
    assert result.database == "soyoung_dw"
    assert result.dry_run is True
    assert result.columns == ["门店", "核销收入"]
    assert result.row_count == 2
    assert len(result.sample_rows) == 2
    assert "门店" in result.sample_rows[0]


def test_mcp_router_routes_registered_database_to_executor():
    router = create_mcp_router(
        database="soyoung_dw",
        executor=create_sql_executor("mock"),
    )

    result = router.execute(
        MCPExecutionRequest(
            database="soyoung_dw",
            sql="SELECT sy_hospital_name AS 门店, SUM(exe_income) AS 核销收入 FROM t",
            max_rows=10,
        )
    )

    assert result.status == "success"
    assert result.mode == "mock"
    assert result.database == "soyoung_dw"
    assert result.columns == ["门店", "核销收入"]


def test_mcp_router_rejects_unregistered_database():
    router = create_mcp_router(
        database="soyoung_dw",
        executor=create_sql_executor("disabled"),
    )

    result = router.execute(
        MCPExecutionRequest(
            database="soyoung_analysis",
            sql="SELECT 1",
        )
    )

    assert result.enabled is False
    assert result.status == "blocked"
    assert result.database == "soyoung_analysis"
    assert "mcp_database_not_registered:soyoung_analysis" in result.error


def test_pipeline_execution_stage_uses_mcp_router():
    pipeline = AskDataPipeline.__new__(AskDataPipeline)
    pipeline.executor = create_sql_executor("mock")
    pipeline.mcp_router = create_mcp_router(executor=pipeline.executor)
    trace = PipelineTrace(question="q")

    result = pipeline._stage_sql_execution(
        "SELECT sy_hospital_name AS 门店, SUM(exe_income) AS 核销收入 FROM t",
        SqlSafetyResult(passed=True),
        trace,
        database="soyoung_dw",
    )

    stage = trace.stages[-1]
    assert result.status == "success"
    assert stage.inputs["mcp_router_enabled"] is True
    assert stage.inputs["mcp_tool"] == "execute_sql"
    assert stage.outputs["mcp_database"] == "soyoung_dw"
    assert stage.outputs["mcp_executor_mode"] == "mock"


def test_sqlite_executor_executes_local_select(tmp_path):
    import sqlite3

    db_path = tmp_path / "demo.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE demo (id INTEGER, name TEXT)")
        conn.execute("INSERT INTO demo VALUES (1, 'alpha')")
        conn.commit()

    executor = SQLiteSqlExecutor(str(db_path))
    result = executor.execute(SqlExecutionRequest(sql="SELECT id, name FROM demo", max_rows=10))

    assert result.status == "success"
    assert result.dry_run is False
    assert result.columns == ["id", "name"]
    assert result.sample_rows == [{"id": 1, "name": "alpha"}]
    assert result.row_count == 1


def test_maxcompute_executor_without_credentials_fails_as_dry_run():
    executor = MaxComputeSqlExecutor(access_id="", secret_access_key="")

    result = executor.execute(SqlExecutionRequest(sql="SELECT 1", max_rows=10))

    assert result.enabled is True
    assert result.mode == "maxcompute"
    assert result.status == "failed"
    assert result.dry_run is True
    assert "maxcompute_not_configured" in result.error


def test_maxcompute_executor_rejects_unregistered_database_before_credentials():
    executor = MaxComputeSqlExecutor(
        access_id="",
        secret_access_key="",
        project="soyoung_dw",
    )

    result = executor.execute(
        SqlExecutionRequest(
            database="soyoung_analysis",
            sql="SELECT 1",
            max_rows=10,
        )
    )

    assert result.status == "failed"
    assert result.database == "soyoung_analysis"
    assert "maxcompute_database_not_registered" in result.error


def test_maxcompute_executor_rejects_write_sql_before_network():
    executor = MaxComputeSqlExecutor(access_id="ak", secret_access_key="sk")

    result = executor.execute(SqlExecutionRequest(sql="DROP TABLE demo_table", max_rows=10))

    assert result.status == "failed"
    assert result.dry_run is False
    assert "maxcompute_readonly_violation" in result.error


def test_maxcompute_executor_appends_sample_limit_without_wrapping_cte():
    executor = MaxComputeSqlExecutor(access_id="ak", secret_access_key="sk")

    sql = "WITH base AS (SELECT 1 AS id) SELECT id FROM base"

    assert executor._limit_sql(sql, 10).endswith("LIMIT 10")
    assert "SELECT * FROM (" not in executor._limit_sql(sql, 10)
