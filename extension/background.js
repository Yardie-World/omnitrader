'use strict';

/**
 * OmniTrader Floating AI Analyzer - background service worker.
 *
 * The ONLY place the OmniTrader access token is handled. Content scripts and
 * the popup talk to this worker via chrome.runtime messages; the token is
 * stored in chrome.storage.session (`ot_auth`, in-memory for the browser
 * session, access restricted to trusted extension contexts) and is never
 * returned to content scripts or written into any page DOM. All backend calls
 * are read-only: login, health/capability checks and the paper-only
 * /api/analyzer/host-analyze endpoint, which analyzes ONLY the host chart
 * page snapshot captured by the extension. The backend's own-feed analyzer
 * endpoint is never called and no trading or execution endpoint is ever called.
 */

const DEFAULT_SETTINGS = Object.freeze({
  backendUrl: 'http://127.0.0.1:8000',
  timeframe: '15m',
  refreshSeconds: 15,
  showOnAllSites: false,
  autoDetect: true,
});

const TIMEFRAMES = ['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M'];
const STORAGE_SETTINGS = 'ot_settings';
const STORAGE_AUTH = 'ot_auth';
const REQUEST_TIMEOUT_MS = 25000;
const HEALTH_TIMEOUT_MS = 8000;
const MAX_ERROR_DETAIL = 180;
// Mirrors host_analyzer.MAX_CAPTURE_BYTES: snapshots above this are rejected
// by the backend with HTTP 413, so refuse locally before sending.
const MAX_HOST_BODY_BYTES = 1500000;

// Live-mirror stream hub (strictly live host-page updates, no snapshots, no
// backend market data). Source tabs forward host-bridge live batches over an
// `ot-mirror-source` port; OmniTrader app `/mirror` tabs subscribe over an
// `ot-mirror-viewer` port and receive the live stream state.
const LIVE_TFS = ['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M'];
const MAX_LIVE_TICKS = 120;
const MAX_LIVE_BAR_EVENTS = 60;
const LIVE_SOURCE_TTL_MS = 15 * 60 * 1000;
const MAX_LIVE_SOURCES = 8;
const STREAM_BROADCAST_MIN_MS = 180;
const liveSources = new Map(); // source tab id -> live stream state
const sourcePorts = new Map(); // source tab id -> Port
const viewerPorts = new Set(); // viewer Ports
let streamBroadcastTimer = null;
let lastStreamBroadcast = 0;

function liveText(value, max) {
  return String(value == null ? '' : value).replace(/[<>]/g, '').replace(/\s+/g, ' ').trim().slice(0, max);
}

function livePos(value) {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : null;
}

function liveSigned(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function liveNonNeg(value) {
  const n = Number(value);
  return Number.isFinite(n) && n >= 0 ? n : null;
}

function liveEpoch(value) {
  let n = Number(value);
  if (!Number.isFinite(n) || n <= 0) return null;
  if (n > 1e12) n = n / 1000; // milliseconds -> seconds
  if (n < 946684800 || n > 4102444800) return null;
  return Math.floor(n);
}

function liveNormSymbol(value) {
  let s = String(value == null ? '' : value).trim().toUpperCase();
  if (!s) return '';
  if (s.indexOf(':') !== -1) s = s.slice(s.lastIndexOf(':') + 1);
  return s.replace(/[^A-Z0-9]/g, '');
}

function sanitizeLiveQuote(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  let bid = livePos(raw.bid);
  let ask = livePos(raw.ask);
  if (bid !== null && ask !== null && ask < bid) {
    bid = null;
    ask = null;
  }
  const price = livePos(raw.price);
  if (price === null && !(bid !== null && ask !== null)) return null;
  const out = {
    bid: bid,
    ask: ask,
    open: livePos(raw.open),
    high: livePos(raw.high),
    low: livePos(raw.low),
    prev_close: livePos(raw.prev_close),
    change: liveSigned(raw.change),
    change_pct: liveSigned(raw.change_pct),
    volume: liveNonNeg(raw.volume),
    ts: liveEpoch(raw.ts),
    updated_at: liveEpoch(raw.updated_at),
    via: liveText(raw.via, 16).toLowerCase() || 'unknown',
    source_text: liveText(raw.source_text, 80) || 'Host chart page live feed',
  };
  if (price !== null) out.price = price;
  return out;
}

function sanitizeLiveBarRow(row) {
  if (!Array.isArray(row) || row.length < 5) return null;
  const ts = Number(row[0]);
  const o = livePos(row[1]);
  const h = livePos(row[2]);
  const l = livePos(row[3]);
  const c = livePos(row[4]);
  const v = liveNonNeg(row.length > 5 ? row[5] : 0);
  if (!Number.isFinite(ts) || ts < 946684800 || ts > 4102444800) return null;
  if (o === null || h === null || l === null || c === null) return null;
  if (h + 1e-9 < Math.max(o, c, l) || l - 1e-9 > Math.min(o, c, h)) return null;
  return [Math.floor(ts), o, h, l, c, v === null ? 0 : v];
}

function handleLiveBatch(tabId, batch, fromDom) {
  if (!batch || typeof batch !== 'object' || Array.isArray(batch)) return;
  const now = Date.now();
  let src = liveSources.get(tabId);
  // When the host bridge is streaming real traffic (including a live quote),
  // the DOM price fallback is silent (avoids duplicate/noisier ticks). When
  // the bridge is quiet or only supplies bars/history, DOM ticks supply the
  // live quote honestly labelled via "dom".
  if (
    fromDom &&
    src &&
    src.lastBridgeAt &&
    now - src.lastBridgeAt < 3000 &&
    src.quote &&
    src.quote.via !== 'dom'
  ) {
    return;
  }
  const meta = {
    adapter: liveText(batch.adapter, 24).toLowerCase(),
    adapter_label: liveText(batch.adapter_label, 40),
    page_host: liveText(batch.page_host, 80),
    page_url: liveText(batch.page_url, 300),
    page_title: liveText(batch.page_title, 120),
    chart_symbol: liveText(batch.chart_symbol, 48),
    chart_tf: liveText(batch.chart_tf, 8),
  };
  if (!src) {
    src = {
      tab_id: tabId,
      first_at: now,
      updated_at: now,
      adapter: 'generic',
      adapter_label: 'Host page',
      page_host: '',
      page_url: '',
      page_title: '',
      chart_symbol: '',
      chart_tf: '',
      quote: null,
      ticks: [],
      bars: {},
      bar_events: [],
      events: 0,
      lastBridgeAt: 0,
      hasDomSource: false,
      lastQuoteSig: '',
      lastQuoteSigAt: 0,
      lastBarSig: Object.create(null),
    };
    liveSources.set(tabId, src);
  }
  if (fromDom) src.hasDomSource = true;
  else src.lastBridgeAt = now;
  let changed = Boolean(fromDom && !src.hasDomSource);
  if (meta.adapter) {
    const adapter = meta.adapter;
    if (adapter && adapter !== src.adapter) {
      src.adapter = adapter;
      changed = true;
    }
  }
  if (meta.adapter_label && meta.adapter_label !== src.adapter_label) {
    src.adapter_label = meta.adapter_label;
    changed = true;
  }
  for (const key of ['page_host', 'page_url', 'page_title', 'chart_symbol', 'chart_tf']) {
    if (!meta[key]) continue;
    if (key === 'chart_symbol' && src.chart_symbol) {
      // Keep the existing display spelling when it is the same instrument.
      if (liveNormSymbol(src.chart_symbol) === liveNormSymbol(meta[key])) continue;
    }
    if (meta[key] !== src[key]) {
      src[key] = meta[key];
      changed = true;
    }
  }
  const events = Array.isArray(batch.events) ? batch.events.slice(0, 200) : [];
  for (let i = 0; i < events.length; i++) {
    const ev = events[i];
    if (!ev || typeof ev !== 'object') continue;
    if (ev.kind === 'quote') {
      const sym = liveText(ev.symbol, 48);
      if (!sym) continue;
      if (src.chart_symbol && liveNormSymbol(sym) !== liveNormSymbol(src.chart_symbol)) continue;
      if (!src.chart_symbol) {
        src.chart_symbol = sym;
        changed = true;
      }
      const q = sanitizeLiveQuote(ev.quote);
      if (!q) continue;
      const sig = [sym, q.price, q.bid, q.ask, q.open, q.high, q.low, q.prev_close, q.change, q.change_pct, q.volume, q.ts, q.updated_at, q.via].join('|');
      if (sig === src.lastQuoteSig && now - src.lastQuoteSigAt < 1500) continue;
      src.lastQuoteSig = sig;
      src.lastQuoteSigAt = now;
      const received_at = now;
      src.quote = Object.assign({}, q, { received_at: received_at });
      src.ticks.push(Object.assign({}, q, { symbol: sym, received_at: received_at }));
      if (src.ticks.length > MAX_LIVE_TICKS) src.ticks.splice(0, src.ticks.length - MAX_LIVE_TICKS);
      src.events += 1;
      changed = true;
    } else if (ev.kind === 'bars') {
      const sym = liveText(ev.symbol, 48);
      const tf = liveText(ev.tf, 8);
      if (!sym || LIVE_TFS.indexOf(tf) === -1) continue;
      if (src.chart_symbol && liveNormSymbol(sym) !== liveNormSymbol(src.chart_symbol)) continue;
      if (!src.chart_symbol) {
        src.chart_symbol = sym;
        changed = true;
      }
      const rows = Array.isArray(ev.rows) ? ev.rows.slice(-5) : [];
      const clean = [];
      for (let j = 0; j < rows.length; j++) {
        const row = sanitizeLiveBarRow(rows[j]);
        if (row) clean.push(row);
      }
      if (!clean.length) continue;
      const via = liveText(ev.via, 16).toLowerCase() || 'unknown';
      const sourceText = liveText(ev.source_text, 80) || 'Host chart page live feed';
      let latest = null;
      for (let j = 0; j < clean.length; j++) {
        const row = clean[j];
        latest = {
          ts: row[0],
          open: row[1],
          high: row[2],
          low: row[3],
          close: row[4],
          volume: row[5],
          tf: tf,
          received_at: now,
          via: via,
          source_text: sourceText,
        };
      }
      if (latest) {
        const bsig = [sym, tf, latest.ts, latest.open, latest.high, latest.low, latest.close, latest.volume, via].join('|');
        const prevSig = src.lastBarSig[tf];
        if (prevSig && bsig === prevSig.sig && now - prevSig.at < 1500) continue;
        src.lastBarSig[tf] = { sig: bsig, at: now };
        src.bars[tf] = latest;
        src.bar_events.push(latest);
        if (src.bar_events.length > MAX_LIVE_BAR_EVENTS) {
          src.bar_events.splice(0, src.bar_events.length - MAX_LIVE_BAR_EVENTS);
        }
        src.events += clean.length;
        changed = true;
      }
    }
  }
  if (!changed) return;
  src.updated_at = now;
  // Trim/de-dupe the source map (latest source first, stale entries dropped).
  const cutoff = now - LIVE_SOURCE_TTL_MS;
  for (const [id, s] of liveSources) {
    if (s !== src && s.updated_at < cutoff) liveSources.delete(id);
  }
  if (liveSources.size > MAX_LIVE_SOURCES) {
    const ordered = Array.from(liveSources.values()).sort((a, b) => b.updated_at - a.updated_at);
    for (let i = MAX_LIVE_SOURCES; i < ordered.length; i++) liveSources.delete(ordered[i].tab_id);
  }
  broadcastLiveStream(false);
}

function serializeLiveSource(src) {
  return {
    tab_id: src.tab_id,
    first_at: src.first_at,
    updated_at: src.updated_at,
    connected: sourcePorts.has(src.tab_id) || Boolean(src.hasDomSource),
    adapter: src.adapter,
    adapter_label: src.adapter_label,
    page_host: src.page_host,
    page_url: src.page_url,
    page_title: src.page_title,
    chart_symbol: src.chart_symbol,
    chart_tf: src.chart_tf,
    quote: src.quote,
    ticks: src.ticks,
    bars: src.bars,
    bar_events: src.bar_events,
    events: src.events,
  };
}

function liveStreamPayload() {
  const now = Date.now();
  const cutoff = now - LIVE_SOURCE_TTL_MS;
  const sources = Array.from(liveSources.values())
    .filter((s) => s.updated_at >= cutoff)
    .sort((a, b) => b.updated_at - a.updated_at)
    .slice(0, MAX_LIVE_SOURCES)
    .map(serializeLiveSource);
  return { __otMirrorRelay: 'stream', ts: now, connected: true, sources };
}

let lastDomNudge = 0;
function nudgeMirrorDomSampling() {
  const now = Date.now();
  if (now - lastDomNudge < 600) return;
  lastDomNudge = now;
  for (const tabId of liveSources.keys()) {
    try {
      chrome.tabs.sendMessage(tabId, { type: 'ot:mirrorSampleNow' }, () => {
        void chrome.runtime.lastError;
      });
    } catch (_err) {
      /* tab closed / no content script */
    }
  }
}

function broadcastLiveStream(force) {
  const now = Date.now();
  const wait = STREAM_BROADCAST_MIN_MS - (now - lastStreamBroadcast);
  if (!force && wait > 0) {
    if (!streamBroadcastTimer) {
      streamBroadcastTimer = setTimeout(() => {
        streamBroadcastTimer = null;
        broadcastLiveStream(true);
      }, wait);
    }
    return;
  }
  if (streamBroadcastTimer) {
    clearTimeout(streamBroadcastTimer);
    streamBroadcastTimer = null;
  }
  lastStreamBroadcast = now;
  if (!viewerPorts.size) return;
  const payload = liveStreamPayload();
  for (const port of viewerPorts) {
    try {
      port.postMessage(payload);
    } catch (_err) {
      /* port will disconnect itself */
    }
  }
}

function normalizeBackendUrl(raw) {
  let text = String(raw == null ? '' : raw).trim();
  if (!text) throw new Error('Backend URL is required.');
  if (!/^https?:\/\//i.test(text)) text = 'http://' + text;
  let parsed;
  try {
    parsed = new URL(text);
  } catch (_err) {
    throw new Error('Backend URL is not valid.');
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error('Backend URL must use http:// or https://.');
  }
  if (parsed.username || parsed.password) {
    throw new Error('Do not put credentials in the backend URL.');
  }
  parsed.hash = '';
  parsed.search = '';
  const path = parsed.pathname.replace(/\/+$/, '');
  const base = parsed.origin + (path && path !== '/' ? path : '');
  return base.replace(/\/+$/, '');
}

function backendOriginPattern(backendUrl) {
  try {
    return new URL(backendUrl).origin + '/*';
  } catch (_err) {
    return '';
  }
}

function clampRefreshSeconds(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return DEFAULT_SETTINGS.refreshSeconds;
  return Math.min(120, Math.max(8, Math.round(num)));
}

async function getSettings() {
  const stored = (await chrome.storage.local.get(STORAGE_SETTINGS))[STORAGE_SETTINGS] || {};
  let backendUrl = DEFAULT_SETTINGS.backendUrl;
  try {
    backendUrl = normalizeBackendUrl(stored.backendUrl || backendUrl);
  } catch (_err) {
    backendUrl = DEFAULT_SETTINGS.backendUrl;
  }
  return {
    backendUrl,
    timeframe: TIMEFRAMES.includes(stored.timeframe) ? stored.timeframe : DEFAULT_SETTINGS.timeframe,
    refreshSeconds: clampRefreshSeconds(stored.refreshSeconds),
    showOnAllSites: stored.showOnAllSites === true,
    autoDetect: stored.autoDetect !== false,
  };
}

async function saveSettings(patch) {
  const current = await getSettings();
  const next = { ...current };
  const body = patch && typeof patch === 'object' ? patch : {};
  if (Object.prototype.hasOwnProperty.call(body, 'backendUrl')) {
    next.backendUrl = normalizeBackendUrl(body.backendUrl);
  }
  if (Object.prototype.hasOwnProperty.call(body, 'timeframe')) {
    if (TIMEFRAMES.includes(body.timeframe)) next.timeframe = body.timeframe;
  }
  if (Object.prototype.hasOwnProperty.call(body, 'refreshSeconds')) {
    next.refreshSeconds = clampRefreshSeconds(body.refreshSeconds);
  }
  if (Object.prototype.hasOwnProperty.call(body, 'showOnAllSites')) {
    next.showOnAllSites = body.showOnAllSites === true;
  }
  if (Object.prototype.hasOwnProperty.call(body, 'autoDetect')) {
    next.autoDetect = body.autoDetect !== false;
  }
  await chrome.storage.local.set({ [STORAGE_SETTINGS]: next });
  return next;
}

// Session storage is in-memory (cleared when the browser closes) and, with
// the default TRUSTED_CONTEXTS access level, is unreadable by content scripts.
function authStore() {
  return chrome.storage.session || chrome.storage.local;
}

async function getAuth() {
  const stored = (await authStore().get(STORAGE_AUTH))[STORAGE_AUTH] || {};
  return {
    token: typeof stored.token === 'string' ? stored.token : '',
    username: typeof stored.username === 'string' ? stored.username : '',
  };
}

async function setAuth(auth) {
  if (!auth || !auth.token) {
    await authStore().remove(STORAGE_AUTH);
    return;
  }
  await authStore().set({
    [STORAGE_AUTH]: { token: String(auth.token), username: String(auth.username || '') },
  });
}

function sanitizeDetail(value, fallback) {
  if (typeof value === 'string') {
    const clean = value.replace(/[<>]/g, '').replace(/\s+/g, ' ').trim().slice(0, MAX_ERROR_DETAIL);
    if (clean) return clean;
  }
  return fallback;
}

function detailFromBody(body) {
  if (!body || typeof body !== 'object') return '';
  const detail = body.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && detail.length && typeof detail[0] === 'object') {
    const msg = detail[0] && detail[0].msg;
    return typeof msg === 'string' ? msg : '';
  }
  return '';
}

function httpError(status, body, fallback) {
  const detail = detailFromBody(body);
  if (status === 400) return sanitizeDetail(detail, 'Request was rejected by the backend.');
  if (status === 401) return 'Session expired or invalid credentials - sign in again.';
  if (status === 403) return 'Access denied by the backend.';
  if (status === 404) return 'Endpoint not found - update your OmniTrader backend.';
  if (status === 413) return sanitizeDetail(detail, 'Host snapshot is too large. Limit bars or capture fewer timeframes.');
  if (status === 422) return sanitizeDetail(detail, 'The backend rejected the request parameters.');
  if (status === 429) return 'Too many requests - wait a moment and try again.';
  if (status >= 500) return 'OmniTrader backend error (HTTP ' + status + ').';
  return sanitizeDetail(detail, fallback || 'Request failed (HTTP ' + status + ').');
}

async function fetchJson(url, options, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs || REQUEST_TIMEOUT_MS);
  try {
    const resp = await fetch(url, {
      ...(options || {}),
      signal: controller.signal,
      cache: 'no-store',
      credentials: 'omit',
    });
    const text = await resp.text();
    let body = null;
    if (text) {
      try {
        body = JSON.parse(text);
      } catch (_err) {
        body = null;
      }
    }
    return { ok: resp.ok, status: resp.status, body };
  } finally {
    clearTimeout(timer);
  }
}

function networkError(backendUrl) {
  return (
    'Cannot reach the OmniTrader backend at ' + backendUrl + '. Make sure it is running' +
    ' (and, for a non-local backend, allow access in the extension popup).'
  );
}

async function handleLogin(message) {
  const username = typeof message.username === 'string' ? message.username.trim() : '';
  const password = typeof message.password === 'string' ? message.password : '';
  if (!username || username.length > 64) return { ok: false, error: 'Enter your OmniTrader username.' };
  if (!password || password.length > 128) return { ok: false, error: 'Enter your OmniTrader password.' };

  let settings = await getSettings();
  if (typeof message.backendUrl === 'string' && message.backendUrl.trim()) {
    try {
      const backendUrl = normalizeBackendUrl(message.backendUrl);
      if (backendUrl !== settings.backendUrl) settings = await saveSettings({ backendUrl });
    } catch (err) {
      return { ok: false, error: err instanceof Error ? err.message : 'Backend URL is not valid.' };
    }
  }

  let res;
  try {
    res = await fetchJson(
      settings.backendUrl + '/api/auth/login',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ username, password }),
      },
      REQUEST_TIMEOUT_MS
    );
  } catch (_err) {
    return { ok: false, error: networkError(settings.backendUrl) };
  }
  if (!res.ok) {
    return { ok: false, error: httpError(res.status, res.body, 'Sign-in failed.') };
  }
  const token = res.body && typeof res.body.access_token === 'string' ? res.body.access_token : '';
  if (!token) return { ok: false, error: 'Backend returned no access token.' };

  await setAuth({ token, username });
  return { ok: true, authenticated: true, username };
}

async function handleLogout() {
  await setAuth(null);
  return { ok: true, authenticated: false, username: '' };
}

async function handleHostAnalyze(message) {
  const snapshot = message && message.snapshot;
  if (!snapshot || typeof snapshot !== 'object' || Array.isArray(snapshot)) {
    return { ok: false, error: 'Host feed missing: no host chart snapshot was captured from this page.' };
  }
  const settings = await getSettings();
  const interval = TIMEFRAMES.includes(message.interval) ? message.interval : settings.timeframe;

  const auth = await getAuth();
  if (!auth.token) return { ok: false, error: 'Not signed in.', needsLogin: true };

  let bodyText;
  try {
    bodyText = JSON.stringify({ snapshot, interval });
  } catch (_err) {
    return { ok: false, error: 'Host snapshot could not be serialized.' };
  }
  if (!bodyText || bodyText.length > MAX_HOST_BODY_BYTES) {
    return { ok: false, error: 'Host snapshot is too large. Limit bars or capture fewer timeframes.' };
  }

  let res;
  try {
    res = await fetchJson(
      settings.backendUrl + '/api/analyzer/host-analyze',
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'application/json',
          Authorization: 'Bearer ' + auth.token,
        },
        body: bodyText,
      },
      REQUEST_TIMEOUT_MS
    );
  } catch (_err) {
    return { ok: false, error: networkError(settings.backendUrl) };
  }
  if (res.status === 401) {
    await setAuth(null);
    return { ok: false, error: 'Session expired - sign in again from the extension popup.', needsLogin: true };
  }
  if (!res.ok) {
    return { ok: false, error: httpError(res.status, res.body, 'Host analysis request failed.') };
  }
  const data = res.body;
  // Never display or fall back to anything that was not produced strictly
  // from the host-page snapshot we sent.
  if (
    !data || typeof data !== 'object' || Array.isArray(data) ||
    data.feed_source !== 'host_page' || data.backend_market_data_used !== false
  ) {
    return { ok: false, error: 'Backend response was not produced from host-page data; refusing to use it.' };
  }
  return { ok: true, data };
}

async function handleTestConnection() {
  const settings = await getSettings();
  const base = settings.backendUrl;
  let health;
  try {
    health = await fetchJson(base + '/api/health', { headers: { Accept: 'application/json' } }, HEALTH_TIMEOUT_MS);
  } catch (_err) {
    return { ok: false, error: networkError(base), backendUrl: base };
  }
  if (!health.ok || !health.body || typeof health.body !== 'object') {
    return {
      ok: false,
      error: health.ok ? 'Unexpected /api/health response.' : httpError(health.status, health.body, 'Backend health check failed.'),
      backendUrl: base,
    };
  }

  const auth = await getAuth();
  let authenticated = false;
  let status = null;
  let authError = null;
  if (auth.token) {
    try {
      const res = await fetchJson(
        base + '/api/analyzer/status',
        { headers: { Accept: 'application/json', Authorization: 'Bearer ' + auth.token } },
        HEALTH_TIMEOUT_MS
      );
      if (res.ok && res.body && typeof res.body === 'object') {
        authenticated = true;
        status = res.body;
      } else if (res.status === 401) {
        await setAuth(null);
        authError = 'Session expired - sign in again.';
      } else {
        authError = httpError(res.status, res.body, 'Analyzer status check failed.');
      }
    } catch (_err) {
      authError = networkError(base);
    }
  }
  return {
    ok: true,
    backendUrl: base,
    health: {
      status: typeof health.body.status === 'string' ? health.body.status : 'ok',
      version: typeof health.body.version === 'string' ? health.body.version : '',
    },
    authenticated,
    username: authenticated ? auth.username : '',
    analyzer: status,
    authError,
  };
}

async function handleMirrorDomTick(message, sender) {
  const tab = sender && sender.tab;
  const tabId = tab && typeof tab.id === 'number' ? tab.id : null;
  if (tabId === null) return { ok: false, error: 'No tab.' };
  const tick = message && message.tick;
  if (!tick || typeof tick !== 'object' || Array.isArray(tick)) return { ok: false, error: 'No tick.' };
  const sym = liveText(tick.symbol, 48);
  const price = livePos(tick.price);
  if (!sym || price === null) return { ok: false, error: 'Invalid tick.' };
  const ts = liveEpoch(tick.ts) || Math.floor(Date.now() / 1000);
  handleLiveBatch(
    tabId,
    {
      ts: Date.now(),
      adapter: liveText(tick.adapter, 24),
      adapter_label: liveText(tick.adapter_label, 40),
      page_host: liveText(tick.page_host, 80),
      page_url: liveText(tick.page_url, 300),
      page_title: liveText(tick.page_title, 120),
      chart_symbol: sym,
      chart_tf: liveText(tick.chart_tf, 8),
      events: [
        {
          kind: 'quote',
          symbol: sym,
          quote: {
            price: price,
            ts: ts,
            updated_at: ts,
            via: 'dom',
            source_text: 'DOM displayed text',
          },
        },
      ],
    },
    true
  );
  return { ok: true };
}

async function handleOpenPopup() {
  try {
    if (chrome.action && typeof chrome.action.openPopup === 'function') {
      await chrome.action.openPopup();
      return { ok: true };
    }
  } catch (_err) {
    /* requires a user gesture on some Chrome versions */
  }
  return { ok: false };
}

async function routeMessage(message, sender) {
  switch (message.type) {
    case 'ot:getState': {
      const settings = await getSettings();
      const auth = await getAuth();
      return {
        ok: true,
        settings,
        authenticated: Boolean(auth.token),
        username: auth.token ? auth.username : '',
        version: chrome.runtime.getManifest().version,
      };
    }
    case 'ot:saveSettings': {
      try {
        const settings = await saveSettings(message.settings);
        return { ok: true, settings };
      } catch (err) {
        return { ok: false, error: err instanceof Error ? err.message : 'Could not save settings.' };
      }
    }
    case 'ot:login':
      return handleLogin(message);
    case 'ot:logout':
      return handleLogout();
    case 'ot:hostAnalyze':
      return handleHostAnalyze(message);
    case 'ot:mirrorDomTick':
      return handleMirrorDomTick(message, sender);
    case 'ot:testConnection':
      return handleTestConnection();
    case 'ot:openPopup':
      return handleOpenPopup();
    default:
      return { ok: false, error: 'Unknown request.' };
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!sender || sender.id !== chrome.runtime.id) return false;
  if (!message || typeof message !== 'object' || typeof message.type !== 'string') return false;
  if (!message.type.startsWith('ot:')) return false;
  (async () => {
    try {
      return await routeMessage(message, sender);
    } catch (_err) {
      return { ok: false, error: 'Unexpected extension error. Reload the extension and try again.' };
    }
  })().then(sendResponse);
  return true;
});

// Live-mirror ports: chart tabs stream host-page live batches in; OmniTrader
// app `/mirror` tabs receive the live stream state out. No snapshot/analysis
// data and no backend market feed travel over these ports.
chrome.runtime.onConnect.addListener((port) => {
  if (!port || !port.sender || port.sender.id !== chrome.runtime.id) return;
  if (port.name === 'ot-mirror-source') {
    const tab = port.sender.tab;
    const tabId = tab && typeof tab.id === 'number' ? tab.id : null;
    if (tabId === null) return;
    const previous = sourcePorts.get(tabId);
    if (previous && previous !== port) {
      try {
        previous.disconnect();
      } catch (_err) {
        /* ignore */
      }
    }
    // Do not wipe an existing DOM-tick source here: a bridge source port often
    // connects shortly after the controller's first DOM tick on the same page.
    // Navigation/reload clears the source via tabs.onUpdated instead.
    sourcePorts.set(tabId, port);
    port.onMessage.addListener((message) => {
      if (!message || message.type !== 'live' || !message.batch) return;
      try {
        handleLiveBatch(tabId, message.batch);
      } catch (_err) {
        /* never break the port on malformed host data */
      }
    });
    port.onDisconnect.addListener(() => {
      if (sourcePorts.get(tabId) === port) sourcePorts.delete(tabId);
      broadcastLiveStream(true);
    });
    broadcastLiveStream(true);
    return;
  }
  if (port.name === 'ot-mirror-viewer') {
    viewerPorts.add(port);
    try {
      port.postMessage(liveStreamPayload());
    } catch (_err) {
      /* ignore */
    }
    port.onMessage.addListener((message) => {
      if (message && (message.type === 'hello' || message.type === 'ping')) {
        try {
          port.postMessage(liveStreamPayload());
        } catch (_err) {
          /* ignore */
        }
        // While a mirror viewer is watching, drive the DOM sampler in source
        // tabs explicitly so hidden/background-throttled chart tabs keep
        // producing live changes promptly.
        nudgeMirrorDomSampling();
      }
    });
    port.onDisconnect.addListener(() => {
      viewerPorts.delete(port);
    });
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  let changed = false;
  if (liveSources.delete(tabId)) changed = true;
  if (sourcePorts.delete(tabId)) changed = true;
  if (changed) broadcastLiveStream(true);
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo && changeInfo.status === 'loading' && liveSources.delete(tabId)) {
    broadcastLiveStream(true);
  }
});

chrome.runtime.onInstalled.addListener(() => {
  // Keep defaults explicit in storage so the popup and content scripts agree.
  getSettings()
    .then((settings) => chrome.storage.local.set({ [STORAGE_SETTINGS]: settings }))
    .catch(() => {});
});
