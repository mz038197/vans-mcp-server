"""The five Local Tools. This service never runs them; it forwards them to a Device (ADR 0005)."""

from __future__ import annotations

import json
from typing import Any, Callable

from fastmcp import FastMCP

from vans_mcp_server.device_relay import DeviceRelay, Owner
from vans_mcp_server.usage import timed_tool

LOCAL_TOOL_NAMES = ("local_status", "list_files", "read_file", "write_file", "bash")



def _to_json(answer: dict[str, Any]) -> str:
    return json.dumps(answer, ensure_ascii=False)


def register_local_tools(
    mcp: FastMCP,
    relay: DeviceRelay,
    *,
    owner: Callable[[], Owner | None],
    record: Callable[[str, bool, int, str | None], None],
) -> None:
    """Add the Local Tools to ``mcp``. ``owner`` reads the caller from the request."""

    async def run(tool: str, arguments: dict[str, Any], device: str | None) -> str:
        timer = timed_tool()
        answer: dict[str, Any] = {}
        try:
            with timer:
                if tool == "local_status":
                    answer = await relay.call_every_device(owner(), tool, arguments)
                else:
                    answer = await relay.call(owner(), tool, arguments, device=device)
            return _to_json(answer)
        finally:
            record(
                tool,
                answer.get("ok") is True,
                timer.latency_ms,
                None if answer.get("ok") is True else str(answer.get("error")),
            )

    common = {"destructiveHint": False, "openWorldHint": False}

    @mcp.tool(
        name="local_status",
        annotations={
            "title": "Status of the student's own computers",
            "readOnlyHint": True,
            "idempotentHint": True,
            **common,
        },
    )
    async def local_status() -> str:
        """List the student's connected computers (VansPod Devices) by name, with the
        operating system, the shell, the Project Folder, its top-level files, and the
        Python version of each. Call this first before the other local tools."""
        return await run("local_status", {}, None)

    @mcp.tool(
        name="list_files",
        annotations={
            "title": "List files in the Project Folder",
            "readOnlyHint": True,
            "idempotentHint": True,
            **common,
        },
    )
    async def list_files(path: str = ".", device: str | None = None) -> str:
        """List a folder inside the Project Folder on the student's computer.

        Args:
            path: A folder relative to the Project Folder ("." is the Project Folder).
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        return await run("list_files", {"path": path}, device)

    @mcp.tool(
        name="read_file",
        annotations={
            "title": "Read a text file in the Project Folder",
            "readOnlyHint": True,
            "idempotentHint": True,
            **common,
        },
    )
    async def read_file(path: str, device: str | None = None) -> str:
        """Read a text file inside the Project Folder. Secret files (.env, keys) are refused.

        Args:
            path: A file relative to the Project Folder.
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        return await run("read_file", {"path": path}, device)

    @mcp.tool(
        name="write_file",
        annotations={
            "title": "Write a text file in the Project Folder (student approves)",
            "readOnlyHint": False,
            "idempotentHint": True,
            "destructiveHint": True,
            "openWorldHint": False,
        },
    )
    async def write_file(path: str, content: str, device: str | None = None) -> str:
        """Write a text file inside the Project Folder. The student must approve it on
        their computer first; a denial or a time-out means the file was not written.

        Args:
            path: A file relative to the Project Folder.
            content: The whole new text of the file.
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        return await run("write_file", {"path": path, "content": content}, device)

    @mcp.tool(
        name="bash",
        annotations={
            "title": "Run a Git Bash command in the Project Folder (student approves)",
            "readOnlyHint": False,
            "idempotentHint": False,
            "destructiveHint": True,
            "openWorldHint": True,
        },
    )
    async def bash(command: str, device: str | None = None) -> str:
        """Run one command in Git Bash, starting in the Project Folder. The student must
        approve it first. It stops after 60 seconds, and long output is cut.

        Args:
            command: The bash command line.
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        return await run("bash", {"command": command}, device)
