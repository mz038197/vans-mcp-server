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
from test_device_relay import FakeDevice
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
    assert "VansPod" in save["message"]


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
