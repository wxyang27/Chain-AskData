"""Factory for execution-mode selection."""

from app.core.config import settings
from app.execution.base import SqlExecutor
from app.execution.maxcompute_executor import MaxComputeSqlExecutor
from app.execution.mock_executor import MockSqlExecutor
from app.execution.objects import (
    MCPExecutionRequest,
    MCPExecutionResult,
    SqlExecutionRequest,
    SqlExecutionResult,
)
from app.execution.sqlite_executor import SQLiteSqlExecutor


class DisabledSqlExecutor(SqlExecutor):
    @property
    def mode(self) -> str:
        return "disabled"

    @property
    def enabled(self) -> bool:
        return False

    def execute(self, request: SqlExecutionRequest) -> SqlExecutionResult:
        return SqlExecutionResult(
            enabled=False,
            mode=self.mode,
            status="skipped",
            database=request.database,
            sql=request.sql,
            error="execution_disabled",
            dry_run=True,
        )


def create_sql_executor(mode: str | None = None) -> SqlExecutor:
    selected = (mode or settings.execution_mode or "disabled").strip().lower()
    if selected == "disabled":
        return DisabledSqlExecutor()
    if selected == "mock":
        return MockSqlExecutor()
    if selected == "sqlite":
        return SQLiteSqlExecutor(settings.execution_sqlite_path)
    if selected in {"maxcompute", "odps"}:
        return MaxComputeSqlExecutor()
    return DisabledSqlExecutor()


class MCPRouter:
    """Local MCP-style database router for SQL execution."""

    def __init__(self) -> None:
        self.executors: dict[str, SqlExecutor] = {}

    def register_executor(self, database: str, executor: SqlExecutor) -> None:
        resolved_database = database.strip()
        if not resolved_database:
            raise ValueError("database must not be empty")
        self.executors[resolved_database] = executor

    def get_executor(self, database: str) -> SqlExecutor | None:
        return self.executors.get(database.strip())

    def execute(
        self,
        request: MCPExecutionRequest | SqlExecutionRequest | dict,
    ) -> MCPExecutionResult:
        resolved = self._coerce_request(request)
        database = resolved.database.strip() or _default_database_name()
        executor = self.get_executor(database)
        if executor is None:
            return MCPExecutionResult(
                enabled=False,
                mode=resolved.mode or "mcp",
                status="blocked",
                database=database,
                sql=resolved.sql,
                error=f"mcp_database_not_registered:{database}",
                dry_run=True,
            )

        sql_request = SqlExecutionRequest(
            sql=resolved.sql,
            database=database,
            mode=executor.mode,
            timeout_seconds=resolved.timeout_seconds,
            max_rows=resolved.max_rows,
        )
        return MCPExecutionResult.from_sql_result(executor.execute(sql_request))

    @staticmethod
    def _coerce_request(
        request: MCPExecutionRequest | SqlExecutionRequest | dict,
    ) -> MCPExecutionRequest:
        if isinstance(request, MCPExecutionRequest):
            return request
        if isinstance(request, SqlExecutionRequest):
            return MCPExecutionRequest(
                sql=request.sql,
                database=request.database,
                mode=request.mode,
                timeout_seconds=request.timeout_seconds,
                max_rows=request.max_rows,
            )
        return MCPExecutionRequest(
            sql=str(request["sql"]),
            database=str(request.get("database") or _default_database_name()),
            mode=str(request.get("mode") or settings.execution_mode or "disabled"),
            timeout_seconds=int(request.get("timeout_seconds") or settings.execution_timeout_seconds),
            max_rows=int(request.get("max_rows") or settings.execution_max_rows),
        )


def create_mcp_router(
    *,
    database: str | None = None,
    executor: SqlExecutor | None = None,
    mode: str | None = None,
) -> MCPRouter:
    router = MCPRouter()
    router.register_executor(
        database or _default_database_name(),
        executor or create_sql_executor(mode),
    )
    return router


def _default_database_name() -> str:
    return settings.odps_project_name or "soyoung_dw"
