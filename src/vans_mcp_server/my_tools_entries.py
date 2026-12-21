"""Turn one answer of VCStage to list_my_tools into entries for the tool list (ADR 0007).

This module knows nothing about Devices or MCP. The answer comes from a student's
computer, so nothing in it is sure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PREFIX = "my_"
RULES = (
    "使用規則：缺少必填的值時，先問使用者，不要自己填。"
    "學生要先在自己的電腦上允許，工具才會執行。"
    "讀回答裡的 result.ok：是 false 時表示沒有做完，不要說已完成。"
    "失敗後不要自己重試，先把 message 告訴使用者。"
)
_JSON_TYPES = {
    "text": "string",
    "integer": "integer",
    "decimal": "number",
    "yes_no": "boolean",
}


@dataclass(frozen=True)
class ListedEntry:
    """One Listed My Tool as the agent reads it."""

    name: str
    description: str
    parameters: dict[str, Any]


def entries_from_answer(answer: Any) -> list[ListedEntry]:
    """The entries of the tools that can be used. A tool that cannot be read is left out."""
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        return []
    tools = answer.get("tools")
    entries = []
    for tool in tools if isinstance(tools, list) else []:
        try:
            if tool["usable"] is True:
                entries.append(_entry(tool))
        except (KeyError, TypeError, ValueError):
            continue
    return entries


# This service does not know the tools after these of one computer (ADR 0007).
MAX_KNOWN_TOOLS = 200
# A model does not accept a longer name, so no call can have one.
_MAX_KNOWN_NAME = 64


def known_tool_names(answer: Any) -> frozenset[str] | None:
    """The names, without the prefix, of the first 200 tools, also those not on the list.

    None when ``answer`` is not a list of tools, for example an error.
    """
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        return None
    tools = answer.get("tools")
    if not isinstance(tools, list):
        return None
    names = set()
    for tool in tools[:MAX_KNOWN_TOOLS]:
        try:
            name = _text(tool["tool_name"])
        except (KeyError, TypeError, ValueError):
            continue
        if len(name) <= _MAX_KNOWN_NAME:
            names.add(name)
    return frozenset(names)


def _entry(tool: dict[str, Any]) -> ListedEntry:
    parts = [f"學生自己做的工具：{_text(tool['title'])}", _text(tool["purpose"]), RULES]
    return ListedEntry(
        name=PREFIX + _text(tool["tool_name"]),
        description="\n".join(part for part in parts if part),
        parameters=_parameters(tool["values"]),
    )


def _parameters(values: list[dict[str, Any]]) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            _text(value["name"]): {
                "type": _JSON_TYPES[value["type"]],
                "description": _text(value["label"]),
            }
            for value in values
        },
    }
    required = [value["name"] for value in values if value["required"] is True]
    if required:
        schema["required"] = required
    return schema


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("not a text")
    value.encode()  # half a character cannot be sent, and would stop the whole list
    return value
