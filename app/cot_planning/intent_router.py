from dataclasses import dataclass, field
from typing import Any

from app.knowledge_indexer.retrieval_context import RetrievalContext
from app.llm.local_client import LocalLLMClient


@dataclass(frozen=True)
class IntentRouteResult:
    intent: str
    confidence: float
    reason: str
    evidence: list[str] = field(default_factory=list)
    candidates: dict[str, float] = field(default_factory=dict)
    score_breakdown: dict[str, dict[str, float]] = field(default_factory=dict)
    is_ambiguous: bool = False
    query_shape: str = ""
    workflow: str = ""
    llm_used: bool = False
    llm_error: str = ""


class IntentRouter:
    """Evidence-driven router with an LLM fallback for genuinely ambiguous input.

    Rules remain the deterministic first line. The optional LLM is never used
    for explicit unsupported or diagnosis boundaries, and only resolves close
    deterministic candidates.
    """

    _CALIBER_WORDS = (
        "口径", "区别", "差别", "有什么不同", "什么区别", "定义", "分母", "分子",
        "怎么算", "怎么计算", "怎么看", "如何算", "如何计算", "如何看", "应该优先使用",
    )
    _METRIC_WORDS = (
        "核销", "支付", "gmv", "收入", "客单价", "人数", "人次", "渗透率", "占比", "0元", "品项",
    )
    _SCHEMA_WORDS = ("哪个字段", "哪些字段", "用什么字段", "字段", "schema", "表")
    _SCHEMA_EXPLAIN_WORDS = ("是什么", "应该用", "怎么匹配", "解释")
    _STRONG_SCHEMA_WORDS = ("用哪个字段", "哪个字段", "哪些字段", "哪里取")
    _QUERY_WORDS = (
        "昨天", "今日", "今天", "本周", "上周", "本月", "近", "最近", "top", "前",
        "多少", "汇总", "总计", "排名", "排行", "趋势", "同比", "环比", "按", "各",
    )
    _BUSINESS_WORDS = (
        "核销", "支付", "待核销", "收入", "gmv", "客单价", "门店", "品项", "新客", "老客",
        "渠道", "升单", "渗透率", "到店", "复购", "成交", "消耗",
    )
    _DIAGNOSIS_WORDS = (
        "为什么", "原因", "下降", "上涨", "有问题", "诊断", "归因", "异常", "帮我分析", "分析哪个",
    )
    _UNSUPPORTED_WORDS = (
        "天气", "满意度", "股价", "抖音热榜", "股票", "电影", "外卖", "快递", "机票", "酒店",
        "预测", "预估", "下个月",
    )
    _ALLOWED_INTENTS = {
        "caliber_explain", "schema_explain", "nl2sql", "diagnosis", "unsupported", "unknown",
    }
    _ALLOWED_QUERY_SHAPES = {"aggregate", "breakdown", "ranking", "trend", "comparison"}

    def __init__(
        self,
        *,
        enabled: bool = False,
        model: str = "",
        timeout_seconds: int = 30,
        client: LocalLLMClient | None = None,
    ) -> None:
        self.llm_enabled = enabled
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.client = client

    def route(self, question: str, retrieval_context: RetrievalContext) -> IntentRouteResult:
        normalized = question.lower().strip()
        field_names = retrieval_context.top_field_names(limit=8)
        metric_ids = retrieval_context.top_metric_ids(limit=5)
        example_ids = retrieval_context.top_example_ids(limit=3)

        if self._contains_any(normalized, self._UNSUPPORTED_WORDS):
            return self._fixed_route(
                intent="unsupported",
                confidence=1.0,
                reason="问题超出当前连锁经管数据问答的支持范围",
                workflow="reject",
            )

        if self._contains_any(normalized, self._DIAGNOSIS_WORDS):
            return self._fixed_route(
                intent="diagnosis",
                confidence=0.98,
                reason="问题要求原因诊断或归因，当前版本尚未开放诊断工作流",
                workflow="diagnosis_boundary",
            )

        candidates, breakdown = self._candidate_scores(normalized, retrieval_context)
        ordered = sorted(candidates.items(), key=lambda item: item[1], reverse=True)
        intent, confidence = ordered[0]
        runner_up_score = ordered[1][1]
        margin = confidence - runner_up_score
        is_ambiguous = confidence < 0.55 or margin < 0.15
        query_shape = self._query_shape(normalized) if intent == "nl2sql" else ""
        evidence = self._evidence_for(intent, field_names, metric_ids, example_ids)
        route = IntentRouteResult(
            intent=intent,
            confidence=round(confidence, 2),
            reason=self._reason_for(intent, is_ambiguous),
            evidence=evidence,
            candidates={name: round(score, 2) for name, score in candidates.items()},
            score_breakdown=breakdown,
            is_ambiguous=is_ambiguous,
            query_shape=query_shape,
            workflow=self._workflow_for(intent),
        )
        return self._resolve_ambiguous_with_llm(question, route)

    def _fixed_route(
        self,
        *,
        intent: str,
        confidence: float,
        reason: str,
        workflow: str,
    ) -> IntentRouteResult:
        return IntentRouteResult(
            intent=intent,
            confidence=confidence,
            reason=reason,
            candidates={intent: confidence},
            score_breakdown={intent: {"explicit_boundary": confidence}},
            workflow=workflow,
        )

    def _candidate_scores(
        self,
        question: str,
        retrieval_context: RetrievalContext,
    ) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
        has_metric_word = self._contains_any(question, self._METRIC_WORDS)
        has_business_word = self._contains_any(question, self._BUSINESS_WORDS)
        has_caliber_word = self._contains_any(question, self._CALIBER_WORDS)
        has_schema_word = self._contains_any(question, self._SCHEMA_WORDS)
        has_schema_explain_word = self._contains_any(question, self._SCHEMA_EXPLAIN_WORDS)
        has_strong_schema_word = self._contains_any(question, self._STRONG_SCHEMA_WORDS)
        query_word_count = self._match_count(question, self._QUERY_WORDS)
        has_metric_evidence = bool(retrieval_context.top_metric_ids(limit=1))
        has_field_evidence = bool(retrieval_context.top_field_names(limit=1))
        has_example_evidence = bool(retrieval_context.top_example_ids(limit=1))

        caliber = {
            "caliber_keyword": 0.45 if has_caliber_word else 0.0,
            "metric_keyword": 0.25 if has_metric_word else 0.0,
            "metric_evidence": 0.10 if has_metric_evidence else 0.0,
            "query_conflict": -0.10 if query_word_count else 0.0,
        }
        schema = {
            "strong_schema_phrase": 0.65 if has_strong_schema_word else 0.0,
            "schema_keyword": 0.20 if has_schema_word else 0.0,
            "explain_keyword": 0.25 if has_schema_explain_word else 0.0,
            "field_evidence": 0.15 if has_field_evidence else 0.0,
            "query_conflict": -0.10 if query_word_count else 0.0,
        }
        nl2sql = {
            "business_or_metric_keyword": 0.40 if (has_business_word or has_metric_word) else 0.0,
            "query_structure": min(0.25, query_word_count * 0.08),
            "metric_or_example_evidence": 0.25 if (has_metric_evidence or has_example_evidence) else 0.0,
            "caliber_conflict": -0.15 if has_caliber_word else 0.0,
            "schema_conflict": -0.15 if has_strong_schema_word else 0.0,
        }
        unknown = {
            "no_business_or_retrieval_evidence": (
                0.85
                if not has_business_word and not retrieval_context.has_meaningful_evidence()
                else 0.05
            ),
        }
        breakdown = {
            "caliber_explain": caliber,
            "schema_explain": schema,
            "nl2sql": nl2sql,
            "unknown": unknown,
        }
        scores = {
            intent: self._bounded_score(parts.values())
            for intent, parts in breakdown.items()
        }
        return scores, breakdown

    def _resolve_ambiguous_with_llm(
        self,
        question: str,
        route: IntentRouteResult,
    ) -> IntentRouteResult:
        if not route.is_ambiguous or not self.llm_enabled or not self.client or not self.model:
            return route

        messages = [
            {
                "role": "system",
                "content": (
                    "你是 Chain-AskData 的意图路由裁决器。只在规则候选接近时选择最合适的后续工作流。"
                    "只返回 JSON：intent 只能是 caliber_explain、schema_explain、nl2sql、diagnosis、unsupported、unknown；"
                    "query_shape 只能是 aggregate、breakdown、ranking、trend、comparison 或空字符串；"
                    "confidence 只能是 high、medium、low；reason 用一句中文说明。"
                    "口径/定义问题选 caliber_explain，字段/表映射问题选 schema_explain，明确取数选 nl2sql，"
                    "原因/归因/异常分析选 diagnosis，无关领域选 unsupported。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"问题：{question}\n"
                    f"规则候选：{route.candidates}\n"
                    f"规则证据：{route.score_breakdown}"
                ),
            },
        ]
        try:
            response = self.client.chat_json(
                model=self.model,
                messages=messages,
                temperature=0,
                timeout_seconds=self.timeout_seconds,
            )
        except Exception as exc:
            return IntentRouteResult(
                **{**route.__dict__, "llm_used": True, "llm_error": str(exc)[:300]}
            )

        intent = str(response.get("intent", "")).strip()
        confidence_label = str(response.get("confidence", "low")).strip().lower()
        query_shape = str(response.get("query_shape", "")).strip()
        reason = str(response.get("reason", "LLM 未提供路由理由")).strip()
        if intent not in self._ALLOWED_INTENTS or confidence_label not in {"high", "medium", "low"}:
            return IntentRouteResult(
                **{**route.__dict__, "llm_used": True, "llm_error": "LLM 路由结果不符合白名单"}
            )
        if query_shape not in self._ALLOWED_QUERY_SHAPES:
            query_shape = ""

        llm_confidence = {"high": 0.85, "medium": 0.70, "low": 0.50}[confidence_label]
        return IntentRouteResult(
            intent=intent,
            confidence=llm_confidence,
            reason=f"LLM 模糊路由裁决：{reason}",
            evidence=route.evidence,
            candidates=route.candidates,
            score_breakdown=route.score_breakdown,
            is_ambiguous=confidence_label == "low",
            query_shape=query_shape or (route.query_shape if intent == "nl2sql" else ""),
            workflow=self._workflow_for(intent),
            llm_used=True,
        )

    def _evidence_for(
        self,
        intent: str,
        field_names: list[str],
        metric_ids: list[str],
        example_ids: list[str],
    ) -> list[str]:
        if intent == "schema_explain":
            return field_names
        if intent == "caliber_explain":
            return field_names + metric_ids
        if intent == "nl2sql":
            return metric_ids + example_ids
        return []

    @staticmethod
    def _reason_for(intent: str, is_ambiguous: bool) -> str:
        if is_ambiguous:
            return "规则候选分差不足，等待 LLM 裁决或向用户澄清"
        reasons = {
            "caliber_explain": "口径词与指标证据共同支持口径解释工作流",
            "schema_explain": "字段/Schema 解释词与字段证据共同支持字段解释工作流",
            "nl2sql": "业务指标、查询结构与检索证据共同支持取数工作流",
            "unknown": "未发现足够的业务或知识库证据，不能可靠选择工作流",
        }
        return reasons[intent]

    @staticmethod
    def _workflow_for(intent: str) -> str:
        return {
            "caliber_explain": "caliber_answer",
            "schema_explain": "schema_answer",
            "nl2sql": "semantic_contract_sql",
            "diagnosis": "diagnosis_boundary",
            "unsupported": "reject",
            "unknown": "clarify_or_reject",
        }[intent]

    def _query_shape(self, question: str) -> str:
        if self._contains_any(question, ("top", "前", "排行", "排名", "从高到低")):
            return "ranking"
        if self._contains_any(question, ("趋势", "每天", "按天", "按周", "走势")):
            return "trend"
        if self._contains_any(question, ("同比", "环比", "对比", "较", "相比")):
            return "comparison"
        if self._contains_any(question, ("新客", "老客", "门店", "渠道", "品项", "城市", "区域", "各")):
            return "breakdown"
        return "aggregate"

    @staticmethod
    def _contains_any(question: str, words: tuple[str, ...]) -> bool:
        return any(word in question for word in words)

    @staticmethod
    def _match_count(question: str, words: tuple[str, ...]) -> int:
        return sum(word in question for word in words)

    @staticmethod
    def _bounded_score(values: Any) -> float:
        return max(0.0, min(1.0, sum(values)))
