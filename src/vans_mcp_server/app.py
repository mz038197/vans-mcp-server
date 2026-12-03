from __future__ import annotations

import base64
import logging
import os
from html import escape
from typing import Any, Awaitable, Callable

import httpx
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_access_token
from fastmcp.tools.tool import ToolResult
from googleapiclient.errors import HttpError
from mcp.types import ImageContent, TextContent
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.websockets import WebSocket

from vans_mcp_server.auth import (
    OAUTH_ENTRY_PATH,
    OAuthChallengeOn401,
    VcrApiKeyVerifier,
    api_key_http_middleware,
    protected_resource_metadata,
    protected_resource_metadata_path,
)
from vans_mcp_server import legal
from vans_mcp_server.database import warn_if_router_database_url
from vans_mcp_server.device_relay import DeviceRelay, owner_from_claims
from vans_mcp_server.errors import ToolArgumentError
from vans_mcp_server.oauth.discord_connect import DiscordConnectState
from vans_mcp_server.oauth.google import GoogleOAuthService
from vans_mcp_server.oauth.store import OAuthConnectionStore
from vans_mcp_server.router_client import RouterClient
from vans_mcp_server.signal_forwarder import start_signal_forwarding
from vans_mcp_server.tools import calendar as calendar_tools
from vans_mcp_server.tools import discord as discord_tools
from vans_mcp_server.tools import gmail as gmail_tools
from vans_mcp_server.tools import image as image_tools
from vans_mcp_server.tools import knowledge
from vans_mcp_server.tools import tasks as tasks_tools
from vans_mcp_server.tools import web as web_tools
from vans_mcp_server.tools.answers import to_json
from vans_mcp_server.tools.local import register_local_tools
from vans_mcp_server.usage import UsageLogger, timed_tool

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("vans_mcp_server")
_signal_forwarder = start_signal_forwarding()
warn_if_router_database_url(logger)

usage = UsageLogger.from_env()
auth = VcrApiKeyVerifier.from_env()
google_oauth = GoogleOAuthService.from_env()
oauth_store = OAuthConnectionStore.from_env(oauth=google_oauth)
discord_connect = DiscordConnectState.from_env()
# Cloud tools call the router with the caller's own key (ADR 0005).
router = RouterClient(vcr_url=auth.key_check.vcr_url)


def _public_url() -> str:
    return (os.environ.get("PUBLIC_URL") or "http://127.0.0.1:8080").rstrip("/")


# Do not pass auth= to FastMCP: its RequireAuthMiddleware advertises OAuth via
# WWW-Authenticate and VS Code enters Dynamic Client Registration.
mcp = FastMCP(
    "vans_mcp_server",
    instructions=(
        "Vans MCP Portal for Agent Dungeon. "
        "Knowledge (mock Notion), Planning (Google Calendar + Tasks), and Communication "
        "(Gmail search/draft/send/read/labels; Discord classroom bot list/read/send). "
        "Google tools require /connect/google authorization separate from portal login. "
        "Discord uses each student's own bot: discord_get_connect_url (paste token in "
        "browser, never in chat), then invite bot to the classroom guild. "
        "gmail_send_email, gmail_trash_message, gmail_delete_label, "
        "calendar_delete_event, tasks_delete_task, "
        "and discord_send_message require confirm=true. "
        "gmail_search_messages returns unread and User Label names. "
        "gmail_list_labels lists User Label names (read-only). "
        "gmail_mark_read, gmail_mark_unread, and gmail_modify_labels take message_ids "
        "(1-25, no confirm). gmail_modify_labels add_labels creates a missing User Label; "
        "remove_labels fails if the name does not exist. "
        "gmail_trash_message takes message_ids (1-25) with confirm=true. "
        "gmail_delete_label takes one User Label name with confirm=true. "
        "User Labels are Gmail display names; System Labels cannot be changed via "
        "gmail_modify_labels or gmail_delete_label. "
        "web_search searches the web (1-3 queries) when the class has opened "
        "網路搜尋與讀取; a refusal carries a message to pass on to the student. "
        "web_fetch reads the text of 1-3 web pages (optional query keeps the parts "
        "that match) under the same switch; each page says ok, its text or error, "
        "and truncated when it was cut. "
        "generate_image draws one image from a prompt with the class's image models "
        "and returns it as image content; with save_to_device=true the student's "
        "computer also saves it under images/ in the Project Folder after approval."
    ),
)


def _claims() -> dict[str, Any]:
    token = get_access_token()
    if token is None:
        return {}
    return dict(token.claims or {})


def _user_id() -> int | None:
    claims = _claims()
    raw = claims.get("user_id")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _record(tool_name: str, success: bool, latency_ms: int, error_type: str | None = None) -> None:
    claims = _claims()
    usage.record(
        tool_name=tool_name,
        success=success,
        user_id=claims.get("user_id"),
        latency_ms=latency_ms,
        error_type=error_type,
    )


def _require_user_id() -> int:
    user_id = _user_id()
    if user_id is None:
        raise RuntimeError("authenticated user_id missing")
    return user_id


def _http_status_and_body(exc: BaseException) -> tuple[int | None, str]:
    if isinstance(exc, HttpError):
        status = getattr(exc, "status_code", None)
        if status is None:
            status = getattr(getattr(exc, "resp", None), "status", None)
        content = exc.content or b""
        if isinstance(content, bytes):
            body = content.decode("utf-8", errors="replace")
        else:
            body = str(content)
        return (int(status) if status else None), body
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        return exc.response.status_code, exc.response.text or ""
    return None, str(exc)


def _is_google_http(exc: BaseException) -> bool:
    if isinstance(exc, HttpError):
        return True
    if isinstance(exc, httpx.HTTPStatusError) and exc.request is not None:
        host = exc.request.url.host or ""
        return "googleapis.com" in host or host.endswith(".google.com")
    return False


def _is_invalid_grant(exc: BaseException) -> bool:
    from google.auth.exceptions import RefreshError

    status, body = _http_status_and_body(exc)
    detail = f"{body} {exc}"
    if "invalid_grant" not in detail:
        return False
    if isinstance(exc, RefreshError):
        return True
    if status is not None and 400 <= status < 500:
        return True
    return False


def _is_benign_user_error(exc: BaseException) -> bool:
    """User mistakes the tool turns into a payload, with no Signal.

    LookupError and PermissionError match by exact type so KeyError,
    IndexError, and other subclasses still page. RuntimeError stays a
    Discord configuration failure (no Signal), including subclasses.
    """
    if type(exc) is LookupError or type(exc) is PermissionError:
        return True
    return isinstance(exc, RuntimeError)


def _forwards_as_signal(exc: BaseException) -> bool:
    if type(exc) is LookupError or type(exc) is PermissionError:
        return False
    if type(exc) is ToolArgumentError:
        return False
    if _is_invalid_grant(exc):
        return False
    status, body = _http_status_and_body(exc)
    if status == 401 and "invalid_client" in body and _is_google_http(exc):
        return True
    if status == 429 and _is_google_http(exc):
        return True
    if status is not None and 400 <= status < 500:
        return False
    return True


def _log_unexpected_failure(exc: BaseException) -> None:
    if _forwards_as_signal(exc):
        logger.exception("unexpected tool failure")


@mcp.tool(
    name="notion_search_pages",
    annotations={
        "title": "Search Notion pages (course mock)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
def notion_search_pages(query: str, limit: int = 5) -> str:
    """Search course Knowledge Portal pages (mock Notion observe).

    Args:
        query: Free-text search against title, summary, and tags.
        limit: Max pages to return (1-20).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            result = knowledge.search_pages(query, limit=limit)
            out = knowledge.to_json(result)
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("notion_search_pages", ok, timer.latency_ms, err)


@mcp.tool(
    name="notion_read_page",
    annotations={
        "title": "Read Notion page (course mock)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
def notion_read_page(page_id: str) -> str:
    """Read one course Knowledge Portal page by id (mock Notion observe).

    Args:
        page_id: Page id from notion_search_pages (e.g. page_hualien_guide).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            result = knowledge.read_page(page_id)
            out = knowledge.to_json(result)
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("notion_read_page", ok, timer.latency_ms, err)


@mcp.tool(
    name="google_get_connect_url",
    annotations={
        "title": "Get Google Portal connect URL",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
def google_get_connect_url() -> str:
    """Return the browser URL to connect Google Calendar, Gmail, and Tasks for this student.

    Separate from portal/dungeon Google login. Re-open after scope upgrades
    (e.g. adding Tasks after a Calendar/Gmail-only connect).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            result = calendar_tools.connection_status(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            out = calendar_tools.to_json(result)
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("google_get_connect_url", ok, timer.latency_ms, err)


def _calendar_guard_or_payload(user_id: int) -> str | None:
    """Return JSON error string when Calendar cannot be used; else None."""
    oauth_ok = google_oauth is not None and google_oauth.is_configured()
    if oauth_store is None or not oauth_ok:
        return calendar_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=calendar_tools.build_connect_url(
                    google_oauth, public_url=_public_url(), user_id=user_id
                ),
                oauth_configured=oauth_ok,
            )
        )
    if not oauth_store.is_connected(user_id):
        return calendar_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=calendar_tools.build_connect_url(
                    google_oauth, public_url=_public_url(), user_id=user_id
                ),
                oauth_configured=True,
            )
        )
    return None


@mcp.tool(
    name="calendar_list_events",
    annotations={
        "title": "List Google Calendar events",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def calendar_list_events(
    time_min: str,
    time_max: str,
    timezone_name: str = "Asia/Taipei",
    max_results: int = 20,
) -> str:
    """List events on the student's primary Google Calendar.

    Args:
        time_min: Range start (ISO-8601; naive times use timezone_name).
        time_max: Range end (ISO-8601).
        timezone_name: IANA timezone (default Asia/Taipei).
        max_results: Max events to return (1-50).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            blocked = _calendar_guard_or_payload(user_id)
            if blocked is not None:
                out = blocked
            else:
                assert oauth_store is not None and google_oauth is not None
                result = calendar_tools.list_events(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    time_min=time_min,
                    time_max=time_max,
                    timezone_name=timezone_name,
                    max_results=max_results,
                )
                out = calendar_tools.to_json(result)
        ok = True
        if '"error": "not_connected"' in out or '"error":"not_connected"' in out:
            err = "not_connected"
        return out
    except LookupError as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        err = "not_connected"
        user_id = _user_id() or 0
        out = calendar_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=calendar_tools.build_connect_url(
                    google_oauth, public_url=_public_url(), user_id=user_id
                ),
                oauth_configured=google_oauth is not None,
            )
        )
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("calendar_list_events", ok, timer.latency_ms, err)


@mcp.tool(
    name="calendar_find_free_time",
    annotations={
        "title": "Find free time on Google Calendar",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def calendar_find_free_time(
    time_min: str,
    time_max: str,
    duration_minutes: int = 30,
    timezone_name: str = "Asia/Taipei",
) -> str:
    """Find free slots on the student's primary calendar via FreeBusy.

    Args:
        time_min: Range start (ISO-8601).
        time_max: Range end (ISO-8601).
        duration_minutes: Minimum slot length in minutes.
        timezone_name: IANA timezone (default Asia/Taipei).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            blocked = _calendar_guard_or_payload(user_id)
            if blocked is not None:
                out = blocked
            else:
                assert oauth_store is not None and google_oauth is not None
                result = calendar_tools.find_free_time(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    time_min=time_min,
                    time_max=time_max,
                    duration_minutes=duration_minutes,
                    timezone_name=timezone_name,
                )
                out = calendar_tools.to_json(result)
        ok = True
        return out
    except LookupError as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        err = "not_connected"
        user_id = _user_id() or 0
        out = calendar_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=calendar_tools.build_connect_url(
                    google_oauth, public_url=_public_url(), user_id=user_id
                ),
                oauth_configured=google_oauth is not None,
            )
        )
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("calendar_find_free_time", ok, timer.latency_ms, err)


@mcp.tool(
    name="calendar_create_event",
    annotations={
        "title": "Create Google Calendar event",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def calendar_create_event(
    summary: str,
    start: str,
    end: str,
    description: str = "",
    timezone_name: str = "Asia/Taipei",
    attendees: list[str] = [],
) -> str:
    """Create an event on the student's primary Google Calendar.

    When attendees are provided, Google notifies them (sendUpdates=all).

    Args:
        summary: Event title.
        start: Start datetime (ISO-8601).
        end: End datetime (ISO-8601).
        description: Optional description.
        timezone_name: IANA timezone (default Asia/Taipei).
        attendees: Attendee emails to invite. Empty means no attendees.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            blocked = _calendar_guard_or_payload(user_id)
            if blocked is not None:
                out = blocked
            else:
                assert oauth_store is not None and google_oauth is not None
                result = calendar_tools.create_event(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    summary=summary,
                    start=start,
                    end=end,
                    description=description,
                    timezone_name=timezone_name,
                    attendees=attendees,
                )
                out = calendar_tools.to_json(result)
        ok = True
        return out
    except LookupError as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        err = "not_connected"
        user_id = _user_id() or 0
        out = calendar_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=calendar_tools.build_connect_url(
                    google_oauth, public_url=_public_url(), user_id=user_id
                ),
                oauth_configured=google_oauth is not None,
            )
        )
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("calendar_create_event", ok, timer.latency_ms, err)


@mcp.tool(
    name="calendar_update_event",
    annotations={
        "title": "Update Google Calendar event",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def calendar_update_event(
    event_id: str,
    summary: str | None = None,
    start: str | None = None,
    end: str | None = None,
    description: str | None = None,
    timezone_name: str = "Asia/Taipei",
    attendees: list[str] = [],
    clear_attendees: bool = False,
) -> str:
    """Update fields on an existing primary-calendar event.

    Provide at least one of summary, start/end (both required together),
    description, attendees, or clear_attendees. event_id comes from
    calendar_list_events or calendar_create_event. A non-empty attendees list
    replaces the Attendee list and Google notifies them (sendUpdates=all).
    An empty attendees list leaves the Attendee list unchanged.
    clear_attendees=true removes everyone.

    Args:
        event_id: Google Calendar event id.
        summary: New title (omit to leave unchanged).
        start: New start datetime ISO-8601 (must pair with end).
        end: New end datetime ISO-8601 (must pair with start).
        description: New description (omit to leave unchanged; pass "" to clear).
        timezone_name: IANA timezone for start/end (default Asia/Taipei).
        attendees: Attendee emails to set (full replace). Empty leaves the Attendee list unchanged.
        clear_attendees: If true, replace the Attendee list with empty.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            blocked = _calendar_guard_or_payload(user_id)
            if blocked is not None:
                out = blocked
            else:
                assert oauth_store is not None and google_oauth is not None
                result = calendar_tools.update_event(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    event_id=event_id,
                    summary=summary,
                    start=start,
                    end=end,
                    description=description,
                    timezone_name=timezone_name,
                    attendees=attendees,
                    clear_attendees=clear_attendees,
                )
                out = calendar_tools.to_json(result)
        ok = True
        return out
    except LookupError as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        err = "not_connected"
        user_id = _user_id() or 0
        out = calendar_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=calendar_tools.build_connect_url(
                    google_oauth, public_url=_public_url(), user_id=user_id
                ),
                oauth_configured=google_oauth is not None,
            )
        )
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("calendar_update_event", ok, timer.latency_ms, err)


@mcp.tool(
    name="calendar_delete_event",
    annotations={
        "title": "Delete Google Calendar event",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def calendar_delete_event(event_id: str, confirm: bool = False) -> str:
    """Delete an event from the student's primary Google Calendar.

    Requires confirm=true after human approval. Without confirm, returns
    confirmation_required and does not delete. Typical flow: calendar_list_events
    to find ids, then delete with confirm=true.

    Args:
        event_id: Google Calendar event id from list/create results.
        confirm: Must be true to actually delete.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            eid = (event_id or "").strip()
            if not eid:
                raise ToolArgumentError("event_id is required")
            if not confirm:
                out = calendar_tools.to_json(
                    calendar_tools.confirmation_required_payload(
                        event_id=eid, action="delete"
                    )
                )
                err = "confirmation_required"
            else:
                blocked = _calendar_guard_or_payload(user_id)
                if blocked is not None:
                    out = blocked
                else:
                    assert oauth_store is not None and google_oauth is not None
                    result = calendar_tools.delete_event(
                        user_id=user_id,
                        store=oauth_store,
                        oauth=google_oauth,
                        event_id=eid,
                        confirm=True,
                    )
                    out = calendar_tools.to_json(result)
        ok = True
        return out
    except LookupError as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        err = "not_connected"
        user_id = _user_id() or 0
        out = calendar_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=calendar_tools.build_connect_url(
                    google_oauth, public_url=_public_url(), user_id=user_id
                ),
                oauth_configured=google_oauth is not None,
            )
        )
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("calendar_delete_event", ok, timer.latency_ms, err)


def _gmail_error_payload(user_id: int, exc: Exception) -> str:
    connect_url = calendar_tools.build_connect_url(
        google_oauth, public_url=_public_url(), user_id=user_id
    )
    if isinstance(exc, LookupError):
        return gmail_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=connect_url,
                oauth_configured=google_oauth is not None,
            )
        )
    if isinstance(exc, PermissionError):
        granted = None
        if oauth_store is not None:
            granted = oauth_store.get_granted_scopes(user_id)
        return gmail_tools.to_json(
            gmail_tools.missing_scopes_payload(
                connect_url=connect_url, granted=granted
            )
        )
    raise exc


@mcp.tool(
    name="gmail_search_messages",
    annotations={
        "title": "Search Gmail messages",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def gmail_search_messages(query: str, max_results: int = 10) -> str:
    """Search the student's Gmail inbox with a Gmail query string.

    Each result includes unread (bool) and labels (User Label names).

    Args:
        query: Gmail search query (e.g. from:alice newer_than:7d).
        max_results: Max messages to return (1-25).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = gmail_tools.ensure_gmail_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            if error_payload is not None:
                out = gmail_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = gmail_tools.search_messages(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    query=query,
                    max_results=max_results,
                )
                out = gmail_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _gmail_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("gmail_search_messages", ok, timer.latency_ms, err)


@mcp.tool(
    name="gmail_summarize_thread",
    annotations={
        "title": "Summarize Gmail thread (structured digest)",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def gmail_summarize_thread(thread_id: str, max_messages: int = 10) -> str:
    """Return a structured digest of a Gmail thread (no server-side LLM).

    Args:
        thread_id: Gmail thread id (from search results).
        max_messages: Max messages to include (1-20).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = gmail_tools.ensure_gmail_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            if error_payload is not None:
                out = gmail_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = gmail_tools.summarize_thread(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    thread_id=thread_id,
                    max_messages=max_messages,
                )
                out = gmail_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _gmail_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("gmail_summarize_thread", ok, timer.latency_ms, err)


@mcp.tool(
    name="gmail_create_draft",
    annotations={
        "title": "Create Gmail draft",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def gmail_create_draft(to: str, subject: str, body: str = "") -> str:
    """Create a Gmail draft (does not send).

    Args:
        to: Recipient email address.
        subject: Email subject.
        body: Plain-text body.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = gmail_tools.ensure_gmail_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            if error_payload is not None:
                out = gmail_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = gmail_tools.create_draft(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    to=to,
                    subject=subject,
                    body=body,
                )
                out = gmail_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _gmail_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("gmail_create_draft", ok, timer.latency_ms, err)


@mcp.tool(
    name="gmail_send_email",
    annotations={
        "title": "Send Gmail message",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def gmail_send_email(
    to: str,
    subject: str,
    body: str = "",
    confirm: bool = False,
) -> str:
    """Send an email from the student's Gmail account.

    Requires confirm=true after human approval. Without confirm, returns
    confirmation_required and does not send.

    Args:
        to: Recipient email address.
        subject: Email subject.
        body: Plain-text body.
        confirm: Must be true to actually send.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            if not confirm:
                out = gmail_tools.to_json(
                    gmail_tools.confirmation_required_payload(to=to, subject=subject)
                )
                err = "confirmation_required"
            else:
                error_payload, conn = gmail_tools.ensure_gmail_ready(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    public_url=_public_url(),
                )
                if error_payload is not None:
                    out = gmail_tools.to_json(error_payload)
                    err = error_payload.get("error")
                else:
                    assert oauth_store is not None and google_oauth is not None and conn
                    result = gmail_tools.send_email(
                        user_id=user_id,
                        store=oauth_store,
                        oauth=google_oauth,
                        to=to,
                        subject=subject,
                        body=body,
                        confirm=True,
                    )
                    out = gmail_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _gmail_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("gmail_send_email", ok, timer.latency_ms, err)


@mcp.tool(
    name="gmail_trash_message",
    annotations={
        "title": "Move Gmail messages to Trash",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def gmail_trash_message(message_ids: list[str], confirm: bool = False) -> str:
    """Move Gmail messages to Trash (not permanent delete).

    Typical flow: gmail_search_messages to find ids, then trash with confirm=true
    after human approval. One confirmation covers the whole set (max 25).

    Args:
        message_ids: Gmail message ids from search results (1-25).
        confirm: Must be true to actually move to Trash.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            if not confirm:
                result = gmail_tools.trash_message(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    message_ids=message_ids,
                    confirm=False,
                )
                out = gmail_tools.to_json(result)
                err = result.get("error")
            else:
                error_payload, conn = gmail_tools.ensure_gmail_ready(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    public_url=_public_url(),
                    required_scopes=gmail_tools.GMAIL_MODIFY_SCOPES,
                )
                if error_payload is not None:
                    out = gmail_tools.to_json(error_payload)
                    err = error_payload.get("error")
                else:
                    assert oauth_store is not None and google_oauth is not None and conn
                    result = gmail_tools.trash_message(
                        user_id=user_id,
                        store=oauth_store,
                        oauth=google_oauth,
                        message_ids=message_ids,
                        confirm=True,
                    )
                    out = gmail_tools.to_json(result)
                    err = result.get("error")
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _gmail_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("gmail_trash_message", ok, timer.latency_ms, err)


def _run_gmail_modify(tool_name: str, fn, **kwargs) -> str:
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = gmail_tools.ensure_gmail_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
                required_scopes=gmail_tools.GMAIL_MODIFY_SCOPES,
            )
            if error_payload is not None:
                out = gmail_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = fn(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    **kwargs,
                )
                out = gmail_tools.to_json(result)
                err = result.get("error")
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _gmail_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record(tool_name, ok, timer.latency_ms, err)


@mcp.tool(
    name="gmail_mark_read",
    annotations={
        "title": "Mark Gmail messages read",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def gmail_mark_read(message_ids: list[str]) -> str:
    """Clear Unread on Gmail messages. Does not require confirm.

    Args:
        message_ids: Gmail message ids from search results (1-25).
    """
    return _run_gmail_modify(
        "gmail_mark_read", gmail_tools.mark_read, message_ids=message_ids
    )


@mcp.tool(
    name="gmail_mark_unread",
    annotations={
        "title": "Mark Gmail messages unread",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def gmail_mark_unread(message_ids: list[str]) -> str:
    """Set Unread on Gmail messages. Does not require confirm.

    Args:
        message_ids: Gmail message ids from search results (1-25).
    """
    return _run_gmail_modify(
        "gmail_mark_unread", gmail_tools.mark_unread, message_ids=message_ids
    )


@mcp.tool(
    name="gmail_modify_labels",
    annotations={
        "title": "Add or remove Gmail User Labels",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def gmail_modify_labels(
    message_ids: list[str],
    add_labels: list[str] = [],
    remove_labels: list[str] = [],
) -> str:
    """Add and/or remove User Labels on Gmail messages. Does not require confirm.

    Names must match Gmail display names exactly after trimming whitespace.
    A missing add_labels name is created, then added. remove_labels still
    fails if the name does not exist. A slash is part of the name, not a folder.
    System Labels (INBOX, UNREAD, TRASH, SPAM, STARRED, …) are rejected.

    Args:
        message_ids: Gmail message ids from search results (1-25).
        add_labels: User Label names to add. Missing names are created.
        remove_labels: User Label names to remove.
    """
    return _run_gmail_modify(
        "gmail_modify_labels",
        gmail_tools.modify_labels,
        message_ids=message_ids,
        add_labels=add_labels,
        remove_labels=remove_labels,
    )


@mcp.tool(
    name="gmail_list_labels",
    annotations={
        "title": "List Gmail User Labels",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def gmail_list_labels() -> str:
    """List User Label names in the mailbox. Read-only. Does not require confirm.

    Returns display names only, including names not on any Message.
    System Labels are omitted.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = gmail_tools.ensure_gmail_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            if error_payload is not None:
                out = gmail_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = gmail_tools.list_user_labels(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                )
                out = gmail_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _gmail_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("gmail_list_labels", ok, timer.latency_ms, err)


@mcp.tool(
    name="gmail_delete_label",
    annotations={
        "title": "Delete a Gmail User Label",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def gmail_delete_label(name: str, confirm: bool = False) -> str:
    """Permanently delete one User Label by Gmail display name.

    Strips that name from every Message that had it; Messages are not Trashed.
    Requires confirm=true. A missing name is unknown_label, not success.
    A slash is part of the name; deletion does not cascade.

    Args:
        name: User Label display name (exactly one).
        confirm: Must be true to actually delete the User Label.
    """
    return _run_gmail_modify(
        "gmail_delete_label",
        gmail_tools.delete_label,
        name=name,
        confirm=confirm,
    )


def _tasks_error_payload(user_id: int, exc: Exception) -> str:
    connect_url = calendar_tools.build_connect_url(
        google_oauth, public_url=_public_url(), user_id=user_id
    )
    if isinstance(exc, LookupError):
        return tasks_tools.to_json(
            calendar_tools.not_connected_payload(
                connect_url=connect_url,
                oauth_configured=google_oauth is not None,
            )
        )
    if isinstance(exc, PermissionError):
        granted = None
        if oauth_store is not None:
            granted = oauth_store.get_granted_scopes(user_id)
        return tasks_tools.to_json(
            tasks_tools.missing_scopes_payload(
                connect_url=connect_url, granted=granted
            )
        )
    raise exc


@mcp.tool(
    name="tasks_list_tasklists",
    annotations={
        "title": "List Google Tasks lists",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def tasks_list_tasklists(max_results: int = 20) -> str:
    """List the student's Google Tasks task lists.

    Args:
        max_results: Max task lists to return (1-100).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = tasks_tools.ensure_tasks_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            if error_payload is not None:
                out = tasks_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = tasks_tools.list_tasklists(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    max_results=max_results,
                )
                out = tasks_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _tasks_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("tasks_list_tasklists", ok, timer.latency_ms, err)


@mcp.tool(
    name="tasks_list_tasks",
    annotations={
        "title": "List Google Tasks",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def tasks_list_tasks(
    tasklist_id: str = "@default",
    max_results: int = 20,
    show_completed: bool = False,
) -> str:
    """List tasks in a Google Tasks list.

    Args:
        tasklist_id: Task list id (default @default).
        max_results: Max tasks to return (1-100).
        show_completed: Include completed/hidden tasks when true.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = tasks_tools.ensure_tasks_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            if error_payload is not None:
                out = tasks_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = tasks_tools.list_tasks(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    tasklist_id=tasklist_id,
                    max_results=max_results,
                    show_completed=show_completed,
                )
                out = tasks_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _tasks_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("tasks_list_tasks", ok, timer.latency_ms, err)


@mcp.tool(
    name="tasks_create_task",
    annotations={
        "title": "Create Google Task",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def tasks_create_task(
    title: str,
    notes: str = "",
    due: str = "",
    tasklist_id: str = "@default",
) -> str:
    """Create a task in Google Tasks.

    Args:
        title: Task title.
        notes: Optional notes.
        due: Optional due datetime (RFC 3339, e.g. 2026-07-20T00:00:00.000Z).
        tasklist_id: Task list id (default @default).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = tasks_tools.ensure_tasks_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            if error_payload is not None:
                out = tasks_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = tasks_tools.create_task(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    title=title,
                    notes=notes,
                    due=due,
                    tasklist_id=tasklist_id,
                )
                out = tasks_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _tasks_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("tasks_create_task", ok, timer.latency_ms, err)


@mcp.tool(
    name="tasks_update_task",
    annotations={
        "title": "Update Google Task",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def tasks_update_task(
    task_id: str,
    tasklist_id: str = "@default",
    title: str | None = None,
    notes: str | None = None,
    due: str | None = None,
    status: str | None = None,
) -> str:
    """Update a Google Task (title, notes, due, or status).

    To mark complete, pass status=completed. To reopen, pass status=needsAction.

    Args:
        task_id: Task id from list/create results.
        tasklist_id: Task list id (default @default).
        title: New title (optional).
        notes: New notes (optional).
        due: New due datetime RFC 3339, or empty string to clear (optional).
        status: needsAction or completed (optional).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            error_payload, conn = tasks_tools.ensure_tasks_ready(
                user_id=user_id,
                store=oauth_store,
                oauth=google_oauth,
                public_url=_public_url(),
            )
            if error_payload is not None:
                out = tasks_tools.to_json(error_payload)
                err = error_payload.get("error")
            else:
                assert oauth_store is not None and google_oauth is not None and conn
                result = tasks_tools.update_task(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    task_id=task_id,
                    tasklist_id=tasklist_id,
                    title=title,
                    notes=notes,
                    due=due,
                    status=status,
                )
                out = tasks_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _tasks_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("tasks_update_task", ok, timer.latency_ms, err)


@mcp.tool(
    name="tasks_delete_task",
    annotations={
        "title": "Delete Google Task",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def tasks_delete_task(
    task_id: str,
    tasklist_id: str = "@default",
    confirm: bool = False,
) -> str:
    """Delete a Google Task.

    Requires confirm=true after human approval. Without confirm, returns
    confirmation_required and does not delete. Typical flow: tasks_list_tasks
    to find ids, then delete with confirm=true.

    Args:
        task_id: Task id from list/create results.
        tasklist_id: Task list id (default @default).
        confirm: Must be true to actually delete.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            tid = (task_id or "").strip()
            if not tid:
                raise ToolArgumentError("task_id is required")
            if not confirm:
                out = tasks_tools.to_json(
                    tasks_tools.confirmation_required_payload(
                        task_id=tid,
                        tasklist_id=tasklist_id or "@default",
                    )
                )
                err = "confirmation_required"
            else:
                error_payload, conn = tasks_tools.ensure_tasks_ready(
                    user_id=user_id,
                    store=oauth_store,
                    oauth=google_oauth,
                    public_url=_public_url(),
                )
                if error_payload is not None:
                    out = tasks_tools.to_json(error_payload)
                    err = error_payload.get("error")
                else:
                    assert oauth_store is not None and google_oauth is not None and conn
                    result = tasks_tools.delete_task(
                        user_id=user_id,
                        store=oauth_store,
                        oauth=google_oauth,
                        task_id=tid,
                        tasklist_id=tasklist_id,
                        confirm=True,
                    )
                    out = tasks_tools.to_json(result)
        ok = True
        return out
    except (LookupError, PermissionError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _tasks_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("tasks_delete_task", ok, timer.latency_ms, err)


def _discord_error_payload(user_id: int, exc: Exception) -> str:
    connect_url = discord_tools.build_connect_url(
        discord_connect, public_url=_public_url(), user_id=user_id
    )
    if isinstance(exc, RuntimeError) and str(exc) == "not_configured":
        return discord_tools.to_json(discord_tools.not_configured_payload())
    return discord_tools.to_json(
        discord_tools.not_connected_payload(
            connect_url=connect_url,
            store_configured=oauth_store is not None,
            state_configured=bool(
                discord_connect is not None and discord_connect.is_configured()
            ),
        )
    )


@mcp.tool(
    name="discord_get_connect_url",
    annotations={
        "title": "Get Discord bot connect URL",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
def discord_get_connect_url() -> str:
    """Return the browser URL to register this student's Discord bot token.

    Student creates an Application + Bot in Discord Developer Portal, opens
    connect_url, pastes Application ID and Bot Token (never paste the token
    into chat), then uses the invite_url to add the bot to the classroom server.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            result = discord_tools.connection_status(
                user_id=user_id,
                store=oauth_store,
                state_svc=discord_connect,
                public_url=_public_url(),
            )
            out = discord_tools.to_json(result)
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("discord_get_connect_url", ok, timer.latency_ms, err)


@mcp.tool(
    name="discord_list_channels",
    annotations={
        "title": "List classroom Discord text channels",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def discord_list_channels() -> str:
    """List text channels in the classroom Discord server using the student's bot.

    Requires discord_get_connect_url flow and bot invite into DISCORD_GUILD_ID.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            result = discord_tools.list_channels(user_id=user_id, store=oauth_store)
            out = discord_tools.to_json(result)
            if result.get("error"):
                err = str(result["error"])
        ok = True
        return out
    except (LookupError, RuntimeError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _discord_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("discord_list_channels", ok, timer.latency_ms, err)


@mcp.tool(
    name="discord_read_messages",
    annotations={
        "title": "Read Discord channel messages",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
def discord_read_messages(channel_id: str, limit: int = 20) -> str:
    """Read recent messages from a classroom Discord text channel.

    Channel must belong to DISCORD_GUILD_ID. Enable Message Content Intent on
    the bot application if message text is empty.

    Args:
        channel_id: Channel id from discord_list_channels.
        limit: Max messages to return (1-100, default 20).
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            result = discord_tools.read_messages(
                user_id=user_id,
                store=oauth_store,
                channel_id=channel_id,
                limit=limit,
            )
            out = discord_tools.to_json(result)
            if result.get("error"):
                err = str(result["error"])
        ok = True
        return out
    except (LookupError, RuntimeError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _discord_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("discord_read_messages", ok, timer.latency_ms, err)


@mcp.tool(
    name="discord_send_message",
    annotations={
        "title": "Send Discord channel message",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
def discord_send_message(
    channel_id: str, content: str, confirm: bool = False
) -> str:
    """Send a message to a classroom Discord channel as the student's bot.

    Requires confirm=true after human approval. Without confirm, returns
    confirmation_required and does not send.

    Args:
        channel_id: Channel id from discord_list_channels.
        content: Message text to send.
        confirm: Must be true to actually send.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    out = ""
    try:
        with timer:
            user_id = _require_user_id()
            cid = (channel_id or "").strip()
            if not cid:
                raise ToolArgumentError("channel_id is required")
            if not confirm:
                out = discord_tools.to_json(
                    discord_tools.confirmation_required_payload(
                        channel_id=cid, content=content or ""
                    )
                )
                err = "confirmation_required"
            else:
                result = discord_tools.send_message(
                    user_id=user_id,
                    store=oauth_store,
                    channel_id=cid,
                    content=content,
                    confirm=True,
                )
                out = discord_tools.to_json(result)
                if result.get("error"):
                    err = str(result["error"])
        ok = True
        return out
    except (LookupError, RuntimeError) as exc:
        if not _is_benign_user_error(exc):
            err = type(exc).__name__
            _log_unexpected_failure(exc)
            raise
        user_id = _user_id() or 0
        out = _discord_error_payload(user_id, exc)
        err = type(exc).__name__
        ok = True
        return out
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("discord_send_message", ok, timer.latency_ms, err)


def _caller_api_key() -> str:
    """The bearer key the caller sent; the cloud tools pass it on to the router."""
    token = get_access_token()
    if token is None or not token.token:
        raise RuntimeError("authenticated api key missing")
    return token.token


async def _run_web_tool(
    tool_name: str, work: Callable[[str], Awaitable[dict[str, Any]]]
) -> str:
    """Run one web tool for the caller and record it; a router refusal is a failure."""
    timer = timed_tool()
    ok = False
    err: str | None = None
    try:
        with timer:
            result = await work(_caller_api_key())
        err = result.get("error")
        ok = err is None
        return to_json(result)
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record(tool_name, ok, timer.latency_ms, err)


@mcp.tool(
    name="web_search",
    annotations={
        "title": "Search the web",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def web_search(queries: list[str]) -> str:
    """Search the web and get titles, links, and short excerpts.

    Works only when the teacher has opened 網路搜尋與讀取 for the class. A refusal
    comes back as {"error", "message"}; pass the message on to the student.

    Args:
        queries: One to three search queries, each up to 1000 characters.
    """
    return await _run_web_tool(
        "web_search",
        lambda api_key: web_tools.search(router, api_key=api_key, queries=queries),
    )


@mcp.tool(
    name="web_fetch",
    annotations={
        "title": "Read web pages",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": True,
    },
)
async def web_fetch(urls: list[str], query: str | None = None) -> str:
    """Read the text of one to three web pages, for example pages that web_search found.

    Works only when the teacher has opened 網路搜尋與讀取 for the class. Each page
    comes back as {"url", "ok", "text", "truncated", "error"}: the text when ok is
    true, or the failure reason in error. truncated=true means the page was cut
    and text is missing. A refusal of the whole call comes back as
    {"error", "message"}; pass the message on to the student.

    Args:
        urls: One to three http:// or https:// addresses, each up to 2048 characters.
        query: Optional. What you look for (up to 1000 characters); each page then
            returns only the parts that match it best.
    """
    return await _run_web_tool(
        "web_fetch",
        lambda api_key: web_tools.fetch(
            router, api_key=api_key, urls=urls, query=query
        ),
    )


@mcp.tool(
    name="generate_image",
    annotations={
        "title": "Generate an image (optionally save it on the student's computer)",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": True,
    },
)
async def generate_image(
    prompt: str, save_to_device: bool = False, device: str | None = None
) -> ToolResult:
    """Generate one image from a text description and return the image.

    Uses the Image Generation Models that the teacher checked for the class.
    A refusal comes back as {"error", "message"}; pass the message on to the student.

    With save_to_device=true, the image is also sent to the student's computer
    (VansPod), which saves it under images/ in the Project Folder after the student
    approves. The answer then has a JSON text block: {"saved": true, "device",
    "path"} or {"saved": false, "error", "message"}. The image is returned either way.

    Args:
        prompt: What the image should show, up to 4000 characters.
        save_to_device: Also save the image on the student's computer.
        device: The computer name from local_status. Used only with save_to_device;
            may be omitted when exactly one computer is connected.
    """
    timer = timed_tool()
    ok = False
    err: str | None = None
    try:
        with timer:
            result = await image_tools.generate(
                router, api_key=_caller_api_key(), prompt=prompt
            )
        if isinstance(result, dict):
            err = result.get("error")
            refusal = TextContent(type="text", text=to_json(result))
            return ToolResult(content=[refusal])
        ok = True
        content: list[TextContent | ImageContent] = [
            TextContent(type="text", text=f"已產生圖片（模型：{result.model}）。"),
            ImageContent(
                type="image",
                data=base64.b64encode(result.data).decode("ascii"),
                mimeType=result.mime_type,
            ),
        ]
        if save_to_device:
            saved = await image_tools.save_to_device(
                device_relay, owner_from_claims(_claims()), result, device=device
            )
            content.append(TextContent(type="text", text=to_json(saved)))
        return ToolResult(content=content)
    except Exception as exc:
        err = type(exc).__name__
        _log_unexpected_failure(exc)
        raise
    finally:
        _record("generate_image", ok, timer.latency_ms, err)


async def mcp_oauth_metadata(_request: Request) -> JSONResponse:
    """RFC 9728 metadata for /mcp-oauth only; /mcp advertises nothing (ADR 0004)."""
    return JSONResponse(
        protected_resource_metadata(
            public_url=_public_url(),
            vcr_url=auth.key_check.vcr_url,
        )
    )


async def health(_request: Request) -> JSONResponse:
    mode = "key_check_with_dev_bypass" if auth.bypass_key else "key_check"
    return JSONResponse(
        {
            "ok": True,
            "service": "vans-mcp-server",
            "auth": mode,
            "public_url": os.environ.get("PUBLIC_URL", ""),
            "google_oauth_configured": bool(
                google_oauth is not None and google_oauth.is_configured()
            ),
            "database_configured": usage.database_url is not None,
            "oauth_store_configured": oauth_store is not None,
            "discord_guild_configured": discord_tools.guild_configured(),
            "discord_connect_configured": bool(
                discord_connect is not None and discord_connect.is_configured()
            ),
        }
    )


async def connect_google_start(request: Request) -> RedirectResponse | HTMLResponse:
    if google_oauth is None or not google_oauth.is_configured():
        return HTMLResponse(
            "<h1>Google OAuth not configured</h1>"
            "<p>Set GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, and SESSION_SECRET.</p>",
            status_code=503,
        )
    state = request.query_params.get("state") or ""
    user_id = google_oauth.verify_connect_state(state)
    if user_id is None:
        return HTMLResponse(
            "<h1>Invalid or expired connect link</h1>"
            "<p>Ask your agent for a new google_get_connect_url.</p>",
            status_code=400,
        )
    # Re-sign so callback state is fresh and still bound to the same user.
    fresh_state = google_oauth.create_connect_state(user_id)
    return RedirectResponse(google_oauth.authorize_url(fresh_state), status_code=302)


async def connect_google_callback(request: Request) -> HTMLResponse:
    if google_oauth is None or not google_oauth.is_configured():
        return HTMLResponse(
            "<h1>Google OAuth not configured</h1>",
            status_code=503,
        )
    if oauth_store is None:
        return HTMLResponse(
            "<h1>OAuth store not configured</h1>"
            "<p>VANS_MCP_DATABASE_URL and OAUTH_TOKEN_ENCRYPTION_KEY are required.</p>",
            status_code=503,
        )

    error = request.query_params.get("error")
    if error:
        return HTMLResponse(
            f"<h1>Google authorization failed</h1><p>{error}</p>",
            status_code=400,
        )

    state = request.query_params.get("state") or ""
    code = request.query_params.get("code") or ""
    user_id = google_oauth.verify_connect_state(state)
    if user_id is None:
        return HTMLResponse(
            "<h1>Invalid or expired state</h1>"
            "<p>Please request a new connect URL from your agent.</p>",
            status_code=400,
        )
    if not code:
        return HTMLResponse("<h1>Missing authorization code</h1>", status_code=400)

    try:
        bundle = google_oauth.exchange_code(code)
        if not bundle.refresh_token:
            # May happen if user previously authorized without offline; force re-consent.
            return HTMLResponse(
                "<h1>No refresh token returned</h1>"
                "<p>Revoke app access at "
                "<a href='https://myaccount.google.com/permissions'>Google Account permissions</a> "
                "and connect again.</p>",
                status_code=400,
            )
        oauth_store.upsert_google_tokens(user_id=user_id, bundle=bundle)
    except Exception as exc:
        if _is_invalid_grant(exc):
            logger.warning(
                "google connect callback invalid_grant user_id=%s", user_id
            )
            return HTMLResponse(
                "<h1>Failed to save Google connection</h1>"
                "<p>Check server logs and try again.</p>",
                status_code=500,
            )
        logger.exception("google connect callback failed user_id=%s", user_id)
        return HTMLResponse(
            "<h1>Failed to save Google connection</h1>"
            "<p>Check server logs and try again.</p>",
            status_code=500,
        )

    return HTMLResponse(
        """
        <html><body style="font-family: system-ui; max-width: 40rem; margin: 2rem auto;">
        <h1>Google Portal connected</h1>
        <p>You can close this tab and return to your agent.
        Calendar and Gmail tools can now use your Google account.</p>
        </body></html>
        """,
        status_code=200,
    )


async def connect_discord_start(request: Request) -> HTMLResponse:
    if discord_connect is None or not discord_connect.is_configured():
        return HTMLResponse(
            "<h1>Discord connect not configured</h1>"
            "<p>Set SESSION_SECRET on the server.</p>",
            status_code=503,
        )
    if not discord_tools.guild_configured():
        return HTMLResponse(
            "<h1>Classroom Discord not configured</h1>"
            "<p>Set DISCORD_GUILD_ID on the server.</p>",
            status_code=503,
        )
    if oauth_store is None:
        return HTMLResponse(
            "<h1>OAuth store not configured</h1>"
            "<p>VANS_MCP_DATABASE_URL and OAUTH_TOKEN_ENCRYPTION_KEY are required.</p>",
            status_code=503,
        )
    state = request.query_params.get("state") or ""
    user_id = discord_connect.verify_connect_state(state)
    if user_id is None:
        return HTMLResponse(
            "<h1>Invalid or expired connect link</h1>"
            "<p>Ask your agent for a new discord_get_connect_url.</p>",
            status_code=400,
        )
    # Re-sign so the form POST state is fresh and still bound to the same user.
    fresh_state = discord_connect.create_connect_state(user_id)
    guild_id = escape(discord_tools.classroom_guild_id() or "")
    safe_state = escape(fresh_state, quote=True)
    return HTMLResponse(
        f"""
        <html><body style="font-family: system-ui; max-width: 40rem; margin: 2rem auto;">
        <h1>Connect your Discord bot</h1>
        <p>Create an Application + Bot in the
        <a href="https://discord.com/developers/applications" target="_blank" rel="noopener">
        Discord Developer Portal</a>, then paste the values below.
        <strong>Never paste your Bot Token into chat.</strong></p>
        <p>Classroom guild id: <code>{guild_id}</code></p>
        <form method="post" action="/connect/discord/submit">
          <input type="hidden" name="state" value="{safe_state}" />
          <p>
            <label>Application ID<br/>
              <input name="application_id" required style="width:100%;" autocomplete="off" />
            </label>
          </p>
          <p>
            <label>Bot Token<br/>
              <input name="bot_token" type="password" required style="width:100%;" autocomplete="off" />
            </label>
          </p>
          <p><button type="submit">Save bot connection</button></p>
        </form>
        </body></html>
        """,
        status_code=200,
    )


async def connect_discord_submit(request: Request) -> HTMLResponse:
    if discord_connect is None or not discord_connect.is_configured():
        return HTMLResponse(
            "<h1>Discord connect not configured</h1>",
            status_code=503,
        )
    if not discord_tools.guild_configured():
        return HTMLResponse(
            "<h1>Classroom Discord not configured</h1>"
            "<p>Set DISCORD_GUILD_ID on the server.</p>",
            status_code=503,
        )
    if oauth_store is None:
        return HTMLResponse(
            "<h1>OAuth store not configured</h1>"
            "<p>VANS_MCP_DATABASE_URL and OAUTH_TOKEN_ENCRYPTION_KEY are required.</p>",
            status_code=503,
        )

    form = await request.form()
    state = str(form.get("state") or "")
    application_id = str(form.get("application_id") or "").strip()
    bot_token = str(form.get("bot_token") or "").strip()
    user_id = discord_connect.verify_connect_state(state)
    if user_id is None:
        return HTMLResponse(
            "<h1>Invalid or expired state</h1>"
            "<p>Please request a new connect URL from your agent.</p>",
            status_code=400,
        )
    if not application_id or not bot_token:
        return HTMLResponse(
            "<h1>Missing Application ID or Bot Token</h1>",
            status_code=400,
        )

    try:
        me = discord_tools.verify_bot_token(bot_token)
        bot_user_id = str(me.get("id") or "") or None
        oauth_store.upsert_discord_bot_token(
            user_id=user_id,
            bot_token=bot_token,
            application_id=application_id,
            bot_user_id=bot_user_id,
        )
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code if exc.response is not None else 0
        if status >= 500:
            logger.exception("discord connect submit failed user_id=%s", user_id)
            return HTMLResponse(
                "<h1>Discord 暫時有問題</h1>"
                "<p>請稍後再用新的連線連結試一次。</p>",
                status_code=502,
            )
        logger.warning("discord bot token verify failed user_id=%s", user_id)
        return HTMLResponse(
            "<h1>Invalid Bot Token</h1>"
            "<p>Discord rejected the token. Reset the token in the Developer Portal "
            "if needed, then try again with a fresh connect link.</p>",
            status_code=400,
        )
    except Exception:
        logger.exception("discord connect submit failed user_id=%s", user_id)
        return HTMLResponse(
            "<h1>Failed to save Discord bot connection</h1>"
            "<p>Check server logs and try again.</p>",
            status_code=500,
        )

    guild_id = discord_tools.classroom_guild_id() or ""
    invite_url = discord_tools.build_invite_url(
        application_id=application_id, guild_id=guild_id
    )
    safe_invite = escape(invite_url, quote=True)
    return HTMLResponse(
        f"""
        <html><body style="font-family: system-ui; max-width: 40rem; margin: 2rem auto;">
        <h1>Discord bot connected</h1>
        <p>Token saved. Next: add the bot to the classroom server:</p>
        <p><a href="{safe_invite}">Invite bot to classroom guild</a></p>
        <p>Then return to your agent and use discord_list_channels /
        discord_read_messages / discord_send_message.</p>
        <p>At course end, reset the Bot Token in the Developer Portal.</p>
        </body></html>
        """,
        status_code=200,
    )


# Local Tools go to the caller's own Device; the relay is in memory, so one machine (ADR 0005).
device_relay = DeviceRelay()
register_local_tools(
    mcp,
    device_relay,
    owner=lambda: owner_from_claims(_claims()),
    record=_record,
)


async def device_entry(websocket: WebSocket) -> None:
    """VansPod connects here as a Device (docs/device-relay-protocol.md)."""
    await device_relay.serve(websocket, auth.authenticate)


# Mount prefix /mcp is the public path; http_app path="/" avoids double-prefixing.
mcp_app = mcp.http_app(path="/")
for mw in reversed(api_key_http_middleware(auth)):
    # Starlette add_middleware: last added runs first on the request.
    mcp_app.add_middleware(mw.cls, *mw.args, **mw.kwargs)

app = Starlette(
    routes=[
        Route("/health", health, methods=["GET"]),
        Route("/privacy", legal.privacy, methods=["GET"]),
        Route("/terms", legal.terms, methods=["GET"]),
        WebSocketRoute("/device", device_entry),
        Route("/connect/google/start", connect_google_start, methods=["GET"]),
        Route("/connect/google/callback", connect_google_callback, methods=["GET"]),
        Route("/connect/discord/start", connect_discord_start, methods=["GET"]),
        Route("/connect/discord/submit", connect_discord_submit, methods=["POST"]),
        Route(
            protected_resource_metadata_path(),
            mcp_oauth_metadata,
            methods=["GET"],
        ),
        Mount("/mcp", app=mcp_app),
        # Same MCP app and same key check; only the 401 differs (ADR 0004).
        Mount(
            OAUTH_ENTRY_PATH,
            app=OAuthChallengeOn401(
                mcp_app,
                metadata_url=_public_url() + protected_resource_metadata_path(),
            ),
        ),
    ],
    lifespan=mcp_app.lifespan,
)
