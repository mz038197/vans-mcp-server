from __future__ import annotations

import importlib

import pytest
from starlette.testclient import TestClient


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MCP_DEV_BYPASS_KEY", "vcr_sk_dev_local_only")
    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    monkeypatch.delenv("VANS_MCP_DATABASE_URL", raising=False)
    import vans_mcp_server.app as app_module

    importlib.reload(app_module)
    with TestClient(app_module.app) as c:
        yield c


def test_privacy_page_is_public_html(client):
    res = client.get("/privacy")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")


def test_privacy_page_states_google_limited_use(client):
    body = client.get("/privacy").text
    assert "Google API Services User Data Policy" in body
    assert "Limited Use requirements" in body
    assert "https://developers.google.com/terms/api-services-user-data-policy" in body


def test_terms_page_is_public_html_and_links_to_privacy(client):
    res = client.get("/terms")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert 'href="/privacy"' in res.text


def test_privacy_page_says_gmail_only_sends_mail(client):
    body = client.get("/privacy").text
    assert "寄信" in body
    for claim in ("搜尋和讀取郵件", "讀取郵件", "草稿", "標籤", "已讀", "垃圾桶"):
        assert claim not in body
    assert "Limited Use requirements" in body


def test_homepage_names_the_app_and_links_to_privacy_and_terms(client):
    res = client.get("/")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert "Vans MCP Server" in res.text
    assert 'href="/privacy"' in res.text
    assert 'href="/terms"' in res.text
