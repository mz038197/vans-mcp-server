"""The images behind the Image Download Links (GLOSSARY.md).

The images are only in the memory of this process. A restart deletes them.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import secrets
from dataclasses import dataclass, field

from vans_mcp_server.device_relay import Clock

DOWNLOAD_PATH = "/generated-images/"
KEEP_MINUTES = 10
MAX_TOTAL_BYTES = 200 * 1024 * 1024


@dataclass(frozen=True)
class DownloadableImage:
    data: bytes
    mime_type: str
    file_name: str


@dataclass(eq=False)
class _Kept:
    image: DownloadableImage
    expires_at: float
    # Drops the image at ``expires_at``, also when no request comes.
    expiry: asyncio.Task = field(init=False)


class ImageDownloads:
    """Keeps each image for 10 minutes, and 200 MB in total at most."""

    def __init__(self) -> None:
        self.clock = Clock()
        # The oldest image is first.
        self._kept: dict[str, _Kept] = {}

    def put(self, image: DownloadableImage) -> str | None:
        """Keep ``image`` and return its token. None: the image is too large.

        Call it in the event loop.
        """
        size = len(image.data)
        if size > MAX_TOTAL_BYTES:
            return None
        self._drop_expired()
        total = sum(len(kept.image.data) for kept in self._kept.values())
        while total + size > MAX_TOTAL_BYTES:
            total -= len(self._drop(next(iter(self._kept))).data)
        token = secrets.token_urlsafe(32)
        kept = _Kept(image, expires_at=self.clock.now() + KEEP_MINUTES * 60)
        self._kept[token] = kept
        # An empty context: the task must not keep the request in memory.
        kept.expiry = asyncio.get_running_loop().create_task(
            self._expire(token), context=contextvars.Context()
        )
        return token

    def get(self, token: str) -> DownloadableImage | None:
        """The image of ``token``. None: expired, dropped, or never there."""
        self._drop_expired()
        kept = self._kept.get(token)
        return kept.image if kept is not None else None

    async def _expire(self, token: str) -> None:
        try:
            async with self.clock.timeout(KEEP_MINUTES * 60):
                await asyncio.Event().wait()
        except TimeoutError:
            self._kept.pop(token, None)

    def _drop_expired(self) -> None:
        now = self.clock.now()
        for token, kept in list(self._kept.items()):
            if now >= kept.expires_at:
                self._drop(token)

    def _drop(self, token: str) -> DownloadableImage:
        kept = self._kept.pop(token)
        kept.expiry.cancel()
        return kept.image


def keep_links_out_of_logs() -> None:
    """Drop the log records of other packages that have an Image Download Link.

    uvicorn sets up its loggers before it imports the app. That setup and a later
    one both keep these filters.
    """
    logging.getLogger("uvicorn.access").addFilter(_is_other_request)
    # uvicorn writes the path of a refused WebSocket here.
    logging.getLogger("uvicorn.error").addFilter(_has_no_link)
    # At the DEBUG level, this one writes each answer of a tool.
    logging.getLogger("sse_starlette.sse").addFilter(_has_no_link)


def _is_other_request(record: logging.LogRecord) -> bool:
    """Look only at the path: another request can have the text in its query."""
    if not isinstance(record.args, tuple) or len(record.args) != 5:
        return _has_no_link(record)
    path = str(record.args[2]).partition("?")[0]
    return DOWNLOAD_PATH not in path


def _has_no_link(record: logging.LogRecord) -> bool:
    return DOWNLOAD_PATH not in record.getMessage()
