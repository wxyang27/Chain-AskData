"""User feedback events for the Reflection loop."""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.reflection.failure_taxonomy import FailureType


FEEDBACK_FAILURE_TYPES = {
    "wrong_caliber": FailureType.SEMANTIC_MAPPING_ERROR.value,
    "wrong_field": FailureType.SQL_SCHEMA_ERROR.value,
    "wrong_result": FailureType.RESULT_VALIDATION_GAP.value,
    "sql_error": FailureType.EXECUTION_ERROR.value,
}

FEEDBACK_REASONS = {
    "wrong_caliber": "同事反馈：指标/业务口径不符合预期。",
    "wrong_field": "同事反馈：字段、维度或表选择可能不正确。",
    "wrong_result": "同事反馈：结果为空、异常或和业务认知不一致。",
    "sql_error": "同事反馈：SQL 或执行表现异常。",
}


@dataclass(frozen=True)
class ReflectionFeedbackEvent:
    """One Feishu/user feedback event normalized into Reflection taxonomy."""

    event_id: str
    created_at: str
    source: str
    feedback_type: str
    failure_type: str
    reason: str
    question: str = ""
    resolved_question: str = ""
    sql_source: str = ""
    template_id: str = ""
    sql_preview: str = ""
    user_id: str = ""
    message_id: str = ""
    raw_payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "created_at": self.created_at,
            "source": self.source,
            "feedback_type": self.feedback_type,
            "failure_type": self.failure_type,
            "reason": self.reason,
            "question": self.question,
            "resolved_question": self.resolved_question,
            "sql_source": self.sql_source,
            "template_id": self.template_id,
            "sql_preview": self.sql_preview,
            "user_id": self.user_id,
            "message_id": self.message_id,
            "raw_payload": self.raw_payload,
        }


class ReflectionFeedbackRecorder:
    """Append colleague feedback into a reviewable Reflection JSONL log."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or settings.reflection_feedback_log_path)

    def write(self, event: ReflectionFeedbackEvent) -> ReflectionFeedbackEvent:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True))
            f.write("\n")
        return event


def feedback_type_to_failure_type(feedback_type: str) -> str:
    return FEEDBACK_FAILURE_TYPES.get(feedback_type, FailureType.FEISHU_ENTRY_ERROR.value)


def build_feedback_event(
    payload: dict[str, Any],
    *,
    user_id: str = "",
    message_id: str = "",
    source: str = "feishu_card",
) -> ReflectionFeedbackEvent:
    feedback_type = str(payload.get("feedback_type") or payload.get("type") or "").strip()
    failure_type = feedback_type_to_failure_type(feedback_type)
    question = str(payload.get("question") or "")
    resolved_question = str(payload.get("resolved_question") or question)
    sql_preview = _clip(str(payload.get("sql_preview") or payload.get("sql") or ""), 1200)
    event_id = _event_id(
        feedback_type=feedback_type,
        question=question,
        resolved_question=resolved_question,
        sql_preview=sql_preview,
        user_id=user_id,
        message_id=message_id,
    )
    return ReflectionFeedbackEvent(
        event_id=event_id,
        created_at=datetime.now(UTC).isoformat(),
        source=source,
        feedback_type=feedback_type or "unknown",
        failure_type=failure_type,
        reason=FEEDBACK_REASONS.get(feedback_type, "同事反馈：飞书入口或结果体验存在问题。"),
        question=question,
        resolved_question=resolved_question,
        sql_source=str(payload.get("sql_source") or ""),
        template_id=str(payload.get("template_id") or ""),
        sql_preview=sql_preview,
        user_id=user_id,
        message_id=message_id,
        raw_payload=dict(payload),
    )


def extract_card_action_value(event: Any) -> dict[str, Any]:
    """Extract button value from common lark-channel/raw callback shapes."""

    action = getattr(event, "action", None)
    action_value = getattr(action, "value", None)
    if isinstance(action_value, dict):
        return action_value
    if isinstance(action_value, str) and action_value.strip():
        try:
            parsed = json.loads(action_value)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed

    if isinstance(event, dict):
        raw = event
    else:
        raw = getattr(event, "raw", None) or getattr(event, "data", None) or {}
        if not isinstance(raw, dict):
            raw = {}

    candidates = [
        _walk(raw, "event", "action", "value"),
        _walk(raw, "event", "action", "option"),
        _walk(raw, "event", "value"),
        _walk(raw, "action", "value"),
        _walk(raw, "value"),
        getattr(event, "value", None) if not isinstance(event, dict) else None,
    ]
    for candidate in candidates:
        if isinstance(candidate, dict):
            return candidate
        if isinstance(candidate, str) and candidate.strip():
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return {}


def extract_card_action_user_id(event: Any) -> str:
    operator = getattr(event, "operator", None)
    if operator is not None:
        value = getattr(operator, "open_id", None) or getattr(operator, "user_id", None)
        if value:
            return str(value)

    raw = event if isinstance(event, dict) else getattr(event, "raw", {}) or {}
    if not isinstance(raw, dict):
        return str(getattr(event, "user_id", "") or "")
    return str(
        _walk(raw, "event", "operator", "operator_id", "open_id")
        or _walk(raw, "event", "user_id", "open_id")
        or _walk(raw, "event", "sender", "sender_id", "open_id")
        or getattr(event, "user_id", "")
        or ""
    )


def extract_card_action_message_id(event: Any) -> str:
    value = getattr(event, "message_id", None)
    if value:
        return str(value)

    raw = event if isinstance(event, dict) else getattr(event, "raw", {}) or {}
    if not isinstance(raw, dict):
        return str(getattr(event, "message_id", "") or "")
    return str(
        _walk(raw, "event", "context", "open_message_id")
        or _walk(raw, "event", "message_id")
        or _walk(raw, "event", "open_message_id")
        or getattr(event, "message_id", "")
        or ""
    )


def _walk(payload: dict[str, Any], *keys: str) -> Any:
    value: Any = payload
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _event_id(
    *,
    feedback_type: str,
    question: str,
    resolved_question: str,
    sql_preview: str,
    user_id: str,
    message_id: str,
) -> str:
    digest = hashlib.sha1(
        "|".join([feedback_type, question, resolved_question, sql_preview, user_id, message_id]).encode("utf-8")
    ).hexdigest()[:12]
    return f"FB_{digest}"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."
