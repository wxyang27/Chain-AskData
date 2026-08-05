"""Short-term conversation memory objects.

The first version stores a small sliding window of structured states.
It is enough for follow-up questions such as "那上海呢" without bringing
summary compression into the main Text2SQL pipeline.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class MemoryKind(str, Enum):
    STRUCTURED = "structured"
    UNSTRUCTURED = "unstructured"


@dataclass(frozen=True)
class MemoryMessage:
    id: int
    session_id: str
    user_id: str
    role: MessageRole
    content: str
    message_type: str = "text"
    payload: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    token_count: int = 0
    created_at: str = ""


@dataclass(frozen=True)
class ConversationSummary:
    id: int
    session_id: str
    user_id: str
    version: int
    content: str
    through_message_id: int
    created_at: str = ""


@dataclass(frozen=True)
class ShortTermContext:
    session_id: str
    user_id: str
    messages: list[MemoryMessage] = field(default_factory=list)
    summary: ConversationSummary | None = None
    summary_pending: bool = False

    def to_prompt_context(self) -> str:
        parts: list[str] = []
        if self.summary and self.summary.content:
            parts.extend(["[较早对话摘要]", self.summary.content])
        if self.messages:
            parts.append("[近期对话]")
            for message in self.messages:
                role = {
                    MessageRole.USER: "用户",
                    MessageRole.ASSISTANT: "助手",
                    MessageRole.SYSTEM: "系统",
                }[message.role]
                parts.append(f"{role}：{message.content}")
        return "\n".join(parts)


@dataclass(frozen=True)
class LongTermMemory:
    id: str
    user_id: str
    kind: MemoryKind
    summary: str
    content: Any
    metadata: dict[str, Any] = field(default_factory=dict)
    embedding: Any = None
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class MemoryHit:
    memory: LongTermMemory
    score: float
    vector_score: float
    rerank_score: float | None = None


@dataclass(frozen=True)
class ConversationMemoryContext:
    short_term: ShortTermContext
    long_term_hits: list[MemoryHit] = field(default_factory=list)
    long_term_enabled: bool = False

    def to_prompt_context(self) -> str:
        parts: list[str] = []
        short_text = self.short_term.to_prompt_context()
        if short_text:
            parts.append(short_text)
        if self.long_term_enabled and self.long_term_hits:
            parts.append("[个人知识库召回]")
            for index, hit in enumerate(self.long_term_hits, start=1):
                parts.append(f"{index}. {hit.memory.summary}")
        return "\n".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "short_term": {
                "session_id": self.short_term.session_id,
                "user_id": self.short_term.user_id,
                "message_count": len(self.short_term.messages),
                "summary_pending": self.short_term.summary_pending,
                "summary": (
                    {
                        "version": self.short_term.summary.version,
                        "through_message_id": self.short_term.summary.through_message_id,
                        "content": self.short_term.summary.content,
                    }
                    if self.short_term.summary
                    else {}
                ),
                "messages": [
                    {
                        "id": message.id,
                        "role": message.role.value,
                        "content": message.content,
                        "message_type": message.message_type,
                        "created_at": message.created_at,
                    }
                    for message in self.short_term.messages
                ],
            },
            "long_term_enabled": self.long_term_enabled,
            "long_term_hits": [
                {
                    "id": hit.memory.id,
                    "kind": hit.memory.kind.value,
                    "summary": hit.memory.summary,
                    "score": hit.score,
                    "vector_score": hit.vector_score,
                    "rerank_score": hit.rerank_score,
                    "metadata": hit.memory.metadata,
                }
                for hit in self.long_term_hits
            ],
        }


@dataclass
class ConversationState:
    session_id: str
    turn_id: int = 0
    last_question: str = ""
    last_resolved_question: str = ""
    time_range: str = ""
    metrics: list[str] = field(default_factory=list)
    dimensions: list[str] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)
    top_n: int | None = None
    template_id: str = ""
    last_sql: str = ""

    def has_context(self) -> bool:
        return bool(self.last_resolved_question or self.last_question)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "last_question": self.last_question,
            "last_resolved_question": self.last_resolved_question,
            "time_range": self.time_range,
            "metrics": self.metrics,
            "dimensions": self.dimensions,
            "filters": self.filters,
            "top_n": self.top_n,
            "template_id": self.template_id,
            "last_sql": self.last_sql,
        }


@dataclass
class FollowUpDelta:
    """Structured patch parsed from a follow-up question.

    It describes how the follow-up changes the previous query state.  The
    first iteration uses it to produce a cleaner resolved question; later
    iterations can pass it deeper into semantic planning.
    """

    operations: list[str] = field(default_factory=list)
    set_filters: dict[str, str] = field(default_factory=dict)
    remove_filters: list[str] = field(default_factory=list)
    remove_dimensions: list[str] = field(default_factory=list)
    add_dimensions: list[str] = field(default_factory=list)
    set_metrics: list[str] = field(default_factory=list)
    set_time_range: str = ""
    set_top_n: int | None = None
    output_grain: str = ""
    preserve: list[str] = field(default_factory=list)

    def has_changes(self) -> bool:
        return bool(
            self.operations
            or self.set_filters
            or self.remove_filters
            or self.remove_dimensions
            or self.add_dimensions
            or self.set_metrics
            or self.set_time_range
            or self.set_top_n is not None
            or self.output_grain
            or self.preserve
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "operations": self.operations,
            "set_filters": self.set_filters,
            "remove_filters": self.remove_filters,
            "remove_dimensions": self.remove_dimensions,
            "add_dimensions": self.add_dimensions,
            "set_metrics": self.set_metrics,
            "set_time_range": self.set_time_range,
            "set_top_n": self.set_top_n,
            "output_grain": self.output_grain,
            "preserve": self.preserve,
        }


@dataclass
class MemoryResolution:
    original_question: str
    resolved_question: str
    session_id: str = ""
    used_memory: bool = False
    is_follow_up: bool = False
    reason: str = ""
    previous_state: ConversationState | None = None
    memory_window_size: int = 0
    selected_turn_id: int | None = None
    delta: FollowUpDelta | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "original_question": self.original_question,
            "resolved_question": self.resolved_question,
            "used_memory": self.used_memory,
            "is_follow_up": self.is_follow_up,
            "reason": self.reason,
            "memory_window_size": self.memory_window_size,
            "selected_turn_id": self.selected_turn_id,
            "previous_state": (
                self.previous_state.to_dict()
                if self.previous_state
                else {}
            ),
            "delta": self.delta.to_dict() if self.delta else {},
        }
