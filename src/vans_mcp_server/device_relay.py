"""Device relay: forward Local Tool calls to the caller's own VansPod (ADR 0005).

A VansPod connects to the ``/device`` WebSocket entry, sends its Classroom API
Key and computer name, and becomes a Device of the student and Class Session
that the Key Check answers. A Local Tool call reaches only a Device of the same
Owner. Matching never uses the key string.

The relay lives in this process's memory, so the app must run on one machine.
The wire protocol is in docs/device-relay-protocol.md.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from starlette.websockets import WebSocket, WebSocketDisconnect

from fastmcp.server.auth import AccessToken

from vans_mcp_server.key_check import KeyRefusal, key_prefix

logger = logging.getLogger(__name__)

HELLO_TIMEOUT_SECONDS = 10.0
# A Local Tool Approval may wait in VansPod's queue and then 2 minutes on screen;
# bash runs up to 60 s after that. The relay gives up after this long.
CALL_TIMEOUT_SECONDS = 300.0
MAX_DEVICE_NAME = 64

CLOSE_BAD_HELLO = 4400
CLOSE_REFUSED = 4401
CLOSE_REPLACED = 4409
CLOSE_KEY_CHECK_UNAVAILABLE = 4503

NO_DEVICE_HINT = (
    "找不到你的電腦。請打開 VansPod，開啟「讓 Agent Builder 使用這台電腦」，"
    "並用和 VansPod 同一個身分登入 Agent Builder："
    "VansPod 用暱稱，就輸入一模一樣的暱稱（大小寫要相同）；"
    "VansPod 用 Google，就用同一個 Google 帳號。"
)
DEVICE_REQUIRED_MESSAGE = "你有好幾台電腦連著，請用 device 指定其中一台：{names}。"
UNKNOWN_DEVICE_MESSAGE = "找不到名為「{name}」的電腦。目前連著的電腦：{names}。"
DISCONNECTED_MESSAGE = "電腦「{name}」在工具執行途中斷線了，不知道有沒有做完，請先確認再重試。"
TIMEOUT_MESSAGE = "電腦「{name}」在 {seconds:g} 秒內沒有回應，工具沒有完成。"
# What a send or close on a connection that is already gone raises: Starlette
# raises RuntimeError or WebSocketDisconnect, the server's transport an OSError.
_CLOSED_SOCKET_ERRORS = (WebSocketDisconnect, RuntimeError, OSError)

BAD_HELLO_MESSAGE = "連線的第一則訊息必須是 hello，並帶 api_key 與 device（電腦名稱）。"


@dataclass(frozen=True)
class Owner:
    """Whose Devices these are: one student (or Personal API Key user) in one Class Session."""

    kind: str
    user_id: int
    class_session_id: int | None


def owner_from_claims(claims: dict[str, Any]) -> Owner | None:
    if claims.get("user_id") is None:
        return None
    raw_session = claims.get("class_session_id")
    return Owner(
        kind=str(claims.get("kind") or ""),
        user_id=int(claims["user_id"]),
        class_session_id=int(raw_session) if raw_session is not None else None,
    )


@dataclass(eq=False)
class _Device:
    name: str
    owner: Owner
    websocket: WebSocket
    pending: dict[str, asyncio.Future] = field(default_factory=dict)
    closed: bool = False


Authenticate = Callable[[str], Awaitable[AccessToken | KeyRefusal]]


class DeviceRelay:
    def __init__(self, *, call_timeout: float = CALL_TIMEOUT_SECONDS) -> None:
        self.call_timeout = call_timeout
        self._devices: dict[Owner, dict[str, _Device]] = {}

    # --- what the Local Tools use ------------------------------------------

    async def call(
        self,
        owner: Owner | None,
        tool: str,
        arguments: dict[str, Any],
        *,
        device: str | None = None,
    ) -> dict[str, Any]:
        """Forward one call to one Device of ``owner`` and return the tool's answer."""
        chosen = self._choose(owner, device)
        if isinstance(chosen, dict):
            return chosen
        return await self._forward(chosen, tool, arguments)

    async def call_every_device(
        self, owner: Owner | None, tool: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """Forward one call to each Device of ``owner`` (used by local_status)."""
        devices = self._owned(owner)
        if not devices:
            return _no_device()
        names = sorted(devices)
        answers = await asyncio.gather(
            *(self._forward(devices[name], tool, arguments) for name in names)
        )
        return {"ok": True, "devices": answers}

    def _owned(self, owner: Owner | None) -> dict[str, _Device]:
        if owner is None:
            return {}
        return dict(self._devices.get(owner, {}))

    def _choose(self, owner: Owner | None, device: str | None) -> _Device | dict:
        devices = self._owned(owner)
        names = sorted(devices)
        if not devices:
            return _no_device()
        wanted = (device or "").strip()
        if wanted:
            if wanted in devices:
                return devices[wanted]
            return {
                "ok": False,
                "error": "unknown_device",
                "message": UNKNOWN_DEVICE_MESSAGE.format(
                    name=wanted, names="、".join(names)
                ),
                "devices": names,
            }
        if len(devices) > 1:
            return {
                "ok": False,
                "error": "device_required",
                "message": DEVICE_REQUIRED_MESSAGE.format(names="、".join(names)),
                "devices": names,
            }
        return devices[names[0]]

    async def _forward(
        self, device: _Device, tool: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        if device.closed:
            return _failed(
                device, "device_disconnected", DISCONNECTED_MESSAGE.format(name=device.name)
            )
        call_id = uuid.uuid4().hex
        reply: asyncio.Future = asyncio.get_running_loop().create_future()
        device.pending[call_id] = reply
        try:
            await device.websocket.send_json(
                {"type": "call", "id": call_id, "tool": tool, "arguments": arguments}
            )
            async with asyncio.timeout(self.call_timeout):
                message = await reply
        except TimeoutError:
            await self._send_quietly(device, {"type": "cancel", "id": call_id})
            return _failed(
                device,
                "device_timeout",
                TIMEOUT_MESSAGE.format(name=device.name, seconds=self.call_timeout),
            )
        except (WebSocketDisconnect, RuntimeError, ConnectionError):
            return _failed(
                device, "device_disconnected", DISCONNECTED_MESSAGE.format(name=device.name)
            )
        finally:
            device.pending.pop(call_id, None)
        if message is None:
            return _failed(
                device, "device_disconnected", DISCONNECTED_MESSAGE.format(name=device.name)
            )
        return _answer(device, message)

    async def _send_quietly(self, device: _Device, message: dict) -> None:
        try:
            await device.websocket.send_json(message)
        except _CLOSED_SOCKET_ERRORS as exc:
            logger.warning(
                "could not send %s to device %r (%s)",
                message.get("type"),
                device.name,
                type(exc).__name__,
            )

    # --- the /device WebSocket entry ----------------------------------------

    async def serve(self, websocket: WebSocket, authenticate: Authenticate) -> None:
        await websocket.accept()
        hello = await self._read_hello(websocket)
        if hello is None:
            await websocket.send_json(
                {"type": "refused", "reason": "bad_hello", "message": BAD_HELLO_MESSAGE}
            )
            await websocket.close(code=CLOSE_BAD_HELLO)
            return
        api_key, name = hello
        identity = await authenticate(api_key)
        if isinstance(identity, KeyRefusal):
            await websocket.send_json(
                {
                    "type": "refused",
                    "reason": identity.reason,
                    "message": identity.message,
                }
            )
            code = (
                CLOSE_KEY_CHECK_UNAVAILABLE
                if identity.reason == "unavailable"
                else CLOSE_REFUSED
            )
            await websocket.close(code=code)
            return
        owner = owner_from_claims(dict(identity.claims or {}))
        if owner is None:
            await websocket.close(code=CLOSE_REFUSED)
            return
        device = _Device(name=name, owner=owner, websocket=websocket)
        await self._register(device)
        logger.info(
            "device %r connected for user %s session %s (key %s)",
            name,
            owner.user_id,
            owner.class_session_id,
            key_prefix(api_key),
        )
        await websocket.send_json({"type": "welcome", "device": name})
        try:
            await self._receive_replies(device)
        finally:
            self._unregister(device)
            logger.info("device %r disconnected for user %s", name, owner.user_id)

    async def _read_hello(self, websocket: WebSocket) -> tuple[str, str] | None:
        try:
            async with asyncio.timeout(HELLO_TIMEOUT_SECONDS):
                text = await websocket.receive_text()
            message = json.loads(text)
        except (TimeoutError, ValueError, KeyError, WebSocketDisconnect):
            return None
        if not isinstance(message, dict) or message.get("type") != "hello":
            return None
        api_key = message.get("api_key")
        name = message.get("device")
        if not isinstance(api_key, str) or not isinstance(name, str):
            return None
        name = name.strip()
        if not name or len(name) > MAX_DEVICE_NAME:
            return None
        return api_key.strip(), name

    async def _register(self, device: _Device) -> None:
        devices = self._devices.setdefault(device.owner, {})
        stale = devices.get(device.name)
        devices[device.name] = device
        if stale is not None:
            # The same computer reconnected before its old connection was noticed as gone.
            self._fail_pending(stale)
            try:
                await stale.websocket.close(code=CLOSE_REPLACED)
            except _CLOSED_SOCKET_ERRORS as exc:
                logger.warning(
                    "could not close the replaced connection of device %r (%s)",
                    stale.name,
                    type(exc).__name__,
                )

    def _unregister(self, device: _Device) -> None:
        devices = self._devices.get(device.owner, {})
        if devices.get(device.name) is device:
            del devices[device.name]
            if not devices:
                self._devices.pop(device.owner, None)
        self._fail_pending(device)

    def _fail_pending(self, device: _Device) -> None:
        device.closed = True
        for reply in device.pending.values():
            if not reply.done():
                reply.set_result(None)

    async def _receive_replies(self, device: _Device) -> None:
        while True:
            try:
                text = await device.websocket.receive_text()
            except (WebSocketDisconnect, RuntimeError):
                return
            try:
                message = json.loads(text)
            except ValueError:
                continue
            if not isinstance(message, dict) or message.get("type") != "result":
                continue
            reply = device.pending.get(str(message.get("id")))
            if reply is not None and not reply.done():
                reply.set_result(message)


def _no_device() -> dict[str, Any]:
    return {"ok": False, "error": "no_device", "message": NO_DEVICE_HINT}


def _failed(device: _Device, error: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "device": device.name,
        "error": error,
        "message": message,
    }


def _answer(device: _Device, message: dict[str, Any]) -> dict[str, Any]:
    if message.get("ok") is True:
        return {"ok": True, "device": device.name, "result": message.get("result")}
    return {
        "ok": False,
        "device": device.name,
        "error": str(message.get("error") or "failed"),
        "message": str(message.get("message") or "電腦回報工具失敗。"),
    }
