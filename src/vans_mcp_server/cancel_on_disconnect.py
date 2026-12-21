"""Cancel a tool when nobody can get its answer any more.

The platform calls a tool with one HTTP POST, and the answer goes back on that POST.
When the POST ends before the answer, the MCP library lets the tool go on. Then a
Local Tool Approval stays open on the student's computer, and a second try of the
agent makes a second one. So this module cancels the tool. A tool that runs in a
thread still completes the work that it started.

A POST ends early when the platform closes the MCP session (DELETE) or when the TCP
connection drops. For ``notifications/cancelled``, the MCP library cancels the tool
by itself.
"""

from __future__ import annotations

import anyio
import mcp.types as mt
from fastmcp.server.dependencies import get_http_request
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools.tool import ToolResult
from starlette.types import ASGIApp, Receive, Scope, Send

_SCOPE_KEY = "vans_mcp_server.cancel_with_post"


class PostEndMiddleware:
    """ASGI side: give each POST a cancel scope, and cancel it when the POST ends."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        # One POST carries one MCP message, so at most one tool runs in this scope.
        tool_scope = anyio.CancelScope()
        try:
            await self.app({**scope, _SCOPE_KEY: tool_scope}, receive, send)
        finally:
            # After a normal answer, the tool has left the scope, and this does nothing.
            tool_scope.cancel()


class CancelToolWithPost(Middleware):
    """MCP side: run each tool in the cancel scope of its POST."""

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        try:
            tool_scope = get_http_request().scope.get(_SCOPE_KEY)
        except RuntimeError:  # The call did not come over HTTP.
            tool_scope = None
        if tool_scope is None:
            return await call_next(context)
        with tool_scope:
            return await call_next(context)
        # The POST is gone, so the MCP library drops this result.
        return ToolResult(content="The caller disconnected.", is_error=True)
