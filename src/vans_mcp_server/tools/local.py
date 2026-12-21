"""The Local Tools. This service never runs them; it forwards them to a Device (ADR 0005).

list_my_tools and use_my_tool are only for the accounts on a list (ADR 0007).
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, Awaitable, Callable

from fastmcp import FastMCP
from fastmcp.server.auth import AuthContext
from fastmcp.tools import Tool
from mcp.types import ToolAnnotations
from pydantic import Field, WithJsonSchema

from vans_mcp_server.device_relay import DeviceRelay, Owner
from vans_mcp_server.my_tools_testers import MyToolsTesters
from vans_mcp_server.tools.answers import to_json
from vans_mcp_server.usage import timed_tool

# What the agent reads about a value that this service does not check (ADR 0007).
AsText = Annotated[Any, WithJsonSchema({"type": "string"})]
AsObject = Annotated[Any, WithJsonSchema({"type": "object", "additionalProperties": True})]

# The agent did not give the argument. None is not the same: the agent can send null.
NOT_GIVEN = object()

# Writes one call to mcp_usage: the name, the success, the milliseconds, the error.
Record = Callable[[str, bool, int, str | None], None]


async def answer_and_record(
    call: Awaitable[dict[str, Any]], record: Record, usage_name: str
) -> str:
    """Wait for the relay's answer and give it as JSON text. Record it as ``usage_name``."""
    timer = timed_tool()
    answer: dict[str, Any] = {}
    try:
        with timer:
            answer = await call
        return to_json(answer)
    except asyncio.CancelledError:
        answer = {"error": "cancelled"}
        raise
    finally:
        ok = answer.get("ok") is True
        record(usage_name, ok, timer.latency_ms, None if ok else str(answer.get("error")))


def register_local_tools(
    mcp: FastMCP,
    relay: DeviceRelay,
    *,
    owner: Callable[[], Owner | None],
    record: Record,
    my_tools_testers: MyToolsTesters,
) -> None:
    """Add the Local Tools to ``mcp``. ``owner`` reads the caller from the request."""

    async def run(tool: str, arguments: dict[str, Any], device: str | None) -> str:
        if tool == "local_status":
            call = relay.call_every_device(owner(), tool, arguments)
        else:
            call = relay.call(owner(), tool, arguments, device=device)
        return await answer_and_record(call, record, tool)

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
            "title": "List files on the student's computer",
            "readOnlyHint": True,
            "idempotentHint": True,
            **common,
        },
    )
    async def list_files(path: str = ".", device: str | None = None) -> str:
        """List a folder at any path on the student's computer. A relative path starts at
        the Project Folder. The path can be C:\\..., C:/..., /c/... (Git Bash) or
        ~/... (the student's home folder). For a folder outside the Project Folder,
        the student must approve the call on their computer first (VansPod approves it
        for them during Auto Approval). Only after the approval does VansPod check the
        path, so a denied call says nothing about it. The reply shows the full path.
        A folder that is wholly secret is refused without a question: ~/.ssh, the
        GitHub CLI config folder, the Chrome and Edge user data folders, and the
        VansPod data folders, in the student's real home and app-data folders. A
        folder with the same name in another place is a normal folder. A normal
        folder still shows the names of its Secret Files.

        Args:
            path: A folder path ("." is the Project Folder).
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        return await run("list_files", {"path": path}, device)

    @mcp.tool(
        name="read_file",
        annotations={
            "title": "Read a text file on the student's computer",
            "readOnlyHint": True,
            "idempotentHint": True,
            **common,
        },
    )
    async def read_file(path: str, device: str | None = None) -> str:
        """Read a text file at any path on the student's computer. A relative path starts
        at the Project Folder. The path can be C:\\..., C:/..., /c/... (Git Bash) or
        ~/... (the student's home folder). For a file outside the Project Folder, the
        student must approve the call on their computer first (VansPod approves it for
        them during Auto Approval). Only after the approval does VansPod check the
        path, so a denied call says nothing about it. The reply shows the full path.
        A Secret File is refused without a question: .env, keys, .git-credentials, or
        any file in a folder that is wholly secret. These folders are ~/.ssh, the
        GitHub CLI config folder, the Chrome and Edge user data folders, and the
        VansPod data folders, in the student's real home and app-data folders. A
        folder with the same name in another place is a normal folder.

        Args:
            path: A file path.
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        return await run("read_file", {"path": path}, device)

    @mcp.tool(
        name="write_file",
        annotations={
            "title": "Write a text file on the student's computer (student approves)",
            "readOnlyHint": False,
            "idempotentHint": True,
            "destructiveHint": True,
            "openWorldHint": False,
        },
    )
    async def write_file(path: str, content: str, device: str | None = None) -> str:
        """Write a text file at any path on the student's computer. A relative path starts
        at the Project Folder. The path can be C:\\..., C:/..., /c/... (Git Bash) or
        ~/... (the student's home folder). The student must approve every write on
        their computer first (VansPod approves it for them during Auto Approval,
        except a write to a Secret File such as .env, a key, or a file in ~/.ssh). The approval
        marks a path outside the Project Folder, and the reply shows its full path.
        A denial or a time-out means the file was not written.

        Args:
            path: A file path.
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
        Use read_file to read a file and list_files to list a folder, also outside the
        Project Folder: they check for Secret Files and give a fixed reply format.

        Args:
            command: The bash command line.
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        return await run("bash", {"command": command}, device)

    def for_testers(_context: AuthContext) -> bool:
        # FastMCP asks this on each request. When it is False, the tool is not in
        # tools/list, and a call gets "Unknown tool".
        return my_tools_testers.include(owner())

    @mcp.tool(
        name="list_my_tools",
        auth=for_testers,
        annotations={
            "title": "List the tools the student made (My Tools)",
            "readOnlyHint": True,
            "idempotentHint": True,
            **common,
        },
    )
    async def list_my_tools(device: str | None = None) -> str:
        """List My Tools (我的工具): the tools that the student made in their own VCStage
        project, for example 登記點心 (order_snack). Call this first, before use_my_tool.
        Each tool has its English tool_name, its Chinese title, its purpose, its values
        (the name, the Chinese label, the type, and whether it is required), and usable.
        Do not use a tool whose usable is false: tell the student its file, line and
        reason. Read result.ok: when it is false, the call failed, and result.message
        says why.

        Args:
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        return await run("list_my_tools", {}, device)

    async def use_my_tool(
        tool_name: AsText = Field(default_factory=lambda: NOT_GIVEN),
        values: AsObject = Field(default_factory=dict),
        device: str | None = None,
    ) -> str:
        """Use one of My Tools (我的工具), a tool that the student made in their own VCStage
        project. Call list_my_tools first, and take the tool_name and the value names
        from it. When a required value is missing, ask the user; do not make it up.
        The student must approve the call on their computer first (VansPod approves it
        for them during Auto Approval). A denial or an approval time-out means the tool
        did not run. Read result.ok: when it is false, the tool failed, so do not say
        that it is done. When a call fails, do not try again by yourself: the tool may
        have done a part of its work. Tell the user what result.message or message
        says, and let the user decide.

        Args:
            tool_name: The English tool_name from list_my_tools, for example order_snack.
            values: An object with the English value names from list_my_tools, for
                example {"name": "小明", "snack": "雞蛋糕"}. May be omitted when the
                tool has no values.
            device: The computer name from local_status. May be omitted when exactly
                one computer is connected; required when there are two or more.
        """
        arguments = {"tool_name": tool_name, "values": values}
        if tool_name is NOT_GIVEN:
            del arguments["tool_name"]
        return await run("use_my_tool", arguments, device)

    use_my_tool_tool = Tool.from_function(
        use_my_tool,
        name="use_my_tool",
        auth=for_testers,
        annotations=ToolAnnotations(
            title="Use a tool the student made (student approves)",
            readOnlyHint=False,
            idempotentHint=False,
            destructiveHint=True,
            openWorldHint=True,
        ),
    )
    # The agent must give tool_name, so the schema says so. A call without it still
    # goes to the Device, because VCStage answers it in Chinese (ADR 0007).
    use_my_tool_tool.parameters["required"] = ["tool_name"]
    mcp.add_tool(use_my_tool_tool)
