"""Regression tests for the final security hardening pass."""
import asyncio

from app.services import news_context


def test_safe_http_url_allows_only_absolute_http_and_https():
    assert news_context._safe_http_url("https://example.com/news?a=1") == "https://example.com/news?a=1"
    assert news_context._safe_http_url("http://example.com/path") == "http://example.com/path"
    bad_values = [
        "javascript:alert(1)",
        "JavaScript:alert(document.cookie)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "//evil.example/x",
        "/relative/path",
        "ftp://example.com/file",
        "",
        None,
        "https://example.com/a b",
        "https://example.com/\nnext",
        "https://example.com/" + "a" * 400,
        "file:///etc/passwd",
    ]
    for bad in bad_values:
        assert news_context._safe_http_url(bad) == "", f"unsafe URL accepted: {bad!r}"


def test_news_brief_drops_unsafe_headline_urls_and_keeps_https(monkeypatch):
    news_context.clear_cache()

    async def fake_headlines(kind, category):  # noqa: ARG001
        return (
            [
                {
                    "headline": "Gold rallies on safe-haven demand",
                    "url": "javascript:alert(1)",
                    "source": "Feed",
                    "datetime": 1798570000,
                    "summary": "gold prices rise",
                },
                {
                    "headline": "Gold ETF inflows climb",
                    "url": "https://example.com/gold-etf",
                    "source": "Feed",
                    "datetime": 1798570100,
                    "summary": "gold demand",
                },
            ],
            "ok",
        )

    class FakePipeline:
        def analyze_batch(self, texts):
            return {
                "average_compound": 0.4,
                "sentiment": "bullish",
                "details": [{"label": "positive", "compound": 0.4} for _ in texts],
            }

    monkeypatch.setattr(news_context, "_finnhub_headlines", fake_headlines)
    monkeypatch.setattr("app.services.finbert_pipeline.get_pipeline", lambda: FakePipeline())
    try:
        out = asyncio.run(news_context.get_news_brief("XAUUSD", "forex"))
        assert out["available"] is True
        assert len(out["headlines"]) == 2
        assert out["headlines"][0]["url"] == ""
        assert out["headlines"][1]["url"] == "https://example.com/gold-etf"
    finally:
        news_context.clear_cache()
