"""How long generate_image waits for the router, and what it says after that.

The router is fake. It moves a still clock and keeps the limits that httpx gives to
its transport, so no test waits for real time.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from starlette.testclient import TestClient

import test_cloud_tools
from test_generate_image import PNG_B64, PNG_BYTES, FakeImageRouter, _call, _refusal
from test_my_tools_last_list import StillClock

app_with_router = test_cloud_tools.app_with_router

IMAGES = "/v1/images"


class SlowRouter(FakeImageRouter):
    """A router that sends nothing for some seconds on the paths of ``silent``."""

    def __init__(self, clock: StillClock, *, silent: dict[str, float], **answers) -> None:
        super().__init__(**answers)
        self.clock = clock
        self.silent = silent

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        seconds = self.silent.get(request.url.path, 0)
        limit = request.extensions["timeout"]["read"]
        self.clock.advance(min(seconds, limit))
        if seconds >= limit:
            raise httpx.ReadTimeout("no answer", request=request)
        return super().__call__(request)


@pytest.fixture
def clock() -> StillClock:
    return StillClock()


@pytest.fixture
def start(app_with_router, clock):
    def run(router):
        app_module = app_with_router(router)
        app_module.router.clock = clock
        app_module.usage = test_cloud_tools.UsageSpy()
        return app_module

    return run


@pytest.mark.parametrize("entry", ["/mcp", "/mcp-oauth"])
def test_an_image_that_takes_239_seconds_comes_back(start, clock, entry):
    app_module = start(SlowRouter(clock, silent={IMAGES: 239}))

    with TestClient(app_module.app) as client:
        result = _call(client, entry, {"prompt": "貓"})

    assert [block["type"] for block in result["content"]] == ["text", "image"]
    assert result["content"][1]["data"] == PNG_B64


TOO_LATE = {
    "error": "image_timeout",
    "message": "圖片畫太久，這次沒有拿到。請先問使用者要不要再試，不要自動重試。",
}


def test_after_240_seconds_the_agent_must_ask_before_a_new_try(start, clock):
    app_module = start(SlowRouter(clock, silent={IMAGES: 1000}))
    began = clock.now()

    with TestClient(app_module.app) as client:
        out = _refusal(_call(client, "/mcp", {"prompt": "貓"}))

    assert out == TOO_LATE
    assert clock.now() - began == 240
    [row] = [r for r in app_module.usage.rows if r["tool_name"] == "generate_image"]
    assert row["success"] is False
    assert row["error_type"] == "image_timeout"


class SlowSender(SlowRouter):
    """A router that sends the answer in small parts, 50 seconds apart."""

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        answer = await super().__call__(request)
        if request.url.path != IMAGES:
            return answer
        return httpx.Response(200, content=self._parts(answer.content))

    async def _parts(self, body: bytes):
        size = len(body) // 9
        for start in range(0, len(body), size):
            self.clock.advance(50)
            for _ in range(10):  # Let a limit that has passed stop this call.
                await asyncio.sleep(0)
            yield body[start : start + size]


def test_the_240_seconds_are_for_the_whole_answer(start, clock):
    app_module = start(SlowSender(clock, silent={}))
    began = clock.now()

    with TestClient(app_module.app) as client:
        out = _refusal(_call(client, "/mcp", {"prompt": "貓"}))

    assert out == TOO_LATE
    assert clock.now() - began == 250  # The first part after the limit.


UNREACHABLE = {
    "error": "router_unreachable",
    "message": "目前連不上 AI 路由服務，請稍後再試。",
}


@pytest.mark.parametrize("error", [httpx.ConnectTimeout, httpx.ConnectError])
def test_no_connection_is_not_a_slow_image(start, clock, error):
    class NoConnection(FakeImageRouter):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == IMAGES:
                if error is httpx.ConnectTimeout:
                    clock.advance(request.extensions["timeout"]["connect"])
                raise error("no connection", request=request)
            return super().__call__(request)

    app_module = start(NoConnection())
    began = clock.now()

    with TestClient(app_module.app) as client:
        out = _refusal(_call(client, "/mcp", {"prompt": "貓"}))

    assert out == UNREACHABLE
    assert clock.now() - began <= 60
    [row] = [r for r in app_module.usage.rows if r["tool_name"] == "generate_image"]
    assert row["error_type"] == "router_unreachable"


def test_the_model_list_still_waits_60_seconds(start, clock):
    app_module = start(SlowRouter(clock, silent={"/v1/images/models": 1000}))
    began = clock.now()

    with TestClient(app_module.app) as client:
        out = _refusal(_call(client, "/mcp", {"prompt": "貓"}))

    assert out == UNREACHABLE
    assert clock.now() - began == 60


def test_the_download_of_an_image_url_still_waits_60_seconds(start, clock):
    url = "https://cdn.images.test/cat.png"
    router = SlowRouter(
        clock,
        silent={"/cat.png": 1000},
        image=(200, {"data": [{"url": url}]}),
        files={url: PNG_BYTES},
    )
    app_module = start(router)
    began = clock.now()

    with TestClient(app_module.app) as client:
        out = _refusal(_call(client, "/mcp", {"prompt": "貓"}))

    assert out["error"] == "image_unreadable"
    assert clock.now() - began == 60


@pytest.mark.parametrize(
    ("tool", "arguments", "path"),
    [
        ("web_search", {"queries": ["貓"]}, "/v1/search"),
        ("web_fetch", {"urls": ["https://example.com"]}, "/v1/fetch"),
    ],
)
def test_the_other_cloud_tools_still_wait_60_seconds(start, clock, tool, arguments, path):
    app_module = start(SlowRouter(clock, silent={path: 1000}))
    began = clock.now()

    with TestClient(app_module.app) as client:
        out = test_cloud_tools._call_tool(client, "/mcp", tool, arguments)

    assert out == UNREACHABLE
    assert clock.now() - began == 60
