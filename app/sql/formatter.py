"""Small SQL pretty-printer for display-facing SQL strings."""

from __future__ import annotations

import re


def format_sql(sql: str, *, width: int = 96) -> str:
    """Format one-line SQL into a readable multi-line string.

    This is intentionally lightweight: it preserves SQL semantics and avoids
    parsing the full dialect, but it is good enough for LLM SQL display.
    """

    value = _normalize_sql_whitespace(str(sql or "").strip().rstrip(";"))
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
    lines: list[str] = []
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
        lines.extend(_wrap_sql_line(line, width=width))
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
