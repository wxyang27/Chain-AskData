from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from app.core.config import settings
from app.memory.long_term import (
    LocalMemoryEmbeddingClient,
    LongTermMemoryConfig,
    LongTermMemoryService,
    MemoryReranker,
)
from app.memory.objects import (
    ConversationMemoryContext,
    LongTermMemory,
    MemoryHit,
    MemoryKind,
    MemoryMessage,
    MessageRole,
)
from app.memory.short_term import ShortTermMemoryConfig, ShortTermMemoryService
from app.memory.storage import SQLiteMemoryStore
from app.memory.summarizer import ExtractiveMemorySummarizer, MemorySummarizer


@dataclass
class MemoryServiceConfig:
    db_path: str | Path = field(default_factory=lambda: settings.memory_db_path)
    embedding_dimensions: int = 1024
    short_term: ShortTermMemoryConfig = field(default_factory=ShortTermMemoryConfig)
    long_term: LongTermMemoryConfig = field(default_factory=LongTermMemoryConfig)


class ConversationMemoryService:
    """Unified short-term and explicit long-term memory facade."""

    def __init__(
        self,
        config: MemoryServiceConfig | None = None,
        *,
        store: SQLiteMemoryStore | None = None,
        summarizer: MemorySummarizer | None = None,
        embedding_client: Any = None,
        reranker: MemoryReranker | None = None,
    ):
        self.config = config or MemoryServiceConfig()
        self.store = store or SQLiteMemoryStore(self.config.db_path)
        self.summarizer = summarizer or ExtractiveMemorySummarizer()
        resolved_embedding = embedding_client or LocalMemoryEmbeddingClient(
            dimensions=self.config.embedding_dimensions
        )
        self.short_term = ShortTermMemoryService(
            store=self.store,
            summarizer=self.summarizer,
            config=self.config.short_term,
        )
        self.long_term = LongTermMemoryService(
            store=self.store,
            embedding_client=resolved_embedding,
            summarizer=self.summarizer,
            reranker=reranker,
            config=self.config.long_term,
        )

    def begin_user_turn(
        self,
        *,
        user_id: str,
        session_id: str,
        query: str,
        enable_long_term: bool = False,
        long_term_top_k: int | None = None,
        memory_kinds: Sequence[MemoryKind] | None = None,
        metadata_filters: dict[str, Any] | None = None,
    ) -> ConversationMemoryContext:
        self.short_term.add_message(
            user_id=user_id,
            session_id=session_id,
            role=MessageRole.USER,
            content=query,
        )
        return self.get_context(
            user_id=user_id,
            session_id=session_id,
            query=query,
            enable_long_term=enable_long_term,
            long_term_top_k=long_term_top_k,
            memory_kinds=memory_kinds,
            metadata_filters=metadata_filters,
        )

    def get_context(
        self,
        *,
        user_id: str,
        session_id: str,
        query: str = "",
        enable_long_term: bool = False,
        long_term_top_k: int | None = None,
        memory_kinds: Sequence[MemoryKind] | None = None,
        metadata_filters: dict[str, Any] | None = None,
    ) -> ConversationMemoryContext:
        short_context = self.short_term.get_context(user_id=user_id, session_id=session_id)
        hits: list[MemoryHit] = []
        if enable_long_term and query.strip():
            hits = self.long_term.recall(
                user_id=user_id,
                query=query,
                top_k=long_term_top_k,
                kinds=memory_kinds,
                metadata_filters=metadata_filters,
            )
        return ConversationMemoryContext(
            short_term=short_context,
            long_term_hits=hits,
            long_term_enabled=enable_long_term,
        )

    def record_assistant_message(
        self,
        *,
        user_id: str,
        session_id: str,
        content: str,
        message_type: str = "text",
        payload: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> MemoryMessage:
        return self.short_term.add_message(
            user_id=user_id,
            session_id=session_id,
            role=MessageRole.ASSISTANT,
            content=content,
            message_type=message_type,
            payload=payload,
            metadata=metadata,
        )

    def save_structured_result(
        self,
        *,
        user_id: str,
        query: str,
        result: Any,
        database: str = "",
        tables: list[str] | None = None,
        columns: list[str] | None = None,
        filters: dict[str, Any] | None = None,
        sql: str | list[str] = "",
        extra_metadata: dict[str, Any] | None = None,
    ) -> LongTermMemory:
        return self.long_term.save_structured(
            user_id=user_id,
            query=query,
            result=result,
            database=database,
            tables=tables,
            columns=columns,
            filters=filters,
            sql=sql,
            extra_metadata=extra_metadata,
        )

    def save_unstructured_content(
        self,
        *,
        user_id: str,
        content: Any,
        title: str = "",
        extra_metadata: dict[str, Any] | None = None,
    ) -> LongTermMemory:
        return self.long_term.save_unstructured(
            user_id=user_id,
            content=content,
            title=title,
            extra_metadata=extra_metadata,
        )

    def save_pipeline_result(self, *, user_id: str, result: Any) -> LongTermMemory:
        sql = getattr(result, "final_sql", "") or ""
        trace = result.trace.to_dict() if getattr(result, "trace", None) else {}
        query_plan = getattr(result, "query_plan", None)
        database = ""
        tables: list[str] = []
        columns: list[str] = []
        if query_plan:
            source_tables = getattr(query_plan, "source_tables", []) or []
            tables = [str(table) for table in source_tables]
            columns = [str(field) for field in getattr(query_plan, "retrieved_field_names", []) or []]
            if getattr(query_plan, "query_plan_cot", None):
                database = query_plan.query_plan_cot[0].database
        where_conditions = []
        match = re.search(r"\bWHERE\b(.*?)(?:;|$)", sql, flags=re.IGNORECASE | re.DOTALL)
        if match:
            where_conditions.append(" ".join(match.group(1).split()))
        result_payload = {
            "question": getattr(result, "question", ""),
            "final_sql": sql,
            "sql_source": getattr(result, "sql_source", ""),
            "template_id": getattr(result, "template_id", ""),
            "execution_result": (
                result.execution_result.to_dict()
                if getattr(result, "execution_result", None)
                and hasattr(result.execution_result, "to_dict")
                else {}
            ),
            "trace": trace,
        }
        return self.save_structured_result(
            user_id=user_id,
            query=getattr(result, "question", ""),
            result=result_payload,
            database=database,
            tables=tables,
            columns=columns,
            filters={"sql_where": where_conditions},
            sql=sql,
            extra_metadata={"source": "chain_askdata_pipeline"},
        )

    def delete_long_term_memory(self, *, user_id: str, memory_id: str) -> bool:
        return self.long_term.delete(user_id=user_id, memory_id=memory_id)

    def clear_session(self, *, user_id: str, session_id: str) -> None:
        self.store.clear_session(user_id=user_id, session_id=session_id)

    def close(self, wait: bool = True) -> None:
        self.short_term.close(wait=wait)


_DEFAULT_MEMORY_SERVICE: ConversationMemoryService | None = None


def get_default_memory_service() -> ConversationMemoryService:
    global _DEFAULT_MEMORY_SERVICE
    if _DEFAULT_MEMORY_SERVICE is None:
        _DEFAULT_MEMORY_SERVICE = ConversationMemoryService()
    return _DEFAULT_MEMORY_SERVICE


def memory_context_preview(context: ConversationMemoryContext) -> dict[str, Any]:
    text = context.to_prompt_context()
    return {
        "enabled": bool(text),
        "short_term_message_count": len(context.short_term.messages),
        "summary_pending": context.short_term.summary_pending,
        "has_summary": bool(context.short_term.summary),
        "long_term_enabled": context.long_term_enabled,
        "long_term_hit_count": len(context.long_term_hits),
        "prompt_chars": len(text),
        "prompt_preview": text[:1000],
    }
