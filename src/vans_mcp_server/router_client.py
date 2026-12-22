"""Router client for the cloud tools (ADR 0005).

The cloud tools call the router's student-facing calls with the caller's own
Classroom API Key or Personal API Key, never with the service credential, so
the teacher's switches and shelves apply. A refusal becomes one Traditional
Chinese sentence that the agent can pass on to the student.
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any, AsyncContextManager

import httpx

from vans_mcp_server.device_relay import Clock
from vans_mcp_server.key_check import key_prefix
from vans_mcp_server.tools.answers import refusal

DEFAULT_TIMEOUT_SECONDS = 60.0

logger = logging.getLogger(__name__)

# Router error code -> the sentence the agent passes on. Other cloud tools add
# their own codes here.
REFUSAL_SENTENCES: dict[str, str] = {
    "web_search_disabled": (
        "這個課堂還沒有開放「網路搜尋與讀取」，請向老師詢問是否可以開啟。"
    ),
    "web_search_rate_limited": "搜尋太頻繁了，請等一分鐘後再試。",
    "web_search_unavailable": "網路搜尋目前無法使用，請稍後再試，或告訴老師。",
    "web_fetch_disabled": (
        "這個課堂還沒有開放「網路搜尋與讀取」，請向老師詢問是否可以開啟。"
    ),
    "web_fetch_unavailable": "網頁讀取目前無法使用，請稍後再試，或告訴老師。",
    "invalid_urls": (
        "urls 必須是 1 到 3 個以 http:// 或 https:// 開頭的公開網址，"
        "每個網址最多 2048 個字元。"
    ),
    "invalid_query": "query 必須是 1 到 1000 個字元。",
    "image_generation_disabled": (
        "這個課堂還沒有勾選任何生圖模型，請向老師詢問是否可以開放生圖。"
    ),
    "image_generation_not_supported": (
        "這個課堂選的模型無法產生圖片，請告訴老師換一個生圖模型。"
    ),
}
UNREACHABLE_SENTENCE = "目前連不上 AI 路由服務，請稍後再試。"
INVALID_KEY_SENTENCE = "API 金鑰已失效，請重新連結或向老師確認金鑰。"
UPSTREAM_SENTENCE = "外部服務暫時出了問題，請稍後再試。"


@dataclass(frozen=True)
class RouterRefusal:
    """The router did not answer the call. ``message`` is for the student."""

    code: str
    message: str

    def payload(self) -> dict[str, str]:
        return refusal(self.code, self.message)


@dataclass(frozen=True)
class AnswerLimit:
    """How long one slow call may take, and what the agent gets after that."""

    seconds: float
    refusal: RouterRefusal


def refusal_sentence(status_code: int, code: str | None) -> str:
    if code and code in REFUSAL_SENTENCES:
        return REFUSAL_SENTENCES[code]
    if status_code == 401:
        return INVALID_KEY_SENTENCE
    return UPSTREAM_SENTENCE


class RouterClient:
    def __init__(
        self,
        *,
        vcr_url: str,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self.vcr_url = vcr_url.rstrip("/")
        self.transport = transport
        self.timeout_seconds = timeout_seconds
        self.clock = Clock()

    async def post(
        self,
        path: str,
        body: dict[str, Any],
        *,
        api_key: str,
        limit: AnswerLimit | None = None,
    ) -> dict[str, Any] | RouterRefusal:
        """POST ``body`` to ``path`` as the key holder. ``limit`` is for a slow answer."""
        return await self._send("POST", path, body, api_key=api_key, limit=limit)

    async def get(self, path: str, *, api_key: str) -> dict[str, Any] | RouterRefusal:
        """GET ``path`` as the key holder."""
        return await self._send("GET", path, None, api_key=api_key)

    async def download(self, url: str) -> bytes | None:
        """GET a file the router pointed to (an image URL); None when it fails.

        It sends no key: the address is not the router's.
        """
        try:
            async with httpx.AsyncClient(
                transport=self.transport, timeout=self.timeout_seconds
            ) as http:
                response = await http.get(url)
        except httpx.HTTPError as exc:
            logger.error("download failed (%s)", type(exc).__name__)
            return None
        if response.status_code == 200 and response.content:
            return response.content
        logger.error("download answered HTTP %s", response.status_code)
        return None

    async def _send(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        *,
        api_key: str,
        limit: AnswerLimit | None = None,
    ) -> dict[str, Any] | RouterRefusal:
        timeout = httpx.Timeout(self.timeout_seconds)
        whole_call: AsyncContextManager[Any] = nullcontext()
        if limit is not None:
            timeout = httpx.Timeout(limit.seconds, connect=self.timeout_seconds)
            # httpx starts its read limit again after each part of the answer.
            whole_call = self.clock.timeout(limit.seconds)
        try:
            async with whole_call:
                async with httpx.AsyncClient(
                    transport=self.transport, timeout=timeout
                ) as http:
                    response = await http.request(
                        method,
                        self.vcr_url + path,
                        json=body,
                        headers={"Authorization": f"Bearer {api_key}"},
                    )
        except (TimeoutError, httpx.HTTPError) as exc:
            if limit is not None and isinstance(
                exc, (TimeoutError, httpx.ReadTimeout, httpx.WriteTimeout)
            ):
                logger.error(
                    "router %s gave no answer in %g s for key %s",
                    path,
                    limit.seconds,
                    key_prefix(api_key),
                )
                return limit.refusal
            logger.error(
                "router %s unreachable (%s) for key %s",
                path,
                type(exc).__name__,
                key_prefix(api_key),
            )
            return RouterRefusal(code="router_unreachable", message=UNREACHABLE_SENTENCE)
        if response.status_code == 200:
            try:
                answer = response.json()
            except ValueError:
                answer = None
            if isinstance(answer, dict):
                return answer
            logger.error("router %s sent an unreadable answer", path)
            return RouterRefusal(code="router_unreadable", message=UPSTREAM_SENTENCE)
        code = _error_code(response)
        # The router reports its own failures; here a refusal is only a warning.
        logger.warning(
            "router %s refused (HTTP %s, %s) for key %s",
            path,
            response.status_code,
            code,
            key_prefix(api_key),
        )
        return RouterRefusal(
            code=code or f"http_{response.status_code}",
            message=refusal_sentence(response.status_code, code),
        )


def _error_code(response: httpx.Response) -> str | None:
    """Read ``error.code`` from the router's OpenAI-compatible error shape."""
    try:
        body = response.json()
    except ValueError:
        return None
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = body["error"].get("code")
        if isinstance(code, str) and code:
            return code
    return None
