"""AskDataPipeline: Text2SQL main chain with per-stage observability.

Each stage is a private method that records inputs, outputs, errors,
and latency in a PipelineTrace.  This makes it easy to answer the
interview question "where did the error happen: retrieval, planning,
or SQL generation?"
"""

from time import perf_counter
from typing import Any

from app.core.config import settings
from app.execution.factory import create_mcp_router, create_sql_executor
from app.execution.objects import MCPExecutionRequest, SqlExecutionResult
from app.followup import FollowUpResolver
from app.reflection.eval_backfill import EvalBackfillWriter
from app.reflection.repair_policy import RepairPolicy, RepairStrategy
from app.reflection.result_validator import ResultValidationResult, ResultValidator
from app.reflection.semantic_rebuilder import SemanticSqlRebuilder
from app.memory.objects import ConversationState, MemoryResolution
from app.memory.conversation import memory_context_preview
from app.memory.rewriter import QuestionRewriter
from app.memory.store import InMemoryConversationStore, get_default_memory_store
from app.cot_planning.intent_router import IntentRouter, IntentRouteResult
from app.knowledge_indexer.retrieval_context import RetrievalContext
from app.knowledge_indexer.service import KnowledgeSearchService
from app.llm.local_client import LocalLLMClient
from app.sql_generation.llm_generator import LLMSqlGenerator, LLMSqlResult
from app.sql.repairer import StaticSqlRepairer
from app.sql.safety_gate import SqlSafetyGate, SqlSafetyResult
from app.models.query import (
    LlmSqlResult as LlmSqlResultModel,
    LlmSqlValidation,
    QueryPlan,
    SemanticContract,
)
from app.askdata_pipeline.objects import PipelineRunResult, PipelineStageLog, PipelineTrace
from app.cot_planning.planner import QueryPlanner
from app.schema_graph.graph import SchemaGraph
from app.schema_retrieval.askdata_style_retriever import AskDataStyleSchemaRetriever
from app.cot_planning.semantic_contract import SemanticContractBuilder
from app.sql_generation.template_generator import SqlGenerator
from app.sql.validator import SqlValidator


def _now_ms() -> int:
    return int(perf_counter() * 1000)


class AskDataPipeline:
    """Lightweight Pipeline that orchestrates the Text2SQL main chain.

    Each ``_stage_*`` method does one thing, records its work in the
    trace, and returns the result.  Method signatures intentionally use
    ``Any`` where the types are heavyweight Pydantic models to avoid
    import-time coupling.
    """

    def __init__(
        self,
        memory_store: InMemoryConversationStore | None = None,
        question_rewriter: QuestionRewriter | None = None,
        followup_resolver: FollowUpResolver | None = None,
    ):
        # --- services ---
        self.knowledge_search = KnowledgeSearchService()
        self.semantic_contract_builder = SemanticContractBuilder()
        self.schema_retriever = AskDataStyleSchemaRetriever(
            schema_indexes=self.knowledge_search.schema_indexes,
        )
        self.intent_router = IntentRouter(
            enabled=settings.llm_enabled,
            model=settings.llm_router_model,
            timeout_seconds=settings.llm_timeout_seconds,
            client=LocalLLMClient(
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key,
            ),
        )
        self.planner = QueryPlanner()
        self.generator = SqlGenerator()
        self.validator = SqlValidator()

        # --- LLM-dependent services ---
        self.llm_sql_generator = LLMSqlGenerator(
            enabled=settings.llm_enabled,
            model=settings.llm_sql_model,
            timeout_seconds=settings.llm_timeout_seconds,
            client=LocalLLMClient(
                base_url=settings.llm_base_url,
                api_key=settings.llm_api_key,
            ),
        )
        self.sql_safety_gate = SqlSafetyGate()
        self.sql_repairer = StaticSqlRepairer()
        self.result_validator = ResultValidator()
        self.repair_policy = RepairPolicy()
        self.eval_backfill_writer = EvalBackfillWriter()
        self.semantic_rebuilder = SemanticSqlRebuilder(self.generator)
        self.memory_store = memory_store or get_default_memory_store()
        self.question_rewriter = question_rewriter or QuestionRewriter()
        self.followup_resolver = followup_resolver or FollowUpResolver()

        # --- SQL execution (disabled → mock/sqlite/maxcompute) ---
        self.executor = create_sql_executor()
        self.mcp_router = create_mcp_router(executor=self.executor)

    # ------------------------------------------------------------------
    # public entry point
    # ------------------------------------------------------------------

    def run(
        self,
        question: str,
        *,
        session_id: str = "",
        use_memory: bool = True,
        memory_states_override: list[ConversationState] | None = None,
        conversation_context: Any | None = None,
    ) -> PipelineRunResult:
        trace = PipelineTrace(
            question=question,
            original_question=question,
            resolved_question=question,
        )
        memory_resolution = self._stage_memory_resolution(
            question=question,
            session_id=session_id,
            use_memory=use_memory,
            memory_states_override=memory_states_override,
            conversation_context=conversation_context,
            trace=trace,
        )
        working_question = memory_resolution.resolved_question
        trace.question = working_question
        trace.resolved_question = working_question

        retrieval_context = self._stage_knowledge_retrieval(working_question, trace)
        semantic_contract = self._stage_semantic_contract(
            working_question, retrieval_context, trace, memory_resolution=memory_resolution,
        )
        schema_result, schema_graph = self._stage_schema_retrieval(
            retrieval_context, semantic_contract, trace,
        )
        route_result = self._stage_intent_route(
            working_question, retrieval_context, semantic_contract, trace,
        )

        if route_result.intent != "nl2sql" or route_result.is_ambiguous:
            trace.final_intent = route_result.intent
            return PipelineRunResult(
                question=question,
                retrieval_context=retrieval_context,
                semantic_contract=semantic_contract,
                intent_route=route_result,
                schema_result=schema_result,
                schema_graph=schema_graph,
                trace=trace,
                memory_resolution=memory_resolution,
            )

        query_plan = self._stage_query_plan(
            working_question,
            retrieval_context,
            schema_graph,
            semantic_contract,
            trace,
            conversation_context=conversation_context,
        )
        template_sql = self._stage_template_sql(query_plan, schema_graph, trace)
        llm_sql, llm_sql_validation, llm_sql_detail = self._stage_llm_sql(
            query_plan,
            schema_graph,
            trace,
            conversation_context=conversation_context,
        )
        final_sql, sql_source, llm_not_adopted_reason = self._stage_sql_selection(
            template_sql, llm_sql, llm_sql_validation, llm_sql_detail, trace,
        )
        query_plan.llm_adopted = sql_source == "llm"
        query_plan.llm_validation_passed = llm_sql_validation.passed
        query_plan.llm_validation_errors = list(llm_sql_validation.errors)
        query_plan.llm_fallback_reason = "" if sql_source == "llm" else llm_not_adopted_reason
        self._stage_sql_generation(final_sql, sql_source, template_sql, llm_sql, trace)
        safety_result = self._stage_sql_safety_gate(
            final_sql,
            schema_graph,
            query_plan.semantic_contract,
            trace,
        )
        (
            final_sql,
            sql_source,
            safety_result,
            gate_repair_attempt,
        ) = self._stage_gate_repair(
            final_sql=final_sql,
            sql_source=sql_source,
            template_sql=template_sql,
            query_plan=query_plan,
            schema_graph=schema_graph,
            safety_result=safety_result,
            trace=trace,
        )

        # Stage 9: The final Gate result is a hard execution boundary.
        execution_database = self._query_plan_database(query_plan)
        execution_result = self._stage_sql_execution(
            final_sql,
            safety_result,
            trace,
            database=execution_database,
        )
        result_validation = self._stage_result_validation(
            final_sql, query_plan, execution_result, trace,
        )
        if safety_result.passed:
            (
                final_sql,
                sql_source,
                execution_result,
                result_validation,
                repair_attempt,
            ) = self._stage_repair_attempt(
                final_sql=final_sql,
                sql_source=sql_source,
                template_sql=template_sql,
                query_plan=query_plan,
                schema_graph=schema_graph,
                safety_result=safety_result,
                execution_result=execution_result,
                result_validation=result_validation,
                trace=trace,
            )
        else:
            repair_attempt = gate_repair_attempt
        query_plan.llm_adopted = sql_source.startswith("llm")
        validation = self.validator.validate(final_sql)
        if not safety_result.passed:
            validation.passed = False
            validation.errors = list(dict.fromkeys(
                validation.errors + [
                    "execution_blocked_by_safety_gate",
                    *safety_result.errors,
                ]
            ))
        trace.final_sql_source = sql_source
        trace.final_intent = route_result.intent
        trace.final_template_id = query_plan.template_id

        return PipelineRunResult(
            question=question,
            retrieval_context=retrieval_context,
            semantic_contract=semantic_contract,
            intent_route=route_result,
            schema_result=schema_result,
            schema_graph=schema_graph,
            query_plan=query_plan,
            template_sql=template_sql,
            llm_sql=llm_sql,
            final_sql=final_sql,
            sql_source=sql_source,
            validation=validation,
            llm_sql_validation=llm_sql_validation,
            llm_sql_detail=llm_sql_detail,
            template_id=query_plan.template_id,
            trace=trace,
            execution_result=execution_result,
            result_validation=result_validation,
            repair_attempt=repair_attempt,
            memory_resolution=memory_resolution,
        )

    # ------------------------------------------------------------------
    # pipeline stages
    # ------------------------------------------------------------------

    def _stage_memory_resolution(
        self,
        *,
        question: str,
        session_id: str,
        use_memory: bool,
        memory_states_override: list[ConversationState] | None = None,
        conversation_context: Any | None = None,
        trace: PipelineTrace,
    ) -> MemoryResolution:
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="memory_resolution",
            inputs={
                "session_id": session_id,
                "use_memory": use_memory,
                "question": question,
            },
        )
        context_text = (
            conversation_context.to_prompt_context()
            if conversation_context and hasattr(conversation_context, "to_prompt_context")
            else ""
        )
        has_prior_context = False
        if conversation_context:
            short_term = getattr(conversation_context, "short_term", None)
            has_prior_context = bool(
                getattr(short_term, "summary", None)
                or len(getattr(short_term, "messages", []) or []) > 1
                or getattr(conversation_context, "long_term_hits", [])
            )
        followup_result = self.followup_resolver.resolve(
            question,
            conversation_context=conversation_context,
            enabled=use_memory,
        )
        resolution = MemoryResolution(
            original_question=question,
            resolved_question=followup_result.resolved_question,
            session_id=session_id,
            used_memory=bool(followup_result.used_memory or (use_memory and has_prior_context)),
            is_follow_up=followup_result.is_follow_up,
            reason=followup_result.reason or (
                "memory_context_loaded"
                if use_memory and context_text
                else ("memory_disabled" if not use_memory else "no_memory_context")
            ),
            memory_window_size=(
                len(getattr(getattr(conversation_context, "short_term", None), "messages", []) or [])
                if conversation_context
                else 0
            ),
            selected_turn_id=followup_result.selected_message_id,
        )
        stage.outputs = {
            "used_memory": resolution.used_memory,
            "is_follow_up": resolution.is_follow_up,
            "resolved_question": resolution.resolved_question,
            "reason": resolution.reason,
            "followup_confidence": followup_result.confidence,
            "followup_base_question": followup_result.base_question,
            "followup_llm_used": followup_result.llm_used,
            "memory_window_size": resolution.memory_window_size,
            "selected_turn_id": resolution.selected_turn_id,
            "has_previous_state": False,
            "override_memory": memory_states_override is not None,
            "target_memory_context": (
                memory_context_preview(conversation_context)
                if conversation_context
                else {}
            ),
        }
        stage.summary = (
            f"used={resolution.used_memory} follow_up={resolution.is_follow_up}"
        )
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return resolution

    def _stage_knowledge_retrieval(
        self, question: str, trace: PipelineTrace,
    ) -> RetrievalContext:
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="knowledge_retrieval",
            inputs={"question": question},
        )
        retrieval_trace_dict = {}
        try:
            ctx, retrieval_trace_dict = self.knowledge_search.search_structured_with_trace(
                question,
                top_k=20,
            )

            stage.outputs = {
                "metric_count": len(ctx.metrics),
                "field_count": len(ctx.fields),
                "table_count": len(ctx.tables),
                "example_count": len(ctx.examples),
                "keyword_hits": retrieval_trace_dict.get("keyword_hit_count", 0),
                "bm25_hits": retrieval_trace_dict.get("bm25_hit_count", 0),
                "vector_hits": retrieval_trace_dict.get("vector_hit_count", 0),
                "rrf_hits": retrieval_trace_dict.get("rrf_hit_count", 0),
                "rerank_hits": retrieval_trace_dict.get("rerank_hit_count", 0),
                "keywords": retrieval_trace_dict.get("keywords", []),
            }
            stage.summary = (
                f"metrics={len(ctx.metrics)} fields={len(ctx.fields)} "
                f"tables={len(ctx.tables)} "
                f"recall=kw:{retrieval_trace_dict.get('keyword_hit_count','?')}/"
                f"bm25:{retrieval_trace_dict.get('bm25_hit_count','?')}/"
                f"vec:{retrieval_trace_dict.get('vector_hit_count','?')}/"
                f"rrf:{retrieval_trace_dict.get('rrf_hit_count','?')}"
            )
        except Exception as exc:
            stage.status = "error"
            stage.errors.append(str(exc))
            ctx = RetrievalContext(query=question)
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return ctx

    def _stage_semantic_contract(
        self,
        question: str,
        retrieval_context: RetrievalContext,
        trace: PipelineTrace,
        memory_resolution: MemoryResolution | None = None,
    ):
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="semantic_contract",
            inputs={"question": question},
        )
        previous_state = (
            memory_resolution.previous_state
            if memory_resolution and memory_resolution.used_memory
            else None
        )
        contract = self.semantic_contract_builder.build(
            question,
            retrieval_context,
            delta=memory_resolution.delta if memory_resolution else None,
            previous_state=previous_state,
        )
        semantic_evidence_added = retrieval_context.ensure_semantic_metric_evidence(
            self.planner.metric_registry.get_many(contract.metrics)
        )
        stage.outputs = {
            "intent": contract.intent,
            "metrics": contract.metrics,
            "dimensions": contract.dimensions,
            "filters": contract.filters,
            "time_range": contract.time_range,
            "template_id": contract.template_id or "",
            "semantic_metric_evidence_added": semantic_evidence_added,
        }
        stage.summary = f"intent={contract.intent} metrics={contract.metrics}"
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return contract

    def _stage_schema_retrieval(
        self,
        retrieval_context: RetrievalContext,
        semantic_contract,
        trace: PipelineTrace,
    ) -> tuple[dict[str, Any], SchemaGraph]:
        t0 = _now_ms()
        template_id = (
            semantic_contract.template_id
            or retrieval_context.top_template_id()
            or self.planner._match_case(
                retrieval_context.query, retrieval_context,
            )["template_id"]
        )
        stage = PipelineStageLog(
            name="schema_retrieval",
            inputs={"template_id": template_id},
        )
        schema_result = self.schema_retriever.retrieve(
            retrieval_context, template_id=template_id,
        )
        sg = schema_result["schema_graph"]
        stage.outputs = {
            "field_count": schema_result.get("field_count", 0),
            "table_count": schema_result.get("table_count", 0),
            "metric_count": schema_result.get("metric_count", 0),
            "relation_count": schema_result.get("relation_count", 0),
        }
        stage.summary = f"fields={stage.outputs['field_count']} tables={stage.outputs['table_count']}"
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return schema_result, sg

    def _stage_intent_route(
        self,
        question: str,
        retrieval_context: RetrievalContext,
        semantic_contract,
        trace: PipelineTrace,
    ) -> IntentRouteResult:
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="intent_route",
            inputs={"question": question},
        )
        route = self.intent_router.route(question, retrieval_context)
        # Semantic contract may override a normal query route, but never weakens
        # an explicit diagnosis/unsupported boundary from the capability router.
        if (
            route.intent not in {"diagnosis", "unsupported"}
            and semantic_contract.intent != route.intent
            and semantic_contract.intent != "nl2sql"
        ):
            route = IntentRouteResult(
                intent=semantic_contract.intent,
                confidence=0.95,
                reason=semantic_contract.reject_reason or "semantic override",
                evidence=semantic_contract.required_fields + semantic_contract.metrics,
                candidates=route.candidates,
                score_breakdown=route.score_breakdown,
                workflow="semantic_boundary",
                llm_used=route.llm_used,
                llm_error=route.llm_error,
            )
        elif (
            route.intent == "nl2sql"
            and route.is_ambiguous
            and semantic_contract.intent == "nl2sql"
            and semantic_contract.template_id
        ):
            route = IntentRouteResult(
                intent="nl2sql",
                confidence=max(route.confidence, 0.75),
                reason="结构化语义契约已明确匹配模板，解除低置信路由拦截",
                evidence=semantic_contract.required_fields + semantic_contract.metrics,
                candidates=route.candidates,
                score_breakdown=route.score_breakdown,
                is_ambiguous=False,
                query_shape=route.query_shape or semantic_contract.output.shape,
                workflow=route.workflow,
                llm_used=route.llm_used,
                llm_error=route.llm_error,
            )
        stage.outputs = {
            "intent": route.intent,
            "confidence": route.confidence,
            "candidates": route.candidates,
            "score_breakdown": route.score_breakdown,
            "is_ambiguous": route.is_ambiguous,
            "query_shape": route.query_shape,
            "workflow": route.workflow,
            "llm_used": route.llm_used,
            "llm_error": route.llm_error,
        }
        stage.summary = (
            f"intent={route.intent} workflow={route.workflow} "
            f"ambiguous={route.is_ambiguous}"
        )
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return route

    def _stage_query_plan(
        self,
        question: str,
        retrieval_context: RetrievalContext,
        schema_graph: SchemaGraph,
        semantic_contract,
        trace: PipelineTrace,
        conversation_context: Any | None = None,
    ) -> QueryPlan:
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="query_plan",
            inputs={"question": question},
        )
        plan = self.planner.plan(
            question,
            retrieval_context=retrieval_context,
            schema_graph=schema_graph,
            semantic_contract=semantic_contract,
            conversation_context=(
                conversation_context.to_prompt_context()
                if conversation_context and hasattr(conversation_context, "to_prompt_context")
                else ""
            ),
        )
        stage.outputs = {
            "intent": plan.intent,
            "template_id": plan.template_id,
            "sql_strategy": plan.sql_strategy,
            "metrics": [m.canonical for m in plan.metrics],
            "llm_adopted": plan.llm_adopted,
            "llm_model": plan.llm_model,
        }
        stage.summary = f"strategy={plan.sql_strategy} metrics={stage.outputs['metrics']}"
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return plan

    def _stage_template_sql(
        self,
        query_plan: QueryPlan,
        schema_graph: SchemaGraph,
        trace: PipelineTrace,
    ) -> str:
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="template_sql",
            inputs={"template_id": query_plan.template_id},
        )
        sql = self.generator.generate(query_plan)
        # Apply static repair to template SQL
        repair = self.sql_repairer.repair(
            sql=sql,
            semantic_contract=query_plan.semantic_contract,
            schema_graph=schema_graph,
            errors=[],
        )
        if repair.repaired:
            safety = self._validate_sql(
                repair.sql, schema_graph, query_plan.semantic_contract,
            )
            if safety.passed:
                sql = repair.sql
                stage.outputs["repair"] = True
                stage.outputs["fixes"] = repair.fixes
        stage.outputs["length"] = len(sql)
        stage.summary = f"template={query_plan.template_id} length={len(sql)}"
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return sql

    def _stage_llm_sql(
        self,
        query_plan: QueryPlan,
        schema_graph: SchemaGraph,
        trace: PipelineTrace,
        conversation_context: Any | None = None,
    ) -> tuple[str, LlmSqlValidation, LlmSqlResultModel]:
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="llm_sql",
            inputs={
                "llm_enabled": self.llm_sql_generator.enabled,
                "model": self.llm_sql_generator.model,
            },
        )
        result = self.llm_sql_generator.generate(
            cot_steps=query_plan.query_plan_cot,
            schema_graph=schema_graph,
            question=query_plan.original_question,
            semantic_contract=query_plan.semantic_contract,
            conversation_context=(
                conversation_context.to_prompt_context()
                if conversation_context and hasattr(conversation_context, "to_prompt_context")
                else ""
            ),
        )
        validation = LlmSqlValidation()
        if result.generated:
            safety = self._validate_sql(
                result.sql, schema_graph, query_plan.semantic_contract,
            )
            if not safety.passed:
                repair = self.sql_repairer.repair(
                    sql=result.sql,
                    semantic_contract=query_plan.semantic_contract,
                    schema_graph=schema_graph,
                    errors=safety.errors,
                )
                if repair.repaired:
                    repaired_safety = self._validate_sql(
                        repair.sql, schema_graph, query_plan.semantic_contract,
                    )
                    if repaired_safety.passed:
                        result.sql = repair.sql
                        safety = repaired_safety
                    else:
                        safety.errors.extend(
                            f"repair_failed:{e}" for e in repaired_safety.errors
                        )
            validation = LlmSqlValidation(
                passed=safety.passed,
                errors=safety.errors,
                warnings=safety.warnings,
                used_tables=safety.used_tables,
                used_fields=safety.used_fields,
            )
            stage.outputs = {
                "generated": True,
                "gate_passed": validation.passed,
                "length": len(result.sql),
                "model": self.llm_sql_generator.model,
            }
            stage.summary = f"generated={result.generated} gate_passed={validation.passed}"
        else:
            stage.outputs = {"generated": False, "error": result.error}
            stage.summary = f"generated=False error={result.error}"
            stage.status = "warning"

        if validation.errors:
            stage.errors = list(validation.errors)

        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return result.sql, validation, self._to_result_model(result)

    def _stage_sql_selection(
        self,
        template_sql: str,
        llm_sql: str,
        llm_sql_validation: LlmSqlValidation,
        llm_sql_detail: LlmSqlResultModel,
        trace: PipelineTrace,
    ) -> tuple[str, str, str]:
        t0 = _now_ms()
        adopt_llm = bool(llm_sql and llm_sql_validation.passed)
        sql_source = "llm" if adopt_llm else "template"
        final_sql = llm_sql if adopt_llm else template_sql
        not_adopted_reason = (
            ""
            if adopt_llm
            else self._llm_sql_not_adopted_reason(
                llm_sql=llm_sql,
                llm_sql_validation=llm_sql_validation,
                llm_sql_detail=llm_sql_detail,
            )
        )

        outputs: dict[str, Any] = {"sql_source": sql_source, "length": len(final_sql)}
        if not_adopted_reason:
            outputs["not_adopted_reason"] = not_adopted_reason

        stage = PipelineStageLog(
            name="sql_selection",
            inputs={"adopt_llm": adopt_llm},
            outputs=outputs,
            summary=(
                f"source={sql_source}"
                if not not_adopted_reason
                else f"source={sql_source} reason={not_adopted_reason}"
            ),
        )
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return final_sql, sql_source, not_adopted_reason

    def _llm_sql_not_adopted_reason(
        self,
        *,
        llm_sql: str,
        llm_sql_validation: LlmSqlValidation,
        llm_sql_detail: LlmSqlResultModel,
    ) -> str:
        if llm_sql and llm_sql_validation.passed:
            return ""
        if llm_sql_validation.errors:
            return "llm_sql_validation_failed:" + ";".join(llm_sql_validation.errors[:3])
        if llm_sql_detail.error:
            return llm_sql_detail.error
        if llm_sql:
            return "llm_sql_validation_failed"
        return "llm_sql_not_generated"

    def _stage_sql_generation(
        self,
        final_sql: str,
        sql_source: str,
        template_sql: str,
        llm_sql: str,
        trace: PipelineTrace,
    ) -> None:
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="sql_generation",
            inputs={
                "sql_source": sql_source,
                "has_template_sql": bool(template_sql),
                "has_llm_sql": bool(llm_sql),
            },
            outputs={
                "final_length": len(final_sql),
                "template_length": len(template_sql),
                "llm_length": len(llm_sql),
            },
            summary=f"source={sql_source} length={len(final_sql)}",
        )
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)

    def _stage_sql_safety_gate(
        self,
        sql: str,
        schema_graph: SchemaGraph,
        semantic_contract: SemanticContract,
        trace: PipelineTrace,
    ) -> SqlSafetyResult:
        t0 = _now_ms()
        stage = PipelineStageLog(name="sql_safety_gate")
        result = self._validate_sql(sql, schema_graph, semantic_contract)
        stage.outputs = {
            "passed": result.passed,
            "error_count": len(result.errors),
            "warning_count": len(result.warnings),
            "used_tables": result.used_tables,
            "used_fields": result.used_fields,
        }
        if not result.passed:
            stage.status = "warning"
            stage.errors = list(result.errors)
        stage.summary = f"passed={result.passed} errors={len(result.errors)}"
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return result

    def _stage_gate_repair(
        self,
        *,
        final_sql: str,
        sql_source: str,
        template_sql: str,
        query_plan: QueryPlan,
        schema_graph: SchemaGraph,
        safety_result: SqlSafetyResult,
        trace: PipelineTrace,
    ) -> tuple[str, str, SqlSafetyResult, dict[str, Any]]:
        """Repair or fall back before an unsafe candidate reaches an executor."""
        t0 = _now_ms()
        stage = PipelineStageLog(name="gate_repair")
        payload: dict[str, Any] = {
            "attempted": False,
            "initial_gate_passed": safety_result.passed,
            "initial_gate_errors": list(safety_result.errors),
            "repair_adopted": False,
            "fallback_used": False,
            "final_sql_source": sql_source,
        }
        if safety_result.passed:
            payload["reason"] = "initial_gate_passed"
            stage.outputs = payload
            stage.status = "skipped"
            stage.summary = "skipped: initial gate passed"
            stage.latency_ms = _now_ms() - t0
            trace.add_stage(stage)
            return final_sql, sql_source, safety_result, payload

        payload["attempted"] = True
        repair = self.sql_repairer.repair(
            sql=final_sql,
            semantic_contract=query_plan.semantic_contract,
            schema_graph=schema_graph,
            errors=safety_result.errors,
        )
        payload["static_repair"] = {
            "repaired": repair.repaired,
            "fixes": repair.fixes,
        }
        if repair.repaired:
            repaired_safety = self._validate_sql(
                repair.sql, schema_graph, query_plan.semantic_contract,
            )
            payload["repaired_gate"] = {
                "passed": repaired_safety.passed,
                "errors": list(repaired_safety.errors),
            }
            if repaired_safety.passed:
                repaired_source = f"{sql_source}_gate_repaired"
                payload.update(
                    repair_adopted=True,
                    final_sql_source=repaired_source,
                    final_gate_passed=True,
                )
                stage.outputs = payload
                stage.summary = f"adopted static repair: {repair.fixes}"
                stage.latency_ms = _now_ms() - t0
                trace.add_stage(stage)
                return repair.sql, repaired_source, repaired_safety, payload

        if sql_source != "template" and template_sql.strip() != final_sql.strip():
            template_safety = self._validate_sql(
                template_sql, schema_graph, query_plan.semantic_contract,
            )
            payload["template_gate"] = {
                "passed": template_safety.passed,
                "errors": list(template_safety.errors),
            }
            if template_safety.passed:
                payload.update(
                    fallback_used=True,
                    final_sql_source="template_gate_fallback",
                    final_gate_passed=True,
                )
                stage.outputs = payload
                stage.summary = "adopted template fallback after gate failure"
                stage.latency_ms = _now_ms() - t0
                trace.add_stage(stage)
                return template_sql, "template_gate_fallback", template_safety, payload

        payload.update(
            final_gate_passed=False,
            execution_decision="blocked_by_safety_gate",
        )
        stage.outputs = payload
        stage.status = "warning"
        stage.errors = list(safety_result.errors)
        stage.summary = "gate repair unavailable; execution blocked"
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return final_sql, sql_source, safety_result, payload

    def _stage_sql_execution(
        self,
        sql: str,
        safety_result: SqlSafetyResult,
        trace: PipelineTrace,
        *,
        database: str = "soyoung_dw",
    ) -> SqlExecutionResult:
        t0 = _now_ms()
        stage = PipelineStageLog(
            name="execution",
            inputs={
                "database": database,
                "mode": self.executor.mode,
                "enabled": self.executor.enabled,
                "gate_passed": safety_result.passed,
                "mcp_router_enabled": True,
                "mcp_tool": "execute_sql",
            },
        )
        if safety_result.passed:
            result = self._execute_sql(
                sql,
                database=database,
                safety_result=safety_result,
            )
            decision = "allowed"
        else:
            result = self._blocked_execution_result(
                sql=sql,
                database=database,
                safety_errors=safety_result.errors,
            )
            decision = "blocked_by_safety_gate"
        stage.outputs = {
            "decision": decision,
            "gate_errors": list(safety_result.errors),
            "enabled": result.enabled,
            "mode": result.mode,
            "status": result.status,
            "dry_run": result.dry_run,
            "columns": result.columns,
            "row_count": result.row_count,
            "sample_row_count": len(result.sample_rows),
            "mcp_database": database,
            "mcp_tool": "execute_sql",
            "mcp_executor_mode": result.mode,
        }
        if result.error:
            stage.errors.append(result.error)
        if result.status in {"skipped", "blocked"}:
            stage.status = "skipped"
        elif result.status != "success":
            stage.status = "warning" if result.dry_run else "error"

        stage.summary = (
            f"mode={result.mode} status={result.status} dry_run={result.dry_run} "
            f"cols={len(result.columns)} rows={result.row_count}"
        )
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return result

    def _stage_result_validation(
        self,
        sql: str,
        query_plan: QueryPlan,
        execution_result: SqlExecutionResult,
        trace: PipelineTrace,
    ) -> ResultValidationResult:
        t0 = _now_ms()
        stage = PipelineStageLog(name="result_validation")
        result = self.result_validator.validate(
            sql=sql,
            query_plan=query_plan,
            execution_result=execution_result,
        )
        stage.outputs = {
            "passed": result.passed,
            "status": result.status,
            "error_count": len(result.errors),
            "warning_count": len(result.warnings),
            "expected_columns": result.expected_columns,
            "actual_columns": result.actual_columns,
        }
        if result.status == "skipped":
            stage.status = "skipped"
        elif not result.passed:
            stage.status = "warning"
            stage.errors = list(result.errors)
        stage.summary = f"status={result.status} passed={result.passed}"
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return result

    def _stage_repair_attempt(
        self,
        *,
        final_sql: str,
        sql_source: str,
        template_sql: str,
        query_plan: QueryPlan,
        schema_graph: SchemaGraph,
        safety_result: SqlSafetyResult,
        execution_result: SqlExecutionResult,
        result_validation: ResultValidationResult,
        trace: PipelineTrace,
    ) -> tuple[str, str, SqlExecutionResult, ResultValidationResult, dict[str, Any]]:
        t0 = _now_ms()
        stage = PipelineStageLog(name="repair_attempt")
        safety_errors = [] if safety_result.passed else list(safety_result.errors)

        # Default disabled mode should stay quiet: no execution feedback exists.
        if result_validation.status == "skipped" and sql_source == "template":
            payload = {
                "attempted": False,
                "reason": "execution_skipped",
                "advice": {"needed": False, "reason": "execution_skipped"},
            }
            stage.outputs = payload
            stage.status = "skipped"
            stage.summary = "skipped: execution disabled"
            stage.latency_ms = _now_ms() - t0
            trace.add_stage(stage)
            return final_sql, sql_source, execution_result, result_validation, payload

        advice = self.repair_policy.advise(
            execution_result=execution_result,
            result_validation=result_validation,
            safety_errors=safety_errors,
            sql_source=sql_source,
        )
        payload: dict[str, Any] = {
            "attempted": False,
            "advice": advice.to_dict(),
            "repair_adopted": False,
            "fallback_used": False,
            "final_sql_source": sql_source,
        }
        if not advice.needed:
            stage.outputs = payload
            stage.summary = "no repair needed"
            stage.latency_ms = _now_ms() - t0
            trace.add_stage(stage)
            return final_sql, sql_source, execution_result, result_validation, payload

        payload["attempted"] = True
        strategy = advice.repair_strategy
        payload["repair_strategy"] = strategy
        payload["repair_steps"] = list(advice.repair_steps)
        payload["eval_backfill"] = self._record_eval_backfill(
            original_question=trace.original_question or trace.question,
            resolved_question=trace.resolved_question or trace.question,
            query_plan=query_plan,
            advice=advice,
            sql=final_sql,
            sql_source=sql_source,
        )

        if strategy == RepairStrategy.KEEP_CURRENT_WITH_REFLECTION.value:
            payload["final_sql_source"] = sql_source
            stage.outputs = payload
            stage.status = "warning"
            stage.errors = result_validation.errors + safety_errors
            stage.summary = "kept current SQL with reflection findings"
            stage.latency_ms = _now_ms() - t0
            trace.add_stage(stage)
            return final_sql, sql_source, execution_result, result_validation, payload

        if strategy == RepairStrategy.TEMPLATE_FALLBACK.value:
            fallback = self._try_template_fallback(
                template_sql=template_sql,
                current_sql=final_sql,
                current_sql_source=sql_source,
                query_plan=query_plan,
                schema_graph=schema_graph,
                payload=payload,
            )
            if fallback is not None:
                (
                    fallback_sql,
                    fallback_source,
                    fallback_execution,
                    fallback_validation,
                ) = fallback
                stage.outputs = payload
                stage.status = "warning"
                stage.summary = "fallback to template SQL by reflection strategy"
                stage.latency_ms = _now_ms() - t0
                trace.add_stage(stage)
                return (
                    fallback_sql,
                    fallback_source,
                    fallback_execution,
                    fallback_validation,
                    payload,
            )

            payload["fallback_unavailable"] = True

        if strategy == RepairStrategy.SEMANTIC_REBUILD_THEN_TEMPLATE_FALLBACK.value:
            rebuild = self.semantic_rebuilder.rebuild(
                query_plan=query_plan,
                current_sql=final_sql,
            )
            payload["semantic_rebuild"] = rebuild.to_dict()
            if rebuild.rebuilt:
                rebuilt_safety = self._validate_sql(
                    rebuild.sql, schema_graph, query_plan.semantic_contract,
                )
                payload["rebuilt_safety"] = {
                    "passed": rebuilt_safety.passed,
                    "errors": rebuilt_safety.errors,
                }
                if rebuilt_safety.passed:
                    rebuilt_execution = self._execute_sql(
                        rebuild.sql,
                        schema_graph=schema_graph,
                        semantic_contract=query_plan.semantic_contract,
                        database=self._query_plan_database(query_plan),
                    )
                    rebuilt_validation = self.result_validator.validate(
                        sql=rebuild.sql,
                        query_plan=query_plan,
                        execution_result=rebuilt_execution,
                    )
                    payload["rebuilt_result_validation"] = rebuilt_validation.to_dict()
                    if rebuilt_validation.passed:
                        payload["repair_adopted"] = True
                        rebuilt_source = f"{sql_source}_semantic_rebuilt"
                        payload["final_sql_source"] = rebuilt_source
                        stage.outputs = payload
                        stage.summary = f"adopted semantic rebuild: {rebuild.template_id}"
                        stage.latency_ms = _now_ms() - t0
                        trace.add_stage(stage)
                        return (
                            rebuild.sql,
                            rebuilt_source,
                            rebuilt_execution,
                            rebuilt_validation,
                            payload,
                        )

        repair = self.sql_repairer.repair(
            sql=final_sql,
            semantic_contract=query_plan.semantic_contract,
            schema_graph=schema_graph,
            errors=safety_errors + result_validation.errors + ([execution_result.error] if execution_result.error else []),
        )
        payload["static_repair"] = {
            "repaired": repair.repaired,
            "fixes": repair.fixes,
        }

        if repair.repaired:
            repaired_safety = self._validate_sql(
                repair.sql, schema_graph, query_plan.semantic_contract,
            )
            payload["repaired_safety"] = {
                "passed": repaired_safety.passed,
                "errors": repaired_safety.errors,
            }
            if repaired_safety.passed:
                repaired_execution = self._execute_sql(
                    repair.sql,
                    schema_graph=schema_graph,
                    semantic_contract=query_plan.semantic_contract,
                    database=self._query_plan_database(query_plan),
                )
                repaired_validation = self.result_validator.validate(
                    sql=repair.sql,
                    query_plan=query_plan,
                    execution_result=repaired_execution,
                )
                payload["repaired_result_validation"] = repaired_validation.to_dict()
                if repaired_validation.passed:
                    payload["repair_adopted"] = True
                    repaired_source = f"{sql_source}_repaired"
                    payload["final_sql_source"] = repaired_source
                    stage.outputs = payload
                    stage.summary = f"adopted static repair: {repair.fixes}"
                    stage.latency_ms = _now_ms() - t0
                    trace.add_stage(stage)
                    return repair.sql, repaired_source, repaired_execution, repaired_validation, payload

        if advice.fallback_to_template:
            fallback = self._try_template_fallback(
                template_sql=template_sql,
                current_sql=final_sql,
                current_sql_source=sql_source,
                query_plan=query_plan,
                schema_graph=schema_graph,
                payload=payload,
            )
            if fallback is not None:
                (
                    fallback_sql,
                    fallback_source,
                    fallback_execution,
                    fallback_validation,
                ) = fallback
                stage.outputs = payload
                stage.status = "warning"
                stage.summary = "fallback to template SQL after repair failed"
                stage.latency_ms = _now_ms() - t0
                trace.add_stage(stage)
                return (
                    fallback_sql,
                    fallback_source,
                    fallback_execution,
                    fallback_validation,
                    payload,
                )
            payload["fallback_unavailable"] = True

        payload["final_sql_source"] = sql_source
        stage.outputs = payload
        stage.status = "warning"
        stage.errors = result_validation.errors + safety_errors
        stage.summary = "repair unavailable; keep current SQL"
        stage.latency_ms = _now_ms() - t0
        trace.add_stage(stage)
        return final_sql, sql_source, execution_result, result_validation, payload

    def _record_eval_backfill(
        self,
        *,
        original_question: str,
        resolved_question: str,
        query_plan: QueryPlan,
        advice: Any,
        sql: str,
        sql_source: str,
    ) -> dict[str, Any]:
        try:
            return self.eval_backfill_writer.record(
                original_question=original_question,
                resolved_question=resolved_question,
                query_plan=query_plan,
                advice=advice,
                sql=sql,
                sql_source=sql_source,
            ).to_dict()
        except Exception as exc:
            return {
                "enabled": getattr(self.eval_backfill_writer, "enabled", False),
                "written": False,
                "path": str(getattr(self.eval_backfill_writer, "path", "")),
                "reason": f"write_failed:{exc}",
            }

    def _try_template_fallback(
        self,
        *,
        template_sql: str,
        current_sql: str,
        current_sql_source: str,
        query_plan: QueryPlan,
        schema_graph: SchemaGraph,
        payload: dict[str, Any],
    ) -> tuple[str, str, SqlExecutionResult, ResultValidationResult] | None:
        if not template_sql:
            return None
        if current_sql_source == "template" and template_sql.strip() == current_sql.strip():
            return None

        template_safety = self._validate_sql(
            template_sql, schema_graph, query_plan.semantic_contract,
        )
        payload["fallback_gate"] = {
            "passed": template_safety.passed,
            "errors": list(template_safety.errors),
        }
        if not template_safety.passed:
            return None

        fallback_execution = self._execute_sql(
            template_sql,
            database=self._query_plan_database(query_plan),
            safety_result=template_safety,
        )
        fallback_validation = self.result_validator.validate(
            sql=template_sql,
            query_plan=query_plan,
            execution_result=fallback_execution,
        )
        payload["fallback_used"] = True
        payload["fallback_result_validation"] = fallback_validation.to_dict()
        payload["final_sql_source"] = "template_fallback"
        return template_sql, "template_fallback", fallback_execution, fallback_validation

    def _execute_sql(
        self,
        sql: str,
        *,
        database: str = "soyoung_dw",
        schema_graph: SchemaGraph | None = None,
        safety_result: SqlSafetyResult | None = None,
        semantic_contract: SemanticContract | None = None,
    ) -> SqlExecutionResult:
        if safety_result is None:
            if schema_graph is None:
                raise ValueError("schema_graph is required when safety_result is not provided")
            safety_result = self._validate_sql(sql, schema_graph, semantic_contract)
        if not safety_result.passed:
            return self._blocked_execution_result(
                sql=sql,
                database=database,
                safety_errors=safety_result.errors,
            )

        self._ensure_default_mcp_executor_registered(database)
        request = MCPExecutionRequest(
            sql=sql,
            database=database,
            mode=self.executor.mode,
            timeout_seconds=settings.execution_timeout_seconds,
            max_rows=settings.execution_max_rows,
        )
        return self.mcp_router.execute(request)

    def _validate_sql(
        self,
        sql: str,
        schema_graph: SchemaGraph,
        semantic_contract: SemanticContract | None,
    ) -> SqlSafetyResult:
        """Keep test/custom gates compatible while the Contract API rolls out."""
        try:
            return self.sql_safety_gate.validate(
                sql,
                schema_graph,
                semantic_contract=semantic_contract,
            )
        except TypeError as exc:
            if "semantic_contract" not in str(exc):
                raise
            return self.sql_safety_gate.validate(sql, schema_graph)

    def _blocked_execution_result(
        self,
        *,
        sql: str,
        database: str,
        safety_errors: list[str],
    ) -> SqlExecutionResult:
        detail = ";".join(safety_errors[:5]) or "gate_failed"
        return SqlExecutionResult(
            enabled=False,
            mode=self.executor.mode,
            status="blocked",
            database=database,
            sql=sql,
            error=f"execution_blocked_by_safety_gate:{detail}",
            dry_run=True,
        )

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _query_plan_database(self, query_plan: QueryPlan) -> str:
        if query_plan.query_plan_cot:
            database = query_plan.query_plan_cot[0].database.strip()
            if database:
                return database
        return settings.odps_project_name or "soyoung_dw"

    def _ensure_default_mcp_executor_registered(self, database: str) -> None:
        default_database = settings.odps_project_name or "soyoung_dw"
        if database == default_database:
            self.mcp_router.register_executor(database, self.executor)

    def _save_memory_state(
        self,
        *,
        session_id: str,
        original_question: str,
        resolved_question: str,
        query_plan: QueryPlan,
        final_sql: str,
        use_memory: bool,
    ) -> None:
        if not session_id or not use_memory or not query_plan:
            return
        state = ConversationState(
            session_id=session_id,
            last_question=original_question,
            last_resolved_question=resolved_question,
            time_range=query_plan.time_range,
            metrics=[metric.canonical for metric in query_plan.metrics],
            dimensions=[dimension.field for dimension in query_plan.dimensions],
            filters=list(query_plan.filters),
            top_n=self._extract_query_plan_top_n(query_plan, final_sql),
            template_id=query_plan.template_id,
            last_sql=final_sql,
        )
        self.memory_store.save(state)

    def _extract_query_plan_top_n(
        self,
        query_plan: QueryPlan,
        sql: str,
    ) -> int | None:
        for step in query_plan.query_plan_cot:
            if step.query_semantics and step.query_semantics.top_n:
                return step.query_semantics.top_n
        import re

        match = re.search(r"\bLIMIT\s+(\d+)", sql, re.IGNORECASE)
        if match:
            return int(match.group(1))
        return None

    def _to_result_model(self, result: LLMSqlResult) -> LlmSqlResultModel:
        return LlmSqlResultModel(
            sql=result.sql,
            used_tables=result.used_tables,
            used_fields=result.used_fields,
            explanation=result.explanation,
            generated=result.generated,
            error=result.error,
        )
