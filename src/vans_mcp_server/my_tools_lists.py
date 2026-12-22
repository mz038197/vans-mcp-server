"""The last list of My Tools of each computer, and when to ask for a new one (ADR 0007).

The lists are only in the memory of this process. A restart deletes them.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace

from vans_mcp_server.device_relay import Device, DeviceRelay, Owner
from vans_mcp_server.listed_tools_accounts import ListedToolsAccounts
from vans_mcp_server.my_tools_entries import (
    MOST_KNOWN_TOOLS,
    PREFIX,
    ListedEntry,
    entries_from_answer,
    first_entries,
    known_tool_names,
)

logger = logging.getLogger(__name__)

LIST_WAIT_SECONDS = 2.0
KEEP_SECONDS = 12 * 60 * 60.0
MAX_LAST_LISTS = 200
MAX_LAST_LISTS_OF_OWNER = 5


@dataclass(frozen=True)
class LastList:
    """The last valid answer of one computer."""

    device: str
    entries: tuple[ListedEntry, ...]
    # Without the prefix, also the tools that are not in ``entries``.
    tool_names: frozenset[str]
    # The time of the answer, from the clock of the relay. A higher one is newer.
    answered_at: float
    connected: bool = False


@dataclass(eq=False)
class _Question:
    """One list_my_tools call of this service. All tools/list requests share it."""

    asked_at: float
    task: asyncio.Task = field(init=False)
    answered: bool = False


class MyToolsLists:
    def __init__(self, relay: DeviceRelay, accounts: ListedToolsAccounts) -> None:
        self._relay = relay
        self._accounts = accounts
        self._last: dict[tuple[Owner, str], LastList] = {}
        self._questions: dict[Device, _Question] = {}
        relay.on_connect = self._ask_on_connect

    async def entries(self, owner: Owner) -> list[ListedEntry]:
        """The tools of ``owner`` for one tools/list. It waits 2 seconds at most."""
        clock = self._relay.clock
        started = clock.now()
        fresh = await self._refresh(owner)
        merged = _merged(self.last_lists(owner))
        entries = [entry for entry, _device in merged]
        logger.info(
            "tools/list user=%s my_tools=%d ms=%d last_list=%s",
            owner.user_id,
            len(entries),
            round((clock.now() - started) * 1000),
            "no" if fresh.issuperset(device for _entry, device in merged) else "yes",
        )
        return entries

    def last_lists(self, owner: Owner | None) -> list[LastList]:
        """Each last list of ``owner`` (None: no lists). It asks no computer.

        The connected computers come first, and then the newest answer.
        """
        self._drop_expired()
        connected = self._relay.connected(owner)
        return sorted(
            (
                replace(last, connected=last.device in connected)
                for (its_owner, _name), last in self._last.items()
                if its_owner == owner
            ),
            key=lambda last: (not last.connected, -last.answered_at, last.device),
        )

    async def _refresh(self, owner: Owner) -> set[str]:
        """Ask all connected Devices at the same time, and wait for the answers.

        Returns the names of the computers that gave a valid answer.
        """
        clock = self._relay.clock
        connected = self._relay.connected(owner)
        questions = {name: self._ask(device) for name, device in connected.items()}
        now = clock.now()
        waiting = [
            question.task
            for question in questions.values()
            if now - question.asked_at <= LIST_WAIT_SECONDS
        ]
        if waiting:
            try:
                async with clock.timeout(LIST_WAIT_SECONDS):
                    # When this request is cancelled, wait() does not stop the tasks.
                    await asyncio.wait(waiting)
            except TimeoutError:
                pass
        return {name for name, question in questions.items() if question.answered}

    def _ask_on_connect(self, device: Device) -> None:
        if self._accounts.include(device.owner):
            self._ask(device)

    def _ask(self, device: Device) -> _Question:
        """The question that ``device`` has now, or a new one."""
        question = self._questions.get(device)
        if question is not None and not question.task.done():
            return question
        question = _Question(asked_at=self._relay.clock.now())
        question.task = device.start_task(self._read(device, question))
        self._questions[device] = question

        def forget(_task: asyncio.Task) -> None:
            if self._questions.get(device) is question:
                del self._questions[device]

        question.task.add_done_callback(forget)
        return question

    async def _read(self, device: Device, question: _Question) -> None:
        try:
            answer = await self._relay.refresh_list(device)
            question.answered = self._keep(device, answer.get("result"))
        except Exception:
            logger.exception("could not read the My Tools of a device")

    def _keep(self, device: Device, result: object) -> bool:
        """Keep a valid answer. Anything else does not change the last list."""
        tool_names = known_tool_names(result)
        if tool_names is None:
            return False
        self._make_place(device)
        known = {**result, "tools": result["tools"][:MOST_KNOWN_TOOLS]}
        self._last[device.owner, device.name] = LastList(
            device=device.name,
            entries=tuple(entries_from_answer(known)),
            tool_names=tool_names,
            answered_at=self._relay.clock.now(),
        )
        return True

    def _make_place(self, device: Device) -> None:
        """Leave a place for the list of ``device``. The oldest answer goes first."""
        self._drop_expired()
        self._last.pop((device.owner, device.name), None)
        of_owner = [key for key in self._last if key[0] == device.owner]
        if len(of_owner) >= MAX_LAST_LISTS_OF_OWNER:
            self._drop_oldest(of_owner)
        if len(self._last) >= MAX_LAST_LISTS:
            self._drop_oldest(list(self._last))

    def _drop_oldest(self, keys: list[tuple[Owner, str]]) -> None:
        del self._last[min(keys, key=lambda key: self._last[key].answered_at)]

    def _drop_expired(self) -> None:
        now = self._relay.clock.now()
        for key, last in list(self._last.items()):
            if now - last.answered_at >= KEEP_SECONDS:
                del self._last[key]


def _merged(last_lists: list[LastList]) -> list[tuple[ListedEntry, str]]:
    """One entry for each name, with its computer: the first one that knows the name.

    When that computer cannot list the tool, the entry of a later one is wrong for it.
    """
    entries: list[ListedEntry] = []
    devices: dict[str, str] = {}
    known: set[str] = set()
    for last in last_lists:
        new = [e for e in last.entries if e.name.removeprefix(PREFIX) not in known]
        entries += new
        devices.update((entry.name, last.device) for entry in new)
        known |= last.tool_names
    return [(entry, devices[entry.name]) for entry in first_entries(entries)]
