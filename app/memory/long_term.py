from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Protocol, Sequence

import numpy as np

from app.memory.objects import LongTermMemory, MemoryHit, MemoryKind
from app.memory.storage import SQLiteMemoryStore
from app.memory.summarizer import ExtractiveMemorySummarizer, MemorySummarizer


class EmbeddingClient(Protocol):
    def embed_texts(self, texts: list[str]) -> np.ndarray: ...


class MemoryReranker(Protocol):
    def rerank(self, query: str, documents: list[str], top_n: int) -> list[tuple[int, float]]: ...


class LocalMemoryEmbeddingClient:
    """Offline hash vectors for demo/dev. Production can inject a real embedding client."""

    def __init__(self, dimensions: int = 1024):
        self.dimensions = dimensions

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dimensions), dtype=np.float32)
        for row_index, text in enumerate(texts):
            for token in self._tokenize(text):
                digest = hashlib.md5(token.encode("utf-8")).hexdigest()
                vectors[row_index, int(digest, 16) % self.dimensions] += 1.0
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.maximum(norms, 1e-8)

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        lowered = text.lower()
        tokens = re.findall(r"[a-zA-Z0-9_]+", lowered)
        for span in re.findall(r"[\u4e00-\u9fff]+", lowered):
            tokens.extend(list(span))
            tokens.extend(span[index:index + 2] for index in range(len(span) - 1))
            tokens.extend(span[index:index + 3] for index in range(len(span) - 2))
        return [token for token in tokens if token]


@dataclass
class LongTermMemoryConfig:
    default_top_k: int = 5
    candidate_multiplier: int = 4
    min_vector_score: float = 0.05


class LongTermMemoryService:
    """Explicit-save personal memory service isolated by user_id."""

    def __init__(
        self,
        store: SQLiteMemoryStore,
        embedding_client: EmbeddingClient,
        summarizer: MemorySummarizer | None = None,
        reranker: MemoryReranker | None = None,
        config: LongTermMemoryConfig | None = None,
    ):
        self.store = store
        self.embedding_client = embedding_client
        self.summarizer = summarizer or ExtractiveMemorySummarizer()
        self.reranker = reranker
        self.config = config or LongTermMemoryConfig()

    def save(
        self,
        *,
        user_id: str,
        kind: MemoryKind | str,
        content: Any,
        metadata: dict[str, Any] | None = None,
        summary: str | None = None,
    ) -> LongTermMemory:
        self._validate_user(user_id)
        resolved_kind = kind if isinstance(kind, MemoryKind) else MemoryKind(kind)
        resolved_metadata = dict(metadata or {})
        resolved_summary = summary or self.summarizer.summarize_memory(
            kind=resolved_kind,
            content=content,
            metadata=resolved_metadata,
        )
        vectors = self.embedding_client.embed_texts([resolved_summary])
        if vectors.shape[0] != 1:
            raise ValueError("embedding client must return one vector for one summary")
        return self.store.save_long_term_memory(
            user_id=user_id,
            kind=resolved_kind,
            summary=resolved_summary,
            content=content,
            metadata=resolved_metadata,
            embedding=vectors[0],
        )

    def save_structured(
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
        metadata: dict[str, Any] = {
            "query": query,
            "database": database,
            "tables": tables or [],
            "columns": columns or [],
            "filters": filters or {},
            "sql": sql,
        }
        metadata.update(extra_metadata or {})
        return self.save(
            user_id=user_id,
            kind=MemoryKind.STRUCTURED,
            content={"query": query, "result": result},
            metadata=metadata,
        )

    def save_unstructured(
        self,
        *,
        user_id: str,
        content: Any,
        title: str = "",
        extra_metadata: dict[str, Any] | None = None,
    ) -> LongTermMemory:
        return self.save(
            user_id=user_id,
            kind=MemoryKind.UNSTRUCTURED,
            content=content,
            metadata={"title": title, **(extra_metadata or {})},
        )

    def recall(
        self,
        *,
        user_id: str,
        query: str,
        top_k: int | None = None,
        kinds: Sequence[MemoryKind] | None = None,
        metadata_filters: dict[str, Any] | None = None,
    ) -> list[MemoryHit]:
        self._validate_user(user_id)
        limit = top_k or self.config.default_top_k
        if limit < 1 or not query.strip():
            return []
        query_vector = np.asarray(self.embedding_client.embed_texts([query])[0], dtype=np.float32)
        query_norm = float(np.linalg.norm(query_vector))
        if query_norm == 0:
            return []
        memories = self.store.list_long_term_memories(user_id=user_id, kinds=kinds)
        memories = [m for m in memories if self._matches_filters(m, metadata_filters or {})]
        scored: list[MemoryHit] = []
        for memory in memories:
            vector = np.asarray(memory.embedding, dtype=np.float32)
            if vector.shape != query_vector.shape:
                continue
            denominator = query_norm * float(np.linalg.norm(vector))
            score = float(np.dot(query_vector, vector) / denominator) if denominator else 0.0
            if score >= self.config.min_vector_score:
                scored.append(MemoryHit(memory=memory, score=score, vector_score=score))
        scored.sort(key=lambda hit: hit.vector_score, reverse=True)
        candidates = scored[: limit * self.config.candidate_multiplier]
        if not self.reranker or not candidates:
            return candidates[:limit]
        reranked = self.reranker.rerank(
            query, [hit.memory.summary for hit in candidates], min(limit, len(candidates))
        )
        output: list[MemoryHit] = []
        for index, rerank_score in reranked:
            if 0 <= index < len(candidates):
                candidate = candidates[index]
                output.append(
                    MemoryHit(
                        memory=candidate.memory,
                        score=float(rerank_score),
                        vector_score=candidate.vector_score,
                        rerank_score=float(rerank_score),
                    )
                )
        return output[:limit]

    def delete(self, *, user_id: str, memory_id: str) -> bool:
        self._validate_user(user_id)
        return self.store.delete_long_term_memory(user_id=user_id, memory_id=memory_id)

    @staticmethod
    def _matches_filters(memory: LongTermMemory, filters: dict[str, Any]) -> bool:
        for key, expected in filters.items():
            actual = memory.metadata.get(key)
            if isinstance(expected, (list, tuple, set)):
                expected_values = set(expected)
                actual_values = set(actual) if isinstance(actual, list) else {actual}
                if not expected_values.intersection(actual_values):
                    return False
            elif actual != expected:
                return False
        return True

    @staticmethod
    def _validate_user(user_id: str) -> None:
        if not user_id.strip():
            raise ValueError("user_id cannot be empty")
