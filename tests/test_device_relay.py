"""Device relay: a fake VansPod connects to /device and Local Tools reach it over MCP.

The MCP app and the WebSocket entry run in one TestClient, with the Key Check
answered by httpx.MockTransport (ADR 0005, docs/device-relay-protocol.md).
"""

from __future__ import annotations

import importlib
import json
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from vans_mcp_server.key_check import KeyCheckClient

CONTRACTS = Path(__file__).parent / "fixtures" / "key_check"
ACCEPT = "application/json, text/event-stream"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}

ALICE = "vcr_sk_alice_session_789"
ALICE_OTHER_COMPUTER = "vcr_sk_alice_second_key_789"
ALICE_LAST_WEEK = "vcr_sk_alice_session_700"
BOB = "vcr_sk_bob_session_789"
REFUSED = "vcr_sk_refused"

NO_DEVICE_HINT_PARTS = ("VansPod", "讓 Agent Builder 使用這台電腦", "暱稱", "Google 帳號")


def _classroom(student_id: int, class_session_id: int) -> dict:
    body = json.loads(
        (CONTRACTS / "classroom-accepted.json").read_text(encoding="utf-8")
    )
    return dict(body, student_id=student_id, class_session_id=class_session_id)


KEY_ANSWERS = {
    ALICE: _classroom(1234, 789),
    # A second key of the same student and sitting: matching never uses the key string.
    ALICE_OTHER_COMPUTER: _classroom(1234, 789),
    ALICE_LAST_WEEK: _classroom(1234, 700),
    BOB: _classroom(5678, 789),
}


def _router(request: httpx.Request) -> httpx.Response:
    key = json.loads(request.content)["api_key"]
    refused = json.loads((CONTRACTS / "refused.json").read_text(encoding="utf-8"))
    return httpx.Response(200, json=KEY_ANSWERS.get(key, refused))


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("MCP_DEV_BYPASS_KEY", raising=False)
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    import vans_mcp_server.app as app_module

    importlib.reload(app_module)
    app_module.auth.key_check = KeyCheckClient(
        vcr_url="https://router.test",
        service_credential="svc",
        transport=httpx.MockTransport(_router),
    )
    with TestClient(app_module.app) as test_client:
        test_client.app_module = app_module
        yield test_client


class FakeDevice:
    """A VansPod on the far end of /device. Calls it receives wait in a queue."""

    def __init__(self, client: TestClient, key: str, name: str, *, answer=None):
        self._cm = client.websocket_connect("/device")
        self.ws = self._cm.__enter__()
        self.ws.send_json({"type": "hello", "api_key": key, "device": name})
        self.welcome = self.ws.receive_json()
        self.answer = answer
        self.calls: queue.Queue = queue.Queue()
        self.seen: list[dict] = []
        if self.welcome.get("type") == "welcome":
            threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        try:
            while True:
                message = self.ws.receive_json()
                self.seen.append(message)
                if message.get("type") != "call":
                    continue
                if self.answer is None:
                    self.calls.put(message)
                else:
                    self.reply(message["id"], **self.answer(message))
        except Exception:
            return

    def next_call(self) -> dict:
        return self.calls.get(timeout=5)

    def reply(self, call_id: str, **fields) -> None:
        self.ws.send_json({"type": "result", "id": call_id, **fields})

    def disconnect(self) -> None:
        try:
            self._cm.__exit__(None, None, None)
        except Exception:
            pass


def echo(message: dict) -> dict:
    return {"ok": True, "result": {"tool": message["tool"], **message["arguments"]}}


def _rpc_result(response: httpx.Response) -> dict:
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        for line in response.text.splitlines():
            if line.startswith("data: "):
                return json.loads(line[len("data: ") :])
        raise AssertionError(response.text)
    return response.json()


def call_tool(
    client: TestClient,
    key: str,
    tool: str,
    arguments: dict | None = None,
    *,
    entry: str = "/mcp/",
) -> dict:
    """The answer of a tool that answers with one JSON object."""
    result = call_tool_result(client, key, tool, arguments, entry=entry)
    return json.loads(result["content"][0]["text"])


def call_tool_result(
    client: TestClient,
    key: str,
    tool: str,
    arguments: dict | None = None,
    *,
    entry: str = "/mcp/",
) -> dict:
    """The whole MCP result, also when it is an error."""
    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": ACCEPT,
        "Content-Type": "application/json",
    }
    init = client.post(entry, headers=headers, json=INITIALIZE)
    assert init.status_code == 200, init.text
    session = init.headers.get("mcp-session-id")
    if session:
        headers["mcp-session-id"] = session
    client.post(
        entry,
        headers=headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    res = client.post(
        entry,
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments or {}},
        },
    )
    assert res.status_code == 200, res.text
    return _rpc_result(res)["result"]


def list_tools(client: TestClient, key: str, entry: str) -> set[str]:
    return {tool["name"] for tool in tool_list(client, key, entry)}


def tool_list(client: TestClient, key: str, entry: str) -> list[dict]:
    headers = {
        "Authorization": f"Bearer {key}",
        "Accept": ACCEPT,
        "Content-Type": "application/json",
    }
    init = client.post(entry, headers=headers, json=INITIALIZE)
    session = init.headers.get("mcp-session-id")
    if session:
        headers["mcp-session-id"] = session
    client.post(
        entry,
        headers=headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    res = client.post(
        entry, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    )
    return _rpc_result(res)["result"]["tools"]


@pytest.fixture
def pool():
    with ThreadPoolExecutor(max_workers=4) as executor:
        yield executor


# --- connecting -----------------------------------------------------------


def test_a_device_with_an_accepted_key_is_welcomed_by_its_name(client):
    device = FakeDevice(client, ALICE, "ALICE-PC")
    assert device.welcome == {"type": "welcome", "device": "ALICE-PC"}
    device.disconnect()


def test_a_refused_key_is_rejected_and_the_connection_closes(client):
    with client.websocket_connect("/device") as ws:
        ws.send_json({"type": "hello", "api_key": REFUSED, "device": "X"})
        assert ws.receive_json() == {
            "type": "refused",
            "reason": "invalid",
            "message": "無效的 API 金鑰",
        }
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 4401


def test_a_hello_without_a_computer_name_is_rejected(client):
    with client.websocket_connect("/device") as ws:
        ws.send_json({"type": "hello", "api_key": ALICE, "device": "  "})
        assert ws.receive_json()["type"] == "refused"
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 4400


# --- the five Local Tools on both entries ---------------------------------


@pytest.mark.parametrize("entry", ["/mcp/", "/mcp-oauth/"])
def test_the_five_local_tools_are_offered_on_both_entries(client, entry):
    names = list_tools(client, ALICE, entry)
    assert {"local_status", "list_files", "read_file", "write_file", "bash"} <= names


# --- what the Remote Agent reads about the Local Tools (VansPod ADR 0016) --


def _tools_by_name(client) -> dict[str, dict]:
    tools = {tool["name"]: tool for tool in tool_list(client, ALICE, "/mcp/")}
    for tool in tools.values():
        # A docstring wraps its lines; the agent reads the words.
        tool["description"] = " ".join(tool["description"].split())
    return tools


@pytest.mark.parametrize("name", ["list_files", "read_file", "write_file"])
def test_a_file_tool_says_it_can_use_any_path_on_the_computer(client, name):
    description = _tools_by_name(client)[name]["description"]

    assert "any path on the student's computer" in description
    assert "A relative path starts at the Project Folder" in description
    for form in ("C:\\...", "C:/...", "/c/...", "~/..."):
        assert form in description
    assert "outside the Project Folder" in description
    assert "student must approve" in description
    assert "Secret File" in description


@pytest.mark.parametrize("name", ["list_files", "read_file"])
def test_a_read_tool_says_the_approval_comes_before_vanspod_checks_the_path(
    client, name
):
    description = _tools_by_name(client)[name]["description"]

    assert "Only after the approval does VansPod check the path" in description


@pytest.mark.parametrize("name", ["list_files", "read_file"])
def test_a_read_tool_names_the_folders_that_are_wholly_secret(client, name):
    description = _tools_by_name(client)[name]["description"]

    assert "a folder that is wholly secret" in description.lower()
    assert "Secret File folder" not in description
    for place in (
        "~/.ssh",
        "GitHub CLI config folder",
        "Chrome and Edge user data folders",
        "VansPod data folders",
    ):
        assert place in description


def test_bash_tells_the_agent_to_read_and_list_with_the_file_tools(client):
    description = _tools_by_name(client)["bash"]["description"]

    assert "Use read_file to read a file" in description
    assert "list_files to list a folder" in description


def test_the_local_tool_arguments_do_not_change(client):
    tools = _tools_by_name(client)

    assert {
        name: set(tools[name]["inputSchema"].get("properties", {}))
        for name in ("local_status", "list_files", "read_file", "write_file", "bash")
    } == {
        "local_status": set(),
        "list_files": {"path", "device"},
        "read_file": {"path", "device"},
        "write_file": {"path", "content", "device"},
        "bash": {"command", "device"},
    }


# --- routing ----------------------------------------------------------------


@pytest.mark.parametrize("entry", ["/mcp/", "/mcp-oauth/"])
def test_a_call_reaches_the_callers_device_and_its_reply_is_the_answer(
    client, pool, entry
):
    device = FakeDevice(client, ALICE, "ALICE-PC")
    answer = pool.submit(
        call_tool, client, ALICE, "read_file", {"path": "main.py"}, entry=entry
    )

    call = device.next_call()
    assert call["tool"] == "read_file"
    assert call["arguments"] == {"path": "main.py"}
    device.reply(call["id"], ok=True, result={"content": "print('hi')"})

    assert answer.result(timeout=5) == {
        "ok": True,
        "device": "ALICE-PC",
        "result": {"content": "print('hi')"},
    }
    device.disconnect()


def test_each_tool_forwards_its_own_arguments(client):
    device = FakeDevice(client, ALICE, "ALICE-PC", answer=echo)

    assert call_tool(client, ALICE, "list_files", {})["result"] == {
        "tool": "list_files",
        "path": ".",
    }
    assert call_tool(
        client, ALICE, "write_file", {"path": "a.py", "content": "x = 1\n"}
    )["result"] == {"tool": "write_file", "path": "a.py", "content": "x = 1\n"}
    assert call_tool(client, ALICE, "bash", {"command": "python a.py"})[
        "result"
    ] == {"tool": "bash", "command": "python a.py"}
    device.disconnect()


def test_a_device_error_is_passed_on_as_the_answer(client):
    device = FakeDevice(
        client,
        ALICE,
        "ALICE-PC",
        answer=lambda _m: {
            "ok": False,
            "error": "denied",
            "message": "學生拒絕了這個指令，沒有執行。",
        },
    )

    assert call_tool(client, ALICE, "bash", {"command": "rm -rf build"}) == {
        "ok": False,
        "device": "ALICE-PC",
        "error": "denied",
        "message": "學生拒絕了這個指令，沒有執行。",
    }
    device.disconnect()


def test_another_students_device_never_receives_the_call(client):
    bobs = FakeDevice(client, BOB, "BOB-PC", answer=echo)

    answer = call_tool(client, ALICE, "read_file", {"path": "secret.txt"})

    assert answer["ok"] is False
    assert answer["error"] == "no_device"
    for part in NO_DEVICE_HINT_PARTS:
        assert part in answer["message"]
    assert bobs.seen == []
    bobs.disconnect()


def test_a_device_from_another_class_session_never_receives_the_call(client):
    last_week = FakeDevice(client, ALICE_LAST_WEEK, "ALICE-PC", answer=echo)

    answer = call_tool(client, ALICE, "bash", {"command": "ls"})

    assert answer["error"] == "no_device"
    assert last_week.seen == []
    last_week.disconnect()


def test_matching_uses_the_student_and_class_session_not_the_key(client):
    device = FakeDevice(client, ALICE_OTHER_COMPUTER, "ALICE-PC", answer=echo)

    answer = call_tool(client, ALICE, "read_file", {"path": "a.py"})

    assert answer["ok"] is True
    assert answer["device"] == "ALICE-PC"
    device.disconnect()


def test_with_no_device_local_status_gives_the_fixed_hint(client):
    answer = call_tool(client, ALICE, "local_status")
    assert answer["ok"] is False
    assert answer["error"] == "no_device"
    for part in NO_DEVICE_HINT_PARTS:
        assert part in answer["message"]


# --- several Devices ------------------------------------------------------


def test_local_status_lists_every_device_of_the_student_by_name(client):
    status = lambda _m: {"ok": True, "result": {"os": "Windows"}}  # noqa: E731
    laptop = FakeDevice(client, ALICE, "LAPTOP", answer=status)
    desktop = FakeDevice(client, ALICE_OTHER_COMPUTER, "DESKTOP", answer=status)
    bobs = FakeDevice(client, BOB, "BOB-PC", answer=status)

    answer = call_tool(client, ALICE, "local_status")

    assert answer["ok"] is True
    assert answer["devices"] == [
        {"device": "DESKTOP", "ok": True, "result": {"os": "Windows"}},
        {"device": "LAPTOP", "ok": True, "result": {"os": "Windows"}},
    ]
    assert bobs.seen == []
    for device in (laptop, desktop, bobs):
        device.disconnect()


def test_with_two_devices_a_call_without_device_names_them(client):
    laptop = FakeDevice(client, ALICE, "LAPTOP", answer=echo)
    desktop = FakeDevice(client, ALICE, "DESKTOP", answer=echo)

    answer = call_tool(client, ALICE, "read_file", {"path": "a.py"})

    assert answer["ok"] is False
    assert answer["error"] == "device_required"
    assert answer["devices"] == ["DESKTOP", "LAPTOP"]
    assert laptop.seen == [] and desktop.seen == []
    laptop.disconnect()
    desktop.disconnect()


def test_with_two_devices_the_named_device_gets_the_call(client):
    laptop = FakeDevice(client, ALICE, "LAPTOP", answer=echo)
    desktop = FakeDevice(client, ALICE, "DESKTOP", answer=echo)

    answer = call_tool(
        client, ALICE, "read_file", {"path": "a.py", "device": "DESKTOP"}
    )

    assert answer["ok"] is True
    assert answer["device"] == "DESKTOP"
    assert answer["result"] == {"tool": "read_file", "path": "a.py"}
    assert laptop.seen == []
    laptop.disconnect()
    desktop.disconnect()


def test_an_unknown_device_name_is_refused_with_the_names(client):
    laptop = FakeDevice(client, ALICE, "LAPTOP", answer=echo)

    answer = call_tool(client, ALICE, "bash", {"command": "ls", "device": "BOB-PC"})

    assert answer["error"] == "unknown_device"
    assert answer["devices"] == ["LAPTOP"]
    assert laptop.seen == []
    laptop.disconnect()


def test_a_reconnect_with_the_same_name_replaces_the_stale_connection(client):
    stale = FakeDevice(client, ALICE, "LAPTOP", answer=echo)
    fresh = FakeDevice(client, ALICE, "LAPTOP", answer=echo)

    answer = call_tool(client, ALICE, "read_file", {"path": "a.py"})

    assert answer["ok"] is True
    assert [m["type"] for m in stale.seen if m.get("type") == "call"] == []
    assert any(m.get("type") == "call" for m in fresh.seen)
    stale.disconnect()
    fresh.disconnect()


# --- closed connections ---------------------------------------------------


def test_a_closed_device_is_removed(client):
    device = FakeDevice(client, ALICE, "ALICE-PC", answer=echo)
    device.disconnect()

    answer = call_tool(client, ALICE, "read_file", {"path": "a.py"})

    assert answer["error"] == "no_device"


def test_a_call_in_flight_on_a_closed_device_is_answered_as_failed(client, pool):
    device = FakeDevice(client, ALICE, "ALICE-PC")
    answer = pool.submit(call_tool, client, ALICE, "bash", {"command": "sleep 100"})

    device.next_call()
    device.disconnect()

    result = answer.result(timeout=5)
    assert result["ok"] is False
    assert result["device"] == "ALICE-PC"
    assert result["error"] == "device_disconnected"


def test_a_device_that_never_answers_times_out_and_is_told_to_cancel(client):
    client.app_module.device_relay.call_timeout = 0.3
    device = FakeDevice(client, ALICE, "ALICE-PC")

    answer = call_tool(client, ALICE, "write_file", {"path": "a.py", "content": ""})

    assert answer["ok"] is False
    assert answer["error"] == "device_timeout"
    call = device.next_call()
    deadline = time.monotonic() + 5
    while not any(m.get("type") == "cancel" for m in device.seen):
        assert time.monotonic() < deadline, "no cancel reached the Device"
        time.sleep(0.02)
    cancel = next(m for m in device.seen if m.get("type") == "cancel")
    assert cancel == {"type": "cancel", "id": call["id"]}
    device.disconnect()
