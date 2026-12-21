"""When the platform stops waiting for a tool, the question on VansPod closes too.

The app runs on a real uvicorn server, because a TestClient cannot drop a TCP
connection. The fake VansPod keeps each call open until the student decides,
and it forgets a call that the relay cancels (docs/device-relay-protocol.md).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import json
import logging

import httpx
import pytest
import uvicorn
import websockets
from sse_starlette.sse import AppStatus
from test_cloud_tools import UsageSpy
from test_device_relay import ACCEPT, ALICE, INITIALIZE, _router, _rpc_result

from vans_mcp_server.key_check import KeyCheckClient

WAIT_SECONDS = 5
# How long a test looks for a frame that must not come.
QUIET_SECONDS = 0.3


@pytest.fixture
async def portal(monkeypatch):
    """The app on a free local port."""
    monkeypatch.delenv("MCP_DEV_BYPASS_KEY", raising=False)
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    # sse_starlette sets this for the whole process when a uvicorn server stops. After
    # that, each SSE answer ends at once, also in the tests that come later.
    monkeypatch.setattr(AppStatus, "should_exit", False)
    import vans_mcp_server.app as app_module

    importlib.reload(app_module)
    app_module.auth.key_check = KeyCheckClient(
        vcr_url="https://router.test",
        service_credential="svc",
        transport=httpx.MockTransport(_router),
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app_module.app,
            host="127.0.0.1",
            port=0,
            log_config=None,
            timeout_graceful_shutdown=1,
        )
    )
    serving = asyncio.create_task(server.serve())
    async with asyncio.timeout(WAIT_SECONDS):
        while not server.started:
            await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"127.0.0.1:{port}"
    server.should_exit = True
    await serving


class StudentComputer:
    """A VansPod whose student decides each call by hand."""

    def __init__(self, ws) -> None:
        self.ws = ws
        self.open: dict[str, dict] = {}
        self.cancelled: list[str] = []
        self.ran: list[dict] = []
        self.changed = asyncio.Condition()

    async def listen(self) -> None:
        async for text in self.ws:
            frame = json.loads(text)
            async with self.changed:
                if frame["type"] == "call":
                    self.open[frame["id"]] = frame
                elif frame["type"] == "cancel":
                    self.cancelled.append(frame["id"])
                    self.open.pop(frame["id"], None)
                self.changed.notify_all()

    async def until(self, condition) -> None:
        async with asyncio.timeout(WAIT_SECONDS), self.changed:
            await self.changed.wait_for(condition)

    async def question(self, path: str) -> str:
        """Wait for the question about ``path`` and give the id of its call."""

        def ids() -> list[str]:
            return [i for i, c in self.open.items() if c["arguments"]["path"] == path]

        await self.until(ids)
        return ids()[0]

    async def allow(self, call_id: str) -> None:
        call = self.open.pop(call_id)
        self.ran.append(call["arguments"])
        await self._reply(call_id, ok=True, result={"path": call["arguments"]["path"]})

    async def deny(self, call_id: str) -> None:
        del self.open[call_id]
        await self._reply(call_id, ok=False, error="denied", message="學生拒絕了。")

    async def _reply(self, call_id: str, **fields) -> None:
        await self.ws.send(json.dumps({"type": "result", "id": call_id, **fields}))


@pytest.fixture
async def computer(portal):
    async with websockets.connect(f"ws://{portal}/device") as ws:
        await ws.send(json.dumps({"type": "hello", "api_key": ALICE, "device": "PC"}))
        assert json.loads(await ws.recv())["type"] == "welcome"
        student = StudentComputer(ws)
        listening = asyncio.create_task(student.listen())
        yield student
        listening.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listening


class Platform:
    """One MCP session of the platform. Its conversations share the session."""

    def __init__(self, portal: str, entry: str) -> None:
        self.url = f"http://{portal}{entry}"
        self.headers = {"Authorization": f"Bearer {ALICE}", "Accept": ACCEPT}
        self.http = httpx.AsyncClient(timeout=30)

    async def send(self, message: dict) -> httpx.Response:
        return await self.http.post(
            self.url, headers=self.headers, json={"jsonrpc": "2.0", **message}
        )

    async def connect(self) -> Platform:
        init = await self.send(INITIALIZE)
        self.headers["mcp-session-id"] = init.headers["mcp-session-id"]
        await self.send({"method": "notifications/initialized"})
        return self

    async def write_file(self, path: str, request_id: int) -> dict:
        params = {"name": "write_file", "arguments": {"path": path, "content": "x"}}
        response = await self.send(
            {"id": request_id, "method": "tools/call", "params": params}
        )
        return json.loads(_rpc_result(response)["result"]["content"][0]["text"])

    # --- the three ways to stop waiting for a tool ---

    async def end_session(self, waiting: asyncio.Task, request_id: int) -> None:
        await self.http.delete(self.url, headers=self.headers)

    async def drop_connection(self, waiting: asyncio.Task, request_id: int) -> None:
        # httpx closes the TCP connection of a request that is cancelled.
        waiting.cancel()

    async def cancel_request(self, waiting: asyncio.Task, request_id: int) -> None:
        params = {"requestId": request_id}
        await self.send({"method": "notifications/cancelled", "params": params})


@pytest.fixture
async def platform(portal):
    """Open sessions of the platform. The test ends them all."""
    sessions: list[Platform] = []

    async def connect(entry: str = "/mcp/") -> Platform:
        sessions.append(Platform(portal, entry))
        return await sessions[-1].connect()

    yield connect
    for session in sessions:
        await session.http.aclose()


every_way = pytest.mark.parametrize(
    "stop",
    [Platform.end_session, Platform.drop_connection, Platform.cancel_request],
    ids=["DELETE", "TCP", "notification"],
)


async def ended(waiting: asyncio.Task) -> None:
    """Wait until the agent's side is over. Its result does not matter here."""
    async with asyncio.timeout(WAIT_SECONDS):
        await asyncio.gather(waiting, return_exceptions=True)


@every_way
@pytest.mark.parametrize("entry", ["/mcp/", "/mcp-oauth/"])
async def test_the_question_closes_when_the_platform_stops_waiting(
    platform, computer, stop, entry, caplog
):
    session = await platform(entry)
    waiting = asyncio.create_task(session.write_file("a.txt", 7))
    call_id = await computer.question("a.txt")

    await stop(session, waiting, 7)

    await computer.until(lambda: computer.cancelled)
    assert computer.cancelled == [call_id]
    assert computer.open == {}
    await ended(waiting)
    # An ERROR record goes to Slack as a Signal. A closed connection is not an error.
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


@every_way
async def test_a_second_try_has_one_question_and_runs_the_tool_once(
    platform, computer, stop
):
    first = await platform()
    waiting = asyncio.create_task(first.write_file("a.txt", 7))
    await computer.question("a.txt")
    await stop(first, waiting, 7)
    await computer.until(lambda: computer.cancelled)
    await ended(waiting)

    second = await platform()
    again = asyncio.create_task(second.write_file("a.txt", 7))
    await computer.question("a.txt")
    assert len(computer.open) == 1
    for call_id in list(computer.open):
        await computer.allow(call_id)

    assert (await again)["ok"] is True
    assert computer.ran == [{"path": "a.txt", "content": "x"}]


@every_way
async def test_the_other_tools_of_the_account_go_on(platform, computer, stop):
    session = await platform()
    other_session = await platform()
    stopped = asyncio.create_task(session.write_file("stopped.txt", 7))
    others = {
        "other.txt": asyncio.create_task(other_session.write_file("other.txt", 7))
    }
    if stop is not Platform.end_session:
        # A DELETE ends the whole session. The two other ways end only one tool.
        others["same.txt"] = asyncio.create_task(session.write_file("same.txt", 8))
    questions = {path: await computer.question(path) for path in others}
    stopped_id = await computer.question("stopped.txt")

    await stop(session, stopped, 7)
    await computer.until(lambda: computer.cancelled)
    await ended(stopped)

    for path, waiting in others.items():
        await computer.allow(questions[path])
        answer = await waiting
        assert answer == {"ok": True, "device": "PC", "result": {"path": path}}
    assert computer.cancelled == [stopped_id]


async def test_an_answered_tool_gets_no_cancel(platform, computer):
    session = await platform()

    allowed = asyncio.create_task(session.write_file("yes.txt", 7))
    await computer.allow(await computer.question("yes.txt"))
    denied = asyncio.create_task(session.write_file("no.txt", 8))
    await computer.deny(await computer.question("no.txt"))

    assert (await allowed)["ok"] is True
    assert (await denied)["error"] == "denied"
    await session.end_session(allowed, 7)
    await asyncio.sleep(QUIET_SECONDS)
    assert computer.cancelled == []


@every_way
async def test_a_cancelled_tool_is_recorded_as_cancelled(platform, computer, stop):
    app_module = importlib.import_module("vans_mcp_server.app")
    app_module.usage = UsageSpy()
    session = await platform()
    waiting = asyncio.create_task(session.write_file("a.txt", 7))
    await computer.question("a.txt")

    await stop(session, waiting, 7)
    await computer.until(lambda: computer.cancelled)
    await ended(waiting)

    [row] = app_module.usage.rows
    assert row["success"] is False
    assert row["error_type"] == "cancelled"
