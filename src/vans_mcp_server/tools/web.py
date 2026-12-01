"""Web Search cloud tool: the router's ``POST /v1/search`` for the key holder."""

from __future__ import annotations

import json
from typing import Any

from vans_mcp_server.router_client import RouterClient, RouterRefusal

SEARCH_PATH = "/v1/search"
MAX_QUERIES = 3
MAX_QUERY_CHARS = 1000
INVALID_QUERIES_SENTENCE = (
    f"queries 必須是 1 到 {MAX_QUERIES} 個查詢，每個查詢 1 到 {MAX_QUERY_CHARS} 個字元。"
)


def to_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _queries_error(queries: list[str]) -> dict[str, str] | None:
    if not 1 <= len(queries) <= MAX_QUERIES:
        return {"error": "invalid_queries", "message": INVALID_QUERIES_SENTENCE}
    for query in queries:
        if not query.strip() or len(query) > MAX_QUERY_CHARS:
            return {"error": "invalid_queries", "message": INVALID_QUERIES_SENTENCE}
    return None


async def search(
    router: RouterClient, *, api_key: str, queries: list[str]
) -> dict[str, Any]:
    """Return ``{"results": [...]}`` or ``{"error", "message"}``."""
    invalid = _queries_error(queries)
    if invalid is not None:
        return invalid
    answer = await router.post(SEARCH_PATH, {"queries": queries}, api_key=api_key)
    if isinstance(answer, RouterRefusal):
        return answer.payload()
    return {
        "results": [
            {
                "query": item.get("query"),
                "title": item.get("title"),
                "link": item.get("url"),
                "excerpt": item.get("text"),
            }
            for item in answer.get("results") or []
            if isinstance(item, dict)
        ]
    }


FETCH_PATH = "/v1/fetch"
MAX_URLS = 3
MAX_URL_CHARS = 2048
INVALID_URLS_SENTENCE = (
    f"urls 必須是 1 到 {MAX_URLS} 個以 http:// 或 https:// 開頭的網址，"
    f"每個網址最多 {MAX_URL_CHARS} 個字元。"
)
INVALID_QUERY_SENTENCE = f"query 必須是 1 到 {MAX_QUERY_CHARS} 個字元。"


def _urls_error(urls: list[str]) -> dict[str, str] | None:
    invalid = {"error": "invalid_urls", "message": INVALID_URLS_SENTENCE}
    if not 1 <= len(urls) <= MAX_URLS:
        return invalid
    for url in urls:
        if len(url) > MAX_URL_CHARS:
            return invalid
        if not url.lower().startswith(("http://", "https://")):
            return invalid
    return None


def _query_error(query: str | None) -> dict[str, str] | None:
    if query is None:
        return None
    if not query.strip() or len(query) > MAX_QUERY_CHARS:
        return {"error": "invalid_query", "message": INVALID_QUERY_SENTENCE}
    return None


async def fetch(
    router: RouterClient, *, api_key: str, urls: list[str], query: str | None = None
) -> dict[str, Any]:
    """Return ``{"results": [...]}`` (one entry per page) or ``{"error", "message"}``."""
    invalid = _urls_error(urls) or _query_error(query)
    if invalid is not None:
        return invalid
    body: dict[str, Any] = {"urls": urls}
    if query is not None:
        body["query"] = query
    answer = await router.post(FETCH_PATH, body, api_key=api_key)
    if isinstance(answer, RouterRefusal):
        return answer.payload()
    return {
        "results": [
            {
                "url": item.get("url"),
                "ok": bool(item.get("ok")),
                "text": item.get("text"),
                "truncated": bool(item.get("truncated")),
                "error": item.get("error"),
            }
            for item in answer.get("results") or []
            if isinstance(item, dict)
        ]
    }
