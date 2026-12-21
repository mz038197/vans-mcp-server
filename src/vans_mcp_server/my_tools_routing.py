"""Send the call of a Listed My Tool to the one computer that has the tool (ADR 0007)."""

from __future__ import annotations

from typing import Any

from vans_mcp_server.device_relay import DeviceRelay, Owner
from vans_mcp_server.my_tools_lists import MyToolsLists

ON_SEVERAL_DEVICES_MESSAGE = (
    "有好幾台連著的電腦都有這個工具：{names}。工具沒有執行。"
    "請使用者只留一台要用的電腦連著，在其他台的 VansPod 關閉「允許 Agent 使用這台電腦」，再試一次。"
)
DEVICE_OFFLINE_MESSAGE = (
    "這個工具在電腦「{names}」上，但是那裡現在沒有連著。工具沒有執行，也沒有改用別台電腦。"
    "請使用者在那台電腦打開 VansPod，開啟「允許 Agent 使用這台電腦」，"
    "選有這個工具的 VCStage 資料夾，在終端機執行 `uv run app` 啟動 VCStage，再試一次。"
)
OFFLINE_ON_SEVERAL_MESSAGE = (
    "這個工具在這些電腦上，但是它們現在都沒有連著：{names}。工具沒有執行，也沒有改用別台電腦。"
    "請使用者只選其中一台，在那台電腦打開 VansPod，開啟「允許 Agent 使用這台電腦」，"
    "選有這個工具的 VCStage 資料夾，在終端機執行 `uv run app` 啟動 VCStage，再試一次。"
)
NOT_ON_LIST_MESSAGE = (
    "連著的電腦有好幾台：{names}，但是不知道哪一台有這個工具。工具沒有執行。"
    "請重新讀取工具清單，再用清單上的名字。"
)


async def use_listed_my_tool(
    relay: DeviceRelay,
    lists: MyToolsLists,
    owner: Owner | None,
    tool_name: str,
    values: dict[str, Any],
) -> dict[str, Any]:
    """Run the tool, or say why nothing ran. ``tool_name`` has no prefix.

    It reads only the last lists. There is no wait between the choice of the computer
    and ``relay.call``, and that call never changes to another computer.
    """
    having = [last for last in lists.last_lists(owner) if tool_name in last.tool_names]
    connected = sorted(last.device for last in having if last.connected)
    if len(connected) > 1:
        return _refused("my_tool_on_several_devices", ON_SEVERAL_DEVICES_MESSAGE, connected)
    if having and not connected:
        names = sorted(last.device for last in having)
        message = DEVICE_OFFLINE_MESSAGE if len(names) == 1 else OFFLINE_ON_SEVERAL_MESSAGE
        return _refused("my_tool_device_offline", message, names)
    if not having:
        names = sorted(relay.connected(owner))
        if len(names) > 1:
            return _refused("my_tool_not_on_list", NOT_ON_LIST_MESSAGE, names)
    # Without a name, the relay takes the only connected computer or says no_device.
    device = connected[0] if connected else None
    arguments = {"tool_name": tool_name, "values": values}
    return await relay.call(owner, "use_my_tool", arguments, device=device)


def _refused(error: str, message: str, names: list[str]) -> dict[str, Any]:
    return {
        "ok": False,
        "error": error,
        "message": message.format(names="、".join(names)),
        "devices": names,
    }
