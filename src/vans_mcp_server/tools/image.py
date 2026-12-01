"""Image Generation cloud tool: the router's ``POST /v1/images`` for the key holder.

The tool names the first id that ``GET /v1/images/models`` lists for the key,
so the sitting's image shelf and Classroom Model Choice decide the model
(router ADR 0025). The image comes back to the agent; nothing is saved.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from vans_mcp_server.router_client import (
    REFUSAL_SENTENCES,
    UPSTREAM_SENTENCE,
    RouterClient,
    RouterRefusal,
)

IMAGES_PATH = "/v1/images"
IMAGE_MODELS_PATH = "/v1/images/models"
MAX_PROMPT_CHARS = 4000
INVALID_PROMPT_SENTENCE = f"prompt 必須是 1 到 {MAX_PROMPT_CHARS} 個字元的圖片描述。"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GeneratedImage:
    data: bytes
    mime_type: str
    model: str


def to_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _refusal(code: str, message: str) -> dict[str, str]:
    return {"error": code, "message": message}


def _first_model(listing: dict[str, Any]) -> str | None:
    for item in listing.get("data") or []:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]:
            return item["id"]
    return None


def _mime_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return "image/png"


async def _image_bytes(item: dict[str, Any], router: RouterClient) -> bytes | None:
    """Read the image from ``b64_json``, a ``data:`` URL, or an http(s) URL."""
    encoded = item.get("b64_json")
    url = item.get("url")
    if not isinstance(encoded, str) and isinstance(url, str) and url.startswith("data:"):
        _, _, encoded = url.partition(",")
    if isinstance(encoded, str) and encoded:
        try:
            return base64.b64decode(encoded, validate=False)
        except (binascii.Error, ValueError):
            return None
    if isinstance(url, str) and url.startswith(("https://", "http://")):
        try:
            async with httpx.AsyncClient(
                transport=router.transport, timeout=router.timeout_seconds
            ) as http:
                response = await http.get(url)
        except httpx.HTTPError as exc:
            logger.error("image download failed (%s)", type(exc).__name__)
            return None
        if response.status_code == 200 and response.content:
            return response.content
        logger.error("image download answered HTTP %s", response.status_code)
    return None


async def generate(
    router: RouterClient, *, api_key: str, prompt: str
) -> GeneratedImage | dict[str, str]:
    """Return the image, or ``{"error", "message"}`` for the student."""
    if not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS:
        return _refusal("invalid_prompt", INVALID_PROMPT_SENTENCE)
    listing = await router.get(IMAGE_MODELS_PATH, api_key=api_key)
    if isinstance(listing, RouterRefusal):
        return listing.payload()
    model = _first_model(listing)
    if model is None:
        # A Personal API Key with an empty template shelf gets an empty list.
        return _refusal(
            "image_generation_disabled", REFUSAL_SENTENCES["image_generation_disabled"]
        )
    answer = await router.post(
        IMAGES_PATH, {"model": model, "prompt": prompt}, api_key=api_key
    )
    if isinstance(answer, RouterRefusal):
        return answer.payload()
    items = [item for item in answer.get("data") or [] if isinstance(item, dict)]
    data = await _image_bytes(items[0], router) if items else None
    if not data:
        logger.error("router %s answered without a readable image", IMAGES_PATH)
        return _refusal("image_unreadable", UPSTREAM_SENTENCE)
    return GeneratedImage(data=data, mime_type=_mime_type(data), model=model)
