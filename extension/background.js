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
 * /api/analyzer/analyze endpoint. No trading or execution endpoint is ever
 * called.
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
const ANALYZE_CACHE_TTL_MS = 3000;
const MAX_ANALYZE_CACHE = 24;
const REQUEST_TIMEOUT_MS = 25000;
const HEALTH_TIMEOUT_MS = 8000;
const MAX_ERROR_DETAIL = 180;

const analyzeCache = new Map(); // cacheKey -> { at, data }
const inflight = new Map(); // cacheKey -> Promise<result>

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

function clearAnalyzeCache() {
  analyzeCache.clear();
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
  clearAnalyzeCache();
  return { ok: true, authenticated: true, username };
}

async function handleLogout() {
  await setAuth(null);
  clearAnalyzeCache();
  return { ok: true, authenticated: false, username: '' };
}

async function handleAnalyze(message) {
  const rawSymbol = typeof message.symbol === 'string' ? message.symbol.trim() : '';
  const settings = await getSettings();
  if (!rawSymbol || rawSymbol.length > 40) {
    return { ok: false, error: 'Enter a symbol to analyze.' };
  }
  const interval = TIMEFRAMES.includes(message.interval) ? message.interval : settings.timeframe;

  const auth = await getAuth();
  if (!auth.token) return { ok: false, error: 'Not signed in.', needsLogin: true };

  const cacheKey = settings.backendUrl + '|' + rawSymbol.toUpperCase() + '|' + interval;
  const now = Date.now();
  const cached = analyzeCache.get(cacheKey);
  if (cached && now - cached.at < ANALYZE_CACHE_TTL_MS) {
    return { ok: true, data: cached.data, cached: true };
  }
  if (inflight.has(cacheKey)) return inflight.get(cacheKey);

  const task = (async () => {
    const url =
      settings.backendUrl +
      '/api/analyzer/analyze?symbol=' +
      encodeURIComponent(rawSymbol) +
      '&interval=' +
      encodeURIComponent(interval) +
      '&news=true';
    let res;
    try {
      res = await fetchJson(url, {
        method: 'GET',
        headers: { Accept: 'application/json', Authorization: 'Bearer ' + auth.token },
      });
    } catch (_err) {
      return { ok: false, error: networkError(settings.backendUrl) };
    }
    if (res.status === 401) {
      await setAuth(null);
      clearAnalyzeCache();
      return { ok: false, error: 'Session expired - sign in again from the extension popup.', needsLogin: true };
    }
    if (!res.ok) {
      return { ok: false, error: httpError(res.status, res.body, 'Analyzer request failed.') };
    }
    if (!res.body || typeof res.body !== 'object') {
      return { ok: false, error: 'Backend returned an unexpected analyzer response.' };
    }
    analyzeCache.set(cacheKey, { at: Date.now(), data: res.body });
    while (analyzeCache.size > MAX_ANALYZE_CACHE) {
      analyzeCache.delete(analyzeCache.keys().next().value);
    }
    return { ok: true, data: res.body };
  })();

  inflight.set(cacheKey, task);
  try {
    return await task;
  } finally {
    inflight.delete(cacheKey);
  }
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

async function routeMessage(message) {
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
        clearAnalyzeCache();
        return { ok: true, settings };
      } catch (err) {
        return { ok: false, error: err instanceof Error ? err.message : 'Could not save settings.' };
      }
    }
    case 'ot:login':
      return handleLogin(message);
    case 'ot:logout':
      return handleLogout();
    case 'ot:analyze':
      return handleAnalyze(message);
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
      return await routeMessage(message);
    } catch (_err) {
      return { ok: false, error: 'Unexpected extension error. Reload the extension and try again.' };
    }
  })().then(sendResponse);
  return true;
});

chrome.runtime.onInstalled.addListener(() => {
  // Keep defaults explicit in storage so the popup and content scripts agree.
  getSettings()
    .then((settings) => chrome.storage.local.set({ [STORAGE_SETTINGS]: settings }))
    .catch(() => {});
});
