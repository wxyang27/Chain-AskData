"""Conversation-aware follow-up contextualization."""

from __future__ import annotations

from dataclasses import dataclass
import re

from app.core.config import settings
from app.llm.local_client import LocalLLMClient
from app.llm.prompts import build_followup_resolver_messages
from app.memory.objects import ConversationMemoryContext, MemoryMessage, MessageRole


AREA_TERMS = ("华北", "华东", "华南", "华中", "华西", "东北", "西北", "西南")
CITY_TERMS = (
    "北京",
    "北京市",
    "上海",
    "上海市",
    "广州",
    "广州市",
    "深圳",
    "深圳市",
    "天津",
    "天津市",
    "南京",
    "南京市",
    "杭州",
    "杭州市",
    "成都",
    "成都市",
    "重庆",
    "重庆市",
    "武汉",
    "武汉市",
    "西安",
    "西安市",
    "郑州",
    "郑州市",
    "长沙",
    "长沙市",
    "青岛",
    "青岛市",
    "苏州",
    "苏州市",
    "合肥",
    "合肥市",
    "宁波",
    "宁波市",
    "佛山",
    "佛山市",
    "东莞",
    "东莞市",
)
LOCATION_PATTERN = re.compile(
    r"(华北|华东|华南|华中|华西|东北|西北|西南|北京|北京市|上海|上海市|广州|广州市|深圳|深圳市|天津|天津市|南京|南京市|杭州|杭州市|成都|成都市|重庆|重庆市|武汉|武汉市|西安|西安市|郑州|郑州市|长沙|长沙市|青岛|青岛市|苏州|苏州市|合肥|合肥市|宁波|宁波市|佛山|佛山市|东莞|东莞市)(大区|地区|区域|城市)?"
)
TOP_N_PATTERN = re.compile(r"(?i)(top|前)\s*(\d+)")

TIME_GROUPS = (
    ("本月", ("本月", "这个月", "当月")),
    ("上月", ("上月", "上个月")),
    ("本周", ("本周", "这周", "本星期")),
    ("昨天", ("昨天", "昨日")),
    ("最近30天", ("最近30天", "近30天", "过去30天")),
    ("最近60天", ("最近60天", "近60天", "过去60天")),
    ("最近90天", ("最近90天", "近90天", "过去90天")),
)

METRIC_GROUPS = (
    ("支付GMV", ("支付GMV", "支付 GMV", "支付金额", "支付收入", "付款金额", "流水")),
    ("支付人数", ("支付人数", "付款人数", "下单人数")),
    ("支付订单数", ("支付订单数", "支付单量", "订单数", "下单数")),
    ("支付客单价", ("支付客单价", "付款客单价")),
    ("核销收入", ("核销收入", "消耗收入", "核销金额")),
    ("核销GMV", ("核销GMV", "核销 GMV", "消耗GMV")),
    ("核销人数", ("核销人数", "消耗人数")),
    ("核销人次", ("核销人次", "消耗人次")),
    ("核销订单数", ("核销订单数", "核销单量")),
    ("待核销金额", ("待核销金额", "未核销金额", "剩余金额")),
)

ITEM_GROUPS = (
    ("奇迹胶原", ("奇迹胶原",)),
    ("奇迹童颜", ("奇迹童颜",)),
    ("BBL HERO", ("BBL HERO", "bbl hero")),
    ("新一代热玛吉", ("新一代热玛吉",)),
    ("热玛吉", ("热玛吉",)),
)

CHANNEL_GROUPS = (
    ("私域", ("私域",)),
    ("公域", ("公域",)),
    ("老带新", ("老带新",)),
)

CUSTOMER_GROUPS = (
    ("新客", ("新客",)),
    ("老客", ("老客",)),
)

FOLLOW_UP_MARKERS = (
    "那",
    "那么",
    "换成",
    "改成",
    "再看",
    "继续看",
    "同样",
    "一样",
    "刚才",
    "刚刚",
    "这个",
    "这个数",
    "这个结果",
    "它",
)


@dataclass(frozen=True)
class FollowUpResolverConfig:
    enabled: bool = True
    llm_enabled: bool = settings.llm_enabled
    model: str = settings.llm_followup_model
    timeout_seconds: int = settings.llm_timeout_seconds
    confidence_threshold: float = 0.65
    max_context_chars: int = 4000


@dataclass(frozen=True)
class FollowUpResolveResult:
    original_question: str
    resolved_question: str
    used_memory: bool = False
    is_follow_up: bool = False
    reason: str = ""
    confidence: float = 0.0
    base_question: str = ""
    selected_message_id: int | None = None
    llm_used: bool = False


@dataclass(frozen=True)
class _BaseTurn:
    question: str
    message_id: int | None = None


class FollowUpResolver:
    """Resolve terse follow-ups into standalone questions before retrieval."""

    def __init__(
        self,
        config: FollowUpResolverConfig | None = None,
        client: LocalLLMClient | None = None,
    ) -> None:
        self.config = config or FollowUpResolverConfig()
        self.client = client or LocalLLMClient(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
        )

    def resolve(
        self,
        question: str,
        *,
        conversation_context: ConversationMemoryContext | None = None,
        enabled: bool = True,
    ) -> FollowUpResolveResult:
        original = question.strip()
        if not original:
            return FollowUpResolveResult(original, original, reason="empty_question")
        if not enabled or not self.config.enabled:
            return FollowUpResolveResult(original, original, reason="followup_disabled")

        short_term = getattr(conversation_context, "short_term", None)
        messages = getattr(short_term, "messages", []) or []
        base_turn = self._select_base_turn(original, messages)
        has_memory = bool(
            base_turn
            or getattr(short_term, "summary", None)
            or getattr(conversation_context, "long_term_hits", [])
        )
        if not base_turn:
            return FollowUpResolveResult(
                original,
                original,
                used_memory=has_memory,
                reason="no_base_question",
            )

        if self._is_standalone_question(original):
            return FollowUpResolveResult(
                original,
                original,
                used_memory=has_memory,
                reason="standalone_question",
                base_question=base_turn.question,
                selected_message_id=base_turn.message_id,
            )

        if not self._looks_like_follow_up(original):
            return FollowUpResolveResult(
                original,
                original,
                used_memory=has_memory,
                reason="not_follow_up",
                base_question=base_turn.question,
                selected_message_id=base_turn.message_id,
            )

        rewritten = self._rule_rewrite(base_turn.question, original)
        if rewritten and rewritten != original and rewritten != base_turn.question:
            return FollowUpResolveResult(
                original,
                rewritten,
                used_memory=True,
                is_follow_up=True,
                reason="rule_rewritten",
                confidence=0.82,
                base_question=base_turn.question,
                selected_message_id=base_turn.message_id,
            )

        llm_result = self._llm_rewrite(
            original,
            base_turn=base_turn,
            conversation_context=conversation_context,
        )
        if llm_result:
            return llm_result

        return FollowUpResolveResult(
            original,
            original,
            used_memory=has_memory,
            is_follow_up=True,
            reason="follow_up_unresolved",
            confidence=0.2,
            base_question=base_turn.question,
            selected_message_id=base_turn.message_id,
        )

    def _select_base_turn(
        self,
        question: str,
        messages: list[MemoryMessage],
    ) -> _BaseTurn | None:
        fallback_user: _BaseTurn | None = None
        for message in reversed(messages):
            content = (message.content or "").strip()
            if not content:
                continue
            if message.role == MessageRole.USER:
                if content == question:
                    continue
                if fallback_user is None:
                    fallback_user = _BaseTurn(content, message.id)
                continue
            if message.role != MessageRole.ASSISTANT:
                continue
            payload = message.payload or {}
            candidate = (
                str(payload.get("resolved_question") or "").strip()
                or str(payload.get("original_question") or "").strip()
            )
            if candidate:
                return _BaseTurn(candidate, message.id)
            extracted = self._extract_question_from_assistant_text(content)
            if extracted:
                return _BaseTurn(extracted, message.id)
        return fallback_user

    def _extract_question_from_assistant_text(self, content: str) -> str:
        first_line = content.splitlines()[0].strip() if content else ""
        marker = "你想查询："
        if marker in first_line:
            return first_line.split(marker, 1)[1].strip()
        return ""

    def _is_standalone_question(self, question: str) -> bool:
        if self._starts_with_follow_up_marker(question):
            return False
        return self._has_metric(question) and (
            self._has_time(question) or self._has_location(question) or len(question) >= 12
        )

    def _looks_like_follow_up(self, question: str) -> bool:
        clean = self._clean(question)
        if self._starts_with_follow_up_marker(question):
            return True
        if any(token in question for token in ("刚才", "刚刚", "上一个", "这个数", "这个结果", "它")):
            return True
        return len(clean) <= 12 and (
            self._has_location(clean)
            or self._has_time(clean)
            or self._has_metric(clean)
            or self._has_item(clean)
            or self._has_channel(clean)
            or self._has_customer(clean)
            or self._extract_top_n(clean) is not None
        )

    def _starts_with_follow_up_marker(self, question: str) -> bool:
        q = question.strip()
        return any(q.startswith(marker) for marker in FOLLOW_UP_MARKERS)

    def _rule_rewrite(self, base: str, follow_up: str) -> str:
        result = base.strip()
        changed = False

        location_match = LOCATION_PATTERN.search(follow_up)
        if location_match:
            replacement = location_match.group(1) + (location_match.group(2) or "")
            result, did_change = self._replace_location(result, replacement)
            changed = changed or did_change

        time_phrase = self._find_group_phrase(follow_up, TIME_GROUPS)
        if time_phrase:
            result, did_change = self._replace_group(result, TIME_GROUPS, time_phrase, prepend=True)
            changed = changed or did_change

        metric_phrase = self._find_group_phrase(follow_up, METRIC_GROUPS)
        if metric_phrase:
            result, did_change = self._replace_group(result, METRIC_GROUPS, metric_phrase)
            changed = changed or did_change

        item_phrase = self._find_group_phrase(follow_up, ITEM_GROUPS)
        if item_phrase:
            result, did_change = self._replace_or_insert_qualifier(result, ITEM_GROUPS, item_phrase)
            changed = changed or did_change

        channel_phrase = self._find_group_phrase(follow_up, CHANNEL_GROUPS)
        if channel_phrase:
            result, did_change = self._replace_or_insert_qualifier(
                result,
                CHANNEL_GROUPS,
                channel_phrase,
                insert_before_groups=CUSTOMER_GROUPS,
            )
            changed = changed or did_change

        customer_phrase = self._find_group_phrase(follow_up, CUSTOMER_GROUPS)
        if customer_phrase:
            result, did_change = self._replace_or_insert_qualifier(result, CUSTOMER_GROUPS, customer_phrase)
            changed = changed or did_change

        top_n = self._extract_top_n(follow_up)
        if top_n is not None:
            result, did_change = self._replace_top_n(result, top_n)
            changed = changed or did_change

        return result if changed else ""

    def _replace_location(self, text: str, replacement: str) -> tuple[str, bool]:
        if LOCATION_PATTERN.search(text):
            return LOCATION_PATTERN.sub(
                lambda match: self._location_replacement(match, replacement),
                text,
                count=1,
            ), True
        return f"{replacement}{text}", True

    def _location_replacement(self, match: re.Match[str], replacement: str) -> str:
        if re.search(r"(大区|地区|区域|城市|市)$", replacement):
            return replacement
        if replacement in AREA_TERMS and (match.group(2) or "") in {"大区", "地区", "区域"}:
            return replacement + (match.group(2) or "")
        return replacement

    def _replace_group(
        self,
        text: str,
        groups: tuple[tuple[str, tuple[str, ...]], ...],
        replacement: str,
        *,
        prepend: bool = False,
    ) -> tuple[str, bool]:
        for _, aliases in groups:
            for alias in sorted(aliases, key=len, reverse=True):
                if alias in text:
                    return text.replace(alias, replacement, 1), True
        if prepend:
            return f"{replacement}{text}", True
        return f"{text}{replacement}", True

    def _replace_or_insert_qualifier(
        self,
        text: str,
        groups: tuple[tuple[str, tuple[str, ...]], ...],
        replacement: str,
        *,
        insert_before_groups: tuple[tuple[str, tuple[str, ...]], ...] | None = None,
    ) -> tuple[str, bool]:
        for _, aliases in groups:
            for alias in sorted(aliases, key=len, reverse=True):
                if alias in text:
                    return text.replace(alias, replacement, 1), True
        if insert_before_groups:
            insertion_index = self._find_first_alias_index(text, insert_before_groups)
            if insertion_index >= 0:
                return text[:insertion_index] + replacement + text[insertion_index:], True
        return self._insert_before_metric(text, replacement), True

    def _find_first_alias_index(
        self,
        text: str,
        groups: tuple[tuple[str, tuple[str, ...]], ...],
    ) -> int:
        indexes: list[int] = []
        for _, aliases in groups:
            for alias in aliases:
                index = text.find(alias)
                if index >= 0:
                    indexes.append(index)
        return min(indexes) if indexes else -1

    def _insert_before_metric(self, text: str, qualifier: str) -> str:
        aliases: list[str] = []
        for _, metric_aliases in METRIC_GROUPS:
            aliases.extend(metric_aliases)
        for alias in sorted(set(aliases), key=len, reverse=True):
            index = text.find(alias)
            if index >= 0:
                return text[:index] + qualifier + text[index:]
        return f"{qualifier}{text}"

    def _replace_top_n(self, text: str, top_n: int) -> tuple[str, bool]:
        if TOP_N_PATTERN.search(text):
            return TOP_N_PATTERN.sub(lambda match: f"{match.group(1).upper()}{top_n}", text, count=1), True
        return f"{text} TOP{top_n}", True

    def _find_group_phrase(
        self,
        text: str,
        groups: tuple[tuple[str, tuple[str, ...]], ...],
    ) -> str:
        for canonical, aliases in groups:
            for alias in aliases:
                if alias in text:
                    return alias if alias in canonical else canonical
        return ""

    def _has_location(self, text: str) -> bool:
        return bool(LOCATION_PATTERN.search(text))

    def _has_time(self, text: str) -> bool:
        return bool(self._find_group_phrase(text, TIME_GROUPS))

    def _has_metric(self, text: str) -> bool:
        return bool(self._find_group_phrase(text, METRIC_GROUPS))

    def _has_item(self, text: str) -> bool:
        return bool(self._find_group_phrase(text, ITEM_GROUPS))

    def _has_channel(self, text: str) -> bool:
        return bool(self._find_group_phrase(text, CHANNEL_GROUPS))

    def _has_customer(self, text: str) -> bool:
        return bool(self._find_group_phrase(text, CUSTOMER_GROUPS))

    def _extract_top_n(self, text: str) -> int | None:
        match = TOP_N_PATTERN.search(text)
        if not match:
            return None
        return int(match.group(2))

    def _clean(self, question: str) -> str:
        q = question.strip()
        for marker in FOLLOW_UP_MARKERS:
            if q.startswith(marker):
                q = q[len(marker):]
                break
        return q.strip(" ，,。？?呢吗")

    def _llm_rewrite(
        self,
        question: str,
        *,
        base_turn: _BaseTurn,
        conversation_context: ConversationMemoryContext | None,
    ) -> FollowUpResolveResult | None:
        if not self.config.llm_enabled:
            return None
        try:
            context_text = (
                conversation_context.to_prompt_context()
                if conversation_context
                and hasattr(conversation_context, "to_prompt_context")
                else ""
            )
            messages = build_followup_resolver_messages(
                question=question,
                base_question=base_turn.question,
                conversation_context=context_text[: self.config.max_context_chars],
            )
            payload = self.client.chat_json(
                model=self.config.model,
                messages=messages,
                temperature=0,
                timeout_seconds=self.config.timeout_seconds,
            )
        except Exception:
            return None

        resolved = str(payload.get("resolved_question") or "").strip()
        is_follow_up = bool(payload.get("is_follow_up", False))
        try:
            confidence = float(payload.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        if (
            not is_follow_up
            or confidence < self.config.confidence_threshold
            or not resolved
            or resolved == question
            or "select " in resolved.lower()
        ):
            return None
        return FollowUpResolveResult(
            question,
            resolved,
            used_memory=True,
            is_follow_up=True,
            reason=str(payload.get("reason") or "llm_rewritten"),
            confidence=confidence,
            base_question=base_turn.question,
            selected_message_id=base_turn.message_id,
            llm_used=True,
        )
