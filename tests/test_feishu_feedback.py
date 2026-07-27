import json
from decimal import Decimal
from types import SimpleNamespace

from app.feishu_bot.cards import build_query_card
from app.models.query import MetricPlan, QueryPlan, QueryResponse, ValidationResult
from app.reflection.user_feedback import (
    ReflectionFeedbackRecorder,
    build_feedback_event,
    extract_card_action_value,
    feedback_type_to_failure_type,
)


def _response() -> QueryResponse:
    return QueryResponse(
        project="chain",
        question_summary="最近30天核销收入",
        original_question="最近30天核销收入",
        resolved_question="最近30天整体核销收入是多少？",
        query_plan=QueryPlan(
            intent="nl2sql",
            business_domain="chain",
            original_question="最近30天整体核销收入是多少？",
            template_id="execution_metric_summary_30d",
            metrics=[
                MetricPlan(
                    canonical="execution_income",
                    display_name="核销收入",
                    formula="SUM(exe_income)",
                )
            ],
        ),
        sql="SELECT SUM(exe_income) AS total_income FROM soyoung_dw.dm_opt_qy_user_execution_record_all_d",
        validation=ValidationResult(passed=True),
        caliber_notes=[],
        sql_source="template",
        execution_enabled=True,
        execution_mode="mock",
        execution_status="success",
        sample_rows=[{"total_income": Decimal("12.34")}],
        row_count=1,
    )


def test_query_card_exposes_reflection_feedback_chips_by_default():
    card = build_query_card(_response())
    chip = card["body"]["elements"][-1]

    assert chip["tag"] == "markdown"
    assert "口径不对" in chip["content"]
    assert "字段不对" in chip["content"]
    assert "结果异常" in chip["content"]
    assert "SQL报错" in chip["content"]


def test_query_card_exposes_reflection_feedback_buttons_when_callback_enabled(monkeypatch):
    import app.feishu_bot.cards as cards

    monkeypatch.setattr(
        cards,
        "settings",
        SimpleNamespace(feishu_card_callback_enabled=True),
    )
    card = build_query_card(_response())
    action = next(
        element
        for element in card["body"]["elements"]
        if element["tag"] == "column_set"
        and element["columns"][0]["elements"][0]["tag"] == "button"
    )
    buttons = [column["elements"][0] for column in action["columns"]]
    feedback_types = [button["value"]["feedback_type"] for button in buttons]

    assert feedback_types == ["wrong_caliber", "wrong_field", "wrong_result", "sql_error"]
    assert [column["width"] for column in action["columns"]] == ["auto", "auto", "auto", "auto"]
    assert buttons[0]["value"]["action"] == "reflection_feedback"
    assert buttons[0]["behaviors"][0]["type"] == "callback"
    assert buttons[0]["size"] == "small"
    assert buttons[0]["value"]["template_id"] == "execution_metric_summary_30d"
    assert "exe_income" in buttons[0]["value"]["sql_preview"]


def test_feedback_event_maps_button_type_to_failure_type_and_writes_jsonl(tmp_path):
    payload = {
        "action": "reflection_feedback",
        "feedback_type": "wrong_caliber",
        "question": "最近30天核销收入",
        "resolved_question": "最近30天整体核销收入是多少？",
        "template_id": "execution_metric_summary_30d",
        "sql_source": "template",
        "sql_preview": "SELECT SUM(exe_income)",
    }
    event = build_feedback_event(payload, user_id="ou_x", message_id="om_x")
    path = tmp_path / "reflection_feedback_events.jsonl"

    ReflectionFeedbackRecorder(path).write(event)
    written = json.loads(path.read_text(encoding="utf-8").strip())

    assert feedback_type_to_failure_type("wrong_caliber") == "semantic_mapping_error"
    assert event.failure_type == "semantic_mapping_error"
    assert written["event_id"] == event.event_id
    assert written["source"] == "feishu_card"


def test_extract_card_action_value_supports_raw_feishu_shape():
    raw = {
        "event": {
            "action": {
                "value": {
                    "action": "reflection_feedback",
                    "feedback_type": "wrong_result",
                }
            }
        }
    }

    assert extract_card_action_value(raw)["feedback_type"] == "wrong_result"


def test_extract_card_action_value_supports_lark_channel_event_shape():
    class Action:
        value = {
            "action": "reflection_feedback",
            "feedback_type": "wrong_field",
        }

    class Operator:
        open_id = "ou_x"
        user_id = "u_x"

    class Event:
        action = Action()
        operator = Operator()
        message_id = "om_x"

    event = Event()

    assert extract_card_action_value(event)["feedback_type"] == "wrong_field"
