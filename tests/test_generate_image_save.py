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
