"""The last list of each computer, and how long a tools/list waits (ADR 0007).

The fake Device connects as in the relay tests. The clock stands still until a test
moves it, so no test waits for real time.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

import pytest
from starlette.websockets import WebSocketDisconnect

from test_device_relay import (
    ACCEPT,
    ALICE,
    BOB,
    INITIALIZE,
    KEY_ANSWERS,
    _classroom,
    call_tool,
    tool_list,
)
from test_listed_my_tools import (
    BOTH,
    ORDER_SNACK,
    direct,  # noqa: F401 (fixture)
    vcstage,
)
from test_my_tools import ENTRIES, connect, portal  # noqa: F401 (fixtures)
from vans_mcp_server.my_tools_entries import known_tool_names

HOUR = 3600.0
LIST_WAIT = 2.0
QUESTION_LIMIT = 12.0


class StillClock:
    """The clock of the service. Only ``advance`` moves it."""

    def __init__(self) -> None:
        self._now = 1000.0
        self._limits: list[tuple[float, float, asyncio.AbstractEventLoop, asyncio.Timeout]] = []
        self._lock = threading.Lock()
        self._stopped = False

    def now(self) -> float:
        return self._now

    @asynccontextmanager
    async def timeout(self, seconds: float):
        async with asyncio.timeout(0 if self._stopped else None) as limit:
            entry = (seconds, self._now + seconds, asyncio.get_running_loop(), limit)
            with self._lock:
                self._limits.append(entry)
            try:
                yield
            finally:
                with self._lock:
                    self._limits.remove(entry)

    def advance(self, seconds: float) -> None:
        def expire(limit: asyncio.Timeout) -> None:
            if any(entry[3] is limit for entry in self._limits):
                limit.reschedule(asyncio.get_running_loop().time())

        with self._lock:
            self._now += seconds
            due = [entry for entry in self._limits if entry[1] <= self._now]
        for _seconds, _end, loop, limit in due:
            loop.call_soon_threadsafe(expire, limit)

    def stop(self) -> None:
        """End each wait now, also the later ones. Then a failed test does not hang."""
        self._stopped = True
        self.advance(HOUR)

    def waiting(self, seconds: float) -> int:
        with self._lock:
            return sum(entry[0] == seconds for entry in self._limits)


def until(condition, what: str) -> None:
    """Let the service do its work. This is not a wait for a time of the design."""
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, what
        time.sleep(0.005)


def tool(name: str, title: str = "工具") -> dict:
    return {**ORDER_SNACK, "tool_name": name, "title": title}


def answer_list(device, call: dict, *tools: dict) -> None:
    device.reply(call["id"], **vcstage(*tools)(call))


@pytest.fixture
def clock() -> StillClock:
    return StillClock()


@pytest.fixture
def pool(clock):
    with ThreadPoolExecutor(max_workers=4) as executor:
        yield executor
        clock.stop()


@pytest.fixture
def start(direct, clock):  # noqa: F811
    def run(accounts: str | None = "classroom:1234", *, testers: str | None = None):
        client = direct(accounts, testers=testers)
        client.app_module.device_relay.clock = clock
        return client

    return run


def names(client, key: str = ALICE) -> set[str]:
    listed = [tool["name"] for tool in tool_list(client, key, "/mcp/")]
    assert len(listed) == len(set(listed)), "a name is on the list two times"
    return {name for name in listed if name.startswith("my_")}


@pytest.fixture
def slow(connect, clock):  # noqa: F811
    """Connect a Device that answered its first question with ``tools``, and no other."""

    def run(client, *tools: dict, name: str = "ALICE-PC", key: str = ALICE):
        device = connect(client, key, name, answer=None)
        answer_list(device, device.next_call(), *tools)
        until(lambda: clock.waiting(QUESTION_LIMIT) == 0, "the first answer is not kept")
        return device

    return run


# --- a last list ----------------------------------------------------------


def test_with_no_device_the_last_list_comes_at_once(start, connect, clock):  # noqa: F811
    client = start()
    device = connect(client, ALICE, answer=vcstage(ORDER_SNACK))
    assert names(client) == {"my_order_snack"}
    device.disconnect()

    assert names(client) == {"my_order_snack"}  # the clock stands still: no wait


def test_a_slow_device_gives_its_last_list_after_2_seconds(
    start, slow, clock, pool
):
    client = start()
    device = slow(client, ORDER_SNACK)

    listed = pool.submit(names, client)
    device.next_call()
    until(lambda: clock.waiting(LIST_WAIT) == 1, "tools/list does not wait")
    clock.advance(1.9)
    time.sleep(0.05)
    assert not listed.done()
    clock.advance(0.1)

    assert listed.result(timeout=5) == {"my_order_snack"}


@pytest.mark.parametrize(
    "reply",
    [
        {"ok": False, "error": "vcstage_not_running", "message": "VCStage 沒有開"},
        {"ok": True, "result": {"ok": False, "error": "x", "tools": []}},
        {"ok": True, "result": "x"},
        {"ok": True, "result": {"ok": True, "tools": None}},
    ],
)
def test_an_error_does_not_change_the_last_list_or_keep_it_longer(
    start, slow, clock, pool, reply
):
    client = start()
    device = slow(client, ORDER_SNACK)
    clock.advance(11 * HOUR)

    listed = pool.submit(names, client)
    device.reply(device.next_call()["id"], **reply)
    assert listed.result(timeout=5) == {"my_order_snack"}

    device.disconnect()
    clock.advance(1 * HOUR)
    assert names(client) == set()


def test_a_valid_answer_without_tools_empties_the_last_list(
    start, slow, pool
):
    client = start()
    device = slow(client, ORDER_SNACK)

    listed = pool.submit(names, client)
    answer_list(device, device.next_call())
    assert listed.result(timeout=5) == set()

    device.disconnect()
    assert names(client) == set()


def test_a_last_list_is_kept_for_12_hours(start, slow, clock):
    client = start()
    slow(client, ORDER_SNACK).disconnect()

    clock.advance(12 * HOUR - 1)
    assert names(client) == {"my_order_snack"}
    clock.advance(1)
    assert names(client) == set()


def test_the_6th_last_list_of_an_owner_pushes_its_oldest_one_out(start, slow, clock):
    client = start(BOTH)
    slow(client, tool("bobs"), name="BOB-PC", key=BOB).disconnect()
    for number in range(1, 6):
        clock.advance(1)
        slow(client, tool(f"t{number}"), name=f"PC-{number}").disconnect()
    assert names(client) == {f"my_t{number}" for number in range(1, 6)}

    clock.advance(1)
    slow(client, tool("t1"), name="PC-1").disconnect()  # now PC-2 is the oldest
    clock.advance(1)
    slow(client, tool("t6"), name="PC-6").disconnect()

    assert names(client) == {"my_t1", "my_t3", "my_t4", "my_t5", "my_t6"}
    assert names(client, BOB) == {"my_bobs"}


def test_the_201st_last_list_pushes_the_oldest_one_out(
    start, slow, clock, monkeypatch
):
    students = range(9001, 9202)
    for student in students:
        monkeypatch.setitem(KEY_ANSWERS, f"vcr_sk_{student}", _classroom(student, 789))
    client = start(",".join(f"classroom:{student}" for student in students))
    for student in students[:200]:
        clock.advance(1)
        slow(client, ORDER_SNACK, key=f"vcr_sk_{student}").disconnect()
    assert names(client, "vcr_sk_9001") == {"my_order_snack"}

    clock.advance(1)
    slow(client, ORDER_SNACK, key="vcr_sk_9201").disconnect()

    assert names(client, "vcr_sk_9001") == set()
    for student in (9002, 9200, 9201):
        assert names(client, f"vcr_sk_{student}") == {"my_order_snack"}


def test_the_tools_after_the_first_200_of_a_computer_are_not_known(
    start, slow
):
    client = start()
    broken = [{**tool(f"b{number}"), "usable": False} for number in range(199)]
    slow(client, *broken, tool("z_200th"), tool("a_201st")).disconnect()

    listed = names(client)

    assert "my_z_200th" in listed
    assert "my_a_201st" not in listed


def test_the_known_names_have_the_tools_that_are_not_on_the_list():
    # Through the MCP entries, a call shows only some of these names (test_my_tools_routing).
    tools = [
        "x",
        {"title": "no name"},
        {**ORDER_SNACK, "tool_name": 5},
        tool("half\ud83d"),
        tool("n" * 65),
        tool("登記"),
        {**tool("broken"), "usable": False},
        *(tool(f"t{number}") for number in range(300)),
    ]

    known = known_tool_names({"ok": True, "tools": tools})

    assert known == {"登記", "broken", *(f"t{number}" for number in range(193))}
    assert known_tool_names({"ok": True, "tools": []}) == frozenset()


# --- one question at a time -----------------------------------------------


def test_a_late_answer_still_becomes_the_last_list(
    start, slow, clock, pool
):
    client = start()
    device = slow(client, tool("old"))
    listed = pool.submit(names, client)
    question = device.next_call()
    until(lambda: clock.waiting(LIST_WAIT) == 1, "tools/list does not wait")
    clock.advance(2)
    assert listed.result(timeout=5) == {"my_old"}

    clock.advance(9.9)
    answer_list(device, question, tool("new"))
    until(lambda: clock.waiting(QUESTION_LIMIT) == 0, "the late answer is not kept")
    device.disconnect()

    assert names(client) == {"my_new"}


def test_after_12_seconds_the_device_gets_a_cancel_and_its_answer_is_too_late(
    start, slow, clock, pool
):
    client = start()
    device = slow(client, tool("old"))
    listed = pool.submit(names, client)
    question = device.next_call()
    until(lambda: clock.waiting(LIST_WAIT) == 1, "tools/list does not wait")
    clock.advance(12)
    assert listed.result(timeout=5) == {"my_old"}

    cancel = {"type": "cancel", "id": question["id"]}
    until(lambda: device.seen[-1] == cancel, "no cancel")
    answer_list(device, question, tool("new"))
    device.disconnect()
    assert names(client) == {"my_old"}


def test_a_second_list_waits_for_the_same_answer(
    start, slow, clock, pool
):
    client = start()
    device = slow(client)
    first = pool.submit(names, client)
    question = device.next_call()
    until(lambda: clock.waiting(LIST_WAIT) == 1, "the first list does not wait")
    clock.advance(1)
    second = pool.submit(names, client)
    until(lambda: clock.waiting(LIST_WAIT) == 2, "the second list does not wait")

    answer_list(device, question, ORDER_SNACK)

    assert first.result(timeout=5) == second.result(timeout=5) == {"my_order_snack"}
    assert device.calls.empty()


def test_a_list_does_not_wait_for_a_question_older_than_2_seconds(
    start, slow, clock, pool
):
    client = start()
    device = slow(client, ORDER_SNACK)
    first = pool.submit(names, client)
    device.next_call()
    until(lambda: clock.waiting(LIST_WAIT) == 1, "the first list does not wait")
    clock.advance(2.1)
    first.result(timeout=5)

    second = pool.submit(names, client)
    assert second.result(timeout=5) == {"my_order_snack"}  # the clock stands still
    assert device.calls.empty()


def test_a_cancelled_list_does_not_stop_the_question_of_another_list(
    start, slow, clock, pool
):
    client = start()
    device = slow(client)
    headers = {"Authorization": f"Bearer {ALICE}", "Accept": ACCEPT}
    init = client.post("/mcp/", headers=headers, json=INITIALIZE)
    headers["mcp-session-id"] = init.headers["mcp-session-id"]

    def send(method: str, **fields):
        message = {"jsonrpc": "2.0", "method": method, **fields}
        return client.post("/mcp/", headers=headers, json=message)

    send("notifications/initialized")
    cancelled = pool.submit(send, "tools/list", id=7)
    question = device.next_call()
    until(lambda: clock.waiting(LIST_WAIT) == 1, "the first list does not wait")
    other = pool.submit(names, client)
    until(lambda: clock.waiting(LIST_WAIT) == 2, "the second list does not wait")

    send("notifications/cancelled", params={"requestId": 7})
    assert "error" in cancelled.result(timeout=5).text
    until(lambda: clock.waiting(LIST_WAIT) == 1, "the first list still waits")
    answer_list(device, question, ORDER_SNACK)

    assert other.result(timeout=5) == {"my_order_snack"}
    assert device.calls.empty()


# --- several computers ----------------------------------------------------


def test_all_connected_devices_are_asked_at_the_same_time(
    start, slow, pool
):
    client = start()
    laptop = slow(client, name="LAPTOP")
    desktop = slow(client, name="DESKTOP")

    listed = pool.submit(names, client)
    questions = [device.next_call() for device in (laptop, desktop)]  # no answer yet
    answer_list(laptop, questions[0], ORDER_SNACK, tool("only_laptop"))
    answer_list(desktop, questions[1], ORDER_SNACK, tool("only_desktop"))

    expected = {"my_order_snack", "my_only_laptop", "my_only_desktop"}
    assert listed.result(timeout=5) == expected


# --- a Device connects or goes away ---------------------------------------


def test_only_an_account_on_the_list_gets_a_question_when_its_device_connects(
    start, connect, slow  # noqa: F811
):
    client = start()
    bob = connect(client, BOB, "BOB-PC", answer=vcstage(ORDER_SNACK))
    alice = slow(client, ORDER_SNACK)

    [question] = alice.seen
    assert question == {
        "type": "call",
        "id": question["id"],
        "tool": "list_my_tools",
        "arguments": {},
        "list_refresh": True,
    }
    assert names(client, BOB) == set()
    assert bob.seen == []


def test_a_lost_connection_ends_the_wait_and_keeps_the_last_list(
    start, slow, clock, pool
):
    client = start()
    device = slow(client, ORDER_SNACK)
    listed = pool.submit(names, client)
    device.next_call()
    until(lambda: clock.waiting(LIST_WAIT) == 1, "tools/list does not wait")

    device.disconnect()

    assert listed.result(timeout=5) == {"my_order_snack"}
    assert names(client) == {"my_order_snack"}


def test_a_late_answer_of_a_replaced_connection_is_not_kept(
    start, connect, slow  # noqa: F811
):
    client = start()
    stale = connect(client, ALICE, answer=None)
    question = stale.next_call()
    slow(client, tool("new")).disconnect()

    answer_list(stale, question, tool("old"))

    assert names(client) == {"my_new"}


def test_no_task_and_no_lost_exception_stays_after_a_device(
    start, connect, clock, caplog  # noqa: F811
):
    client = start()

    def tasks() -> int:
        return client.portal.call(lambda: len(asyncio.all_tasks()))

    before = tasks()
    stale = connect(client, ALICE, answer=None)
    stale.next_call()
    fresh = connect(client, ALICE, answer=None)
    fresh.next_call()
    fresh.disconnect()
    stale.disconnect()

    until(lambda: tasks() == before, "a background task is still there")
    assert clock.waiting(QUESTION_LIMIT) == 0
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []


class HeldDevice:
    """A Device whose welcome frame does not go out before ``release``."""

    def __init__(self, client, *, fails: bool = False):
        self.frames: list[dict] = []
        self.fails = fails
        self.reached = threading.Event()
        self._portal = client.portal
        self._gate = asyncio.Event()
        self._incoming: asyncio.Queue = asyncio.Queue()
        self.put({"type": "websocket.connect"})
        self.say({"type": "hello", "api_key": ALICE, "device": "ALICE-PC"})
        scope = {
            "type": "websocket",
            "path": "/device",
            "raw_path": b"/device",
            "root_path": "",
            "query_string": b"",
            "headers": [],
            "subprotocols": [],
        }
        self.served = self._portal.start_task_soon(
            client.app_module.app, scope, self._incoming.get, self._send
        )
        assert self.reached.wait(5)

    async def _send(self, message: dict) -> None:
        if message["type"] != "websocket.send":
            return
        frame = json.loads(message["text"])
        if frame["type"] == "welcome":
            self.reached.set()
            await self._gate.wait()
            if self.fails:
                raise WebSocketDisconnect(1006)
        self.frames.append(frame)

    def put(self, message: dict) -> None:
        self._portal.call(self._incoming.put_nowait, message)

    def say(self, message: dict) -> None:
        self.put({"type": "websocket.receive", "text": json.dumps(message)})

    def release(self) -> None:
        self._portal.call(self._gate.set)

    def answer(self, tool: str, *tools: dict) -> dict:
        found: list[dict] = []

        def arrived() -> bool:
            found[:] = [frame for frame in self.frames if frame.get("tool") == tool]
            return bool(found)

        until(arrived, f"no {tool}")
        [call] = found
        self.say({"type": "result", "id": call["id"], **vcstage(*tools)(call)})
        return call


@pytest.fixture
def held(portal):  # noqa: F811
    """Start a HeldDevice. It ends before the service stops, or the service would hang."""
    devices: list[HeldDevice] = []

    def run(client, **options) -> HeldDevice:
        devices.append(HeldDevice(client, **options))
        return devices[-1]

    yield run
    for device in devices:
        device.release()
        device.put({"type": "websocket.disconnect", "code": 1000})
        device.served.exception(timeout=5)


def test_no_frame_goes_out_before_the_welcome(start, held, clock, pool):
    client = start()
    device = held(client)
    listed = pool.submit(names, client)
    until(lambda: clock.waiting(LIST_WAIT) == 1, "tools/list does not wait")
    called = pool.submit(call_tool, client, ALICE, "my_order_snack", {"count": 1})
    until(lambda: clock.waiting(300.0) == 1, "the call does not wait")
    assert device.frames == []

    device.release()
    device.answer("list_my_tools", ORDER_SNACK)
    device.answer("use_my_tool")

    assert listed.result(timeout=5) == {"my_order_snack"}
    assert called.result(timeout=5)["ok"] is True
    kinds = [frame.get("tool", frame["type"]) for frame in device.frames]
    assert kinds[0] == "welcome"
    assert sorted(kinds[1:]) == ["list_my_tools", "use_my_tool"]  # one question only


def test_no_cancel_goes_out_before_the_welcome(start, held, clock, pool):
    client = start()
    device = held(client)
    listed = pool.submit(names, client)
    until(lambda: clock.waiting(QUESTION_LIMIT) == 1, "no question")
    until(lambda: clock.waiting(LIST_WAIT) == 1, "tools/list does not wait")
    clock.advance(12)
    assert listed.result(timeout=5) == set()
    until(lambda: clock.waiting(QUESTION_LIMIT) == 0, "the question did not end")

    device.release()
    device.answer("list_my_tools", ORDER_SNACK)  # the question on connect

    assert [frame["type"] for frame in device.frames] == ["welcome", "call"]


def test_a_device_that_is_lost_before_its_welcome_is_not_connected(
    start, held, clock, pool
):
    client = start()
    device = held(client, fails=True)
    called = pool.submit(call_tool, client, ALICE, "my_order_snack")
    until(lambda: clock.waiting(300.0) == 1, "the call does not wait")

    device.release()

    assert called.result(timeout=5)["error"] == "device_disconnected"
    assert device.served.exception(timeout=5) is not None
    assert call_tool(client, ALICE, "my_order_snack")["error"] == "no_device"


# --- the mark list_refresh ------------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES)
def test_only_a_list_that_the_service_reads_has_the_mark(
    start, connect, entry  # noqa: F811
):
    client = start(testers="classroom:1234")
    device = connect(client, ALICE, answer=vcstage(ORDER_SNACK))
    until(lambda: device.seen, "no question on connect")

    tool_list(client, ALICE, entry)
    by_service = list(device.seen)
    call_tool(client, ALICE, "list_my_tools", entry=entry)
    call_tool(client, ALICE, "use_my_tool", {"tool_name": "order_snack"}, entry=entry)
    call_tool(client, ALICE, "my_order_snack", {"list_refresh": True}, entry=entry)
    by_agent = device.seen[len(by_service) :]

    assert {call["tool"] for call in by_service} == {"list_my_tools"}
    assert all(call["list_refresh"] is True for call in by_service)
    assert all(call["arguments"] == {} for call in by_service)
    assert [call["tool"] for call in by_agent] == [
        "list_my_tools",
        "use_my_tool",
        "use_my_tool",
    ]
    assert all("list_refresh" not in call for call in by_agent)


# --- the service log ------------------------------------------------------


@pytest.fixture
def lines(caplog):
    """The log lines of tools/list since the last time."""
    caplog.set_level(logging.INFO, logger="vans_mcp_server")

    def run() -> list[str]:
        found = [r.getMessage() for r in caplog.records if "tools/list" in r.getMessage()]
        caplog.clear()
        return [line for line in found if "user" in line]

    return run


def test_each_list_has_one_log_line_without_the_names(
    start, slow, clock, pool, lines
):
    client = start()
    device = slow(client, ORDER_SNACK, tool("second"))

    names(client, BOB)
    assert lines() == []

    listed = pool.submit(names, client)
    answer_list(device, device.next_call(), ORDER_SNACK)
    listed.result(timeout=5)
    assert lines() == ["tools/list user=1234 my_tools=1 ms=0 last_list=no"]

    listed = pool.submit(names, client)
    device.next_call()
    until(lambda: clock.waiting(LIST_WAIT) == 1, "tools/list does not wait")
    clock.advance(2)
    listed.result(timeout=5)
    assert lines() == ["tools/list user=1234 my_tools=1 ms=2000 last_list=yes"]


@pytest.mark.parametrize(
    "offline, here, count, used",
    [
        ([tool("only_off")], [ORDER_SNACK], 2, "yes"),
        ([ORDER_SNACK], [ORDER_SNACK], 1, "no"),
        ([], [ORDER_SNACK], 1, "no"),
        ([tool("z")], [tool(f"t{number:02}") for number in range(20)], 20, "no"),
    ],
    ids=["its own entry", "the same name", "no tools", "no place for its entry"],
)
def test_the_log_says_last_list_only_when_an_entry_comes_from_one(
    start, connect, slow, lines, offline, here, count, used  # noqa: F811
):
    client = start()
    slow(client, *offline, name="OFF-PC").disconnect()
    connect(client, ALICE, "HERE", answer=vcstage(*here))

    names(client)

    assert lines() == [f"tools/list user=1234 my_tools={count} ms=0 last_list={used}"]
