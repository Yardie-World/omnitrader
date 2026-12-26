"""World News / OSIRIS integration tests.

Covers URL/HTML sanitisation, normalisation, TTL caching, stale-cache fallback,
partial-failure degradation, auth protection and the absence of raw upstream
HTML fields in API responses. Upstream HTTP is always mocked.
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app import middleware
from app.main import app
from app.services import osiris_news


@pytest.fixture(autouse=True)
def _clear_osiris_cache():
    osiris_news.clear_cache()
    yield
    osiris_news.clear_cache()


def _sample_payloads():
    now = "2026-12-23T11:50:01.000Z"
    return {
        "/api/news": {
            "news": [
                {
                    "id": "n1",
                    "title": "Low risk <b>headline</b>",
                    "description": "Talks continue\x00 in Geneva.",
                    "link": "https://t.me/example/1",
                    "published": "2026-12-23T10:00:00.000Z",
                    "source": "t.me/example",
                    "source_name": "Example News",
                    "lean": "Wire service",
                    "bloc": "western",
                    "flag": None,
                    "media": {"kind": "photo", "thumb": "https://cdn4.telesco.pe/file/abc.jpg"},
                    "views": 12,
                    "risk_score": 2,
                    "risk_keywords": ["talks"],
                    "alert_kind": "news",
                    "coords": [46.2, 6.15],
                    "place": {"label": "Geneva, Switzerland"},
                    "also_reported_by": [
                        {
                            "source_name": "Other",
                            "link": "https://t.me/other/9",
                            "published": "2026-12-23T10:05:00.000Z",
                            "bloc": "regional",
                        }
                    ],
                },
                {
                    "id": "n2",
                    "title": "High risk missile strike reported",
                    "description": "Air defences active.",
                    "link": "javascript:alert(1)",
                    "published": now,
                    "source": "t.me/example2",
                    "source_name": "Example Two",
                    "bloc": "regional",
                    "media": {"kind": "video", "thumb": "https://evil.example/track.png", "duration": "0:42"},
                    "risk_score": 9,
                    "risk_keywords": ["missile", "strike"],
                    "alert_kind": "rocket",
                },
            ],
            "total": 2,
            "sources": [
                {"handle": "example", "name": "Example News", "lean": "Wire service", "bloc": "western", "kind": "telegram", "count": 4, "latest": now},
            ],
            "timestamp": "2026-12-23T11:51:00.000Z",
        },
        "/api/gdelt": {
            "events": [
                {
                    "id": "gdacs-1",
                    "lat": "37.0",
                    "lng": "37.0",
                    "name": "Orange earthquake in Turkey",
                    "url": "https://www.gdacs.org/report.aspx?eventid=1",
                    "html": '<a href="https://www.gdacs.org/report.aspx?eventid=1">Details</a>',
                    "type": "earthquake",
                    "description": "Magnitude 5.8 event.",
                    "alert": "Orange",
                    "severity": "Magnitude 5.8M",
                    "population": "50 thousand",
                    "populationValue": "50000",
                    "country": "Turkey",
                    "eventName": "EQ-1",
                    "from": "19/12/2026",
                    "to": "23/12/2026",
                },
                {
                    "id": "gdacs-2",
                    "lat": "x",
                    "lng": "y",
                    "name": "Green wildfire in Brazil",
                    "url": "http://example.org/fire",
                    "type": "wildfire",
                    "alert": "Green",
                    "description": "Fire detected.",
                    "country": "Brazil",
                },
            ],
            "total": 2,
            "timestamp": "2026-12-23T11:48:00.000Z",
            "source": "GDACS RSS API",
        },
        "/api/conflicts": {
            "zones": [
                {
                    "id": "ukraine",
                    "label": "UKRAINE WAR",
                    "severity": "war",
                    "lat": "48.5",
                    "lng": "31.2",
                    "description": "Ongoing invasion.",
                    "sourceUrl": "https://liveuamap.com/",
                    "region": "ukraine",
                    "headlineCount": "2",
                    "headlines": [
                        {"title": "Strike hits grid", "url": "https://news.example/a", "source": "Example News"},
                        {"title": "Bad link", "url": "javascript:alert(1)", "source": "Example News"},
                    ],
                }
            ],
            "totalZones": 1,
            "totalHeadlines": 2,
            "activeWarzones": 1,
            "sources": ["Example News"],
            "timestamp": "2026-12-23T11:48:00.000Z",
        },
        "/api/live-news": {
            "feeds": [
                {
                    "id": "nbcnews",
                    "name": "NBC News NOW",
                    "city": "New York",
                    "country": "US",
                    "lat": 40.759,
                    "lng": -73.98,
                    "url": "https://www.youtube.com/channel/abc/live",
                    "embed_allowed": False,
                    "category": "mainstream",
                    "language": "en",
                }
            ],
            "total": 1,
            "categories": ["mainstream", "finance"],
            "timestamp": "2026-12-23T07:12:00.000Z",
        },
        "/api/country-risk": {
            "countries": [
                {"code": "PS", "base_risk": 90, "quake_magnitude": 0, "risk_score": 90, "risk_level": "CRITICAL", "tags": ["active_conflict"], "basis": "editorial"},
                {"code": "US", "base_risk": 20, "quake_magnitude": 0, "risk_score": 20, "risk_level": "LOW", "tags": [], "basis": "editorial"},
            ],
            "methodology": {
                "basis": "editorial",
                "summary": "Hand-assigned ordering, not a calibrated probability.",
                "baseline_reviewed": "2026-09-15",
                "countries_covered": 20,
                "observed_component": "USGS M4.5+ sum",
                "quakes_available": True,
            },
            "exchanges": [
                {"name": "NYSE", "country": "US", "open": False},
                {"name": "LSE", "country": "GB", "open": True},
            ],
            "timestamp": "2026-12-23T11:53:00.000Z",
        },
    }


def _fake_fetch_factory(fail_paths=()):
    payloads = _sample_payloads()
    calls = []

    async def fake_fetch(path, params=None):
        calls.append((path, params))
        if path in fail_paths:
            return None, "timeout"
        return payloads[path], "ok"

    return fake_fetch, calls


def test_url_and_media_sanitisation():
    assert osiris_news._safe_http_url("https://example.com/a") == "https://example.com/a"
    assert osiris_news._safe_http_url("http://example.com/a") == "http://example.com/a"
    for bad in (
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "ftp://example.com/file",
        "https://user:pass@example.com/",
        "",
        None,
        123,
    ):
        assert osiris_news._safe_http_url(bad) == ""
    assert osiris_news._safe_media_url("https://cdn4.telesco.pe/file/abc.jpg") == "https://cdn4.telesco.pe/file/abc.jpg"
    assert osiris_news._safe_media_url("http://cdn4.telesco.pe/file/abc.jpg") == ""
    assert osiris_news._safe_media_url("https://evil.example/track.png") == ""
    assert osiris_news._safe_media_url("https://cdn4.telesco.pe.evil.example/x.jpg") == ""


def test_news_normalisation_sorting_and_sanitisation():
    payload = osiris_news._normalize_news_payload(_sample_payloads()["/api/news"])
    assert payload is not None
    assert payload["available"] is True
    items = payload["items"]
    # Highest risk/newest first: the 9-risk rocket item leads.
    assert [item["risk_score"] for item in items] == [9, 2]
    low = items[1]
    assert "\x00" not in low["description"]
    assert low["media"]["thumb"] == "https://cdn4.telesco.pe/file/abc.jpg"
    assert low["place"] == "Geneva, Switzerland"
    assert low["coords"] == [46.2, 6.15]
    assert low["also_reported_by"][0]["link"] == "https://t.me/other/9"

    high = items[0]
    assert high["link"] == ""  # javascript: link stripped
    assert high["media"]["thumb"] == ""  # non-Telegram host stripped
    assert high["media"]["duration"] == "0:42"
    assert high["description"] != high["title"]
    summary = payload["summary"]
    assert summary["total"] == 2
    assert summary["sources"] == 1
    assert summary["high_risk"] == 1
    assert summary["with_media"] == 2
    assert summary["with_coords"] == 1
    assert summary["by_bloc"] == {"regional": 1, "western": 1}


def test_events_conflicts_broadcasts_risk_normalisation():
    payloads = _sample_payloads()

    events = osiris_news._normalize_events_payload(payloads["/api/gdelt"])
    assert events is not None
    assert events["summary"]["total"] == 2
    assert events["summary"]["orange_or_higher"] == 1
    assert events["items"][0]["type"] == "earthquake"  # orange alert sorts first
    assert events["items"][0]["alert"] == "orange"
    assert events["items"][0]["coords"] == [37.0, 37.0]
    # Raw upstream HTML is intentionally dropped.
    assert all("html" not in item for item in events["items"])
    assert events["upstream_source"] == "GDACS RSS API"
    assert events["items"][1]["coords"] is None  # invalid coordinates rejected

    conflicts = osiris_news._normalize_conflicts_payload(payloads["/api/conflicts"])
    assert conflicts is not None
    zone = conflicts["items"][0]
    assert conflicts["summary"]["active_warzones"] == 1
    assert len(zone["headlines"]) == 2
    assert zone["headlines"][1]["url"] == ""  # javascript: stripped
    assert zone["coords"] == [48.5, 31.2]

    broadcasts = osiris_news._normalize_broadcasts_payload(payloads["/api/live-news"])
    assert broadcasts is not None
    assert broadcasts["summary"]["total"] == 1
    assert broadcasts["summary"]["by_category"] == {"mainstream": 1}
    assert broadcasts["categories"] == ["mainstream", "finance"]

    risk = osiris_news._normalize_risk_payload(payloads["/api/country-risk"])
    assert risk is not None
    assert [c["code"] for c in risk["items"]] == ["PS", "US"]
    assert risk["open_exchanges"] == 1
    assert risk["total_exchanges"] == 2
    assert risk["methodology"]["basis"] == "editorial"


def test_cache_ttl_and_stale_fallback(monkeypatch):
    fake_fetch, calls = _fake_fetch_factory()
    monkeypatch.setattr(osiris_news, "_fetch_json", fake_fetch)

    first = asyncio.run(osiris_news.get_news_feed())
    second = asyncio.run(osiris_news.get_news_feed())
    assert first["available"] is True
    assert second["available"] is True
    assert len([c for c in calls if c[0] == "/api/news"]) == 1  # second call served from cache

    # Expire the cache entry and make upstream fail: last good copy is served stale.
    async def failing_fetch(path, params=None):
        return None, "timeout"

    monkeypatch.setattr(osiris_news, "_fetch_json", failing_fetch)
    expires, payload = osiris_news._CACHE["news"]
    osiris_news._CACHE["news"] = (0.0, payload)
    stale = asyncio.run(osiris_news.get_news_feed())
    assert stale["available"] is True
    assert stale["stale"] is True
    assert stale["status"] == "stale"
    assert stale["items"][0]["risk_score"] == 9
    assert "timeout" in stale["error"]

    # With no cached copy at all, the section degrades cleanly.
    osiris_news.clear_cache()
    unavailable = asyncio.run(osiris_news.get_news_feed())
    assert unavailable["available"] is False
    assert unavailable["items"] == []
    assert unavailable["error"]


def test_overview_degrades_when_one_section_fails(monkeypatch):
    fake_fetch, _calls = _fake_fetch_factory(fail_paths={"/api/conflicts"})
    monkeypatch.setattr(osiris_news, "_fetch_json", fake_fetch)

    overview = asyncio.run(osiris_news.get_overview())
    assert overview["available"] is True
    assert overview["news"]["available"] is True
    assert overview["events"]["available"] is True
    assert overview["conflicts"]["available"] is False
    assert overview["conflicts"]["items"] == []
    assert overview["broadcasts"]["available"] is True
    assert overview["country_risk"]["available"] is True
    assert overview["attribution"]["url"] == "https://osirisai.live"


def _register(client: TestClient, username: str) -> dict:
    client.post(
        "/api/auth/register",
        json={"username": username, "email": f"{username}@example.com", "password": "Secret12345"},
    )
    response = client.post("/api/auth/login", json={"username": username, "password": "Secret12345"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_world_news_api_requires_auth_and_returns_sanitised_overview(monkeypatch):
    fake_fetch, _calls = _fake_fetch_factory()
    monkeypatch.setattr(osiris_news, "_fetch_json", fake_fetch)

    with TestClient(app) as client:
        for path in ("/api/world-news/overview", "/api/world-news/news", "/api/world-news/events"):
            assert client.get(path).status_code in (401, 403)
        auth = _register(client, "worldnewsuser")
        overview = client.get("/api/world-news/overview", headers=auth)
        assert overview.status_code == 200, overview.text
        body = overview.json()
        assert body["available"] is True
        assert body["news"]["summary"]["total"] == 2
        assert body["events"]["summary"]["total"] == 2
        assert body["conflicts"]["summary"]["total"] == 1
        assert body["broadcasts"]["summary"]["total"] == 1
        assert body["country_risk"]["items"][0]["code"] == "PS"
        # Raw upstream HTML and javascript: links never reach the browser.
        assert "<a href=" not in overview.text
        assert "javascript:alert" not in overview.text
        assert '"html"' not in overview.text

        for path in ("news", "events", "conflicts", "broadcasts", "country-risk"):
            resp = client.get(f"/api/world-news/{path}", headers=auth)
            assert resp.status_code == 200, (path, resp.text)


def test_csp_allows_only_expected_media_hosts():
    assert "img-src 'self' data:" in middleware.CSP_POLICY
    assert "https://*.telesco.pe" in middleware.CSP_POLICY
    assert "connect-src 'self' ws: wss:" in middleware.CSP_POLICY


def test_cached_section_single_flight(monkeypatch):
    calls = 0
    payloads = _sample_payloads()

    async def slow_fetch(path, params=None):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return payloads[path], "ok"

    monkeypatch.setattr(osiris_news, "_fetch_json", slow_fetch)

    async def run():
        return await asyncio.gather(*(osiris_news.get_news_feed() for _ in range(8)))

    results = asyncio.run(run())
    assert calls == 1
    assert all(r["available"] is True and r["stale"] is False for r in results)


def test_failed_section_negative_cache_cooldown(monkeypatch):
    calls = 0

    async def failing_fetch(path, params=None):
        nonlocal calls
        calls += 1
        return None, "timeout"

    monkeypatch.setattr(osiris_news, "_fetch_json", failing_fetch)

    first = asyncio.run(osiris_news.get_news_feed())
    second = asyncio.run(osiris_news.get_news_feed())
    assert first["available"] is False
    assert second["available"] is False
    assert second["status"] == "timeout"
    assert calls == 1  # cooldown prevents retrying upstream on every request


def test_stale_copy_served_during_failure_cooldown_then_recovers(monkeypatch):
    fake_fetch, calls = _fake_fetch_factory()
    monkeypatch.setattr(osiris_news, "_fetch_json", fake_fetch)
    first = asyncio.run(osiris_news.get_news_feed())
    assert first["available"] is True

    failing_calls = 0

    async def failing_fetch(path, params=None):
        nonlocal failing_calls
        failing_calls += 1
        return None, "timeout"

    monkeypatch.setattr(osiris_news, "_fetch_json", failing_fetch)
    expires, payload = osiris_news._CACHE["news"]
    osiris_news._CACHE["news"] = (0.0, payload)

    stale1 = asyncio.run(osiris_news.get_news_feed())
    stale2 = asyncio.run(osiris_news.get_news_feed())
    assert stale1["stale"] is True and stale2["stale"] is True
    assert "timeout" in stale1["error"]
    assert failing_calls == 1

    # Cooldown expires -> next call tries upstream again and recovers.
    osiris_news._FAILURES["news"] = (0.0, "timeout")
    monkeypatch.setattr(osiris_news, "_fetch_json", fake_fetch)
    fresh = asyncio.run(osiris_news.get_news_feed())
    assert fresh["available"] is True and fresh["stale"] is False
    assert len([c for c in calls if c[0] == "/api/news"]) == 2


def test_fetch_json_rejects_oversized_response(monkeypatch):
    class _FakeResponse:
        status_code = 200
        headers: dict = {}

        async def aiter_bytes(self):
            yield b"x" * (osiris_news.OSIRIS_MAX_RESPONSE_BYTES + 1)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def stream(self, *args, **kwargs):
            return _FakeResponse()

    monkeypatch.setattr(osiris_news.httpx, "AsyncClient", _FakeClient)
    data, status = asyncio.run(osiris_news._fetch_json("/api/news"))
    assert data is None
    assert status == "too_large"
