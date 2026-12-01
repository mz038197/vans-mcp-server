"""Cloud tools over MCP HTTP: the router answers with the caller's own key (ADR 0005)."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from vans_mcp_server.key_check import KeyCheckClient
from vans_mcp_server.router_client import RouterClient

CONTRACTS = Path(__file__).parent / "fixtures" / "key_check"
STUDENT_KEY = "vcr_sk_student_secret_value"
SERVICE_CREDENTIAL = "svc-credential"
ACCEPT = "application/json, text/event-stream"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


def contract(name: str) -> dict:
    return json.loads((CONTRACTS / name).read_text(encoding="utf-8"))


class FakeRouter:
    """Answers the Key Check and the student-facing calls of the router."""

    def __init__(
        self,
        search_answer: tuple[int, dict] | None = None,
        fetch_answer: tuple[int, dict] | None = None,
        fetch_raises: bool = False,
    ) -> None:
        self.search_answer = search_answer
        self.fetch_answer = fetch_answer
        self.fetch_raises = fetch_raises
        self.searches: list[httpx.Request] = []
        self.fetches: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/key-check":
            return httpx.Response(200, json=contract("classroom-accepted.json"))
        if request.url.path == "/v1/search":
            self.searches.append(request)
            status, body = self.search_answer
            return httpx.Response(status, json=body)
        if request.url.path == "/v1/fetch":
            self.fetches.append(request)
            if self.fetch_raises:
                raise httpx.ConnectError("router down", request=request)
            status, body = self.fetch_answer
            return httpx.Response(status, json=body)
        return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture
def app_with_router(monkeypatch):
    def build(router: FakeRouter):
        monkeypatch.delenv("MCP_DEV_BYPASS_KEY", raising=False)
        monkeypatch.delenv("FLY_APP_NAME", raising=False)
        monkeypatch.delenv("VANS_MCP_DATABASE_URL", raising=False)
        import vans_mcp_server.app as app_module

        importlib.reload(app_module)
        transport = httpx.MockTransport(router)
        app_module.auth.key_check = KeyCheckClient(
            vcr_url="https://router.test",
            service_credential=SERVICE_CREDENTIAL,
            transport=transport,
        )
        app_module.router = RouterClient(
            vcr_url="https://router.test", transport=transport
        )
        return app_module

    return build


def _rpc_result(response: httpx.Response) -> dict:
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        for line in response.text.splitlines():
            if line.startswith("data: "):
                return json.loads(line[len("data: ") :])
        raise AssertionError(response.text)
    return response.json()


def _call_tool(
    client: TestClient, entry: str, tool: str, arguments: dict
) -> dict:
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
            "params": {"name": tool, "arguments": arguments},
        },
    )
    assert res.status_code == 200, res.text
    result = _rpc_result(res)["result"]
    return json.loads(result["content"][0]["text"])


SEARCH_ANSWER = {
    "results": [
        {
            "query": "台北 週末 天氣",
            "title": "台北市天氣預報",
            "url": "https://weather.example/taipei",
            "text": "週六晴，週日午後雷陣雨。",
        }
    ]
}


@pytest.mark.parametrize("entry", ["/mcp", "/mcp-oauth"])
def test_web_search_answers_with_titles_links_and_excerpts(app_with_router, entry):
    router = FakeRouter((200, SEARCH_ANSWER))
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, entry, "web_search", {"queries": ["台北 週末 天氣"]})

    assert out == {
        "results": [
            {
                "query": "台北 週末 天氣",
                "title": "台北市天氣預報",
                "link": "https://weather.example/taipei",
                "excerpt": "週六晴，週日午後雷陣雨。",
            }
        ]
    }
    [search] = router.searches
    assert search.headers["authorization"] == f"Bearer {STUDENT_KEY}"
    assert SERVICE_CREDENTIAL not in search.headers["authorization"]
    assert json.loads(search.content) == {"queries": ["台北 週末 天氣"]}


def _openai_error(code: str, message: str, error_type: str) -> dict:
    return {"error": {"message": message, "type": error_type, "param": None, "code": code}}


def test_web_search_disabled_tells_the_student_to_ask_the_teacher(app_with_router):
    router = FakeRouter(
        (403, _openai_error("web_search_disabled", "此課堂未開放網路搜尋", "invalid_request_error"))
    )
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, "/mcp-oauth", "web_search", {"queries": ["天氣"]})

    assert out["error"] == "web_search_disabled"
    assert "網路搜尋與讀取" in out["message"]
    assert "老師" in out["message"]


@pytest.mark.parametrize(
    ("status", "code", "error_type", "words"),
    [
        (429, "web_search_rate_limited", "rate_limit_error", "太頻繁"),
        (503, "web_search_unavailable", "server_error", "無法使用"),
    ],
)
def test_web_search_other_refusals_get_their_own_sentence(
    app_with_router, status, code, error_type, words
):
    router = FakeRouter((status, _openai_error(code, "router wording", error_type)))
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, "/mcp", "web_search", {"queries": ["天氣"]})

    assert out["error"] == code
    assert words in out["message"]
    assert "網路搜尋與讀取" not in out["message"]


def test_web_search_refuses_more_than_three_queries_without_calling_the_router(
    app_with_router,
):
    router = FakeRouter((200, SEARCH_ANSWER))
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, "/mcp", "web_search", {"queries": ["a", "b", "c", "d"]})

    assert out["error"] == "invalid_queries"
    assert router.searches == []


FETCH_ANSWER = {
    "results": [
        {
            "url": "https://weather.example/taipei",
            "ok": True,
            "text": "# 台北市天氣預報\n\n週六晴。",
            "truncated": True,
            "error": None,
        },
        {
            "url": "https://broken.example/page",
            "ok": False,
            "text": None,
            "truncated": False,
            "error": "page could not be opened",
        },
    ]
}
FETCH_URLS = ["https://weather.example/taipei", "https://broken.example/page"]


@pytest.mark.parametrize("entry", ["/mcp", "/mcp-oauth"])
def test_web_fetch_answers_each_page_with_text_or_failure_and_the_cut_mark(
    app_with_router, entry
):
    router = FakeRouter(fetch_answer=(200, FETCH_ANSWER))
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(
            client, entry, "web_fetch", {"urls": FETCH_URLS, "query": "週末天氣"}
        )

    assert out == FETCH_ANSWER
    [fetch] = router.fetches
    assert fetch.headers["authorization"] == f"Bearer {STUDENT_KEY}"
    assert SERVICE_CREDENTIAL not in fetch.headers["authorization"]
    assert json.loads(fetch.content) == {"urls": FETCH_URLS, "query": "週末天氣"}


def test_web_fetch_disabled_tells_the_student_to_ask_the_teacher(app_with_router):
    router = FakeRouter(
        fetch_answer=(
            403,
            _openai_error(
                "web_fetch_disabled", "此課堂未開放網路搜尋與讀取", "invalid_request_error"
            ),
        )
    )
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, "/mcp-oauth", "web_fetch", {"urls": FETCH_URLS})

    assert out["error"] == "web_fetch_disabled"
    assert "網路搜尋與讀取" in out["message"]
    assert "老師" in out["message"]


@pytest.mark.parametrize(
    ("status", "code", "words"),
    [
        (503, "web_fetch_unavailable", "網頁讀取目前無法使用"),
        (400, "invalid_urls", "網址"),
        (400, "invalid_query", "query"),
        (401, "invalid_api_key", "金鑰"),
    ],
)
def test_web_fetch_other_refusals_get_their_own_sentence(
    app_with_router, status, code, words
):
    router = FakeRouter(fetch_answer=(status, _openai_error(code, "router wording", "x")))
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, "/mcp", "web_fetch", {"urls": FETCH_URLS})

    assert out["error"] == code
    assert words in out["message"]
    assert "router wording" not in out["message"]


def test_web_fetch_provider_failure_without_a_code_says_try_later(app_with_router):
    router = FakeRouter(
        fetch_answer=(503, _openai_error(None, "upstream failed", "server_error"))
    )
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, "/mcp", "web_fetch", {"urls": FETCH_URLS})

    assert out["error"] == "http_503"
    assert "稍後再試" in out["message"]


def test_web_fetch_unreachable_router_says_try_later(app_with_router):
    router = FakeRouter(fetch_raises=True)
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, "/mcp", "web_fetch", {"urls": FETCH_URLS})

    assert out["error"] == "router_unreachable"
    assert "稍後再試" in out["message"]


@pytest.mark.parametrize(
    ("arguments", "code"),
    [
        ({"urls": []}, "invalid_urls"),
        ({"urls": ["https://a.example"] * 4}, "invalid_urls"),
        ({"urls": ["ftp://a.example/file"]}, "invalid_urls"),
        ({"urls": ["https://a.example/" + "x" * 2048]}, "invalid_urls"),
        ({"urls": ["https://a.example"], "query": " "}, "invalid_query"),
        ({"urls": ["https://a.example"], "query": "x" * 1001}, "invalid_query"),
    ],
)
def test_web_fetch_refuses_bad_arguments_without_calling_the_router(
    app_with_router, arguments, code
):
    router = FakeRouter(fetch_answer=(200, FETCH_ANSWER))
    app_module = app_with_router(router)

    with TestClient(app_module.app) as client:
        out = _call_tool(client, "/mcp", "web_fetch", arguments)

    assert out["error"] == code
    assert out["message"]
    assert router.fetches == []


class UsageSpy:
    """Stands in for the usage log; keeps what each tool call recorded."""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def record(self, **row) -> None:
        self.rows.append(row)


@pytest.mark.parametrize(
    ("tool", "arguments", "router"),
    [
        (
            "web_search",
            {"queries": ["天氣"]},
            FakeRouter(search_answer=(403, _openai_error("web_search_disabled", "x", "invalid_request_error"))),
        ),
        (
            "web_fetch",
            {"urls": FETCH_URLS},
            FakeRouter(fetch_answer=(403, _openai_error("web_fetch_disabled", "x", "invalid_request_error"))),
        ),
    ],
)
def test_a_router_refusal_is_recorded_as_a_failed_call(
    app_with_router, tool, arguments, router
):
    app_module = app_with_router(router)
    app_module.usage = UsageSpy()

    with TestClient(app_module.app) as client:
        _call_tool(client, "/mcp", tool, arguments)

    [row] = [r for r in app_module.usage.rows if r["tool_name"] == tool]
    assert row["success"] is False
    assert row["error_type"] == f"{tool}_disabled"


def test_an_answered_search_is_recorded_as_a_success(app_with_router):
    app_module = app_with_router(FakeRouter(search_answer=(200, SEARCH_ANSWER)))
    app_module.usage = UsageSpy()

    with TestClient(app_module.app) as client:
        _call_tool(client, "/mcp", "web_search", {"queries": ["天氣"]})

    [row] = [r for r in app_module.usage.rows if r["tool_name"] == "web_search"]
    assert row["success"] is True
    assert row["error_type"] is None
