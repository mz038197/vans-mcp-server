"""Gmail only sends mail (ADR 0006): the connect URL, the MCP tools and send."""

from __future__ import annotations

import asyncio
import base64
import email
import importlib
import json
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest

from vans_mcp_server.oauth.google import GoogleOAuthService

_GOOGLE = "https://www.googleapis.com/auth/"


def _oauth() -> GoogleOAuthService:
    return GoogleOAuthService(
        client_id="cid",
        client_secret="csecret",
        redirect_uri="http://127.0.0.1:8080/connect/google/callback",
        session_secret="session-secret-for-tests",
    )


def _requested_scopes(url: str) -> set[str]:
    return set(parse_qs(urlparse(url).query)["scope"][0].split())


# --- Seam 1: the Google connect authorize URL ------------------------------


def test_authorize_url_requests_send_and_no_restricted_gmail_scope():
    scopes = _requested_scopes(_oauth().authorize_url("abc"))
    assert f"{_GOOGLE}gmail.send" in scopes
    assert f"{_GOOGLE}calendar" in scopes
    assert f"{_GOOGLE}tasks" in scopes
    assert f"{_GOOGLE}gmail.readonly" not in scopes
    assert f"{_GOOGLE}gmail.compose" not in scopes
    assert f"{_GOOGLE}gmail.modify" not in scopes


# --- Seam 2: the MCP tools --------------------------------------------------

_REMOVED_GMAIL_TOOLS = {
    "gmail_search_messages",
    "gmail_summarize_thread",
    "gmail_create_draft",
    "gmail_list_labels",
    "gmail_modify_labels",
    "gmail_delete_label",
    "gmail_mark_read",
    "gmail_mark_unread",
    "gmail_trash_message",
}


@pytest.fixture
def app_module(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MCP_DEV_BYPASS_KEY", "vcr_sk_dev_local_only")
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    monkeypatch.delenv("VANS_MCP_DATABASE_URL", raising=False)
    import vans_mcp_server.app as module

    importlib.reload(module)
    monkeypatch.setattr(module, "_require_user_id", lambda: 1)
    monkeypatch.setattr(module, "_user_id", lambda: 1)
    return module


def test_the_only_gmail_tool_is_send_email(app_module):
    names = {tool.name for tool in asyncio.run(app_module.mcp.list_tools())}
    gmail_names = {name for name in names if name.startswith("gmail_")}
    assert gmail_names == {"gmail_send_email"}
    assert not names & _REMOVED_GMAIL_TOOLS


def _connect(app_module, scopes: str) -> MagicMock:
    """Connect user 1 to Google with a stored grant that holds these scopes."""
    store = MagicMock()
    store.is_connected.return_value = True
    store.get_granted_scopes.return_value = scopes
    store.get_valid_access_token.return_value = MagicMock(
        access_token="access", refresh_token="refresh", scopes=scopes
    )
    app_module.oauth_store = store
    app_module.google_oauth = _oauth()
    gmail_api = MagicMock()
    gmail_api.users.return_value.messages.return_value.send.return_value.execute.return_value = {
        "id": "m1",
        "threadId": "t1",
        "labelIds": ["SENT"],
    }
    return gmail_api


def _send(app_module, gmail_api: MagicMock, **kwargs) -> dict:
    with patch("vans_mcp_server.tools.gmail._gmail_service", return_value=gmail_api):
        out = app_module.gmail_send_email(
            to="friend@example.com", subject="會議時間", body="明天 10 點見", **kwargs
        )
    return json.loads(out)


def _sent_messages(gmail_api: MagicMock) -> list[email.message.Message]:
    calls = gmail_api.users.return_value.messages.return_value.send.call_args_list
    return [
        email.message_from_bytes(base64.urlsafe_b64decode(c.kwargs["body"]["raw"]))
        for c in calls
    ]


def test_a_grant_with_only_gmail_send_can_send(app_module):
    gmail_api = _connect(app_module, f"openid email {_GOOGLE}gmail.send")
    result = _send(app_module, gmail_api, confirm=True)
    assert result["sent"] is True
    assert result["id"] == "m1"
    [message] = _sent_messages(gmail_api)
    assert message["to"] == "friend@example.com"


@pytest.mark.parametrize(
    "scopes",
    [
        f"openid email {_GOOGLE}calendar {_GOOGLE}tasks",
        f"openid email {_GOOGLE}gmail.readonly {_GOOGLE}gmail.compose {_GOOGLE}gmail.modify",
    ],
    ids=["no-gmail", "old-compose-grant"],
)
def test_a_grant_without_gmail_send_gets_missing_scopes_and_sends_nothing(
    app_module, scopes
):
    gmail_api = _connect(app_module, scopes)
    result = _send(app_module, gmail_api, confirm=True)
    assert result["error"] == "missing_scopes"
    assert result["required_scopes"] == [f"{_GOOGLE}gmail.send"]
    assert result["connect_url"].startswith("http://127.0.0.1:8080/connect/google/start?state=")
    assert _sent_messages(gmail_api) == []


def test_without_confirm_nothing_is_sent(app_module):
    gmail_api = _connect(app_module, f"openid email {_GOOGLE}gmail.send")
    result = _send(app_module, gmail_api)
    assert result["error"] == "confirmation_required"
    assert result["sent"] is False
    assert result["to"] == "friend@example.com"
    assert result["subject"] == "會議時間"
    assert _sent_messages(gmail_api) == []
