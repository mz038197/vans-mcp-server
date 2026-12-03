"""Gmail tool: send mail only (ADR 0006)."""

from __future__ import annotations

import base64
import json
from email.mime.text import MIMEText
from typing import Any

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from vans_mcp_server.errors import ToolArgumentError
from vans_mcp_server.oauth.google import (
    GMAIL_SEND_SCOPE,
    GOOGLE_PORTAL_SCOPES,
    GoogleOAuthService,
    scopes_include,
)
from vans_mcp_server.oauth.store import OAuthConnectionStore
from vans_mcp_server.tools import calendar as calendar_tools

# Send needs gmail.send only. gmail.compose is not a fallback (ADR 0006).
GMAIL_SEND_SCOPES = (GMAIL_SEND_SCOPE,)


def to_json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def missing_scopes_payload(
    *,
    connect_url: str | None,
    granted: str | None,
) -> dict[str, Any]:
    return {
        "error": "missing_scopes",
        "message": (
            "Google is connected but the gmail.send scope is missing. "
            "Open connect_url and re-authorize to grant gmail.send."
        ),
        "required_scopes": list(GMAIL_SEND_SCOPES),
        "granted_scopes": granted,
        "connect_url": connect_url,
    }


def confirmation_required_payload(*, to: str, subject: str) -> dict[str, Any]:
    return {
        "error": "confirmation_required",
        "message": (
            "Refusing to send email without confirm=true. "
            "Ask the human to confirm, then call again with confirm=true."
        ),
        "action": "send",
        "to": to,
        "subject": subject,
        "sent": False,
    }


def _credentials(
    access_token: str, refresh_token: str | None, oauth: GoogleOAuthService
) -> Credentials:
    return Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=oauth.client_id,
        client_secret=oauth.client_secret,
        scopes=list(GOOGLE_PORTAL_SCOPES),
    )


def _gmail_service(creds: Credentials):
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _build_raw_message(*, to: str, subject: str, body: str) -> str:
    message = MIMEText(body or "", _charset="utf-8")
    message["to"] = to.strip()
    message["subject"] = (subject or "").strip()
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    return raw


def ensure_gmail_ready(
    *,
    user_id: int,
    store: OAuthConnectionStore | None,
    oauth: GoogleOAuthService | None,
    public_url: str,
) -> tuple[dict[str, Any] | None, Any]:
    """Return (error_payload, connection) — connection is StoredGoogleConnection when OK."""
    oauth_ok = oauth is not None and oauth.is_configured()
    connect_url = calendar_tools.build_connect_url(
        oauth, public_url=public_url, user_id=user_id
    )
    if store is None or not oauth_ok:
        return (
            calendar_tools.not_connected_payload(
                connect_url=connect_url, oauth_configured=oauth_ok
            ),
            None,
        )
    if not store.is_connected(user_id):
        return (
            calendar_tools.not_connected_payload(
                connect_url=connect_url, oauth_configured=True
            ),
            None,
        )
    conn = store.get_valid_access_token(user_id)
    if conn is None:
        return (
            calendar_tools.not_connected_payload(
                connect_url=connect_url, oauth_configured=True
            ),
            None,
        )
    if not scopes_include(conn.scopes, GMAIL_SEND_SCOPES):
        return (
            missing_scopes_payload(connect_url=connect_url, granted=conn.scopes),
            None,
        )
    return None, conn


def send_email(
    *,
    user_id: int,
    store: OAuthConnectionStore | None,
    oauth: GoogleOAuthService | None,
    public_url: str,
    to: str,
    subject: str,
    body: str = "",
    confirm: bool = False,
) -> dict[str, Any]:
    """Send one mail, or return an error payload.

    The order of checks: confirm, then the Google connection and the
    gmail.send scope, then the recipient.
    """
    if not confirm:
        return confirmation_required_payload(to=to, subject=subject)
    error_payload, conn = ensure_gmail_ready(
        user_id=user_id, store=store, oauth=oauth, public_url=public_url
    )
    if error_payload is not None:
        return error_payload
    assert oauth is not None
    if not (to or "").strip():
        raise ToolArgumentError("to is required")

    creds = _credentials(conn.access_token, conn.refresh_token, oauth)
    service = _gmail_service(creds)
    raw = _build_raw_message(to=to, subject=subject, body=body)
    sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()
    return {
        "sent": True,
        "id": sent.get("id"),
        "threadId": sent.get("threadId"),
        "labelIds": sent.get("labelIds"),
        "to": to,
        "subject": subject,
        "source": "gmail",
    }
