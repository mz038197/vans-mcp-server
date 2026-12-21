"""Turn one answer of VCStage to list_my_tools into entries for the tool list (ADR 0007).

This module knows nothing about Devices or MCP. The answer comes from a student's
computer, so nothing in it is sure. One text in it can have millions of characters, and
all students wait during the work here. So cut a text or check its length first.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

PREFIX = "my_"
TITLE_LENGTH = 40
PURPOSE_LENGTH = 500
LABEL_LENGTH = 100
REASON_LENGTH = 300
PLACE_LENGTH = 100  # tools/<name>.py and the line. A real one is always shorter
NAME_LENGTH = 64  # of a name on the list, with the prefix, and of a value name
MOST_VALUES = 20
MOST_ENTRIES = 20  # for one Owner, also with several computers
MOST_KNOWN_TOOLS = 200  # of one computer. This service does not know the tools after them
RULES = (
    "使用規則：缺少必填的值時，先問使用者，不要自己填。"
    "學生要先在自己的電腦上允許，工具才會執行。"
    "讀回答裡的 result.ok：是 false 時表示沒有做完，不要說已完成。"
    "失敗後不要自己重試，先把 message 告訴使用者。"
)
MOST_BLANKS = 500  # read before the first word of a text. A real text has fewer
# Control characters, and the line breaks of Unicode, become spaces.
_BREAKS = dict.fromkeys([*range(0x20), *range(0x7F, 0xA0), 0x2028, 0x2029], " ")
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
    usable: bool


def entries_from_answer(answer: Any) -> list[ListedEntry]:
    """The entries of one answer, in the order of the list.

    A tool that cannot be read, or that a model does not accept, is left out.
    """
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        return []
    tools = answer.get("tools")
    entries = []
    for tool in tools if isinstance(tools, list) else []:
        try:
            entries.append(_entry(tool))
        except (KeyError, TypeError, ValueError):
            continue
    return first_entries(entries)


def first_entries(entries: Iterable[ListedEntry]) -> list[ListedEntry]:
    """Order and cut the entries of one Owner: usable tools first, then broken ones.

    When a name comes more than one time, the first entry with that name stays.
    """
    by_name: dict[str, ListedEntry] = {}
    for entry in entries:
        by_name.setdefault(entry.name, entry)
    ordered = sorted(by_name.values(), key=lambda entry: (not entry.usable, entry.name))
    return ordered[:MOST_ENTRIES]


def known_tool_names(answer: Any) -> frozenset[str] | None:
    """The names, without the prefix, of the first 200 tools, also those not on the list.

    A name longer than ``NAME_LENGTH`` is left out, because no call can have it.

    None when ``answer`` is not a list of tools, for example an error.
    """
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        return None
    tools = answer.get("tools")
    if not isinstance(tools, list):
        return None
    names = (
        tool.get("tool_name") for tool in tools[:MOST_KNOWN_TOOLS] if isinstance(tool, dict)
    )
    return frozenset(
        name for name in names if isinstance(name, str) and _is_known_name(name)
    )


def _is_known_name(name: str) -> bool:
    if len(name) > NAME_LENGTH:
        return False
    try:
        name.encode()  # half a character cannot be sent
    except UnicodeEncodeError:
        return False
    return True


def _entry(tool: dict[str, Any]) -> ListedEntry:
    usable = tool["usable"]
    if not isinstance(usable, bool):
        raise TypeError("not a yes or no")
    parts = [
        f"學生自己做的工具：{_text(tool['title'], TITLE_LENGTH)}",
        "" if usable else _why_broken(tool),
        _text(tool["purpose"], PURPOSE_LENGTH),
        RULES,
    ]
    return ListedEntry(
        name=_name(PREFIX, tool["tool_name"]),
        description="\n".join(part for part in parts if part),
        parameters=_parameters(tool["values"]),
        usable=usable,
    )


def _why_broken(tool: dict[str, Any]) -> str:
    if type(tool["line"]) is not int:  # True is an int too
        raise TypeError("not a line number")
    if tool["line"].bit_length() > 64:  # str() of thousands of digits is slow
        raise ValueError("not a line number")
    file = _text(tool["file"], PLACE_LENGTH)
    place = _text(f"{file} 第 {tool['line']} 行", PLACE_LENGTH)
    return f"現在不能用：{place}：{_text(tool['reason'], REASON_LENGTH)}"


def _parameters(values: list[dict[str, Any]]) -> dict[str, Any]:
    if len(values) > MOST_VALUES:
        raise ValueError("too many values")
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            _name("", value["name"]): {
                "type": _JSON_TYPES[value["type"]],
                "description": _text(value["label"], LABEL_LENGTH),
            }
            for value in values
        },
    }
    if len(schema["properties"]) < len(values):
        raise ValueError("two values have the same name")
    required = [value["name"] for value in values if value["required"] is True]
    if required:
        schema["required"] = required
    return schema


def _name(prefix: str, name: str) -> str:
    """A name that each model accepts. One wrong name could stop all tools of the agent."""
    too_long = len(prefix) + len(name) > NAME_LENGTH
    if too_long or not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise ValueError("not a name for the list")
    return prefix + name


def _text(value: Any, length: int) -> str:
    """One line of at most ``length`` characters."""
    if not isinstance(value, str):
        raise TypeError("not a text")
    start = value[: MOST_BLANKS + length]
    start.encode()  # half a character cannot be sent, and would stop the whole list
    return start.translate(_BREAKS).strip()[:length]
