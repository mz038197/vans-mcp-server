"""list_my_tools and use_my_tool: forwarded like read_file, only for the testers (ADR 0007).

The fake Device and the Key Check answers are the ones from the relay tests.
"""

from __future__ import annotations

import importlib
import logging
from contextlib import ExitStack

import httpx
import pytest
from starlette.testclient import TestClient

from test_cloud_tools import UsageSpy
from test_device_relay import (
    ACCEPT,
    ALICE,
    BOB,
    INITIALIZE,
    FakeDevice,
    _router,
    _rpc_result,
    call_tool,
    call_tool_result,
    list_tools,
    tool_list,
)
from vans_mcp_server.key_check import KeyCheckClient

ENTRIES = ["/mcp/", "/mcp-oauth/"]
MY_TOOLS = {"list_my_tools", "use_my_tool"}
ORDER = {"tool_name": "order_snack", "values": {"name": "小明", "snack": "雞蛋糕"}}


@pytest.fixture
def portal(monkeypatch):
    """Start the service with one value of MY_TOOLS_TESTERS (None: not set)."""
    with ExitStack() as running:

        def start(testers: str | None) -> TestClient:
            monkeypatch.delenv("MCP_DEV_BYPASS_KEY", raising=False)
            monkeypatch.delenv("FLY_APP_NAME", raising=False)
            monkeypatch.delenv("MY_TOOLS_TESTERS", raising=False)
            if testers is not None:
                monkeypatch.setenv("MY_TOOLS_TESTERS", testers)
            import vans_mcp_server.app as app_module

            importlib.reload(app_module)
            app_module.auth.key_check = KeyCheckClient(
                vcr_url="https://router.test",
                service_credential="svc",
                transport=httpx.MockTransport(_router),
            )
            client = running.enter_context(TestClient(app_module.app))
            client.app_module = app_module
            return client

        yield start


@pytest.fixture
def connect(portal):
    """Connect fake Devices. They disconnect before the service stops, or it would hang."""
    devices: list[FakeDevice] = []

    def start(client: TestClient, key: str, name: str = "ALICE-PC", *, answer):
        devices.append(FakeDevice(client, key, name, answer=answer))
        return devices[-1]

    yield start
    for device in devices:
        device.disconnect()


def worked(_message: dict) -> dict:
    return {"ok": True, "result": {"ok": True}}


# --- a tester's call ------------------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize(
    ("tool", "arguments"), [("list_my_tools", {}), ("use_my_tool", ORDER)]
)
def test_a_testers_call_reaches_their_device_and_its_reply_is_the_answer(
    portal, connect, entry, tool, arguments
):
    client = portal("classroom:1234")
    device = connect(client, ALICE, answer=worked)

    answer = call_tool(client, ALICE, tool, arguments, entry=entry)

    [call] = device.seen
    assert (call["tool"], call["arguments"]) == (tool, arguments)
    assert answer == {"ok": True, "device": "ALICE-PC", "result": {"ok": True}}


@pytest.mark.parametrize(
    "result",
    [
        {"ok": True, "tool_name": "order_snack", "title": "登記點心", "result": "已登記"},
        {
            "ok": False,
            "error": "tool_not_found",
            "message": "沒有這個工具",
            "tools": [{"tool_name": "order_snack", "title": "登記點心"}],
        },
    ],
)
def test_the_answer_of_vcstage_is_passed_on_as_it_is(portal, connect, result):
    client = portal("classroom:1234")
    connect(client, ALICE, answer=lambda _m: {"ok": True, "result": result})

    assert call_tool(client, ALICE, "use_my_tool", ORDER) == {
        "ok": True,
        "device": "ALICE-PC",
        "result": result,
    }


def test_the_error_vcstage_not_running_is_passed_on(portal, connect):
    error = {"ok": False, "error": "vcstage_not_running", "message": "VCStage 沒有開"}
    client = portal("classroom:1234")
    connect(client, ALICE, answer=lambda _m: error)

    answer = call_tool(client, ALICE, "list_my_tools")

    assert answer == {"device": "ALICE-PC", **error}


@pytest.mark.parametrize(
    ("sent", "forwarded"),
    [
        ({"tool_name": "登記點心", "values": {"x": [1, None]}}, None),
        ({"tool_name": 5, "values": "小明"}, None),
        ({"tool_name": "", "values": None}, None),
        ({"tool_name": "show_orders"}, {"tool_name": "show_orders", "values": {}}),
        ({"tool_name": None, "values": {}}, None),
        # VCStage must see that the name is missing, to say so in Chinese.
        ({"values": {"name": "小明"}}, None),
        ({}, {"values": {}}),
    ],
)
def test_the_tool_name_and_the_values_are_not_checked_here(
    portal, connect, sent, forwarded
):
    client = portal("classroom:1234")
    device = connect(client, ALICE, answer=worked)

    call_tool(client, ALICE, "use_my_tool", sent)

    [call] = device.seen
    assert call["arguments"] == (forwarded or sent)


def test_a_call_without_a_tool_name_does_not_log_the_values(
    portal, connect, caplog, monkeypatch
):
    client = portal("classroom:1234")
    connect(client, ALICE, answer=worked)
    # FastMCP does not pass its log on to the root logger, where caplog listens.
    monkeypatch.setattr(logging.getLogger("fastmcp"), "propagate", True)

    call_tool_result(client, ALICE, "use_my_tool", {"values": {"name": "PRIVATE-1"}})

    assert "PRIVATE-1" not in caplog.text


@pytest.mark.parametrize(
    ("tool", "arguments"), [("list_my_tools", {}), ("use_my_tool", ORDER)]
)
def test_the_device_rules_are_those_of_read_file(portal, connect, tool, arguments):
    client = portal("classroom:1234")
    assert call_tool(client, ALICE, tool, arguments)["error"] == "no_device"

    desktop = connect(client, ALICE, "DESKTOP", answer=worked)
    laptop = connect(client, ALICE, "LAPTOP", answer=worked)

    assert call_tool(client, ALICE, tool, arguments)["error"] == "device_required"
    unknown = call_tool(client, ALICE, tool, {**arguments, "device": "PHONE"})
    assert unknown["error"] == "unknown_device"
    named = call_tool(client, ALICE, tool, {**arguments, "device": "LAPTOP"})
    assert named["device"] == "LAPTOP"
    assert desktop.seen == []
    [call] = laptop.seen
    assert call["arguments"] == arguments


# --- who gets the two tools -----------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES)
def test_only_a_tester_sees_the_two_tools(portal, entry):
    before = tool_list(portal(None), BOB, entry)

    client = portal("classroom:1234")

    assert tool_list(client, BOB, entry) == before
    assert list_tools(client, ALICE, entry) == {t["name"] for t in before} | MY_TOOLS
    assert not MY_TOOLS & {t["name"] for t in before}


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("list_my_tools", {}), ("use_my_tool", ORDER), ("use_my_tool", {})],
)
def test_another_accounts_call_gets_the_answer_of_a_name_that_does_not_exist(
    portal, connect, entry, tool, arguments
):
    client = portal("classroom:1234")
    device = connect(client, BOB, answer=worked)

    missing = call_tool_result(client, BOB, "no_such_tool", arguments, entry=entry)
    answer = call_tool_result(client, BOB, tool, arguments, entry=entry)

    assert missing["isError"] is True
    assert missing["content"][0]["text"] == "Unknown tool: 'no_such_tool'"
    missing["content"][0]["text"] = f"Unknown tool: '{tool}'"
    assert answer == missing
    assert device.seen == []


@pytest.mark.parametrize("testers", [None, "", "  ", ","])
def test_an_empty_list_gives_the_tools_to_nobody(portal, testers):
    client = portal(testers)

    assert not MY_TOOLS & list_tools(client, ALICE, "/mcp/")


@pytest.mark.parametrize(
    "testers", ["classroom:5678, classroom:1234", "personal:1,,classroom:1234,"]
)
def test_the_list_holds_several_accounts_divided_by_commas(portal, testers):
    assert MY_TOOLS <= list_tools(portal(testers), ALICE, "/mcp/")


@pytest.mark.parametrize(
    "testers", ["personal:1234", "classroom:12345", "1234", "classroom:", "student:1234"]
)
def test_an_entry_that_is_not_the_whole_account_gives_no_tools(portal, testers):
    assert not MY_TOOLS & list_tools(portal(testers), ALICE, "/mcp/")


def test_a_bad_entry_is_logged_and_the_other_entries_still_count(portal, caplog):
    client = portal("student:99,classroom:1234")

    assert "student:99" in caplog.text
    assert MY_TOOLS <= list_tools(client, ALICE, "/mcp/")


# --- usage ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "success", "error_type"),
    [
        # VCStage answered, so it is a success, also when the student's tool failed.
        ({"ok": True, "result": {"ok": False, "error": "tool_failed"}}, True, None),
        (
            {"ok": False, "error": "vcstage_not_running", "message": "x"},
            False,
            "vcstage_not_running",
        ),
    ],
)
def test_usage_has_the_shared_name_and_nothing_of_the_student(
    portal, connect, reply, success, error_type
):
    client = portal("classroom:1234")
    client.app_module.usage = UsageSpy()
    connect(client, ALICE, answer=lambda _m: reply)

    call_tool(client, ALICE, "use_my_tool", ORDER)

    [row] = client.app_module.usage.rows
    latency = row.pop("latency_ms")
    assert isinstance(latency, int)
    assert row == {
        "tool_name": "use_my_tool",
        "success": success,
        "user_id": 1234,
        "error_type": error_type,
    }


# --- what the agent reads -------------------------------------------------


def _testers_tools(portal) -> dict[str, dict]:
    tools = tool_list(portal("classroom:1234"), ALICE, "/mcp/")
    return {tool["name"]: tool for tool in tools}


def test_the_description_tells_the_agent_how_to_use_a_tool(portal):
    tools = _testers_tools(portal)
    use = " ".join(tools["use_my_tool"]["description"].split())

    assert "Call list_my_tools first" in use
    assert "When a required value is missing, ask the user" in use
    assert "do not try again by yourself" in use
    listing = " ".join(tools["list_my_tools"]["description"].split())
    assert "Call this first, before use_my_tool" in listing


def test_the_arguments_tell_the_agent_a_name_and_an_object(portal):
    tools = _testers_tools(portal)

    assert set(tools["list_my_tools"]["inputSchema"].get("properties", {})) == {"device"}
    schema = tools["use_my_tool"]["inputSchema"]
    assert set(schema["properties"]) == {"tool_name", "values", "device"}
    assert schema["properties"]["tool_name"]["type"] == "string"
    assert schema["properties"]["values"]["type"] == "object"
    assert schema["required"] == ["tool_name"]


def test_the_server_instructions_do_not_name_the_two_tools(portal):
    client = portal("classroom:1234")
    headers = {"Authorization": f"Bearer {ALICE}", "Accept": ACCEPT}

    answer = client.post("/mcp/", headers=headers, json=INITIALIZE)

    instructions = _rpc_result(answer)["result"]["instructions"]
    assert "web_search" in instructions
    assert "my_tool" not in instructions
