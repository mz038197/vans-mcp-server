"""list_my_tools and use_my_tool: forwarded like read_file, for every account (ADR 0007).

The fake Device and the Key Check answers are the ones from the relay tests.
"""

from __future__ import annotations

import importlib
import json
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
    CONTRACTS,
    INITIALIZE,
    KEY_ANSWERS,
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
PERSONAL = "vcr_sk_personal_42"
ORDER = {"tool_name": "order_snack", "values": {"name": "小明", "snack": "雞蛋糕"}}


@pytest.fixture
def portal(monkeypatch):
    """Start the service. No setting of My Tools is set, unless the test sets one."""
    for setting in ("MY_TOOLS_TESTERS", "MY_TOOLS_DIRECT"):
        monkeypatch.delenv(setting, raising=False)
    personal = (CONTRACTS / "personal-accepted.json").read_text(encoding="utf-8")
    monkeypatch.setitem(KEY_ANSWERS, PERSONAL, json.loads(personal))
    with ExitStack() as running:

        def start() -> TestClient:
            monkeypatch.delenv("MCP_DEV_BYPASS_KEY", raising=False)
            monkeypatch.delenv("FLY_APP_NAME", raising=False)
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


# --- a call ---------------------------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("key", [ALICE, BOB, PERSONAL], ids=["alice", "bob", "personal"])
@pytest.mark.parametrize(
    ("tool", "arguments"), [("list_my_tools", {}), ("use_my_tool", ORDER)]
)
def test_a_call_reaches_only_the_callers_device_and_its_reply_is_the_answer(
    portal, connect, entry, key, tool, arguments
):
    client = portal()
    devices = {
        ALICE: connect(client, ALICE, "ALICE-PC", answer=worked),
        BOB: connect(client, BOB, "BOB-PC", answer=worked),
        PERSONAL: connect(client, PERSONAL, "HOME-PC", answer=worked),
    }

    answer = call_tool(client, key, tool, arguments, entry=entry)

    own = devices.pop(key)
    [call] = own.seen
    assert (call["tool"], call["arguments"]) == (tool, arguments)
    assert answer == {"ok": True, "device": own.welcome["device"], "result": {"ok": True}}
    assert [device.seen for device in devices.values()] == [[], []]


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
    client = portal()
    connect(client, ALICE, answer=lambda _m: {"ok": True, "result": result})

    assert call_tool(client, ALICE, "use_my_tool", ORDER) == {
        "ok": True,
        "device": "ALICE-PC",
        "result": result,
    }


def test_the_error_vcstage_not_running_is_passed_on(portal, connect):
    error = {"ok": False, "error": "vcstage_not_running", "message": "VCStage 沒有開"}
    client = portal()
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
    client = portal()
    device = connect(client, ALICE, answer=worked)

    call_tool(client, ALICE, "use_my_tool", sent)

    [call] = device.seen
    assert call["arguments"] == (forwarded or sent)


def test_a_call_without_a_tool_name_does_not_log_the_values(
    portal, connect, caplog, monkeypatch
):
    client = portal()
    connect(client, ALICE, answer=worked)
    # FastMCP does not pass its log on to the root logger, where caplog listens.
    monkeypatch.setattr(logging.getLogger("fastmcp"), "propagate", True)

    call_tool_result(client, ALICE, "use_my_tool", {"values": {"name": "PRIVATE-1"}})

    assert "PRIVATE-1" not in caplog.text


@pytest.mark.parametrize(
    ("tool", "arguments"), [("list_my_tools", {}), ("use_my_tool", ORDER)]
)
def test_the_device_rules_are_those_of_read_file(portal, connect, tool, arguments):
    client = portal()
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
@pytest.mark.parametrize("key", [ALICE, BOB, PERSONAL], ids=["alice", "bob", "personal"])
def test_every_account_sees_the_two_tools(portal, entry, key):
    assert MY_TOOLS <= list_tools(portal(), key, entry)


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize(
    ("tool", "arguments"), [("list_my_tools", {}), ("use_my_tool", ORDER)]
)
def test_a_call_without_an_own_device_does_not_go_to_another_account(
    portal, connect, entry, tool, arguments
):
    client = portal()
    device = connect(client, ALICE, answer=worked)

    answer = call_tool(client, BOB, tool, arguments, entry=entry)
    named = {**arguments, "device": "ALICE-PC"}
    by_name = call_tool(client, BOB, tool, named, entry=entry)

    assert (answer["error"], by_name["error"]) == ("no_device", "no_device")
    assert device.seen == []


@pytest.mark.parametrize("entry", ENTRIES)
@pytest.mark.parametrize("old_value", ["", "classroom:1234", "student:99"])
def test_the_old_setting_my_tools_testers_does_nothing(
    portal, monkeypatch, caplog, entry, old_value
):
    client = portal()
    before = {key: tool_list(client, key, entry) for key in (ALICE, BOB)}
    monkeypatch.setenv("MY_TOOLS_TESTERS", old_value)
    caplog.clear()

    client = portal()

    assert {key: tool_list(client, key, entry) for key in (ALICE, BOB)} == before
    assert "MY_TOOLS_TESTERS" not in caplog.text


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
    client = portal()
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


def _tools(portal) -> dict[str, dict]:
    tools = tool_list(portal(), ALICE, "/mcp/")
    return {tool["name"]: tool for tool in tools}


def test_the_description_tells_the_agent_how_to_use_a_tool(portal):
    tools = _tools(portal)
    use = " ".join(tools["use_my_tool"]["description"].split())

    assert "Call list_my_tools first" in use
    assert "When a required value is missing, ask the user" in use
    assert "do not try again by yourself" in use
    listing = " ".join(tools["list_my_tools"]["description"].split())
    assert "Call this first, before use_my_tool" in listing


def test_the_arguments_tell_the_agent_a_name_and_an_object(portal):
    tools = _tools(portal)

    assert set(tools["list_my_tools"]["inputSchema"].get("properties", {})) == {"device"}
    schema = tools["use_my_tool"]["inputSchema"]
    assert set(schema["properties"]) == {"tool_name", "values", "device"}
    assert schema["properties"]["tool_name"]["type"] == "string"
    assert schema["properties"]["values"]["type"] == "object"
    assert schema["required"] == ["tool_name"]


def test_the_server_instructions_do_not_name_the_two_tools(portal):
    client = portal()
    headers = {"Authorization": f"Bearer {ALICE}", "Accept": ACCEPT}

    answer = client.post("/mcp/", headers=headers, json=INITIALIZE)

    instructions = _rpc_result(answer)["result"]["instructions"]
    assert "web_search" in instructions
    assert "my_tool" not in instructions
