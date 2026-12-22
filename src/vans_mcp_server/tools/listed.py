"""The Listed My Tools: each My Tool of the caller as its own MCP tool (ADR 0007).

FastMCP and the MCP SDK also read the tool list during a call, and the SDK keeps one
memory of tools for all accounts. This module keeps the students' tools out of both.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextvars import ContextVar
from typing import Any, Awaitable, Callable

from fastmcp import FastMCP
from fastmcp.server.providers import Provider
from fastmcp.tools import Tool
from fastmcp.tools.tool import ToolResult
from fastmcp.utilities.versions import VersionSpec
from mcp.types import ListToolsRequest, ToolAnnotations
from pydantic import PrivateAttr

from vans_mcp_server.device_relay import DeviceRelay, Owner
from vans_mcp_server.listed_tools_accounts import ListedToolsAccounts
from vans_mcp_server.my_tools_entries import PREFIX
from vans_mcp_server.my_tools_lists import MyToolsLists
from vans_mcp_server.my_tools_routing import use_listed_my_tool
from vans_mcp_server.tools.local import Record, answer_and_record

USAGE_NAME = "my_tool_direct"

# True only while this service answers a tools/list of a client. Only then may the
# provider ask a student's computer.
_client_reads_list: ContextVar[bool] = ContextVar("client_reads_list", default=False)

Use = Callable[[str, dict[str, Any]], Awaitable[str]]


def register_listed_my_tools(
    mcp: FastMCP,
    relay: DeviceRelay,
    *,
    owner: Callable[[], Owner | None],
    record: Record,
    accounts: ListedToolsAccounts,
) -> None:
    """Add the Listed My Tools to ``mcp``. ``owner`` reads the caller from the request."""
    mcp.add_provider(_ListedMyTools(relay, owner, record, accounts))
    _guard_the_list_handler(mcp)


class _ListedMyTool(Tool):
    """Passes all given values on. VCStage checks them, so an old list is safe."""

    _use: Use = PrivateAttr()

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        return ToolResult(content=await self._use(self.name.removeprefix(PREFIX), arguments))


class _ListedMyTools(Provider):
    def __init__(
        self,
        relay: DeviceRelay,
        owner: Callable[[], Owner | None],
        record: Record,
        accounts: ListedToolsAccounts,
    ) -> None:
        super().__init__()
        self._relay = relay
        self._lists = MyToolsLists(relay, accounts)
        self._owner = owner
        self._record = record
        self._accounts = accounts

    async def _list_tools(self) -> Sequence[Tool]:
        owner = self._owner()
        if not _client_reads_list.get() or not self._accounts.include(owner):
            return []
        return [
            self._tool(entry.name, entry.description, entry.parameters)
            for entry in await self._lists.entries(owner)
        ]

    async def _get_tool(
        self, name: str, version: VersionSpec | None = None
    ) -> Tool | None:
        """The tool of a call. It does not read the list: VCStage knows if the tool exists."""
        if not name.startswith(PREFIX) or not self._accounts.include(self._owner()):
            return None
        return self._tool(name, "", {"type": "object"})

    def _tool(self, name: str, description: str, parameters: dict[str, Any]) -> Tool:
        # No version and no output schema (ADR 0007).
        tool = _ListedMyTool(
            name=name,
            description=description,
            parameters=parameters,
            annotations=ToolAnnotations(
                readOnlyHint=False,
                idempotentHint=False,
                destructiveHint=True,
                openWorldHint=True,
            ),
        )
        tool._use = self._use
        return tool

    async def _use(self, tool_name: str, values: dict[str, Any]) -> str:
        return await answer_and_record(
            use_listed_my_tool(self._relay, self._lists, self._owner(), tool_name, values),
            self._record,
            USAGE_NAME,
        )


def _guard_the_list_handler(mcp: FastMCP) -> None:
    server = mcp._mcp_server
    read_list = server.request_handlers[ListToolsRequest]

    async def handler(request: ListToolsRequest | None) -> Any:
        # The SDK calls this handler with None during tools/call, for a name that is
        # not in its memory.
        token = _client_reads_list.set(request is not None)
        try:
            return await read_list(request)
        finally:
            _client_reads_list.reset(token)
            for name in [n for n in server._tool_cache if n.startswith(PREFIX)]:
                del server._tool_cache[name]

    server.request_handlers[ListToolsRequest] = handler
