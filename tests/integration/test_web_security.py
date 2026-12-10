"""Dashboard login, rate limits and security headers."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from poly_bot.bot import Bot
from poly_bot.web.api import create_app
from poly_bot.web.security import SlidingWindow
from tests.conftest import AUTH, FakeProvider
from tests.integration.test_bot_cycle import settings


def _basic(user: str, password: str) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


@pytest.fixture
def bot(tmp_path) -> Bot:
    return Bot(settings(tmp_path), provider=FakeProvider())


@contextmanager
def _client(bot: Bot, **kw) -> Iterator[TestClient]:
    with TestClient(create_app(bot), **kw) as client:
        yield client
        client.portal.call(bot._shutdown)  # close the DB on the client's event loop


def test_every_route_needs_login_except_health(bot):
    with _client(bot) as client:
        for path in ("/", "/api/status", "/api/portfolio", "/api/correlation", "/api/binance"):
            r = client.get(path)
            assert r.status_code == 401, path
            assert r.headers["WWW-Authenticate"].startswith("Basic")
        assert client.post("/api/cycle?dry_run=true").status_code == 401
        assert client.get("/health").status_code == 200
        robots = client.get("/robots.txt")
        assert robots.status_code == 200 and "Disallow: /" in robots.text
        assert client.get("/api/status", headers=_basic("admin", "wrong")).status_code == 401
        assert client.get("/api/status", headers=_basic("other", "test-password")).status_code == 401
        ok = client.get("/api/status", headers=AUTH)
        assert ok.status_code == 200
        assert ok.headers["X-Robots-Tag"] == "noindex, nofollow"
        assert ok.headers["X-Frame-Options"] == "DENY"
        assert client.get("/docs", headers=AUTH).status_code == 404
        assert client.get("/openapi.json", headers=AUTH).status_code == 404


def test_no_password_locks_the_dashboard(bot, monkeypatch):
    monkeypatch.delenv("DASHBOARD_PASSWORD")
    with _client(bot) as client:
        assert client.get("/", headers=AUTH).status_code == 503
        assert client.get("/api/status", headers=_basic("admin", "")).status_code == 503
        assert client.get("/health").status_code == 200


def test_repeated_wrong_passwords_get_429_per_ip(bot):
    with _client(bot) as client:
        bad = {**_basic("admin", "nope"), "X-Forwarded-For": "203.0.113.7"}
        for _ in range(10):
            assert client.get("/api/status", headers=bad).status_code == 401
        blocked = client.get("/api/status", headers={**AUTH, "X-Forwarded-For": "203.0.113.7"})
        assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 0
        # Another visitor (and the owner on another IP) is unaffected
        other = client.get("/api/status", headers={**AUTH, "X-Forwarded-For": "198.51.100.2"})
        assert other.status_code == 200


def test_cycle_endpoint_is_rate_limited(bot):
    with _client(bot, headers=AUTH) as client:
        for _ in range(3):
            assert client.post("/api/cycle?dry_run=true").status_code == 200
        r = client.post("/api/cycle?dry_run=true")
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
        assert "Límite" in r.json()["detail"]
        # settle shares the budget
        assert client.post("/api/settle").status_code == 429


def test_real_cycle_needs_admin_header_on_top_of_login(bot, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "s3cret")
    with _client(bot, headers=AUTH) as client:
        assert client.post("/api/cycle?dry_run=false").status_code == 401
        assert client.post("/api/cycle?dry_run=false",
                           headers={"X-Admin-Token": "nope"}).status_code == 401
        assert client.post("/api/settle").status_code == 401


def test_sliding_window():
    w = SlidingWindow(limit=2, window=10)
    assert w.retry_after(now=0) == 0
    w.hit(now=0)
    w.hit(now=1)
    assert w.retry_after(now=5) == pytest.approx(5)
    assert w.retry_after(now=10.5) == 0  # first hit expired
