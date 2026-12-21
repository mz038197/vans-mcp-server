"""Which computer a Listed My Tool shows and runs on, with several computers (ADR 0007).

The fake Devices and the clock are the ones from the tests of the last list. The
``connect`` fixture closes each Device, also after a failed assertion.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from test_device_relay import (
    ALICE,
    BOB,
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
from test_my_tools_last_list import (  # noqa: F401 (fixtures)
    clock,
    held,
    pool,
    slow,
    start,
    tool,
    until,
)

SWITCH = "「允許 Agent 使用這台電腦」"


def listed(client, key: str = ALICE) -> dict[str, str]:
    """The first line of each Listed My Tool, by name, in the order of the list."""
    tools = [t for t in tool_list(client, key, "/mcp/") if t["name"].startswith("my_")]
    titles = {t["name"]: t["description"].split("\n")[0] for t in tools}
    assert len(titles) == len(tools), "a name is on the list two times"
    return {name: title.removeprefix("學生自己做的工具：") for name, title in titles.items()}


@pytest.fixture
def ready(slow):  # noqa: F811
    """Connect a Device with these tools. From now on it answers each call at once."""

    def run(client, name: str, *tools: dict, key: str = ALICE):
        device = slow(client, *tools, name=name, key=key)
        device.answer = vcstage(*tools)
        device.seen.clear()
        return device

    return run


@pytest.fixture
def no_list(connect, clock):  # noqa: F811
    """Connect a Device that has no last list, because its VCStage is closed."""
    closed = {"ok": False, "error": "vcstage_not_running", "message": "VCStage 沒有開"}

    def answer(message: dict) -> dict:
        return closed if message["tool"] == "list_my_tools" else vcstage()(message)

    def run(client, name: str):
        device = connect(client, ALICE, name, answer=answer)
        until(lambda: device.seen and clock.waiting(12.0) == 0, "no question on connect")
        device.seen.clear()
        return device

    return run


def use(client, name: str = "my_order_snack", **options) -> dict:
    return call_tool(client, options.pop("key", ALICE), name, {"count": 1}, **options)


def used(device) -> list[str]:
    """The tools that ran on ``device``. A call must not read the list of a computer."""
    assert {call["tool"] for call in device.seen} <= {"use_my_tool"}
    return [call["arguments"]["tool_name"] for call in device.seen]


# --- one entry for a name -------------------------------------------------


def test_the_entry_comes_from_the_connected_computer_and_not_from_a_newer_answer(
    start, ready, clock  # noqa: F811
):
    client = start()
    ready(client, "Z-PC", tool("order_snack", "連著"))
    clock.advance(1)
    ready(client, "A-PC", tool("order_snack", "沒連著")).disconnect()

    # No question can make the answer of Z-PC newer here: the clock stands still at
    # the time of A-PC, and the name A-PC comes first.
    assert listed(client) == {"my_order_snack": "連著"}


@pytest.mark.parametrize("order", [("A-PC", "Z-PC"), ("Z-PC", "A-PC")])
def test_with_no_connected_computer_the_entry_comes_from_the_newest_answer(
    start, ready, clock, order  # noqa: F811
):
    client = start()
    for name, title in zip(order, ("舊的", "新的")):
        clock.advance(1)
        ready(client, name, tool("order_snack", title)).disconnect()

    assert listed(client) == {"my_order_snack": "新的"}


def test_the_entry_does_not_come_from_a_computer_that_the_call_does_not_go_to(
    start, ready  # noqa: F811
):
    client = start()
    too_many = [{**ORDER_SNACK["values"][0], "name": f"v{n}"} for n in range(21)]
    not_listed = {**tool("order_snack"), "values": too_many}
    ready(client, "OLD-PC", tool("order_snack", "沒連著"), tool("other")).disconnect()
    ready(client, "HERE", not_listed)

    assert set(listed(client)) == {"my_other"}


def test_several_computers_together_have_at_most_20_entries(
    start, ready  # noqa: F811
):
    client = start()
    broken = {**tool("a_broken"), "usable": False, "file": "tools/a.py", "line": 1, "reason": "錯"}
    ready(client, "A-PC", broken, *(tool(f"t{n:02}") for n in range(0, 12)))
    ready(client, "B-PC", *(tool(f"t{n:02}") for n in range(8, 21)))

    assert list(listed(client)) == [f"my_t{n:02}" for n in range(20)]


# --- which computer runs a call -------------------------------------------


@pytest.mark.parametrize("entry", ENTRIES)
def test_a_call_goes_to_the_one_connected_computer_that_has_the_tool(
    start, ready, entry  # noqa: F811
):
    client = start()
    ready(client, "OFF-PC", ORDER_SNACK).disconnect()
    other = ready(client, "A-PC", tool("other"))
    owner = ready(client, "Z-PC", ORDER_SNACK)

    answer = use(client, entry=entry)

    assert (answer["ok"], answer["device"]) == (True, "Z-PC")
    assert (used(owner), used(other)) == (["order_snack"], [])


@pytest.mark.parametrize("entry", ENTRIES)
def test_a_tool_on_two_connected_computers_runs_only_after_one_disconnects(
    start, ready, entry  # noqa: F811
):
    client = start()
    third = ready(client, "C-PC", tool("other"))
    second = ready(client, "B-PC", ORDER_SNACK)
    first = ready(client, "A-PC", ORDER_SNACK)

    answer = use(client, entry=entry)

    message = answer.pop("message")
    assert answer == {
        "ok": False,
        "error": "my_tool_on_several_devices",
        "devices": ["A-PC", "B-PC"],
    }
    for part in ("A-PC、B-PC", "沒有執行", "只留一台", SWITCH):
        assert part in message
    assert [used(device) for device in (first, second, third)] == [[], [], []]

    second.disconnect()
    assert use(client, entry=entry)["device"] == "A-PC"
    assert used(first) == ["order_snack"]


@pytest.mark.parametrize("entry", ENTRIES)
def test_a_tool_of_a_disconnected_computer_does_not_run_on_another_one(
    start, ready, entry  # noqa: F811
):
    client = start()
    ready(client, "OFF-PC", ORDER_SNACK).disconnect()
    here = ready(client, "HERE", tool("other"))

    answer = use(client, entry=entry)

    message = answer.pop("message")
    assert answer == {
        "ok": False,
        "error": "my_tool_device_offline",
        "devices": ["OFF-PC"],
    }
    for part in ("OFF-PC", "沒有執行", "打開 VansPod", SWITCH, "`uv run app` 啟動 VCStage"):
        assert part in message
    assert used(here) == []

    assert use(client, "my_other", entry=entry)["device"] == "HERE"
    ready(client, "OFF-PC", ORDER_SNACK)
    assert use(client, entry=entry)["device"] == "OFF-PC"


def test_a_connected_computer_without_a_last_list_does_not_have_the_tool(
    start, ready, no_list  # noqa: F811
):
    client = start()
    ready(client, "B-OFF", ORDER_SNACK).disconnect()
    ready(client, "A-OFF", ORDER_SNACK).disconnect()
    here = no_list(client, "HERE")

    answer = use(client)

    assert answer["error"] == "my_tool_device_offline"
    assert answer["devices"] == ["A-OFF", "B-OFF"]
    assert "A-OFF、B-OFF" in answer["message"]
    assert used(here) == []


def test_with_no_connected_computer_a_known_tool_is_offline_and_an_unknown_one_has_no_device(
    start, ready  # noqa: F811
):
    client = start()
    ready(client, "OFF-PC", ORDER_SNACK).disconnect()

    assert use(client)["error"] == "my_tool_device_offline"
    unknown = use(client, "my_unknown")
    assert unknown["error"] == "no_device"
    assert "devices" not in unknown


@pytest.mark.parametrize("entry", ENTRIES)
def test_a_tool_on_no_list_runs_only_when_one_computer_is_connected(
    start, ready, no_list, entry  # noqa: F811
):
    client = start()
    ready(client, "OFF-PC", tool("other")).disconnect()
    second = ready(client, "B-PC", tool("another"))
    first = no_list(client, "A-PC")

    answer = use(client, "my_new", entry=entry)

    message = answer.pop("message")
    assert answer == {
        "ok": False,
        "error": "my_tool_not_on_list",
        "devices": ["A-PC", "B-PC"],
    }
    for part in ("A-PC、B-PC", "沒有執行", "重新讀取工具清單"):
        assert part in message
    assert (used(first), used(second)) == ([], [])

    first.disconnect()
    assert use(client, "my_new", entry=entry)["device"] == "B-PC"
    assert used(second) == ["new"]


def test_a_tool_that_is_known_but_not_on_the_list_still_finds_its_computer(
    start, ready  # noqa: F811
):
    client = start()
    ready(client, "A-PC", tool("other"))
    many = ready(client, "B-PC", *(tool(f"t{n:03}") for n in range(200)))
    assert "my_t199" not in listed(client)
    many.seen.clear()

    assert use(client, "my_t199")["device"] == "B-PC"


def test_a_computer_that_disconnects_during_the_call_is_not_replaced_by_another(
    start, ready, slow, pool  # noqa: F811
):
    client = start()
    other = ready(client, "A-PC", tool("other"))
    chosen = slow(client, ORDER_SNACK, name="B-PC")

    called = pool.submit(use, client)
    assert chosen.next_call()["tool"] == "use_my_tool"
    chosen.disconnect()

    answer = called.result(timeout=5)
    assert (answer["error"], answer["device"]) == ("device_disconnected", "B-PC")
    assert used(other) == []


def test_a_computer_that_disconnects_before_the_send_is_not_replaced_by_another(
    start, ready, clock, pool, held  # noqa: F811
):
    client = start()
    ready(client, "ALICE-PC", ORDER_SNACK).disconnect()
    other = ready(client, "A-PC", tool("other"))
    # Its last list is there, but its welcome is not out yet, so the call waits.
    chosen = held(client, fails=True)

    called = pool.submit(use, client)
    until(lambda: clock.waiting(300.0) == 1, "the call does not wait")
    chosen.release()

    answer = called.result(timeout=5)
    assert (answer["error"], answer["device"]) == ("device_disconnected", "ALICE-PC")
    assert chosen.frames == []
    assert used(other) == []


def test_the_computers_of_another_student_do_not_change_the_route(
    start, ready  # noqa: F811
):
    client = start(BOTH)
    bob = ready(client, "BOB-PC", ORDER_SNACK, key=BOB)
    alice = ready(client, "ALICE-PC", tool("other"))
    ready(client, "BOB-OFF", tool("mine"), key=BOB).disconnect()

    assert use(client)["device"] == "ALICE-PC"  # on no list of Alice
    assert use(client, "my_mine")["device"] == "ALICE-PC"
    assert used(alice) == ["order_snack", "mine"]
    assert use(client, "my_mine", key=BOB)["devices"] == ["BOB-OFF"]
    assert used(bob) == []


def test_calls_of_several_accounts_at_the_same_time_reach_only_their_own_device(
    start, slow, clock, monkeypatch  # noqa: F811
):
    students = range(9001, 9005)
    for student in students:
        monkeypatch.setitem(KEY_ANSWERS, f"vcr_sk_{student}", _classroom(student, 789))
    client = start(",".join(f"classroom:{student}" for student in students))
    devices = {
        student: slow(client, ORDER_SNACK, name=f"PC-{student}", key=f"vcr_sk_{student}")
        for student in students
    }
    # Two calls of each account on each entry, all of the same tool name.
    calls = [
        (student, entry, {"name": f"{student} {entry} {number}"})
        for number in range(2)
        for entry in ENTRIES
        for student in students
    ]

    def run(call: tuple) -> dict:
        student, entry, values = call
        return call_tool(client, f"vcr_sk_{student}", "my_order_snack", values, entry=entry)

    with ThreadPoolExecutor(max_workers=len(calls)) as executor:
        try:
            answers = executor.map(run, calls)
            # No Device answers before each one has all its calls: they all run now.
            frames = {
                student: [device.next_call() for _ in range(4)]
                for student, device in devices.items()
            }
            for student, device in devices.items():
                for frame in reversed(frames[student]):
                    device.reply(frame["id"], **vcstage()(frame))
            answers = list(answers)
        finally:
            clock.stop()  # or a call without an answer would hang here

    for (student, _entry, values), answer in zip(calls, answers, strict=True):
        assert answer["device"] == f"PC-{student}"
        assert answer["result"]["result"] == {"tool_name": "order_snack", "values": values}
    for student, device in devices.items():
        sent = [frame["arguments"]["values"]["name"] for frame in frames[student]]
        assert sorted(sent) == sorted(v["name"] for s, _entry, v in calls if s == student)
        assert device.calls.empty()
