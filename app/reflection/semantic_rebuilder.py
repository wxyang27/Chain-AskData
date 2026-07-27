"""Rebuild SQL from the normalized semantic contract."""

from dataclasses import dataclass, field

from app.models.query import QueryPlan
from app.sql_generation.template_generator import SqlGenerator


@dataclass(frozen=True)
class SemanticRebuildResult:
    """Result of rebuilding SQL from semantic contract evidence."""

    sql: str = ""
    rebuilt: bool = False
    reason: str = ""
    template_id: str = ""
    fixes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "rebuilt": self.rebuilt,
            "reason": self.reason,
            "template_id": self.template_id,
            "fixes": list(self.fixes),
            "sql_length": len(self.sql),
        }


class SemanticSqlRebuilder:
    """Deterministic semantic rebuild using the trusted template generator."""

    def __init__(self, generator: SqlGenerator | None = None):
        self.generator = generator or SqlGenerator()

    def rebuild(self, *, query_plan: QueryPlan, current_sql: str = "") -> SemanticRebuildResult:
        contract = query_plan.semantic_contract
        template_id = contract.template_id or query_plan.template_id
        if not template_id:
            return SemanticRebuildResult(reason="missing_template_id")

        rebuild_plan = query_plan
        if query_plan.template_id != template_id:
            rebuild_plan = query_plan.model_copy(update={"template_id": template_id})

        rebuilt_sql = self.generator.generate(rebuild_plan)
        if not rebuilt_sql.strip():
            return SemanticRebuildResult(
                reason="template_generator_returned_empty_sql",
                template_id=template_id,
            )

        if current_sql.strip() and rebuilt_sql.strip() == current_sql.strip():
            return SemanticRebuildResult(
                sql=rebuilt_sql,
                rebuilt=False,
                reason="rebuilt_sql_same_as_current",
                template_id=template_id,
            )

        return SemanticRebuildResult(
            sql=rebuilt_sql,
            rebuilt=True,
            reason="rebuilt_from_semantic_contract_template",
            template_id=template_id,
            fixes=["rebuild_from_semantic_contract"],
        )
