"""Get the My Tools of an Owner from their Devices (ADR 0007)."""

from __future__ import annotations

from vans_mcp_server.device_relay import DeviceRelay, Owner
from vans_mcp_server.my_tools_entries import ListedEntry, entries_from_answer


class MyToolsLists:
    def __init__(self, relay: DeviceRelay) -> None:
        self._relay = relay

    async def entries(self, owner: Owner) -> list[ListedEntry]:
        """What the one connected Device of ``owner`` answers now."""
        answer = await self._relay.call(owner, "list_my_tools", {})
        return entries_from_answer(answer.get("result"))
