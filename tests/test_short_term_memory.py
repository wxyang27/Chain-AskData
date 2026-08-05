import threading

from app.memory import (
    ConversationMemoryService,
    ExtractiveMemorySummarizer,
    MemoryKind,
    MemoryServiceConfig,
    MessageRole,
    ShortTermMemoryConfig,
    ShortTermMemoryService,
    SQLiteMemoryStore,
)


class BlockingSummarizer(ExtractiveMemorySummarizer):
    def __init__(self) -> None:
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def summarize_conversation(self, previous_summary, messages):
        self.started.set()
        self.release.wait(timeout=5)
        return super().summarize_conversation(previous_summary, messages)


def test_short_term_memory_persists_raw_messages_and_survives_reload(tmp_path):
    db_path = tmp_path / "memory.db"
    memory = ConversationMemoryService(
        MemoryServiceConfig(
            db_path=db_path,
            embedding_dimensions=128,
            short_term=ShortTermMemoryConfig(max_window_messages=4),
        )
    )
    memory.begin_user_turn(user_id="u1", session_id="s1", query="本月华东大区支付GMV")
    memory.record_assistant_message(
        user_id="u1",
        session_id="s1",
        content="已完成数据库查询",
        message_type="sql_result",
        payload={"sql": "SELECT 1"},
    )
    memory.close()

    reloaded = ConversationMemoryService(
        MemoryServiceConfig(
            db_path=db_path,
            embedding_dimensions=128,
            short_term=ShortTermMemoryConfig(max_window_messages=4),
        )
    )
    try:
        context = reloaded.get_context(user_id="u1", session_id="s1")
        assert [message.role for message in context.short_term.messages] == [
            MessageRole.USER,
            MessageRole.ASSISTANT,
        ]
        assert "本月华东大区支付GMV" in context.to_prompt_context()
    finally:
        reloaded.close()


def test_async_summary_does_not_block_context_read(tmp_path):
    store = SQLiteMemoryStore(tmp_path / "memory.db")
    summarizer = BlockingSummarizer()
    service = ShortTermMemoryService(
        store=store,
        summarizer=summarizer,
        config=ShortTermMemoryConfig(
            max_window_messages=2,
            max_window_tokens=1000,
            async_summary=True,
        ),
    )
    try:
        service.add_message(user_id="u1", session_id="s1", role="user", content="第一问")
        service.add_message(user_id="u1", session_id="s1", role="assistant", content="第一答")
        service.add_message(user_id="u1", session_id="s1", role="user", content="第二问")
        assert summarizer.started.wait(timeout=2)

        running = service.get_context(user_id="u1", session_id="s1")
        assert running.summary_pending is True
        assert running.summary is None
        assert [message.content for message in running.messages] == ["第一答", "第二问"]

        summarizer.release.set()
        service.wait_for_summary(user_id="u1", session_id="s1", timeout=5)
        completed = service.get_context(user_id="u1", session_id="s1")
        assert completed.summary is not None
        assert "第一问" in completed.summary.content
    finally:
        summarizer.release.set()
        service.close()


def test_long_term_memory_is_explicit_save_and_user_isolated(tmp_path):
    memory = ConversationMemoryService(
        MemoryServiceConfig(
            db_path=tmp_path / "memory.db",
            embedding_dimensions=128,
            short_term=ShortTermMemoryConfig(max_window_messages=4),
        )
    )
    try:
        memory.begin_user_turn(user_id="u1", session_id="s1", query="解释这个结果")
        memory.record_assistant_message(user_id="u1", session_id="s1", content="这是结果解释")
        assert memory.store.list_long_term_memories(user_id="u1") == []

        saved = memory.save_structured_result(
            user_id="u1",
            query="查询华东支付GMV",
            result={"payment_gmv": 100},
            database="soyoung_dw",
            tables=["dm_opt_qy_order_info_all_d"],
            sql="SELECT SUM(pay_gmv) FROM dm_opt_qy_order_info_all_d",
        )
        memory.save_unstructured_content(
            user_id="u2",
            title="私有信息",
            content="华东支付GMV是 999",
        )

        hits = memory.get_context(
            user_id="u1",
            session_id="s1",
            query="之前华东支付GMV是多少",
            enable_long_term=True,
        ).long_term_hits
        assert hits
        assert hits[0].memory.id == saved.id
        assert hits[0].memory.kind == MemoryKind.STRUCTURED
        assert all(hit.memory.user_id == "u1" for hit in hits)
    finally:
        memory.close()
