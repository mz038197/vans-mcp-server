"""The Image Download Link of generate_image: the image over a plain GET, without a key.

The router is fake, and the clock stands still until a test moves it.
"""

from __future__ import annotations

import base64
import gc
import json
import logging
import re
import threading
import tracemalloc
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
import websockets.exceptions
import websockets.sync.client
from starlette.testclient import TestClient

import test_cloud_tools
import test_generate_image
from test_cloud_tools import STUDENT_KEY
from test_device_relay import FakeDevice
from test_generate_image import JPEG_BYTES, PNG_BYTES, FakeImageRouter
from test_my_tools_last_list import StillClock, until

app_with_router = test_cloud_tools.app_with_router

PUBLIC_URL = "https://mcp.example.test"


@pytest.fixture
def clock() -> StillClock:
    return StillClock()


@pytest.fixture
def start(app_with_router, clock, monkeypatch):
    def run(router: FakeImageRouter):
        monkeypatch.setenv("PUBLIC_URL", PUBLIC_URL)
        app_module = app_with_router(router)
        app_module.image_downloads.clock = clock
        return app_module

    return run


def draw(client, entry: str = "/mcp", **arguments) -> dict:
    return test_generate_image._call(client, entry, {"prompt": "貓", **arguments})


def link_of(result: dict) -> str:
    [link] = re.findall(r"https?://\S+", result["content"][0]["text"])
    assert link.startswith(PUBLIC_URL + "/")
    return link


def fetch(client: TestClient, link: str) -> httpx.Response:
    response = client.get(link.removeprefix(PUBLIC_URL))
    assert "authorization" not in response.request.headers
    return response


@pytest.mark.parametrize("entry", ["/mcp", "/mcp-oauth"])
@pytest.mark.parametrize(
    ("data", "mime_type", "extension"),
    [(PNG_BYTES, "image/png", "png"), (JPEG_BYTES, "image/jpeg", "jpg")],
    ids=["png", "jpeg"],
)
def test_the_link_downloads_the_same_image_without_a_key(
    start, entry, data, mime_type, extension
):
    encoded = base64.b64encode(data).decode()
    app_module = start(FakeImageRouter(image=(200, {"data": [{"b64_json": encoded}]})))

    with TestClient(app_module.app) as client:
        result = draw(client, entry)
        response = fetch(client, link_of(result))

    assert [block["type"] for block in result["content"]] == ["text", "image"]
    text = result["content"][0]["text"]
    assert "10 分鐘" in text
    [file_name] = re.findall(rf"image-\d{{8}}-\d{{6}}\.{extension}", text)
    assert response.status_code == 200
    assert response.content == data
    assert response.headers["content-type"] == mime_type
    assert response.headers["content-disposition"] == f'attachment; filename="{file_name}"'
    assert response.headers["cache-control"] == "no-store"


def test_the_link_works_again_for_10_minutes_and_then_never(start, clock):
    app_module = start(FakeImageRouter())

    with TestClient(app_module.app) as client:
        link = link_of(draw(client))
        assert fetch(client, link).content == PNG_BYTES
        clock.advance(599)
        assert fetch(client, link).content == PNG_BYTES
        clock.advance(1)
        expired = fetch(client, link)
        wrong = fetch(client, link[:-1] + ("A" if link[-1] != "A" else "B"))
        extra = fetch(client, link + "/x")
        empty = fetch(client, link.rpartition("/")[0] + "/")

    for response in (expired, wrong, extra, empty):
        assert response.status_code == 404
        assert response.text == "網址無效或已過期，請重新產生圖片。"
        assert response.headers == expired.headers
    assert expired.headers["cache-control"] == "no-store"


MB = 1024 * 1024


class SeveralImages(FakeImageRouter):
    """Draws the next image of ``images_to_draw`` on each call."""

    def __init__(self, *images_to_draw: bytes) -> None:
        super().__init__()
        self._next = iter(images_to_draw)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/images":
            encoded = base64.b64encode(next(self._next)).decode()
            return httpx.Response(200, json={"data": [{"b64_json": encoded}]})
        return super().__call__(request)


def picture(mark: bytes, size: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + mark * (size - 8)


def test_each_link_gives_only_its_own_image(start):
    first, second = picture(b"1", 100), picture(b"2", 100)
    app_module = start(SeveralImages(first, second))

    with TestClient(app_module.app) as client:
        links = [link_of(draw(client)), link_of(draw(client))]
        downloads = [fetch(client, link).content for link in links]

    assert links[0] != links[1]
    assert downloads == [first, second]


def test_above_200_mb_in_total_the_oldest_image_goes_first(start):
    images = [picture(mark, 80 * MB) for mark in (b"1", b"2", b"3")]
    app_module = start(SeveralImages(*images))

    with TestClient(app_module.app) as client:
        links = [link_of(draw(client)) for _ in images]
        dropped, second, third = (fetch(client, link) for link in links)

    assert dropped.status_code == 404
    assert dropped.text == "網址無效或已過期，請重新產生圖片。"
    assert second.content == images[1]
    assert third.content == images[2]


def test_an_image_above_200_mb_has_no_link_and_drops_no_other_image(start):
    small, large = picture(b"1", 100), picture(b"2", 200 * MB + 1)
    app_module = start(SeveralImages(small, large))

    with TestClient(app_module.app) as client:
        link = link_of(draw(client))
        result = draw(client)
        still_there = fetch(client, link)

    text, image = result["content"]
    assert "已產生圖片" in text["text"]
    assert "http" not in text["text"]
    assert base64.b64decode(image["data"]) == large
    assert still_there.content == small


def test_an_expired_image_leaves_the_memory_without_a_new_request(start, clock):
    app_module = start(SeveralImages(picture(b"1", 20 * MB)))

    def used() -> int:
        gc.collect()
        return tracemalloc.get_traced_memory()[0]

    tracemalloc.start()
    try:
        with TestClient(app_module.app) as client:
            draw(client)
            before = used()
            assert before > 20 * MB
            clock.advance(600)
            until(lambda: used() < before - 19 * MB, "the image is still in memory")
    finally:
        tracemalloc.stop()


def test_a_saved_image_and_a_failed_save_also_have_a_link(start):
    app_module = start(FakeImageRouter())

    with TestClient(app_module.app) as client:
        failed = draw(client, save_to_device=True)
        device = FakeDevice(
            client,
            STUDENT_KEY,
            "ALICE-PC",
            answer=lambda _call: {"ok": True, "result": {"path": "images/a.png"}},
        )
        try:
            saved = draw(client, save_to_device=True)
        finally:
            device.disconnect()
        downloads = [fetch(client, link_of(r)).content for r in (failed, saved)]

    assert downloads == [PNG_BYTES, PNG_BYTES]
    for result in (failed, saved):
        assert [b["type"] for b in result["content"]] == ["text", "image", "text"]
    assert json.loads(failed["content"][2]["text"])["error"] == "no_device"
    assert json.loads(saved["content"][2]["text"]) == {
        "saved": True,
        "device": "ALICE-PC",
        "path": "images/a.png",
    }
    [call] = device.seen
    assert call["arguments"]["file_name"] in saved["content"][0]["text"]


def test_the_link_is_new_after_a_slow_save(start, clock):
    """The student can take minutes to approve the save."""
    app_module = start(FakeImageRouter())

    def slow(_call: dict) -> dict:
        clock.advance(290)
        return {"ok": True, "result": {"path": "images/a.png"}}

    with TestClient(app_module.app) as client:
        device = FakeDevice(client, STUDENT_KEY, "ALICE-PC", answer=slow)
        try:
            link = link_of(draw(client, save_to_device=True))
        finally:
            device.disconnect()
        clock.advance(599)
        assert fetch(client, link).content == PNG_BYTES


@contextmanager
def docker_server():
    """Run the app with uvicorn and the options of the Dockerfile, on a free port."""
    dockerfile = Path(__file__).parents[1] / "Dockerfile"
    [command] = re.findall(
        r"^CMD (\[.*\])", dockerfile.read_text(encoding="utf-8"), re.MULTILINE
    )
    # When the command changes, change the Config below too.
    assert json.loads(command)[2:] == [
        "uvicorn", "vans_mcp_server.app:app", "--host", "0.0.0.0", "--port", "8080",
        "--proxy-headers", "--forwarded-allow-ips=*",
    ]  # fmt: skip
    loggers = [
        logging.getLogger(name)
        for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "uvicorn.asgi")
    ]
    before = [(log, log.handlers[:], log.level, log.propagate) for log in loggers]
    server = uvicorn.Server(
        uvicorn.Config(
            "vans_mcp_server.app:app",
            host="127.0.0.1",
            port=0,
            proxy_headers=True,
            forwarded_allow_ips="*",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        until(lambda: server.started, "the server did not start")
        yield "127.0.0.1:%d" % server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        for log, handlers, level, propagate in before:
            log.handlers[:] = handlers
            log.setLevel(level)
            log.propagate = propagate


def test_no_log_has_the_link_and_other_requests_stay_in_the_access_log(
    start, capfd, caplog
):
    start(FakeImageRouter())
    caplog.set_level(logging.DEBUG)
    # The client of this test writes its own requests to the log.
    for name in ("httpx", "httpcore", "websockets.client"):
        caplog.set_level(logging.WARNING, logger=name)

    with docker_server() as address, httpx.Client(base_url=f"http://{address}") as client:
        link = link_of(draw(client))
        path = link.removeprefix(PUBLIC_URL)
        assert client.get(path).content == PNG_BYTES
        assert client.get(path, params={"a": "1"}).content == PNG_BYTES
        assert client.get(f"http://{address}/{path}").status_code == 404
        assert client.post(path).status_code == 405
        assert client.get("/health?x=/generated-images/").status_code == 200
        with pytest.raises(websockets.exceptions.InvalidStatus):
            websockets.sync.client.connect(f"ws://{address}{path}")
        assert client.get("/privacy").status_code == 200

    captured = capfd.readouterr()
    logs = captured.out + captured.err + caplog.text
    token = path.rpartition("/")[2]
    assert '"GET /health?x=/generated-images/ HTTP/1.1" 200' in logs
    assert '"GET /privacy HTTP/1.1" 200' in logs
    assert '"POST /mcp/ HTTP/1.1" 200' in logs
    assert [line[:200] for line in logs.splitlines() if token in line] == []
