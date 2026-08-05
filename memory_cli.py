"""Terminal question entry for short-term memory debugging.

Usage:
    python memory_cli.py --session local
"""

from __future__ import annotations

import argparse

from app.answer.composer import AnswerComposer
from app.memory.conversation import get_default_memory_service
from app.memory.store import get_default_memory_store


def _clip(text: str, max_chars: int = 240) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "..."


def _print_memory_context(memory_context: dict) -> None:
    short_term = memory_context.get("short_term") or {}
    print(f"记忆消息数: {short_term.get('message_count', 0)}")
    print(f"摘要待完成: {short_term.get('summary_pending', False)}")

    summary = short_term.get("summary") or {}
    if summary.get("content"):
        print(f"较早摘要: {_clip(summary.get('content', ''), 320)}")

    messages = short_term.get("messages") or []
    if messages:
        print("近期记忆:")
        for message in messages[-4:]:
            role = {"user": "用户", "assistant": "助手", "system": "系统"}.get(
                message.get("role", ""),
                message.get("role", ""),
            )
            message_type = message.get("message_type", "text")
            print(f"  - {role}/{message_type}: {_clip(message.get('content', ''))}")

    long_hits = memory_context.get("long_term_hits") or []
    if long_hits:
        print("长期记忆召回:")
        for hit in long_hits[:3]:
            print(f"  - score={hit.get('score', 0):.3f}: {_clip(hit.get('summary', ''))}")


def _is_clear_command(text: str) -> bool:
    return text.lower() in {"clear", "lear"} or text == "清空"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="AskData short-term memory terminal debugger",
    )
    parser.add_argument(
        "--session",
        default="terminal",
        help="session_id used by the in-memory conversation store",
    )
    parser.add_argument(
        "--no-memory",
        action="store_true",
        help="disable follow-up completion",
    )
    args = parser.parse_args()

    composer = AnswerComposer()
    use_memory = not args.no_memory
    print(f"Chain-AskData memory CLI | session_id={args.session} | memory={use_memory}")
    print("输入问题后回车；输入 exit / quit / 退出 结束；输入 clear 清空当前会话记忆。")

    while True:
        question = input("\nAskData> ").strip().lstrip("\ufeff").removeprefix("锘縞")
        if not question:
            continue
        if question.lower() in {"exit", "quit"} or question == "退出":
            break
        if _is_clear_command(question):
            get_default_memory_service().clear_session(
                user_id=args.session,
                session_id=args.session,
            )
            get_default_memory_store().clear(args.session)
            print("当前会话记忆已清空。")
            continue

        response = composer.compose(
            question,
            session_id=args.session,
            user_id=args.session,
            use_memory=use_memory,
        )
        print(f"原始问题: {response.original_question}")
        print(f"当前问题: {response.resolved_question}")
        print(f"使用记忆: {response.memory_used}")
        print(f"窗口大小: {response.memory_resolution.get('memory_window_size', 0)}")
        print(f"继承轮次: {response.memory_resolution.get('selected_turn_id', '')}")
        delta = response.memory_resolution.get("delta") or {}
        if delta:
            print(f"delta: {delta}")
        _print_memory_context(response.memory_context)
        print(f"template_id: {response.query_plan.template_id}")
        print(f"sql_source: {response.sql_source}")
        print(f"llm_generated: {response.llm_sql_detail.generated}")
        print(f"llm_gate_passed: {response.llm_sql_validation.passed}")
        if response.llm_sql_validation.errors:
            print(f"llm_gate_errors: {response.llm_sql_validation.errors}")
        print(f"execution: {response.execution_mode}/{response.execution_status}")
        print("SQL:")
        print(response.sql.strip() or "(no sql)")


if __name__ == "__main__":
    main()
