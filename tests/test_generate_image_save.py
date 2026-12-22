"""generate_image with save_to_device: the image also goes to the caller's Device (ADR 0005).

The fake Device is the one from the relay tests. The image is still returned to
the agent whether or not the Device saved it.
"""

from __future__ import annotations

import base64
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from starlette.testclient import TestClient

import test_cloud_tools
import test_generate_image
from test_cloud_tools import STUDENT_KEY
from test_device_relay import FakeDevice, tool_list
from test_generate_image import PNG_BYTES, FakeImageRouter

app_with_router = test_cloud_tools.app_with_router


@pytest.fixture
def pool():
    with ThreadPoolExecutor(max_workers=2) as executor:
        yield executor


def _blocks(result: dict) -> tuple[list[dict], dict | None]:
    """Return the image blocks and the save answer (the JSON text block), if any."""
    images = [b for b in result["content"] if b["type"] == "image"]
    save = None
    for block in result["content"]:
        if block["type"] == "text" and block["text"].startswith("{"):
            save = json.loads(block["text"])
    return images, save


def _saved_as(path: str):
    return lambda _message: {"ok": True, "result": {"path": path}}


def test_without_save_to_device_no_device_is_called(app_with_router):
    app_module = app_with_router(FakeImageRouter())
    with TestClient(app_module.app) as client:
        device = FakeDevice(client, STUDENT_KEY, "ALICE-PC", answer=_saved_as("x"))
        result = test_generate_image._call(client, "/mcp", {"prompt": "貓"})
        device.disconnect()

    images, save = _blocks(result)
    assert len(images) == 1
    assert save is None
    assert device.seen == []


@pytest.mark.parametrize("entry", ["/mcp", "/mcp-oauth"])
def test_save_to_device_sends_the_image_and_names_the_saved_file(
    app_with_router, pool, entry
):
    app_module = app_with_router(FakeImageRouter())
    with TestClient(app_module.app) as client:
        device = FakeDevice(client, STUDENT_KEY, "ALICE-PC")
        try:
            answer = pool.submit(
                test_generate_image._call,
                client,
                entry,
                {"prompt": "貓", "save_to_device": True},
            )
            call = device.next_call()
            device.reply(call["id"], ok=True, result={"path": "images/image-1.png"})
            result = answer.result(timeout=5)
        finally:
            device.disconnect()

    assert call["tool"] == "save_image"
    arguments = call["arguments"]
    assert base64.b64decode(arguments["data"]) == PNG_BYTES
    assert arguments["mime_type"] == "image/png"
    assert arguments["file_name"].endswith(".png")
    assert "/" not in arguments["file_name"]
    images, save = _blocks(result)
    assert base64.b64decode(images[0]["data"]) == PNG_BYTES
    assert save == {"saved": True, "device": "ALICE-PC", "path": "images/image-1.png"}


def _assert_image_still_returned(result: dict) -> dict:
    images, save = _blocks(result)
    assert base64.b64decode(images[0]["data"]) == PNG_BYTES
    assert save is not None
    return save


def test_with_no_device_the_image_comes_back_with_the_hint(app_with_router):
    app_module = app_with_router(FakeImageRouter())
    with TestClient(app_module.app) as client:
        result = test_generate_image._call(
            client, "/mcp", {"prompt": "貓", "save_to_device": True}
        )

    save = _assert_image_still_returned(result)
    assert save["saved"] is False
    assert save["error"] == "no_device"
    message = save["message"]
    assert 0 <= message.find("下載網址") < message.find("請打開 VansPod")
    assert "用自己的終端機在學生的電腦上執行指令" in message
    assert "http" not in message


def test_without_a_link_the_no_device_hint_is_the_one_of_the_other_tools(app_with_router):
    too_large = PNG_BYTES + bytes(100 * 1024 * 1024)
    encoded = base64.b64encode(too_large).decode()
    router = FakeImageRouter(image=(200, {"data": [{"b64_json": encoded}]}))
    app_module = app_with_router(router)
    with TestClient(app_module.app) as client:
        result = test_generate_image._call(
            client, "/mcp", {"prompt": "貓", "save_to_device": True}
        )
        other_tool = test_cloud_tools._call_tool(client, "/mcp", "local_status", {})

    _, save = _blocks(result)
    assert save["error"] == other_tool["error"] == "no_device"
    assert save["message"] == other_tool["message"]
    assert other_tool["message"].startswith("找不到你的電腦。請打開 VansPod")
    assert "網址" not in other_tool["message"]


@pytest.mark.parametrize("entry", ["/mcp", "/mcp-oauth"])
def test_the_descriptions_say_which_agent_saves_with_the_link(app_with_router, entry):
    app_module = app_with_router(FakeImageRouter())
    with TestClient(app_module.app) as client:
        init = client.post(
            f"{entry}/",
            headers={
                "Authorization": f"Bearer {STUDENT_KEY}",
                "Accept": test_cloud_tools.ACCEPT,
            },
            json=test_cloud_tools.INITIALIZE,
        )
        server = test_cloud_tools._rpc_result(init)["result"]["instructions"]
        [tool] = [
            t["description"]
            for t in tool_list(client, STUDENT_KEY, f"{entry}/")
            if t["name"] == "generate_image"
        ]

    for description in (server, tool):
        text = " ".join(description.split())
        can = text.index(
            "If you can run commands in your own terminal on the student's computer"
        )
        cannot = text.index("If you cannot run commands there in your own terminal")
        assert can < cannot
        assert "The bash tool of this service does not count" in text[can:cannot]
        assert "download link" in text[can:cannot]
        assert "do not use save_to_device" in text[can:cannot]
        assert "save_to_device=true to save the image" in text[cannot:]
        assert "do not show the link to the student" in text[cannot:]


def test_a_denied_save_says_why_and_still_returns_the_image(app_with_router):
    denied = lambda _m: {  # noqa: E731
        "ok": False,
        "error": "denied",
        "message": "學生拒絕了這個指令，沒有執行。",
    }
    app_module = app_with_router(FakeImageRouter())
    with TestClient(app_module.app) as client:
        device = FakeDevice(client, STUDENT_KEY, "ALICE-PC", answer=denied)
        try:
            result = test_generate_image._call(
                client, "/mcp", {"prompt": "貓", "save_to_device": True}
            )
        finally:
            device.disconnect()

    assert _assert_image_still_returned(result) == {
        "saved": False,
        "device": "ALICE-PC",
        "error": "denied",
        "message": "學生拒絕了這個指令，沒有執行。",
    }


def test_a_device_that_does_not_answer_in_time_is_reported(app_with_router):
    app_module = app_with_router(FakeImageRouter())
    app_module.device_relay.call_timeout = 0.2
    with TestClient(app_module.app) as client:
        device = FakeDevice(client, STUDENT_KEY, "ALICE-PC")
        try:
            result = test_generate_image._call(
                client, "/mcp", {"prompt": "貓", "save_to_device": True}
            )
        finally:
            device.disconnect()

    save = _assert_image_still_returned(result)
    assert save["saved"] is False
    assert save["error"] == "device_timeout"


def test_with_two_devices_the_device_argument_picks_one(app_with_router):
    app_module = app_with_router(FakeImageRouter())
    with TestClient(app_module.app) as client:
        laptop = FakeDevice(client, STUDENT_KEY, "LAPTOP", answer=_saved_as("images/a.png"))
        desktop = FakeDevice(client, STUDENT_KEY, "DESKTOP", answer=_saved_as("images/b.png"))
        try:
            unnamed = test_generate_image._call(
                client, "/mcp", {"prompt": "貓", "save_to_device": True}
            )
            named = test_generate_image._call(
                client,
                "/mcp",
                {"prompt": "貓", "save_to_device": True, "device": "DESKTOP"},
            )
        finally:
            laptop.disconnect()
            desktop.disconnect()

    first = _assert_image_still_returned(unnamed)
    assert first["saved"] is False
    assert first["error"] == "device_required"
    assert first["devices"] == ["DESKTOP", "LAPTOP"]
    assert _assert_image_still_returned(named) == {
        "saved": True,
        "device": "DESKTOP",
        "path": "images/b.png",
    }
    assert laptop.seen == []


def test_a_refused_drawing_sends_nothing_to_the_device(app_with_router):
    router = FakeImageRouter(
        models=(200, test_generate_image._model_list()),
    )
    app_module = app_with_router(router)
    with TestClient(app_module.app) as client:
        device = FakeDevice(client, STUDENT_KEY, "ALICE-PC", answer=_saved_as("x"))
        try:
            result = test_generate_image._call(
                client, "/mcp", {"prompt": "貓", "save_to_device": True}
            )
        finally:
            device.disconnect()

    [block] = result["content"]
    assert json.loads(block["text"])["error"] == "image_generation_disabled"
    assert device.seen == []
