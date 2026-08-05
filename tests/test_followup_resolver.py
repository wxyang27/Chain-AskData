from app.askdata_pipeline.objects import PipelineTrace
from app.askdata_pipeline.pipeline import AskDataPipeline
from app.followup import FollowUpResolver, FollowUpResolverConfig
from app.memory.objects import (
    ConversationMemoryContext,
    MemoryMessage,
    MessageRole,
    ShortTermContext,
)


def _memory_context(current_question: str) -> ConversationMemoryContext:
    return _memory_context_with_base("本月华北地区支付GMV", current_question)


def _memory_context_with_base(
    base_question: str,
    current_question: str,
) -> ConversationMemoryContext:
    return ConversationMemoryContext(
        short_term=ShortTermContext(
            session_id="s1",
            user_id="u1",
            messages=[
                MemoryMessage(
                    id=1,
                    session_id="s1",
                    user_id="u1",
                    role=MessageRole.USER,
                    content=base_question,
                ),
                MemoryMessage(
                    id=2,
                    session_id="s1",
                    user_id="u1",
                    role=MessageRole.ASSISTANT,
                    content=f"你想查询：{base_question}",
                    message_type="sql_result",
                    payload={
                        "original_question": base_question,
                        "resolved_question": base_question,
                        "sql": "SELECT SUM(pay_gmv) FROM t",
                    },
                ),
                MemoryMessage(
                    id=3,
                    session_id="s1",
                    user_id="u1",
                    role=MessageRole.USER,
                    content=current_question,
                ),
            ],
        )
    )


def test_followup_resolver_rewrites_area_followup_from_recent_turn():
    resolver = FollowUpResolver(FollowUpResolverConfig(llm_enabled=False))

    result = resolver.resolve(
        "那华东地区呢",
        conversation_context=_memory_context("那华东地区呢"),
    )

    assert result.is_follow_up is True
    assert result.used_memory is True
    assert result.resolved_question == "本月华东地区支付GMV"
    assert result.base_question == "本月华北地区支付GMV"


def test_pipeline_memory_stage_contextualizes_before_retrieval():
    pipeline = AskDataPipeline.__new__(AskDataPipeline)
    pipeline.followup_resolver = FollowUpResolver(FollowUpResolverConfig(llm_enabled=False))
    trace = PipelineTrace(question="那华东地区呢")

    resolution = pipeline._stage_memory_resolution(
        question="那华东地区呢",
        session_id="s1",
        use_memory=True,
        conversation_context=_memory_context("那华东地区呢"),
        trace=trace,
    )

    assert resolution.resolved_question == "本月华东地区支付GMV"
    assert resolution.is_follow_up is True
    assert trace.stages[0].outputs["followup_base_question"] == "本月华北地区支付GMV"


def test_followup_resolver_rewrites_city_item_topn_and_time_slots():
    resolver = FollowUpResolver(FollowUpResolverConfig(llm_enabled=False))
    base = "最近30天北京奇迹胶原核销收入 TOP5门店"

    second = resolver.resolve(
        "那上海呢",
        conversation_context=_memory_context_with_base(base, "那上海呢"),
    )
    assert second.resolved_question == "最近30天上海奇迹胶原核销收入 TOP5门店"

    third = resolver.resolve(
        "那奇迹童颜呢",
        conversation_context=_memory_context_with_base(second.resolved_question, "那奇迹童颜呢"),
    )
    assert third.resolved_question == "最近30天上海奇迹童颜核销收入 TOP5门店"

    fourth = resolver.resolve(
        "top3",
        conversation_context=_memory_context_with_base(third.resolved_question, "top3"),
    )
    assert fourth.resolved_question == "最近30天上海奇迹童颜核销收入 TOP3门店"

    fifth = resolver.resolve(
        "那本周呢",
        conversation_context=_memory_context_with_base(fourth.resolved_question, "那本周呢"),
    )
    assert fifth.resolved_question == "本周上海奇迹童颜核销收入 TOP3门店"


def test_followup_resolver_rewrites_composite_slots():
    resolver = FollowUpResolver(FollowUpResolverConfig(llm_enabled=False))

    result = resolver.resolve(
        "本月上海老客 top10",
        conversation_context=_memory_context_with_base("本周北京新客支付GMV TOP5门店", "本月上海老客 top10"),
    )

    assert result.resolved_question == "本月上海老客支付GMV TOP10门店"
    assert result.is_follow_up is True


def test_followup_resolver_rewrites_channel_slot():
    resolver = FollowUpResolver(FollowUpResolverConfig(llm_enabled=False))

    result = resolver.resolve(
        "那老带新呢",
        conversation_context=_memory_context_with_base("本周私域核销收入", "那老带新呢"),
    )

    assert result.resolved_question == "本周老带新核销收入"


def test_followup_resolver_preserves_customer_when_channel_changes():
    resolver = FollowUpResolver(FollowUpResolverConfig(llm_enabled=False))

    result = resolver.resolve(
        "那公域呢",
        conversation_context=_memory_context_with_base(
            "本周上海奇迹童颜新客核销收入 TOP3门店",
            "那公域呢",
        ),
    )

    assert result.resolved_question == "本周上海奇迹童颜公域新客核销收入 TOP3门店"
