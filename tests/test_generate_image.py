"""generate_image over MCP HTTP: the router draws with the caller's own key (ADR 0005)."""

from __future__ import annotations

import base64
import json

import httpx
import pytest
from starlette.testclient import TestClient
from test_cloud_tools import (  # noqa: F401  (app_with_router is a fixture)
    ACCEPT,
    INITIALIZE,
    SERVICE_CREDENTIAL,
    STUDENT_KEY,
    _openai_error,
    _rpc_result,
    app_with_router,
    contract,
)

PICKED_MODEL = "openrouter@black-forest-labs/flux.2-pro"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
PNG_B64 = base64.b64encode(PNG_BYTES).decode()
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 16


def _model_list(*ids: str) -> dict:
    return {"object": "list", "data": [{"id": i, "object": "model"} for i in ids]}


class FakeImageRouter:
    """Answers the Key Check, the image model list, and image generation."""

    def __init__(
        self,
        *,
        models: tuple[int, dict] = (200, _model_list(PICKED_MODEL)),
        image: tuple[int, dict] = (200, {"created": 1, "data": [{"b64_json": PNG_B64}]}),
        files: dict[str, bytes] | None = None,
    ) -> None:
        self.models = models
        self.image = image
        self.files = files or {}
        self.model_reads: list[httpx.Request] = []
        self.images: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/internal/key-check":
            return httpx.Response(200, json=contract("classroom-accepted.json"))
        if path == "/v1/images/models" and request.method == "GET":
            self.model_reads.append(request)
            status, body = self.models
            return httpx.Response(status, json=body)
        if path == "/v1/images" and request.method == "POST":
            self.images.append(request)
            status, body = self.image
            return httpx.Response(status, json=body)
        if str(request.url) in self.files:
            return httpx.Response(200, content=self.files[str(request.url)])
        return httpx.Response(404, json={"detail": "not found"})


def _call(client: TestClient, entry: str, arguments: dict) -> dict:
    headers = {
        "Authorization": f"Bearer {STUDENT_KEY}",
        "Accept": ACCEPT,
        "Content-Type": "application/json",
    }
    init = client.post(f"{entry}/", headers=headers, json=INITIALIZE)
    assert init.status_code == 200, init.text
    session = init.headers.get("mcp-session-id")
    if session:
        headers["mcp-session-id"] = session
    client.post(
        f"{entry}/",
        headers=headers,
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    res = client.post(
        f"{entry}/",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "generate_image", "arguments": arguments},
        },
    )
    assert res.status_code == 200, res.text
    return _rpc_result(res)["result"]


def _refusal(result: dict) -> dict:
    [block] = result["content"]
    assert block["type"] == "text"
    return json.loads(block["text"])


@pytest.mark.parametrize("entry", ["/mcp", "/mcp-oauth"])
def test_generate_image_returns_the_image_as_mcp_image_content(app_with_router, entry):
    router = FakeImageRouter()
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        result = _call(client, entry, {"prompt": "一張藍色機器人的海報"})

    [image] = [b for b in result["content"] if b["type"] == "image"]
    assert image["mimeType"] == "image/png"
    assert base64.b64decode(image["data"]) == PNG_BYTES
    [listing] = router.model_reads
    [drawing] = router.images
    for request in (listing, drawing):
        assert request.headers["authorization"] == f"Bearer {STUDENT_KEY}"
        assert SERVICE_CREDENTIAL not in request.headers["authorization"]
    assert json.loads(drawing.content) == {
        "model": PICKED_MODEL,
        "prompt": "一張藍色機器人的海報",
    }
