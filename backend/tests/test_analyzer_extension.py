"""Static safety/structure checks for the Floating AI Analyzer extension."""
from __future__ import annotations

import json
import re
from pathlib import Path

EXT = Path(__file__).resolve().parents[2] / "extension"


def _js_files():
    return sorted(p for p in EXT.rglob("*.js") if "node_modules" not in p.parts)


def test_manifest_is_valid_mv3_with_minimal_permissions():
    manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["name"] and manifest["version"]
    # Least privilege: only storage + activeTab, no tabs/cookies/webRequest/proxy.
    assert set(manifest["permissions"]) == {"storage", "activeTab"}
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
    # Content scripts: http/https only, top frame only, ordered, all present.
    scripts = manifest["content_scripts"]
    assert len(scripts) == 1
    cs = scripts[0]
    assert cs["matches"] == ["http://*/*", "https://*/*"]
    assert cs["all_frames"] is False
    assert cs["run_at"] == "document_idle"
    assert cs["js"][-1] == "content/main.js"
    for rel in cs["js"]:
        assert (EXT / rel).is_file(), rel


def test_referenced_scripts_exist_and_js_has_no_dangerous_dom_sinks():
    assert (EXT / "background.js").is_file()
    forbidden = [
        "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
        "eval(", "new Function", "setTimeout(\"", "setTimeout('",
    ]
    files = _js_files()
    assert len(files) >= 7
    for path in files:
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            assert needle not in text, f"{path.name} contains forbidden sink {needle!r}"
        # No inline event handler attributes being assigned by script.
        assert not re.search(r"setAttribute\(\s*['\"]on[a-z]+", text, re.I), path.name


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
    # Content scripts and popup never read the auth store or auth header.
    for path in [p for p in _js_files() if p.name != "background.js"]:
        text = path.read_text(encoding="utf-8")
        assert "ot_auth" not in text, path.name
        assert "access_token" not in text, path.name
        assert "Authorization" not in text, path.name
        assert "chrome.storage.session" not in text, path.name
    assert "ot_auth" not in html and "access_token" not in html
    # The popup never sends the password anywhere except the login message.
    assert popup.count("password") >= 3
    assert "Authorization" in background


def test_background_worker_only_calls_read_only_analyzer_endpoints():
    background = (EXT / "background.js").read_text(encoding="utf-8")
    endpoints = set(re.findall(r"['\"](/api/[a-zA-Z0-9_/\-]+)", background))
    assert endpoints <= {
        "/api/auth/login",
        "/api/health",
        "/api/analyzer/analyze",
        "/api/analyzer/status",
    }, endpoints
    assert "/api/auth/login" in endpoints
    assert "/api/analyzer/analyze" in endpoints
    # No trading / execution / order / transfer endpoints anywhere in the extension.
    banned = ("/api/execution", "/api/orders", "/api/portfolio", "/api/desk", "/withdraw", "/transfer")
    for path in _js_files() + [EXT / "popup.html", EXT / "manifest.json"]:
        text = path.read_text(encoding="utf-8")
        for needle in banned:
            assert needle not in text, f"{path.name} references {needle}"
    # Background only uses GET except for the login POST.
    assert background.count("method: 'POST'") == 1
    assert "method: 'GET'" in background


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


def test_extension_timeframe_lists_include_45m():
    for name in ("background.js", "popup.js", "content/panel.js"):
        text = (EXT / name).read_text(encoding="utf-8")
        assert "'45m'" in text, name
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    assert '<option value="45m">45m</option>' in html


def test_extension_is_paper_only_and_documented():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    readme = (EXT / "README.md").read_text(encoding="utf-8")
    panel = (EXT / "content/panel.js").read_text(encoding="utf-8")
    assert "paper-only" in html.lower() or "paper only" in html.lower()
    assert "No orders are placed" in panel
    assert "not investment advice" in panel.lower()
    for needle in ("Install", "unpacked", "Paper-only", "Troubleshooting", "/api/analyzer/analyze"):
        assert needle in readme, needle
    # Content script defaults must point at the local backend only.
    main = (EXT / "content/main.js").read_text(encoding="utf-8")
    assert "http://127.0.0.1:8000" in main
    bg = (EXT / "background.js").read_text(encoding="utf-8")
    assert "DEFAULT_SETTINGS" in bg and "http://127.0.0.1:8000" in bg
