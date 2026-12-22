"""Image Generation cloud tool: the router's ``POST /v1/images`` for the key holder.

The tool names the first id that ``GET /v1/images/models`` lists for the key,
so the sitting's image shelf and Classroom Model Choice decide the model
(router ADR 0025). The image always comes back to the agent. With
``save_to_device`` it is also sent to the caller's Device, which saves it under
``images/`` in the Project Folder (ADR 0005, docs/device-relay-protocol.md).
"""

from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from vans_mcp_server.device_relay import DeviceRelay, Owner
from vans_mcp_server.router_client import (
    REFUSAL_SENTENCES,
    UPSTREAM_SENTENCE,
    AnswerLimit,
    RouterClient,
    RouterRefusal,
)
from vans_mcp_server.tools.answers import refusal

IMAGES_PATH = "/v1/images"
IMAGE_MODELS_PATH = "/v1/images/models"
# Only for the call that draws. The other calls to the router keep its default.
IMAGE_LIMIT = AnswerLimit(
    seconds=240.0,
    refusal=RouterRefusal(
        code="image_timeout",
        message=(
            "圖片畫太久，這次沒有拿到。請先問使用者要不要再試，不要自動重試。"
        ),
    ),
)
MAX_PROMPT_CHARS = 4000
INVALID_PROMPT_SENTENCE = f"prompt 必須是 1 到 {MAX_PROMPT_CHARS} 個字元的圖片描述。"

SAVE_TOOL = "save_image"
# Comes before the fixed no_device hint, which tells how to open VansPod.
SAVE_WITH_LINK_HINT = (
    "如果你能用自己的終端機在學生的電腦上執行指令，請直接用這次回覆裡的下載網址存檔。"
    "如果不能，不要把網址貼給學生，請把下面的說明轉告學生。"
)
EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GeneratedImage:
    data: bytes
    mime_type: str
    model: str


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
        return await router.download(url)
    return None


async def generate(
    router: RouterClient, *, api_key: str, prompt: str
) -> GeneratedImage | dict[str, str]:
    """Return the image, or ``{"error", "message"}`` for the student."""
    if not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS:
        return refusal("invalid_prompt", INVALID_PROMPT_SENTENCE)
    listing = await router.get(IMAGE_MODELS_PATH, api_key=api_key)
    if isinstance(listing, RouterRefusal):
        return listing.payload()
    model = _first_model(listing)
    if model is None:
        # A Personal API Key with an empty template shelf gets an empty list.
        return refusal(
            "image_generation_disabled", REFUSAL_SENTENCES["image_generation_disabled"]
        )
    answer = await router.post(
        IMAGES_PATH,
        {"model": model, "prompt": prompt},
        api_key=api_key,
        limit=IMAGE_LIMIT,
    )
    if isinstance(answer, RouterRefusal):
        return answer.payload()
    items = [item for item in answer.get("data") or [] if isinstance(item, dict)]
    data = await _image_bytes(items[0], router) if items else None
    if not data:
        logger.error("router %s answered without a readable image", IMAGES_PATH)
        return refusal("image_unreadable", UPSTREAM_SENTENCE)
    return GeneratedImage(data=data, mime_type=_mime_type(data), model=model)


def suggested_file_name(mime_type: str, now: datetime | None = None) -> str:
    """A bare file name; the Device puts it under ``images/`` and may change it."""
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"image-{stamp}.{EXTENSIONS.get(mime_type, 'png')}"


async def save_to_device(
    relay: DeviceRelay,
    owner: Owner | None,
    image: GeneratedImage,
    *,
    file_name: str,
    device: str | None,
) -> dict[str, Any]:
    """Send the image to one Device of ``owner``; say where it was saved, or why not."""
    answer = await relay.call(
        owner,
        SAVE_TOOL,
        {
            "data": base64.b64encode(image.data).decode("ascii"),
            "mime_type": image.mime_type,
            "file_name": file_name,
        },
        device=device,
    )
    if answer.get("ok") is True:
        result = answer.get("result")
        path = result.get("path") if isinstance(result, dict) else None
        return {"saved": True, "device": answer.get("device"), "path": path}
    kept = ("device", "error", "message", "devices")
    return {"saved": False, **{key: answer[key] for key in kept if key in answer}}
