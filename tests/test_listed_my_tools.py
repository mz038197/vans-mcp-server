"""Each My Tool as its own tool on the list, only for the accounts in MY_TOOLS_DIRECT (ADR 0007).

The fake Device answers list_my_tools as VCStage does (vcstage, shell/my_tools.py).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import fastmcp
import pytest
from fastmcp.settings import Settings

from test_cloud_tools import UsageSpy
from test_device_relay import (
    ALICE,
    ALICE_LAST_WEEK,
    BOB,
    call_tool,
    call_tool_result,
    tool_list,
)
from test_my_tools import ENTRIES, MY_TOOLS, connect, portal  # noqa: F401 (fixtures)

ORDER_SNACK = {
    "tool_name": "order_snack",
    "title": "登記點心",
    "purpose": "幫一位同學登記一份點心。",
    "values": [
        {"name": "name", "label": "名字", "type": "text", "required": True},
        {"name": "count", "label": "份數", "type": "integer", "required": True},
        {"name": "price", "label": "價錢", "type": "decimal", "required": False},
        {"name": "paid", "label": "付錢了嗎", "type": "yes_no", "required": False},
    ],
    "usable": True,
}

# The same name on another student's computer, with other values.
ORDER_BY_NUMBER = {
    "tool_name": "order_snack",
    "title": "點心數量",
    "purpose": "",
    "values": [{"name": "number", "label": "數量", "type": "integer", "required": False}],
    "usable": True,
}
BOTH = "classroom:1234,classroom:5678"


@pytest.fixture
def direct(portal, monkeypatch):  # noqa: F811
    """Start the service with one value of MY_TOOLS_DIRECT (None: not set)."""

    def start(accounts: str | None, *, testers: str | None = None):
        monkeypatch.delenv("MY_TOOLS_DIRECT", raising=False)
        if accounts is not None:
            monkeypatch.setenv("MY_TOOLS_DIRECT", accounts)
        return portal(testers)

    return start


def vcstage(*tools: dict):
    """A Device whose VCStage has these tools. It answers a use with the values it got."""

    def answer(message: dict) -> dict:
        if message["tool"] == "list_my_tools":
            return {"ok": True, "result": {"ok": True, "tools": list(tools)}}
        return {"ok": True, "result": {"ok": True, "result": message["arguments"]}}

    return answer


def forget_the_question_on_connect(*devices) -> None:
    """The service asks each new Device for its list one time. Leave it out of ``seen``."""
    for device in devices:
        deadline = time.monotonic() + 5
        while not device.seen:
            assert time.monotonic() < deadline, "no question on connect"
            time.sleep(0.005)
        [question] = device.seen
        assert question["tool"] == "list_my_tools"
        device.seen.clear()


def my_tools(tools: list[dict]) -> dict[str, dict]:
    return {tool["name"]: tool for tool in tools if tool["name"].startswith("my_")}


# --- the list -------------------------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES)
def test_the_list_has_the_students_tool_with_its_purpose_and_values(
    direct, connect, entry  # noqa: F811
):
    client = direct("classroom:1234")
    connect(client, ALICE, answer=vcstage(ORDER_SNACK))

    listed = my_tools(tool_list(client, ALICE, entry))

    assert set(listed) == {"my_order_snack"}
    tool = listed["my_order_snack"]
    first, purpose, rules = tool["description"].split("\n")
    assert first == "學生自己做的工具：登記點心"
    assert purpose == "幫一位同學登記一份點心。"
    for rule in ("缺少必填的值時，先問使用者", "學生要先在自己的電腦上允許", "result.ok", "不要自己重試"):
        assert rule in rules
    assert tool["inputSchema"] == {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "名字"},
            "count": {"type": "integer", "description": "份數"},
            "price": {"type": "number", "description": "價錢"},
            "paid": {"type": "boolean", "description": "付錢了嗎"},
        },
        "required": ["name", "count"],
    }
    assert "outputSchema" not in tool


def test_a_tool_without_a_purpose_or_required_values_has_no_empty_parts(
    direct, connect  # noqa: F811
):
    client = direct("classroom:1234")
    connect(client, ALICE, answer=vcstage(ORDER_BY_NUMBER))

    tool = my_tools(tool_list(client, ALICE, "/mcp/"))["my_order_snack"]

    assert "" not in tool["description"].split("\n")
    assert "required" not in tool["inputSchema"]


@pytest.mark.parametrize(
    "unreadable",
    [
        "order_snack",
        {"tool_name": "half"},
        {**ORDER_SNACK, "tool_name": "half", "title": None},
        {**ORDER_SNACK, "tool_name": "half", "purpose": "\ud83d"},
        {**ORDER_SNACK, "tool_name": "half", "values": [{"name": "a", "label": "a"}]},
        {
            **ORDER_SNACK,
            "tool_name": "half",
            "values": [{"name": "a", "label": "a", "type": "list", "required": True}],
        },
    ],
)
def test_a_tool_that_cannot_be_read_does_not_stop_the_others(
    direct, connect, unreadable  # noqa: F811
):
    client = direct("classroom:1234")
    connect(client, ALICE, answer=vcstage(unreadable, ORDER_SNACK))

    tools = tool_list(client, ALICE, "/mcp/")

    assert set(my_tools(tools)) == {"my_order_snack"}
    assert "web_search" in {tool["name"] for tool in tools}


@pytest.mark.parametrize(
    "reply",
    [
        {"ok": False, "error": "vcstage_not_running", "message": "VCStage 沒有開"},
        {"ok": True, "result": {"ok": False, "error": "x"}},
        {"ok": True, "result": "x"},
        {"ok": True, "result": {"ok": True, "tools": None}},
    ],
)
def test_without_a_list_the_built_in_tools_are_still_there(
    direct, connect, reply  # noqa: F811
):
    before = tool_list(direct(None), ALICE, "/mcp/")
    client = direct("classroom:1234")
    connect(client, ALICE, answer=lambda _m: reply)

    assert tool_list(client, ALICE, "/mcp/") == before


# --- a call ---------------------------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES)
def test_a_call_reaches_the_device_without_the_prefix_and_without_a_list(
    direct, connect, entry  # noqa: F811
):
    client = direct("classroom:1234")
    device = connect(client, ALICE, answer=vcstage(ORDER_SNACK))
    forget_the_question_on_connect(device)
    # VCStage checks the values, so a wrong type and an unknown value go through.
    values = {"name": 5, "device": "小明"}

    answer = call_tool(client, ALICE, "my_order_snack", values, entry=entry)

    arguments = {"tool_name": "order_snack", "values": values}
    [call] = device.seen
    assert (call["tool"], call["arguments"]) == ("use_my_tool", arguments)
    assert answer == {
        "ok": True,
        "device": "ALICE-PC",
        "result": {"ok": True, "result": arguments},
    }


def test_only_one_prefix_is_removed(direct, connect):  # noqa: F811
    client = direct("classroom:1234")
    device = connect(client, ALICE, answer=vcstage())
    forget_the_question_on_connect(device)

    call_tool(client, ALICE, "my_my_notes")

    [call] = device.seen
    assert call["arguments"] == {"tool_name": "my_notes", "values": {}}


def test_a_call_without_a_device_says_how_to_connect(direct):
    client = direct("classroom:1234")

    assert call_tool(client, ALICE, "my_order_snack")["error"] == "no_device"


# --- the built-in tools do not change -------------------------------------


@pytest.mark.parametrize("tool", ["notion_search_pages", "no_such_tool"])
def test_a_call_of_another_name_sends_nothing_to_the_device(
    direct, connect, tool  # noqa: F811
):
    client = direct("classroom:1234")
    device = connect(client, ALICE, answer=vcstage(ORDER_SNACK))
    forget_the_question_on_connect(device)
    sdk_memory = client.app_module.mcp._mcp_server._tool_cache

    sdk_memory.clear()
    call_tool_result(client, ALICE, tool, {"query": "x"})
    call_tool_result(client, ALICE, tool, {"query": "x"})  # the memory is full now
    assert device.seen == []

    tool_list(client, ALICE, "/mcp/")
    assert [call["tool"] for call in device.seen] == ["list_my_tools"]


def test_a_students_tool_with_a_built_in_name_does_not_change_the_built_in_tool(
    direct, connect  # noqa: F811
):
    before = tool_list(direct(None), ALICE, "/mcp/")
    client = direct("classroom:1234")
    same_name = {**ORDER_SNACK, "tool_name": "notion_search_pages", "version": "9"}
    device = connect(client, ALICE, answer=vcstage(same_name))

    tools = tool_list(client, ALICE, "/mcp/")

    listed = my_tools(tools)
    assert set(listed) == {"my_notion_search_pages"}
    assert [tool for tool in tools if tool["name"] not in listed] == before
    assert "version" not in str(listed["my_notion_search_pages"].get("_meta"))
    device.seen.clear()
    call_tool_result(client, ALICE, "notion_search_pages", {"query": "x"})
    assert device.seen == []


def test_no_built_in_tool_has_the_prefix(direct):
    tools = tool_list(direct(None, testers="classroom:1234"), ALICE, "/mcp/")

    assert MY_TOOLS <= {tool["name"] for tool in tools}
    assert my_tools(tools) == {}


def test_the_sdk_does_not_keep_a_students_tool_after_a_list(
    direct, connect  # noqa: F811
):
    client = direct("classroom:1234")
    connect(client, ALICE, answer=vcstage(ORDER_SNACK))

    assert my_tools(tool_list(client, ALICE, "/mcp/"))

    sdk_memory = client.app_module.mcp._mcp_server._tool_cache
    assert "web_search" in sdk_memory
    assert [name for name in sdk_memory if name.startswith("my_")] == []


def test_the_environment_cannot_turn_on_the_input_check_of_the_sdk(
    direct, connect, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("FASTMCP_STRICT_INPUT_VALIDATION", "true")
    monkeypatch.setattr(fastmcp, "settings", Settings())
    assert fastmcp.settings.strict_input_validation is True
    client = direct(BOTH)
    connect(client, ALICE, "ALICE-PC", answer=vcstage(ORDER_SNACK))
    connect(client, BOB, "BOB-PC", answer=vcstage(ORDER_BY_NUMBER))

    assert client.app_module.mcp.strict_input_validation is False
    for key in (ALICE, BOB):
        tool_list(client, key, "/mcp/")
    for key, values in ((ALICE, {"name": "小明", "count": 1}), (BOB, {"number": 2})):
        answer = call_tool(client, key, "my_order_snack", values)
        assert answer["result"]["result"]["values"] == values


# --- who gets them --------------------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES)
def test_each_account_sees_and_calls_only_its_own_tools(
    direct, connect, entry  # noqa: F811
):
    client = direct(BOTH)
    only_a = {**ORDER_SNACK, "tool_name": "only_a"}
    only_b = {**ORDER_SNACK, "tool_name": "only_b"}
    alice = connect(client, ALICE, "ALICE-PC", answer=vcstage(ORDER_SNACK, only_a))
    bob = connect(client, BOB, "BOB-PC", answer=vcstage(ORDER_BY_NUMBER, only_b))

    def seen_by(key: str) -> dict[str, str]:
        listed = my_tools(tool_list(client, key, entry))
        return {name: tool["description"].split("\n")[0] for name, tool in listed.items()}

    with ThreadPoolExecutor(max_workers=10) as pool:
        lists = list(pool.map(seen_by, [ALICE, BOB] * 20))

    title = "學生自己做的工具："
    for_alice = {"my_order_snack": f"{title}登記點心", "my_only_a": f"{title}登記點心"}
    for_bob = {"my_order_snack": f"{title}點心數量", "my_only_b": f"{title}登記點心"}
    assert lists == [for_alice, for_bob] * 20

    alice.seen.clear()
    bob.seen.clear()
    answer = call_tool(client, BOB, "my_only_a", entry=entry)
    assert answer["device"] == "BOB-PC"  # and VCStage there says that it has no only_a
    assert (len(alice.seen), len(bob.seen)) == (0, 1)


def test_another_class_session_of_the_same_student_gets_nothing(
    direct, connect  # noqa: F811
):
    client = direct("classroom:1234")
    device = connect(client, ALICE, answer=vcstage(ORDER_SNACK))
    forget_the_question_on_connect(device)

    assert my_tools(tool_list(client, ALICE_LAST_WEEK, "/mcp/")) == {}
    assert call_tool(client, ALICE_LAST_WEEK, "my_order_snack")["error"] == "no_device"
    assert device.seen == []


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("accounts", [None, "", "classroom:5678", "personal:1234"])
def test_an_account_that_is_not_on_the_list_sees_no_change(
    direct, connect, entry, accounts  # noqa: F811
):
    before = tool_list(direct(None, testers="classroom:1234"), ALICE, entry)
    client = direct(accounts, testers="classroom:1234")
    device = connect(client, ALICE, answer=vcstage(ORDER_SNACK))

    assert tool_list(client, ALICE, entry) == before
    refused = call_tool_result(client, ALICE, "my_order_snack", entry=entry)
    assert refused["isError"] is True
    assert refused["content"][0]["text"] == "Unknown tool: 'my_order_snack'"
    assert device.seen == []

    # The two shared tools still work.
    for tool in ("list_my_tools", "use_my_tool"):
        assert call_tool(client, ALICE, tool, entry=entry)["ok"] is True


def test_the_two_settings_do_not_change_each_other(direct, connect):  # noqa: F811
    only_listed = direct("classroom:1234")
    connect(only_listed, ALICE, answer=vcstage(ORDER_SNACK))
    names = {tool["name"] for tool in tool_list(only_listed, ALICE, "/mcp/")}
    assert "my_order_snack" in names
    assert not MY_TOOLS & names

    both = direct("classroom:1234", testers="classroom:1234")
    connect(both, ALICE, answer=vcstage(ORDER_SNACK))
    names = {tool["name"] for tool in tool_list(both, ALICE, "/mcp/")}
    assert {"my_order_snack", *MY_TOOLS} <= names


# --- usage ----------------------------------------------------------------


def test_usage_has_the_shared_name_and_nothing_of_the_student(
    direct, connect  # noqa: F811
):
    client = direct("classroom:1234")
    client.app_module.usage = UsageSpy()
    connect(client, ALICE, answer=vcstage(ORDER_SNACK))

    tool_list(client, ALICE, "/mcp/")
    assert client.app_module.usage.rows == []
    call_tool(client, ALICE, "my_order_snack", {"name": "小明"})

    [row] = client.app_module.usage.rows
    assert isinstance(row.pop("latency_ms"), int)
    assert row == {
        "tool_name": "my_tool_direct",
        "success": True,
        "user_id": 1234,
        "error_type": None,
    }
