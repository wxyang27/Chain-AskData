from __future__ import annotations

import html
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.config import settings
from app.feishu_bot.formatter import (
    BOT_BOUNDARY_TEXT,
    BOT_EXAMPLES,
    BOT_SCOPE_TEXT,
    _clip,
)
from app.models.query import QueryResponse


Card = dict[str, Any]


def build_processing_card(question: str, resolved_question: str = "") -> Card:
    lines = [f"收到你的问题啦：{_md(_clip(question, 120))}"]
    if resolved_question and resolved_question != question:
        lines.append(f"补齐问题：{_md(_clip(resolved_question, 160))}")
    lines.append("<font color='grey'>我先按经营口径看一下，稍后把结果回复在这里~</font>")
    return _base_card(
        title=" ",
        subtitle="",
        tag_text="处理中",
        body=[_plain_markdown("\n".join(lines))],
        header_template="default",
    )


def build_query_card(response: QueryResponse) -> Card:
    question = response.query_plan.original_question or response.question_summary
    tag_text, tag_color, subtitle = _query_card_state(response)

    elements: list[Card] = []
    status_text = _status_text(response)
    if status_text:
        elements.append(_plain_markdown(status_text))

    elements.append(_mode_block(response))

    if response.sample_rows:
        elements.extend(_result_blocks(response.sample_rows[:5]))

    if response.sql:
        elements.append(_sql_block(response.sql))

    elements.append(_feedback_actions(response))

    return _base_card(
        title=_one_line(question, 42),
        subtitle=subtitle,
        tag_text=tag_text,
        tag_color=tag_color,
        header_template="default",
        body=elements,
    )


def build_greeting_card() -> Card:
    return _bot_info_card("你好~ 我是 CatData", BOT_SCOPE_TEXT)


def build_help_card() -> Card:
    return _bot_info_card("CatData 使用示例", BOT_SCOPE_TEXT)


def build_unsupported_card(question: str) -> Card:
    examples = _example_lines()
    return _base_card(
        title="我先不强行回答这个问题",
        subtitle="新氧连锁经营数据问数助手",
        tag_text="提示",
        tag_color="grey",
        header_template="default",
        body=[
            _plain_markdown(
                f"收到你的问题：**{_md(_clip(question, 120))}** 啦。\n\n"
                f"{_md(BOT_BOUNDARY_TEXT)}"
            ),
            _plain_markdown("**你可以这样问**\n" + examples),
        ],
    )


def build_error_card(question: str, error: Exception) -> Card:
    detail = _clip(str(error), 500)
    return _base_card(
        title="CatData 查询失败",
        subtitle="请稍后重试或在本地接口验证",
        tag_text="失败",
        tag_color="red",
        body=[
            _notice_block(f"**问题**\n{_md(_clip(question, 160))}", color="red"),
            _notice_block(f"**错误信息**\n{_md(detail)}", color="grey"),
        ],
    )


def _bot_info_card(title: str, intro: str, tag_text: str = "帮助", tag_color: str = "green") -> Card:
    examples = _example_lines()
    return _base_card(
        title=title,
        subtitle="新氧连锁经营数据问数助手",
        tag_text=tag_text,
        tag_color=tag_color,
        header_template="default",
        body=[
            _plain_markdown(_md(intro)),
            _plain_markdown("**你可以这样问**\n" + examples),
        ],
    )


def _example_lines() -> str:
    return "\n".join(
        f"- {_md(line[2:])}"
        for line in BOT_EXAMPLES.splitlines()
        if line.startswith("- ")
    )


def _base_card(
    *,
    title: str,
    subtitle: str,
    tag_text: str,
    body: list[Card],
    tag_color: str = "green",
    header_template: str = "default",
) -> Card:
    card = {
        "schema": "2.0",
        "config": {
            "update_multi": True,
            "width_mode": "default",
            "summary": {"content": title},
            "style": {
                "text_size": {
                    "title": {"default": "heading-3", "pc": "heading-3", "mobile": "heading-3"},
                    "body": {"default": "normal", "pc": "normal", "mobile": "normal"},
                    "caption": {"default": "notation", "pc": "notation", "mobile": "notation"},
                },
                "color": {
                    "cat-green": {
                        "light_mode": "rgba(18,128,64,1)",
                        "dark_mode": "rgba(80,190,120,1)",
                    },
                    "cat-muted": {
                        "light_mode": "rgba(100,106,115,1)",
                        "dark_mode": "rgba(150,155,163,1)",
                    },
                },
            },
        },
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": header_template,
            "text_tag_list": [
                {
                    "tag": "text_tag",
                    "text": {"tag": "plain_text", "content": tag_text},
                    "color": tag_color,
                }
            ],
        },
        "body": {
            "direction": "vertical",
            "padding": "12px 12px 16px 12px",
            "vertical_spacing": "10px",
            "elements": body,
        },
    }
    if subtitle:
        card["header"]["subtitle"] = {"tag": "plain_text", "content": subtitle}
    return card


def _query_card_state(response: QueryResponse) -> tuple[str, str, str]:
    sql_source = response.sql_source or "unknown"
    if response.execution_status == "success":
        return "查询完成", "green", f"已执行 · {sql_source}"
    if not response.execution_enabled or response.execution_status == "skipped":
        return "已生成", "grey", f"SQL 生成 · {sql_source}"
    return "查询异常", "red", f"{response.execution_mode or 'unknown'} · {sql_source}"


def _summary_metrics(response: QueryResponse) -> Card:
    status = "成功" if response.execution_status == "success" else response.execution_status
    fields = [
        ("结果行数", str(response.row_count)),
        ("执行模式", response.execution_mode or "unknown"),
        ("SQL 来源", response.sql_source or "unknown"),
        ("状态", status or "unknown"),
    ]
    return {
        "tag": "div",
        "fields": [
            {
                "is_short": True,
                "text": {
                    "tag": "lark_md",
                    "content": f"**{_md(label)}**\n<font color='green'>{_md(_one_line(value, 40))}</font>",
                },
            }
            for label, value in fields
        ],
    }


def _status_text(response: QueryResponse) -> str:
    if response.execution_enabled:
        if response.execution_status == "success":
            return (
                f"**已查到 {response.row_count} 条结果**\n"
                f"<font color='grey'>{_md(response.execution_mode or 'unknown')} · "
                f"{_md(response.sql_source or 'unknown')}</font>"
            )
        if response.execution_error:
            return f"**查询执行异常**\n{_md(_clip(response.execution_error, 500))}"
        return f"**查询执行状态：** {_md(response.execution_status)}"

    return "**已生成 SQL，当前为测试模式，未执行真实查询。**"


def _mode_block(response: QueryResponse) -> Card:
    llm_enabled = bool(response.query_plan.llm_enabled)
    llm_generated = bool(response.llm_sql_detail.generated or response.llm_sql)
    llm_adopted = bool(response.llm_sql_adopted or response.query_plan.llm_adopted)
    not_adopted_reason = _llm_sql_not_adopted_reason(response)
    if not llm_enabled:
        llm_state = "未启用"
    elif llm_adopted:
        llm_state = "已采纳"
    elif llm_generated:
        llm_state = "已生成，未采纳"
    else:
        llm_state = "启用，未生成"
    reason_text = _humanize_llm_not_adopted_reason(not_adopted_reason)

    if response.sql_source.startswith("llm"):
        sql_mode = "LLM SQL"
    elif response.sql_source == "template_fallback":
        sql_mode = "规则模板回退"
    elif "semantic_rebuilt" in response.sql_source:
        sql_mode = "语义重建"
    else:
        sql_mode = "规则模板"

    execution_state = (
        f"已执行（{response.execution_mode or 'unknown'}）"
        if response.execution_enabled and response.execution_status == "success"
        else f"未执行（{response.execution_mode or 'disabled'}）"
    )
    if response.execution_enabled and response.execution_status not in {"success", "skipped"}:
        execution_state = f"{response.execution_status}（{response.execution_mode or 'unknown'}）"

    lines = [
        "**当前模式**",
        f"- SQL：{_md(sql_mode)} · `{_md(response.sql_source or 'unknown')}`",
        f"- LLM SQL：{_md(llm_state)}",
        f"- 执行：{_md(execution_state)}",
    ]
    if llm_enabled and not llm_adopted and reason_text:
        lines.insert(3, f"- 未采纳原因：{_md(reason_text)}")
    return _plain_markdown("\n".join(lines))


def _llm_sql_not_adopted_reason(response: QueryResponse) -> str:
    llm_adopted = bool(response.llm_sql_adopted or response.query_plan.llm_adopted)
    if llm_adopted or (response.sql_source or "").startswith("llm"):
        return ""
    if response.query_plan.llm_fallback_reason:
        return response.query_plan.llm_fallback_reason
    if response.llm_sql_validation.errors:
        return "llm_sql_validation_failed:" + ";".join(response.llm_sql_validation.errors[:3])
    if response.llm_sql_detail.error:
        return response.llm_sql_detail.error
    return ""


def _humanize_llm_not_adopted_reason(raw_reason: str) -> str:
    raw_reason = (raw_reason or "").strip()
    if not raw_reason:
        return ""

    reason_body = raw_reason
    if reason_body.startswith("llm_sql_validation_failed:"):
        reason_body = reason_body.removeprefix("llm_sql_validation_failed:")
    signals = [part.strip() for part in reason_body.split(";") if part.strip()]
    if not signals:
        signals = [raw_reason]

    friendly: list[str] = []
    for signal in signals:
        text = _friendly_llm_signal(signal)
        if text and text not in friendly:
            friendly.append(text)
        if len(friendly) >= 2:
            break

    if not friendly:
        friendly = ["LLM 生成的 SQL 没有通过口径或安全校验，已自动回退到规则模板"]

    return "；".join(friendly)


def _friendly_llm_signal(signal: str) -> str:
    signal = (signal or "").strip()
    if not signal:
        return ""
    if signal == "llm_sql_not_generated" or signal == "empty_sql":
        return "LLM 没有生成有效 SQL，已使用规则模板"
    if signal.startswith("date_semantics:"):
        return "时间条件没有按业务日期口径生成"
    if signal.startswith("mc_syntax:"):
        return "SQL 使用了当前执行引擎不支持的函数或日期写法"
    if signal.startswith("unknown_field:"):
        return "使用了知识库未确认的字段"
    if signal.startswith("unknown_table:"):
        return "使用了知识库未确认的数据表"
    if signal.startswith("missing_question_filter:city_name") or signal.startswith("missing_city_filter"):
        return "漏掉了问题中的城市筛选条件"
    if signal.startswith("missing_question_filter:standard_name") or signal.startswith("missing_item_filter"):
        return "漏掉了问题中的品项筛选条件"
    if signal.startswith("city_filter_should_use_regexp_or_like"):
        return "城市筛选没有使用模糊匹配，可能无法命中标准城市名"
    if signal.startswith("item_filter_should_use_regexp_or_like"):
        return "品项筛选没有使用模糊匹配，可能无法命中标准品项名"
    if signal.startswith("missing_dp_filter") or signal.startswith("invalid_dp_filter"):
        return "缺少正确的分区快照条件"
    if signal.startswith("missing_is_valid_filter"):
        return "缺少有效核销记录过滤条件"
    if signal.startswith("missing_executed_date_filter"):
        return "缺少核销业务日期条件"
    if signal.startswith("top_n_semantics") or signal.startswith("order_by_without_limit"):
        return "TOP 排名缺少正确的排序或数量限制"
    if signal.startswith("business_semantics:"):
        return "业务指标口径约束未满足"
    if signal.startswith("division_without_nullif"):
        return "比率计算缺少除零保护"
    if signal.startswith("forbidden_statement"):
        return "SQL 类型不安全，只允许查询语句"
    return "LLM 生成的 SQL 没有通过口径或安全校验，已自动回退到规则模板"


def _result_blocks(rows: list[dict[str, Any]]) -> list[Card]:
    keys = _select_columns(rows)
    if len(keys) >= 2 and _column_type(rows, keys[1]) == "number":
        return [_ranking_chart(rows, keys[0], keys[1]), _ranking_list(rows, keys[0], keys[1])]
    return [_result_table(rows)]


def _ranking_chart(rows: list[dict[str, Any]], label_key: str, value_key: str) -> Card:
    values = []
    for idx, row in enumerate(rows, start=1):
        value = _number_value(row.get(value_key))
        if value is None:
            continue
        full_name = str(row.get(label_key, "") or "")
        name = _chart_label(full_name, idx)
        values.append(
            {
                "rank": idx,
                "name": f"{idx}. {name}",
                "value": round(value, 4),
            }
        )

    if not values:
        return _ranking_list(rows, label_key, value_key)

    height = min(320, max(200, 42 * len(values) + 72))
    return {
        "tag": "chart",
        "element_id": "ranking_chart",
        "aspect_ratio": "4:3",
        "color_theme": "brand",
        "height": f"{height}px",
        "preview": True,
        "chart_spec": {
            "type": "bar",
            "data": {"values": values},
            "direction": "horizontal",
            "xField": "value",
            "yField": "name",
            "bar": {
                "style": {
                    "fill": "#2E9E6F",
                }
            },
            "label": {
                "visible": True,
                "position": "right",
                "style": {
                    "fill": "#137333",
                    "fontWeight": 600,
                },
            },
            "axes": [
                {
                    "orient": "bottom",
                    "grid": {"visible": False},
                    "label": {"style": {"fill": "#8F959E"}},
                },
                {
                    "orient": "left",
                    "label": {"style": {"fill": "#4E5969", "fontSize": 12}},
                },
            ],
        },
    }


def _ranking_list(rows: list[dict[str, Any]], label_key: str, value_key: str) -> Card:
    lines = ["**门店明细**"]
    for idx, row in enumerate(rows, start=1):
        label = _one_line(row.get(label_key, ""), 52)
        value = _format_number(row.get(value_key))
        lines.append(f"{idx}. {_md(label)}  <font color='green'>{_md(value)}</font>")
    return {
        "tag": "markdown",
        "content": "\n".join(lines),
        "text_size": "normal",
    }


def _result_table(rows: list[dict[str, Any]]) -> Card:
    keys = _select_columns(rows)
    columns = [
        {
            "name": f"c{idx}",
            "display_name": _display_name(key),
            "data_type": _column_type(rows, key),
            "width": "62%" if idx == 0 else "auto",
            "horizontal_align": "left" if idx == 0 else "right",
        }
        for idx, key in enumerate(keys)
    ]
    table_rows = []
    for row in rows:
        table_rows.append({f"c{idx}": _cell_value(row.get(key)) for idx, key in enumerate(keys)})
    return {
        "tag": "table",
        "columns": columns,
        "rows": table_rows,
        "page_size": min(max(len(table_rows), 1), 5),
        "row_height": "middle",
        "row_max_height": "72px",
        "freeze_first_column": True,
        "header_style": {
            "background_style": "grey",
            "bold": True,
            "lines": 1,
        },
    }


def _plain_markdown(content: str) -> Card:
    return {
        "tag": "markdown",
        "content": content,
        "text_size": "normal",
    }


def _sql_block(sql: str) -> Card:
    formatted_sql = _format_sql_for_card(sql)
    return {
        "tag": "collapsible_panel",
        "expanded": False,
        "header": {
            "title": {"tag": "plain_text", "content": "SQL"},
            "background_color": "grey-50",
        },
        "padding": "8px",
        "border": {"color": "grey-200", "corner_radius": "6px"},
        "elements": [
            {
                "tag": "markdown",
                "content": "```sql\n" + _clip(formatted_sql, 3200) + "\n```",
                "text_size": "notation",
            }
        ],
    }


def _feedback_actions(response: QueryResponse) -> Card:
    question = (
        response.original_question
        or response.query_plan.original_question
        or response.question_summary
    )
    resolved_question = response.resolved_question or response.query_plan.original_question or question
    contract = response.query_plan.semantic_contract
    base_value = {
        "action": "reflection_feedback",
        "question": _clip(question, 240),
        "resolved_question": _clip(resolved_question, 300),
        "template_id": response.query_plan.template_id or contract.template_id,
        "sql_source": response.sql_source or "",
        "sql_preview": _clip(response.sql or "", 1200),
    }
    if not settings.feishu_card_callback_enabled:
        return _feedback_chips()
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "horizontal_spacing": "8px",
        "columns": [
            {
                "tag": "column",
                "width": "auto",
                "vertical_align": "top",
                "elements": [_feedback_button("口径不对", "wrong_caliber", base_value)],
            },
            {
                "tag": "column",
                "width": "auto",
                "vertical_align": "top",
                "elements": [_feedback_button("字段不对", "wrong_field", base_value)],
            },
            {
                "tag": "column",
                "width": "auto",
                "vertical_align": "top",
                "elements": [_feedback_button("结果异常", "wrong_result", base_value)],
            },
            {
                "tag": "column",
                "width": "auto",
                "vertical_align": "top",
                "elements": [_feedback_button("SQL报错", "sql_error", base_value)],
            },
        ],
    }


def _feedback_chips() -> Card:
    return _plain_markdown(
        "反馈：`口径不对`  `字段不对`  `结果异常`  `SQL报错`"
    )


def _feedback_button(text: str, feedback_type: str, base_value: dict[str, Any]) -> Card:
    value = dict(base_value)
    value["feedback_type"] = feedback_type
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": text},
        "type": "default",
        "width": "default",
        "size": "small",
        "value": value,
        "behaviors": [
            {
                "type": "callback",
                "value": value,
            }
        ],
    }


def _notice_block(content: str, color: str = "green") -> Card:
    return {
        "tag": "column_set",
        "flex_mode": "none",
        "columns": [
            {
                "tag": "column",
                "width": "weighted",
                "weight": 1,
                "background_style": f"{color}-50",
                "padding": "12px",
                "vertical_spacing": "4px",
                "elements": [
                    {
                        "tag": "markdown",
                        "content": content,
                        "text_size": "normal",
                    }
                ],
            }
        ],
    }


def _select_columns(rows: list[dict[str, Any]]) -> list[str]:
    keys: list[str] = []
    for row in rows:
        for key in row.keys():
            if key not in keys:
                keys.append(key)
    return keys[:4] or ["结果"]


def _display_name(key: str) -> str:
    mapping = {
        "sy_hospital_name": "门店",
        "hospital_name": "门店",
        "tenant_name": "门店",
        "store_name": "门店",
        "total_income": "核销收入",
        "exe_income": "核销收入",
        "exe_amount": "核销GMV",
        "pay_amount": "支付金额",
        "pay_income": "支付收入",
        "cnt": "数量",
        "count": "数量",
    }
    return mapping.get(key, key)


def _column_type(rows: list[dict[str, Any]], key: str) -> str:
    for row in rows:
        value = row.get(key)
        if value is not None:
            return "number" if _number_value(value) is not None else "text"
    return "text"


def _cell_value(value: Any) -> Any:
    if value is None:
        return ""
    number = _number_value(value)
    if number is not None:
        return round(number, 4)
    return _clip(str(value), 120)


def _format_number(value: Any) -> str:
    number = _number_value(value)
    if number is not None:
        return f"{number:,.2f}"
    return _one_line(value, 32)


def _number_value(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            return float(Decimal(text))
        except (InvalidOperation, ValueError):
            return None
    return None


def _chart_label(text: str, fallback_rank: int) -> str:
    match = re.search(r"\bNo\.\s*\d+\b", text, flags=re.IGNORECASE)
    if match:
        return match.group(0).replace(" ", "")
    return _one_line(text, 18) or f"TOP{fallback_rank}"


def _format_sql_for_card(sql: str) -> str:
    value = _normalize_sql_whitespace(sql.strip().rstrip(";"))
    if not value:
        return ""

    keyword_patterns = [
        r"UNION\s+ALL",
        r"LEFT\s+JOIN",
        r"RIGHT\s+JOIN",
        r"INNER\s+JOIN",
        r"FULL\s+JOIN",
        r"GROUP\s+BY",
        r"ORDER\s+BY",
        r"SELECT",
        r"FROM",
        r"WHERE",
        r"HAVING",
        r"LIMIT",
        r"ON",
        r"AND",
        r"OR",
    ]
    for pattern in keyword_patterns:
        value = re.sub(rf"\s+\b({pattern})\b", r"\n\1", value, flags=re.IGNORECASE)
    value = re.sub(
        r"(?<!LEFT)(?<!RIGHT)(?<!INNER)(?<!FULL)\s+\b(JOIN)\b",
        r"\n\1",
        value,
        flags=re.IGNORECASE,
    )

    value = _break_top_level_commas(value)
    lines = []
    for raw_line in value.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith(("ON ", "AND ", "OR ")):
            line = "  " + line
        elif lines and not upper.startswith(
            (
                "SELECT",
                "FROM",
                "LEFT JOIN",
                "RIGHT JOIN",
                "INNER JOIN",
                "FULL JOIN",
                "JOIN",
                "WHERE",
                "GROUP BY",
                "ORDER BY",
                "HAVING",
                "LIMIT",
                "UNION",
            )
        ):
            line = "    " + line
        lines.extend(_wrap_sql_line(line, width=96))
    return "\n".join(lines) + ";"


def _normalize_sql_whitespace(sql: str) -> str:
    result: list[str] = []
    quote: str | None = None
    pending_space = False

    for char in sql:
        if quote:
            result.append(char)
            if char == quote:
                quote = None
            continue
        if char in {"'", '"', "`"}:
            if pending_space and result:
                result.append(" ")
                pending_space = False
            quote = char
            result.append(char)
            continue
        if char.isspace():
            pending_space = True
            continue
        if pending_space and result:
            result.append(" ")
        pending_space = False
        result.append(char)
    return "".join(result).strip()


def _break_top_level_commas(sql: str) -> str:
    result: list[str] = []
    quote: str | None = None
    depth = 0
    for char in sql:
        if quote:
            result.append(char)
            if char == quote:
                quote = None
            continue
        if char in {"'", '"', "`"}:
            quote = char
            result.append(char)
            continue
        if char == "(":
            depth += 1
        elif char == ")" and depth > 0:
            depth -= 1
        if char == "," and depth == 0:
            result.append(",\n")
            continue
        result.append(char)
    return "".join(result)


def _wrap_sql_line(line: str, width: int) -> list[str]:
    if len(line) <= width:
        return [line]

    indent = line[: len(line) - len(line.lstrip())]
    wrapped: list[str] = []
    current = line
    continuation_indent = indent + "    "
    while len(current) > width:
        split_at = current.rfind(" ", 0, width)
        if split_at <= len(indent):
            split_at = width
        wrapped.append(current[:split_at].rstrip())
        current = continuation_indent + current[split_at:].strip()
    if current.strip():
        wrapped.append(current)
    return wrapped


def _md(text: str) -> str:
    return html.escape(str(text or ""), quote=False)


def _one_line(text: str, max_chars: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= max_chars:
        return value
    return value[: max_chars - 1].rstrip() + "…"
