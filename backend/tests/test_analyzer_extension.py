"""Static safety/structure checks for the Floating AI Analyzer extension."""
from __future__ import annotations

import json
import re
from pathlib import Path

EXT = Path(__file__).resolve().parents[2] / "extension"
DOCS = Path(__file__).resolve().parents[2] / "docs"
FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def _js_files():
    return sorted(p for p in EXT.rglob("*.js") if "node_modules" not in p.parts)


def test_manifest_is_valid_mv3_with_minimal_permissions():
    manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["name"] and manifest["version"]
    # Least privilege: only storage + activeTab + scripting (for on-demand
    # re-attach of content scripts after extension reload/install), no
    # tabs/cookies/webRequest/proxy.
    assert set(manifest["permissions"]) == {"storage", "activeTab", "scripting"}
    # Required host permission is only the local default backend.
    assert manifest["host_permissions"] == [
        "http://127.0.0.1:8000/*",
        "http://localhost:8000/*",
    ]
    assert set(manifest["optional_host_permissions"]) == {"http://*/*", "https://*/*"}
    assert manifest["background"] == {"service_worker": "background.js"}
    popup = manifest["action"]["default_popup"]
    assert popup == "popup.html" and (EXT / popup).is_file()
    # Icons are present and are real PNG files.
    for size in ("16", "32", "48", "128"):
        icon = manifest["icons"][size]
        assert manifest["action"]["default_icon"][size] == icon
        data = (EXT / icon).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(data) > 100
    # Manifest copy describes host-page analysis, not a backend feed.
    desc = manifest["description"]
    assert "host chart page" in desc.lower()
    assert "never substitutes" in desc.lower()
    # Content scripts: three top-frame entries on http/https only: the
    # MAIN-world host bridge at document_start, the isolated UI bundle, and the
    # isolated live-mirror relay for the app `/mirror` tab.
    scripts = manifest["content_scripts"]
    assert len(scripts) == 3
    for cs in scripts:
        assert cs["matches"] == ["http://*/*", "https://*/*"]
        assert cs["all_frames"] is False
        for rel in cs["js"]:
            assert (EXT / rel).is_file(), rel
    bridge, ui, mirror = scripts
    assert bridge["js"] == ["content/hostbridge.js"]
    assert bridge["run_at"] == "document_start"
    assert bridge["world"] == "MAIN"
    assert ui["run_at"] == "document_idle"
    assert ui.get("world", "ISOLATED") == "ISOLATED"
    assert ui["js"] == [
        "content/format.js",
        "content/styles.js",
        "content/detect.js",
        "content/panel.js",
        "content/main.js",
    ]
    assert mirror["js"] == ["content/mirror.js"]
    assert mirror["run_at"] == "document_idle"
    assert mirror.get("world", "ISOLATED") == "ISOLATED"


def test_referenced_scripts_exist_and_js_has_no_dangerous_dom_sinks():
    assert (EXT / "background.js").is_file()
    forbidden = [
        "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
        "eval(", "new Function", "setTimeout(\"", "setTimeout('",
    ]
    files = _js_files()
    assert len(files) >= 8
    for path in files:
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            assert needle not in text, f"{path.name} contains forbidden sink {needle!r}"
        # No inline event handler attributes being assigned by script.
        assert not re.search(r"setAttribute\(\s*['\"]on[a-z]+", text, re.I), path.name
    # The MAIN-world bridge must not touch extension APIs or the DOM.
    bridge = (EXT / "content" / "hostbridge.js").read_text(encoding="utf-8")
    assert "chrome." not in bridge
    assert "document." not in bridge


def test_auth_token_is_handled_only_by_background_worker():
    background = (EXT / "background.js").read_text(encoding="utf-8")
    popup = (EXT / "popup.js").read_text(encoding="utf-8")
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    # Token storage is session storage (trusted contexts only), not local.
    assert "chrome.storage.session" in background
    assert "[STORAGE_AUTH]: { token" in background
    # Password is only sent from the popup in the login message and cleared.
    assert "els.password.value = ''" in popup
    assert "type: 'ot:login'" in popup
    # Content scripts (incl. the MAIN-world bridge) and popup never read the
    # auth store or auth header.
    for path in [p for p in _js_files() if p.name != "background.js"]:
        text = path.read_text(encoding="utf-8")
        assert "ot_auth" not in text, path.name
        assert "access_token" not in text, path.name
        assert "Authorization" not in text, path.name
        assert "chrome.storage.session" not in text, path.name
    bridge = (EXT / "content" / "hostbridge.js").read_text(encoding="utf-8")
    assert "chrome." not in bridge
    assert "ot_auth" not in html and "access_token" not in html
    # The popup never sends the password anywhere except the login message.
    assert popup.count("password") >= 3
    assert "Authorization" in background


def test_background_worker_only_calls_read_only_host_analyzer_endpoints():
    background = (EXT / "background.js").read_text(encoding="utf-8")
    endpoints = set(re.findall(r"['\"](/api/[a-zA-Z0-9_/\-]+)", background))
    assert endpoints == {
        "/api/auth/login",
        "/api/health",
        "/api/analyzer/host-analyze",
        "/api/analyzer/status",
    }, endpoints
    # The backend-feed analyzer endpoint is never called by the extension.
    assert "/api/analyzer/analyze" not in background
    # No trading / execution / order / transfer endpoints anywhere in the extension.
    banned = ("/api/execution", "/api/orders", "/api/portfolio", "/api/desk", "/withdraw", "/transfer")
    for path in _js_files() + [EXT / "popup.html", EXT / "manifest.json"]:
        text = path.read_text(encoding="utf-8")
        for needle in banned:
            assert needle not in text, f"{path.name} references {needle}"
    # Only the login and host-analyze calls are POSTs.
    assert background.count("method: 'POST'") == 2
    assert "/api/analyzer/host-analyze" in background
    assert "handleHostAnalyze" in background  # handler for ot:hostAnalyze
    assert "case 'ot:hostAnalyze':" in background
    # No backend-feed analyzer message or fallback anywhere in JS.
    for path in _js_files():
        text = path.read_text(encoding="utf-8")
        assert "ot:analyze" not in text, path.name
        assert "/api/analyzer/analyze" not in text, path.name
    # Host response sanity check and payload size cap mirror the backend.
    assert "data.feed_source !== 'host_page'" in background
    assert "data.backend_market_data_used !== false" in background
    assert "MAX_HOST_BODY_BYTES = 1500000" in background


def test_host_bridge_and_controller_use_host_feed_only():
    main = (EXT / "content" / "main.js").read_text(encoding="utf-8")
    bridge = (EXT / "content" / "hostbridge.js").read_text(encoding="utf-8")
    panel = (EXT / "content" / "panel.js").read_text(encoding="utf-8")
    fmt = (EXT / "content" / "format.js").read_text(encoding="utf-8")
    detect = (EXT / "content" / "detect.js").read_text(encoding="utf-8")

    # Controller: requests the bridge snapshot, validates it, sends host-only
    # analysis, and reports a missing host feed explicitly.
    assert "__otHostBridge" in main
    assert "type: 'ot:hostAnalyze'" in main
    assert "Host feed missing for " in main
    assert "the host page chart is showing " in main
    assert "no live quote or chart bars were captured from the host page" in main
    assert "via: 'dom'" in main and "DOM displayed text" in main
    assert "backend_market_data_used === false" in main
    assert "MAX_HOST_SNAPSHOT_BYTES" in main
    assert "op: 'snapshot'" in main
    assert "pageMatchesSymbol()" in main

    # MAIN-world bridge: hooks page sockets/requests, answers snapshots, and
    # understands TradingView's framed protocol plus generic JSON bars.
    assert "__otHostBridge" in bridge
    assert "__otHostFeedBridgeV1" in bridge
    assert "~m~" in bridge
    assert "WebSocket" in bridge and "XMLHttpRequest" in bridge and "fetch" in bridge
    assert "postMessage" in bridge
    assert "quote_add_symbols" in bridge and "create_series" in bridge
    assert "timescale_update" in bridge and "symbol_resolved" in bridge
    # Live feed event emitter for the mirror (strictly live updates, no snapshot).
    assert "__otHostBridge: 'live'" in bridge
    assert "emitLiveQuote" in bridge and "emitLiveBars" in bridge
    assert "create_study" in bridge and "tvRegisterSeries" in bridge
    assert "__otHostFeedBridgeLive" in bridge
    # Unlabelled host payloads (HeatCharting-style) get the page-URL symbol
    # fallback so they are attributed and streamed to the mirror live.
    assert "pageFallbackSymbol" in bridge
    # HeatCharting chart URLs are /chart/CF:XAUUSD (exchange prefix + colon);
    # the adapter must capture the colon and normalize to XAUUSD, not "CF".
    detect = (EXT / "content" / "detect.js").read_text(encoding="utf-8")
    heat = detect[detect.index("id: 'heatcharting'"):detect.index("id: 'omnitrader'")]
    assert "A-Za-z0-9._:\\/%\\-" in heat or "A-Za-z0-9._:" in heat
    # Live DOM price fallback for host streams the bridge cannot read (strictly
    # live page-price changes, ignored by background while real bridge events flow).
    main = (EXT / "content" / "main.js").read_text(encoding="utf-8")
    assert "publishDomLive" in main and "type: 'ot:mirrorDomTick'" in main
    assert "domLiveTimer = setInterval(publishDomLive" in main
    assert "pagePriceFromTitle" in main and "titlePrice" in main
    assert "ot:mirrorSampleNow" in main
    bg = (EXT / "background.js").read_text(encoding="utf-8")
    assert "handleMirrorDomTick" in bg and "case 'ot:mirrorDomTick':" in bg
    assert "liveNormSymbol" in bg and "hasDomSource" in bg
    assert "nudgeMirrorDomSampling" in bg and "ot:mirrorSampleNow" in bg
    # HeatCharting /chart/CF:XAUUSD path detection + recovery auto-reload.
    popup = (EXT / "popup.js").read_text(encoding="utf-8")
    assert "probeHostBridge" in popup and "chrome.tabs.reload" in popup
    assert "bridge.v1 && !bridge.live" in popup

    # Panel wording: host feed source + provenance, derived/missing labels.
    assert "Host chart page feed only" in panel
    assert "OmniTrader market feed not used" in panel
    assert "not on page" in panel
    assert "vs captured feed" in panel
    assert "unverified" in panel
    assert "tick age n/a" in panel
    assert "host_page: 'Host chart page'" in fmt
    assert "heatcharting" in detect


def test_live_mirror_relay_streams_only_live_host_feed():
    background = (EXT / "background.js").read_text(encoding="utf-8")
    mirror = (EXT / "content" / "mirror.js").read_text(encoding="utf-8")
    bridge = (EXT / "content" / "hostbridge.js").read_text(encoding="utf-8")
    panel = (EXT / "content" / "panel.js").read_text(encoding="utf-8")
    app = (FRONTEND / "src" / "App.tsx").read_text(encoding="utf-8")
    routes = (FRONTEND / "src" / "routes.tsx").read_text(encoding="utf-8")
    sidebar = (FRONTEND / "src" / "components" / "layout" / "Sidebar.tsx").read_text(encoding="utf-8")
    page_path = FRONTEND / "src" / "pages" / "ExtensionMirrorPage.tsx"
    assert page_path.is_file()
    page = page_path.read_text(encoding="utf-8")

    # Background hub: source ports receive live batches, viewer ports receive
    # the live stream; client tabs are cleaned up when closed.
    for needle in (
        "ot-mirror-source", "ot-mirror-viewer", "chrome.runtime.onConnect",
        "handleLiveBatch", "liveStreamPayload", "broadcastLiveStream",
        "chrome.tabs.onRemoved", "MAX_LIVE_TICKS",
    ):
        assert needle in background, needle
    assert "__otMirrorRelay: 'stream'" in background
    assert "omnitrader.ai" not in background  # no backend feed host hardcoded

    # Relay content script connects ports and forwards live batches / stream.
    for needle in (
        "chrome.runtime.connect", "ot-mirror-source", "ot-mirror-viewer",
        "__otHostBridge", "'live'", "__otMirror", "'stream'", "postMessage",
    ):
        assert needle in mirror, needle
    # It never touches the auth store or backend endpoints.
    assert "ot_auth" not in mirror and "access_token" not in mirror
    assert "Authorization" not in mirror and "chrome.storage" not in mirror
    assert "/api/" not in mirror

    # Host bridge emits live quote/bar events for the chart symbol only.
    assert "emitLiveQuote(sym, q)" in bridge
    assert "emitLiveBars(sym, finalTf" in bridge
    assert "sym !== store.chart.symbol" in bridge
    assert "W.postMessage(Object.assign({ __otHostBridge: 'live'" in bridge
    # Panel offers a direct link to the live mirror tab.
    assert "otOpenMirror" in panel and "/mirror" in panel

    # New app tab: routed, in nav, strictly live feed UI with no backend fetch.
    assert "ExtensionMirrorPage" in app and 'path="/mirror"' in app
    assert "ExtensionMirrorPage" in routes and 'path="/mirror"' in routes
    assert "to: '/mirror'" in sidebar
    for needle in (
        "Extension Live Mirror", "LIVE STREAM", "__otMirror", "'subscribe'",
        "mirror-price", "mirror-ticks", "mirror-latest-bars", "mirror-live-status",
        "OmniTrader's backend market data is", "not used on this page",
    ):
        assert needle in page.replace("&apos;", "'"), needle
    # Strictly live feed: the mirror page never calls the backend or displays
    # snapshot/analysis data.
    assert "fetch(" not in page
    assert "/api/" not in page
    assert "lib/api" not in page
    assert "host-analyze" not in page
    assert "paper_plan" not in page


def test_popup_recovers_orphaned_content_scripts_with_active_tab_injection():
    popup = (EXT / "popup.js").read_text(encoding="utf-8")
    manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    panel = (EXT / "content" / "panel.js").read_text(encoding="utf-8")
    assert "scripting" in manifest["permissions"]
    # Real lastError detail is captured (no longer blindly claiming every
    # failure means the page forbids extensions).
    assert "lastError.message" in popup
    assert "Receiving end does not exist" in popup
    # Active-tab recovery: remove stale roots, inject bridge only when absent
    # (MAIN world), then inject the isolated UI bundle in dependency order.
    for needle in (
        "chrome.scripting.executeScript",
        "injectContentScripts",
        "window.__otHostFeedBridgeV1",
        "window.__otHostFeedBridgeLive",
        "probeHostBridge",
        "chrome.tabs.reload",
        "world: 'MAIN'",
        "HOST_BRIDGE_FILE",
        "CONTENT_UI_FILES",
        "content/mirror.js",
        "content/hostbridge.js",
        "#omnitrader-ai-analyzer-root",
        "isRestrictedPageUrl",
        "Could not attach to this tab",
    ):
        assert needle in popup, needle
    assert popup.index("'content/format.js'") < popup.index("'content/styles.js'") < popup.index("'content/detect.js'") < popup.index("'content/panel.js'") < popup.index("'content/main.js'") < popup.index("'content/mirror.js'")
    # Panel mount also clears any stale orphaned panel root.
    assert "Remove any stale panel" in panel
    assert "querySelectorAll('#omnitrader-ai-analyzer-root')" in panel


def test_popup_html_has_no_inline_script_or_handlers():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b([^>]*)>", html, re.I)
    assert scripts, "popup must load popup.js"
    for attrs in scripts:
        assert 'src="popup.js"' in attrs
    assert not re.search(r"<script\b[^>]*>[^<]+</script>", html, re.I), "inline script found"
    assert not re.search(r"\son[a-z]+\s*=", html, re.I), "inline event handler found"
    assert "popup.css" in html
    assert "Paper only" in html and "Not investment advice" in html
    # Popup copy describes host-page capture + the host-analyze endpoint.
    assert "host chart page" in html.lower()
    assert "host-analyze" in html


def test_extension_timeframe_lists_include_45m():
    for name in (
        "background.js", "popup.js", "content/panel.js",
        "content/main.js", "content/hostbridge.js",
    ):
        text = (EXT / name).read_text(encoding="utf-8")
        assert "'45m'" in text, name
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    assert '<option value="45m">45m</option>' in html


def test_extension_is_paper_only_and_documented():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    readme = (EXT / "README.md").read_text(encoding="utf-8")
    doc = (DOCS / "EXTENSION.md").read_text(encoding="utf-8")
    panel = (EXT / "content" / "panel.js").read_text(encoding="utf-8")
    assert "paper-only" in html.lower() or "paper only" in html.lower()
    assert "No orders are placed" in panel
    assert "not investment advice" in panel.lower()
    for needle in (
        "Install", "unpacked", "Paper-only", "Troubleshooting",
        "/api/analyzer/host-analyze", "Host feed missing", "hostbridge.js",
        "Live Mirror", "mirror.js", "/mirror", "strictly live feed",
    ):
        assert needle in readme, needle
    for needle in ("Live mirror", "mirror.js", "/mirror", "strictly live feed"):
        assert needle in doc, needle
    # README documents the host-feed-only behavior and never advertises the
    # backend-feed analyzer endpoint.
    assert "/api/analyzer/analyze" not in readme
    assert "hostbridge" in readme and "window.postMessage" in readme
    assert "Host feed missing" in doc and "/api/analyzer/host-analyze" in doc
    assert "hostbridge.js" in doc and "Host chart page feed only" in doc
    assert "backend_market_data_used" in doc
    # Content script defaults must point at the local backend only.
    main = (EXT / "content" / "main.js").read_text(encoding="utf-8")
    assert "http://127.0.0.1:8000" in main
    bg = (EXT / "background.js").read_text(encoding="utf-8")
    assert "DEFAULT_SETTINGS" in bg and "http://127.0.0.1:8000" in bg
