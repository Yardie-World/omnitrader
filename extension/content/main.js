'use strict';

/**
 * OmniTrader Floating AI Analyzer - content-script controller.
 *
 * Owns per-page state: detection, manual symbol, focus timeframe, refresh
 * loop and panel lifecycle. For each analysis it asks the MAIN-world host
 * bridge (content/hostbridge.js) for a snapshot of the chart page's OWN live
 * feed, keeps only the data for the symbol on screen, and sends that snapshot
 * to the background worker (which holds the auth token) for host-feed-only
 * analysis. There is no fallback to OmniTrader's own backend feed: if the page
 * exposes no usable host data the panel reports that explicitly.
 * Display-only: it cannot place orders or touch accounts.
 */
(() => {
  if (window.top !== window.self) return;
  if (globalThis.__otAnalyzerController) return;
  globalThis.__otAnalyzerController = true;

  const OT = globalThis.__otAnalyzer;
  if (!OT || !OT.detect || !OT.Panel || !OT.fmt) return;

  const UI_KEY = 'ot_panel_ui';
  const DEFAULTS = {
    backendUrl: 'http://127.0.0.1:8000',
    timeframe: '15m',
    refreshSeconds: 15,
    showOnAllSites: false,
    autoDetect: true,
  };

  const state = {
    settings: { ...DEFAULTS },
    authenticated: false,
    username: '',
    detection: OT.detect.detect(),
    manualSymbol: null,
    focus: null,
    loading: false,
    error: null,
    needsLogin: false,
    data: null,
    updatedAt: null,
    countdown: null,
    dismissed: false,
    forceMount: false,
    ui: { collapsed: false, x: null, y: null },
  };

  let panel = null;
  let requestSeq = 0;
  let lastSuccessKey = '';
  let tickTimer = null;
  let watchTimer = null;
  let watchSig = '';
  let refreshTimer = null;
  let domLiveTimer = null;
  let lastDomLiveKey = '';
  let lastDomTitlePrice = null;
  let lastDomElementPrice = null;

  function sendToBackground(message) {
    return new Promise((resolve) => {
      try {
        if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.id) {
          resolve({ ok: false, error: 'Extension was reloaded. Refresh this page.' });
          return;
        }
        chrome.runtime.sendMessage(message, (response) => {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: 'Cannot reach the extension background. Refresh this page or reload the extension.' });
            return;
          }
          resolve(response || { ok: false, error: 'No response from the extension background.' });
        });
      } catch (_err) {
        resolve({ ok: false, error: 'Extension was reloaded. Refresh this page.' });
      }
    });
  }

  function storageGet(keys) {
    return new Promise((resolve) => {
      try {
        if (typeof chrome === 'undefined' || !chrome.storage || !chrome.storage.local) {
          resolve({});
          return;
        }
        chrome.storage.local.get(keys, (result) => resolve(result || {}));
      } catch (_err) {
        resolve({});
      }
    });
  }

  function storageSet(obj) {
    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        chrome.storage.local.set(obj, () => void chrome.runtime.lastError);
      }
    } catch (_err) {
      /* ignore persistence failures */
    }
  }

  function currentSymbol() {
    return state.manualSymbol || state.detection.symbol || '';
  }

  function currentFocus() {
    return state.focus || state.settings.timeframe || '15m';
  }

  function pageMatchesSymbol() {
    const sym = currentSymbol();
    return Boolean(sym) && state.detection.symbol === sym;
  }

  function detectionForPanel() {
    const det = { ...state.detection };
    if (!state.settings.autoDetect && !state.manualSymbol && det.symbolSource !== 'url') {
      det.symbol = '';
    }
    if (!pageMatchesSymbol()) det.pagePrice = null;
    return det;
  }

  function model() {
    return {
      settings: state.settings,
      detection: detectionForPanel(),
      manual: state.manualSymbol,
      loading: state.loading,
      error: state.error,
      needsLogin: state.needsLogin,
      data: state.data,
      focus: currentFocus(),
      countdown: state.countdown,
      updatedAt: state.updatedAt,
    };
  }

  function footerText() {
    const parts = [];
    if (state.data && state.data.generated_at) parts.push('Updated ' + OT.fmt.fmtTime(state.data.generated_at));
    else if (state.updatedAt) parts.push('Updated ' + OT.fmt.fmtTime(new Date(state.updatedAt).toISOString()));
    if (typeof state.countdown === 'number' && currentSymbol()) parts.push('next in ' + state.countdown + 's');
    return parts.length ? parts.join(' · ') : 'Not analyzed yet';
  }

  function render() {
    if (!panel) return;
    panel.render(model());
  }

  function emitUi(ui) {
    state.ui = ui;
    storageSet({ [UI_KEY]: ui });
  }

  function shouldMount() {
    if (state.dismissed) return false;
    if (state.forceMount) return true;
    if (state.settings.showOnAllSites) return true;
    return Boolean(state.detection.isTradingSite);
  }

  function createPanel() {
    if (panel) return panel;
    panel = new OT.Panel({
      onRefresh: () => refreshNow(),
      onSymbolSubmit: (raw) => submitManual(raw),
      onAutoDetect: () => enableAutoDetect(),
      onTimeframeChange: (tf) => setFocus(tf),
      onOpenSettings: () => openPopupHint(),
      onClose: () => dismissPanel(),
      onUiChange: (ui) => emitUi(ui),
    });
    panel.mount(state.ui);
    return panel;
  }

  function ensureMounted() {
    if (!shouldMount()) {
      if (panel) {
        panel.destroy();
        panel = null;
      }
      return;
    }
    createPanel();
    render();
  }

  async function openPopupHint() {
    const resp = await sendToBackground({ type: 'ot:openPopup' });
    if (!resp || !resp.ok) {
      if (panel) panel.showToast('Click the OmniTrader extension icon in the toolbar to sign in / change settings.');
    }
  }

  function dismissPanel() {
    state.dismissed = true;
    if (panel) {
      panel.destroy();
      panel = null;
    }
  }

  function clearRefreshTimer() {
    if (refreshTimer) {
      clearTimeout(refreshTimer);
      refreshTimer = null;
    }
  }

  function resetCountdown() {
    clearRefreshTimer();
    state.countdown = state.settings.refreshSeconds;
    if (panel) panel.setFooterText(footerText());
  }

  /* ----------------------------- host page feed ----------------------------- */
  const HOST_BRIDGE_TIMEOUT_MS = 1500;
  const HOST_ADAPTERS = ['tradingview', 'hfm', 'exness', 'mt5', 'omnitrader', 'heatcharting', 'generic'];
  const HOST_TFS = ['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M'];
  const MAX_HOST_BARS_PER_TF = 600;
  const MAX_HOST_SNAPSHOT_BYTES = 1200000;
  const MIN_HOST_TS = 946684800; // 2000-01-01T00:00:00Z
  const MISSING_FEED_PREFIX = 'Host feed missing for ';

  function hostFinite(value) {
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  }

  function hostPositive(value) {
    const n = hostFinite(value);
    return n !== null && n > 0 ? n : null;
  }

  function hostText(value, max) {
    if (typeof value !== 'string') return '';
    const clean = value.replace(/[<>]/g, '').replace(/[\u0000-\u001f\u007f]/g, ' ').replace(/\s+/g, ' ').trim();
    return clean.slice(0, max || 80);
  }

  function hostNormSymbol(raw) {
    if (typeof raw !== 'string' || !raw.trim()) return '';
    try {
      return OT.detect.normalizeSymbol(raw) || '';
    } catch (_err) {
      return '';
    }
  }

  function hostCleanUrl(raw) {
    const text = hostText(raw, 360);
    if (!text) return '';
    try {
      const u = new URL(text);
      if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
      return (u.origin + u.pathname).slice(0, 300);
    } catch (_err) {
      return text.split('?')[0].split('#')[0].slice(0, 300);
    }
  }

  /** Ask the MAIN-world bridge for the page's captured feed snapshot. */
  function requestHostBridgeSnapshot() {
    return new Promise((resolve) => {
      if (typeof window === 'undefined' || typeof window.postMessage !== 'function') {
        resolve(null);
        return;
      }
      const requestId = 'ot-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
      let settled = false;
      let timer = null;
      const finish = (payload) => {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        try {
          window.removeEventListener('message', onMessage);
        } catch (_err) {
          /* ignore */
        }
        resolve(payload && typeof payload === 'object' ? payload : null);
      };
      const onMessage = (event) => {
        try {
          if (!event || (event.source && event.source !== window)) return;
          const data = event.data;
          if (!data || typeof data !== 'object') return;
          if (data.__otHostBridge !== 'response' || data.requestId !== requestId) return;
          finish(data.ok === true ? data.payload : null);
        } catch (_err) {
          /* ignore malformed window messages */
        }
      };
      window.addEventListener('message', onMessage);
      timer = setTimeout(() => finish(null), HOST_BRIDGE_TIMEOUT_MS);
      try {
        window.postMessage({ __otHostBridge: 'request', op: 'snapshot', requestId }, '*');
      } catch (_err) {
        finish(null);
      }
    });
  }

  /** Keep only well-formed, strictly-increasing OHLCV rows the backend accepts. */
  function sanitizeHostBars(rawBars) {
    if (!Array.isArray(rawBars)) return [];
    const maxTs = Math.floor(Date.now() / 1000) + 300;
    const byTs = new Map();
    const rows = rawBars.length > 4000 ? rawBars.slice(-4000) : rawBars;
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (!Array.isArray(row) || row.length < 5) continue;
      const tsRaw = hostFinite(row[0]);
      const o = hostPositive(row[1]);
      const h = hostPositive(row[2]);
      const l = hostPositive(row[3]);
      const c = hostPositive(row[4]);
      if (tsRaw === null || o === null || h === null || l === null || c === null) continue;
      const ts = Math.floor(tsRaw);
      if (ts < MIN_HOST_TS || ts > maxTs) continue;
      const tol = Math.max(1e-9, Math.abs(c) * 1e-9);
      if (h + tol < Math.max(o, c, l) || l - tol > Math.min(o, c, h)) continue;
      let v = hostFinite(row[5]);
      if (v === null || v < 0 || v > 1e15) v = 0;
      byTs.set(ts, [ts, o, h, l, c, v]);
    }
    const keys = Array.from(byTs.keys()).sort((a, b) => a - b);
    return keys.slice(-MAX_HOST_BARS_PER_TF).map((ts) => byTs.get(ts));
  }

  function pickHostQuote(rawQuote) {
    if (!rawQuote || typeof rawQuote !== 'object' || Array.isArray(rawQuote)) return null;
    const out = {};
    const price = hostPositive(rawQuote.price);
    if (price !== null) out.price = price;
    const bid = hostPositive(rawQuote.bid);
    const ask = hostPositive(rawQuote.ask);
    if (bid !== null && ask !== null && ask >= bid) {
      out.bid = bid;
      out.ask = ask;
    }
    const positiveKeys = ['open', 'high', 'low', 'prev_close'];
    for (let i = 0; i < positiveKeys.length; i++) {
      const n = hostPositive(rawQuote[positiveKeys[i]]);
      if (n !== null) out[positiveKeys[i]] = n;
    }
    const signedKeys = ['change', 'change_pct'];
    for (let i = 0; i < signedKeys.length; i++) {
      const n = hostFinite(rawQuote[signedKeys[i]]);
      if (n !== null) out[signedKeys[i]] = n;
    }
    const volume = hostFinite(rawQuote.volume);
    if (volume !== null && volume >= 0) out.volume = volume;
    const ts = hostFinite(rawQuote.ts);
    if (ts !== null && ts > 0) out.ts = Math.floor(ts);
    const updatedAt = hostFinite(rawQuote.updated_at);
    if (updatedAt !== null && updatedAt > 0) out.updated_at = Math.floor(updatedAt);
    out.via = hostText(rawQuote.via, 16).toLowerCase() || 'unknown';
    out.source_text = hostText(rawQuote.source_text, 80) || 'Host chart page feed';
    if (out.price === undefined && (out.bid === undefined || out.ask === undefined)) return null;
    return out;
  }

  /** Build a validated host-chart snapshot for the current symbol, or an error. */
  function buildHostSnapshot(bridge, symbol) {
    const src = bridge && typeof bridge === 'object' && !Array.isArray(bridge) ? bridge : {};
    const chartRaw = hostText(src.chart && src.chart.symbol, 48);
    const chartNorm = hostNormSymbol(chartRaw);
    if (chartNorm && chartNorm !== symbol) {
      return {
        snapshot: null,
        error: MISSING_FEED_PREFIX + symbol + ': the host page chart is showing ' + chartNorm + ', not ' + symbol + '.',
      };
    }
    const autoMode = !state.manualSymbol && state.settings.autoDetect !== false;
    const quotes = Array.isArray(src.quotes) ? src.quotes : [];
    const allSeries = Array.isArray(src.series) ? src.series : [];
    const labelledQuotes = quotes.filter((q) => q && typeof q === 'object' && hostNormSymbol(q.symbol) === symbol);
    const labelledSeries = allSeries.filter((s) => s && typeof s === 'object' && hostNormSymbol(s.symbol) === symbol);
    // Unlabelled (symbol-less) captures are only trusted in auto mode when the
    // bridge has no chart symbol and nothing symbol-tagged matched.
    const allowUnlabelled = autoMode && !chartRaw && !labelledQuotes.length && !labelledSeries.length;
    const quotePool = labelledQuotes.slice();
    const seriesPool = labelledSeries.slice();
    if (allowUnlabelled) {
      for (let i = 0; i < quotes.length; i++) {
        const q = quotes[i];
        if (q && typeof q === 'object' && hostText(q.symbol, 48) === '') quotePool.push(q);
      }
      for (let i = 0; i < allSeries.length; i++) {
        const s = allSeries[i];
        if (s && typeof s === 'object' && hostText(s.symbol, 48) === '') seriesPool.push(s);
      }
    }

    quotePool.sort((a, b) => {
      const aChart = chartRaw && hostText(a.symbol, 48) === chartRaw ? 1 : 0;
      const bChart = chartRaw && hostText(b.symbol, 48) === chartRaw ? 1 : 0;
      if (aChart !== bChart) return bChart - aChart;
      const aLab = hostText(a.symbol, 48) ? 1 : 0;
      const bLab = hostText(b.symbol, 48) ? 1 : 0;
      if (aLab !== bLab) return bLab - aLab;
      const ap = hostFinite(a.priority) || 0;
      const bp = hostFinite(b.priority) || 0;
      if (ap !== bp) return bp - ap;
      return (hostFinite(b.updated_at) || 0) - (hostFinite(a.updated_at) || 0);
    });
    let quote = null;
    for (let i = 0; i < quotePool.length && !quote; i++) quote = pickHostQuote(quotePool[i]);

    const grouped = {};
    let displayRaw = chartRaw;
    for (let i = 0; i < seriesPool.length; i++) {
      const s = seriesPool[i];
      const tf = hostText(s.tf, 8);
      if (HOST_TFS.indexOf(tf) === -1) continue;
      const rows = sanitizeHostBars(s.bars);
      if (!rows.length) continue;
      const rawSym = hostText(s.symbol, 48);
      if (!displayRaw && rawSym) displayRaw = rawSym;
      if (!grouped[tf]) grouped[tf] = [];
      grouped[tf].push({
        rows,
        via: hostText(s.via, 16).toLowerCase() || 'unknown',
        source_text: hostText(s.source_text, 80) || 'Host chart page feed',
        updated_at: Math.floor(hostFinite(s.updated_at) || 0),
        chartMatch: chartRaw && rawSym === chartRaw ? 1 : 0,
      });
    }

    const timeframes = {};
    const tfNames = Object.keys(grouped);
    for (let i = 0; i < tfNames.length; i++) {
      const tf = tfNames[i];
      const entries = grouped[tf].slice().sort((a, b) =>
        (b.chartMatch - a.chartMatch) || (b.updated_at - a.updated_at) || (b.rows.length - a.rows.length));
      const merged = new Map();
      for (let e = 0; e < entries.length; e++) {
        const rows = entries[e].rows;
        for (let r = 0; r < rows.length; r++) {
          if (!merged.has(rows[r][0])) merged.set(rows[r][0], rows[r]);
        }
      }
      const keys = Array.from(merged.keys()).sort((a, b) => a - b).slice(-MAX_HOST_BARS_PER_TF);
      if (!keys.length) continue;
      const top = entries[0];
      const entry = {
        bars: keys.map((ts) => merged.get(ts)),
        via: top.via,
        source_text: top.source_text,
      };
      if (top.updated_at > 0) entry.updated_at = top.updated_at;
      timeframes[tf] = entry;
    }

    // DOM/title price fallback: only when no bridge quote exists for the
    // symbol on screen, and only when the detected page price belongs to the
    // same symbol. It is marked via:"dom" (never treated as verified live).
    if (!quote && pageMatchesSymbol()) {
      const domPrice = hostPositive(state.detection && state.detection.pagePrice);
      if (domPrice !== null) {
        quote = { price: domPrice, via: 'dom', source_text: 'DOM displayed text' };
      }
    }

    if (!quote && !Object.keys(timeframes).length) {
      return {
        snapshot: null,
        error: MISSING_FEED_PREFIX + symbol + ': no live quote or chart bars were captured from the host page. ' +
          'OmniTrader\'s own market feed is not used.',
      };
    }

    const adapterRaw = hostText(src.adapter, 24).toLowerCase();
    const adapter = HOST_ADAPTERS.indexOf(adapterRaw) !== -1 ? adapterRaw : 'generic';
    const loc = typeof location !== 'undefined' ? location : { hostname: '', origin: '', pathname: '' };
    const pageHost = hostText(src.page_host, 80) || hostText(loc.hostname || '', 80);
    const pageUrl = hostCleanUrl(src.page_url) || hostCleanUrl((loc.origin || '') + (loc.pathname || ''));
    const snapshot = {
      version: 1,
      captured_at: Date.now(),
      adapter,
      page_host: pageHost,
      page_url: pageUrl,
      symbol,
      display_symbol: displayRaw || symbol,
      quote: quote || null,
      timeframes,
    };

    // Stay well under the backend's 1.5 MB snapshot limit; trim bar history
    // (newest bars kept) if a page ever exposes unusually large series.
    if (Object.keys(timeframes).length && JSON.stringify(snapshot).length > MAX_HOST_SNAPSHOT_BYTES) {
      let cap = Math.floor(MAX_HOST_BARS_PER_TF / 2);
      while (cap >= 25) {
        for (let i = 0; i < tfNames.length; i++) {
          const tf = tfNames[i];
          if (!snapshot.timeframes[tf]) continue;
          const bars = snapshot.timeframes[tf].bars;
          if (bars.length > cap) snapshot.timeframes[tf].bars = bars.slice(-cap);
        }
        if (JSON.stringify(snapshot).length <= MAX_HOST_SNAPSHOT_BYTES) break;
        cap = Math.floor(cap / 2);
      }
    }
    return { snapshot, error: '' };
  }

  /* --------------------------------- analyze -------------------------------- */
  async function analyze(reason) {
    const symbol = currentSymbol();
    if (!symbol) {
      state.loading = false;
      state.error = null;
      if (reason === 'symbol') state.data = null;
      render();
      return;
    }
    if (state.loading) {
      // A request is in flight; remember to run again once it settles.
      pendingRefresh = true;
      return;
    }
    const seq = ++requestSeq;
    const focus = currentFocus();
    const key = symbol + '|' + focus;
    state.loading = true;
    state.error = null;
    if (reason === 'symbol' && lastSuccessKey && lastSuccessKey !== key) {
      state.data = null;
    }
    render();

    const bridge = await requestHostBridgeSnapshot();
    if (seq !== requestSeq) return; // superseded
    const built = buildHostSnapshot(bridge, symbol);
    let resp = null;
    if (built.snapshot) {
      // Host-feed-only analysis: never falls back to OmniTrader's backend feed.
      resp = await sendToBackground({ type: 'ot:hostAnalyze', snapshot: built.snapshot, interval: focus });
      if (seq !== requestSeq) return; // superseded
    }
    state.loading = false;
    const data = resp && resp.ok && resp.data &&
      resp.data.feed_source === 'host_page' && resp.data.backend_market_data_used === false
      ? resp.data : null;
    if (data) {
      state.data = data;
      state.updatedAt = Date.now();
      state.needsLogin = false;
      state.authenticated = true;
      state.error = null;
      lastSuccessKey = key;
    } else if (resp && resp.ok && resp.data) {
      state.error = 'Host analysis response was not host-feed only; this data was refused.';
      state.data = null;
      lastSuccessKey = '';
    } else if (!built.snapshot) {
      if (!state.authenticated) {
        state.needsLogin = true;
        state.error = null;
      } else {
        state.error = built.error || (MISSING_FEED_PREFIX + symbol + ': no host-page feed was captured.');
      }
      state.data = null;
      lastSuccessKey = '';
    } else if (resp && resp.needsLogin) {
      state.needsLogin = true;
      state.authenticated = false;
      state.data = null;
      lastSuccessKey = '';
      state.error = null;
    } else {
      const errText = (resp && resp.error) || 'Host analysis request failed.';
      state.error = errText;
      if (
        errText.indexOf(MISSING_FEED_PREFIX) === 0 ||
        errText.indexOf('Host snapshot') === 0 ||
        errText.indexOf('Host analysis response') === 0
      ) {
        state.data = null;
        lastSuccessKey = '';
      } else if (lastSuccessKey !== key) {
        state.data = null;
      }
    }
    state.countdown = state.settings.refreshSeconds;
    render();
    if (pendingRefresh) {
      pendingRefresh = false;
      const nextSymbol = currentSymbol();
      const nextKey = nextSymbol + '|' + currentFocus();
      if (nextSymbol && nextKey !== key) analyze('pending');
    }
  }

  let pendingRefresh = false;

  function refreshNow() {
    // Re-run page detection on manual refresh so a newly opened chart is picked up.
    if (!state.manualSymbol) {
      const det = OT.detect.detect();
      const changed = det.symbol !== state.detection.symbol;
      state.detection = det;
      if (changed && state.data && state.data.symbol !== det.symbol) {
        state.data = null;
        lastSuccessKey = '';
      }
    } else {
      state.detection = OT.detect.detect();
    }
    resetCountdown();
    analyze('refresh');
  }

  function submitManual(raw) {
    const norm = OT.detect.normalizeSymbol(raw);
    if (!norm) {
      if (panel) {
        panel.showToast('Unrecognized symbol. Try XAUUSD, EURUSD, BTC/USDT or AAPL.');
        render();
      }
      return;
    }
    if (state.manualSymbol === norm) {
      if (panel) panel.showToast('Already analyzing ' + norm + '.');
      return;
    }
    state.manualSymbol = norm;
    state.detection = OT.detect.detect();
    if (!state.data || state.data.symbol !== norm) {
      state.data = null;
      lastSuccessKey = '';
    }
    resetCountdown();
    analyze('symbol');
  }

  function enableAutoDetect() {
    if (!state.manualSymbol) {
      const det = OT.detect.detect();
      if (det.symbol !== state.detection.symbol) {
        state.detection = det;
        state.data = null;
        lastSuccessKey = '';
        analyze('symbol');
      } else if (panel) {
        panel.showToast('Already following page detection.');
      }
      return;
    }
    state.manualSymbol = null;
    state.detection = OT.detect.detect();
    if (!state.data || state.data.symbol !== state.detection.symbol) {
      state.data = null;
      lastSuccessKey = '';
    }
    if (panel) panel.showToast(state.detection.symbol ? 'Auto-detected ' + state.detection.symbol : 'Auto-detect on (no symbol detected).');
    resetCountdown();
    analyze('symbol');
  }

  function setFocus(tf) {
    if (!tf || state.focus === tf) return;
    state.focus = tf;
    state.data = null;
    lastSuccessKey = '';
    resetCountdown();
    analyze('focus');
  }

  /* ------------------------------ page watching ----------------------------- */
  // Live DOM price sampler: some host pages (e.g. HeatCharting) stream their
  // chart over transports the page bridge may not see as JSON (binary frames,
  // workers, custom formats). The displayed page price is still visible live;
  // when it changes we forward a strictly live quote tick labelled via:"dom"
  // for the Extension Live Mirror. The background ignores these ticks while
  // real bridge events are flowing, so they are only a fallback.
  function publishDomLive() {
    try {
      const det = OT.detect.detect();
      const sym = (det && det.symbol) || state.manualSymbol || '';
      if (!sym) return;
      // Prefer whichever visible price source actually changed: the tab title
      // often carries the live last price (e.g. "XAUUSD 3577.028 — HeatCharting")
      // even when a page-specific DOM selector matches a static element, and
      // vice versa on sites where the DOM updates but the title does not.
      const titlePrice =
        OT.detect && typeof OT.detect.pagePriceFromTitle === 'function'
          ? hostPositive(OT.detect.pagePriceFromTitle())
          : null;
      const elementPrice = hostPositive(det && det.pagePrice);
      let price = null;
      if (titlePrice !== null && titlePrice !== lastDomTitlePrice) {
        price = titlePrice;
      } else if (elementPrice !== null && elementPrice !== lastDomElementPrice) {
        price = elementPrice;
      } else if (lastDomLiveKey === '') {
        price = titlePrice !== null ? titlePrice : elementPrice;
      }
      if (titlePrice !== null) lastDomTitlePrice = titlePrice;
      if (elementPrice !== null) lastDomElementPrice = elementPrice;
      if (price === null) return;
      const key = sym + '|' + price;
      if (key === lastDomLiveKey) return;
      lastDomLiveKey = key;
      const now = Date.now();
      const loc = typeof location !== 'undefined' ? location : { hostname: '', origin: '', pathname: '' };
      sendToBackground({
        type: 'ot:mirrorDomTick',
        tick: {
          symbol: sym,
          price: price,
          ts: Math.floor(now / 1000),
          adapter: det.adapterId || 'generic',
          adapter_label: det.siteLabel || '',
          page_host: String(loc.hostname || '').slice(0, 80),
          page_url: String((loc.origin || '') + (loc.pathname || '')).slice(0, 300),
          page_title: String((typeof document !== 'undefined' && document.title) || '').slice(0, 120),
        },
      });
    } catch (_err) {
      /* mirror DOM sampling must never disturb the page */
    }
  }

  function checkPageChanges() {
    if (!state.settings.autoDetect && !state.manualSymbol) return;
    const sig = (location.href || '') + '|' + (document.title || '');
    if (sig === watchSig) return;
    watchSig = sig;
    const det = OT.detect.detect();
    const prev = state.detection;
    state.detection = det;
    if (state.manualSymbol) {
      // Manual lock: keep the analysis, just refresh the site/page-price info.
      if (panel) render();
      return;
    }
    if (!state.settings.autoDetect) {
      if (panel) render();
      return;
    }
    const symbolChanged = det.symbol !== prev.symbol;
    const siteChanged = det.isTradingSite !== prev.isTradingSite;
    ensureMounted();
    if (symbolChanged) {
      state.data = null;
      lastSuccessKey = '';
      if (panel && det.symbol) {
        resetCountdown();
        analyze('symbol');
      } else if (panel) {
        render();
      }
    } else if (panel && siteChanged) {
      render();
    }
    // Price-only title changes (TradingView updates the tab title every tick)
    // are collected silently; the next refresh redraws the page-price delta.
  }

  function tick() {
    // Countdown toward the next auto refresh (paused while the tab is hidden).
    if (state.loading) return;
    if (document.visibilityState === 'hidden') return;
    if (!panel) return;
    const symbol = currentSymbol();
    if (!symbol) return;
    if (typeof state.countdown !== 'number') {
      state.countdown = state.settings.refreshSeconds;
    } else if (state.countdown > 0) {
      state.countdown -= 1;
      if (panel) panel.setFooterText(footerText());
    }
    if (state.countdown <= 0) {
      state.countdown = state.settings.refreshSeconds;
      analyze('auto');
    }
  }

  function onVisibilityChange() {
    if (document.visibilityState === 'visible' && panel && currentSymbol() && typeof state.countdown === 'number' && state.countdown > 1) {
      // Coming back to the tab: refresh soon instead of waiting out the interval.
      state.countdown = 1;
    }
  }

  /* ------------------------------ storage sync ------------------------------ */
  function applySettings(next) {
    const prev = state.settings;
    const merged = { ...DEFAULTS, ...(next || {}) };
    state.settings = merged;
    const backendChanged = prev.backendUrl !== merged.backendUrl;
    const tfChanged = prev.timeframe !== merged.timeframe;
    const autoChanged = prev.autoDetect !== merged.autoDetect;
    const showAllChanged = prev.showOnAllSites !== merged.showOnAllSites;
    if (backendChanged) {
      state.data = null;
      lastSuccessKey = '';
      state.error = null;
      state.needsLogin = false;
    }
    if (tfChanged) {
      if (!state.focus) state.data = null;
    }
    if (backendChanged || tfChanged || (autoChanged && !state.manualSymbol) || showAllChanged) {
      ensureMounted();
      if (panel && currentSymbol()) {
        resetCountdown();
        analyze('settings');
      } else if (panel) {
        render();
      }
    } else if (panel) {
      render();
    }
  }

  function onStorageChanged(changes, area) {
    // Only non-secret panel settings live in storage.local and are observed
    // here. The auth token lives in the background worker's session storage
    // and is never read by content scripts; the popup triggers a page refresh
    // after sign-in/out instead.
    if (area !== 'local') return;
    if (changes.ot_settings) {
      const value = changes.ot_settings.newValue;
      if (value) applySettings(value);
    }
  }

  /* --------------------------- popup tab commands --------------------------- */
  function commandResult(extra) {
    return {
      ok: true,
      mounted: Boolean(panel),
      symbol: currentSymbol(),
      loading: state.loading,
      authenticated: state.authenticated,
      hasData: Boolean(state.data),
      ...(extra || {}),
    };
  }

  function handlePanelCommand(message, sendResponse) {
    const command = message.command;
    if (command === 'status') {
      sendResponse(commandResult());
      return;
    }
    if (command === 'toggle') {
      if (panel) {
        dismissPanel();
      } else {
        state.dismissed = false;
        state.forceMount = true;
        state.detection = OT.detect.detect();
        ensureMounted();
        if (currentSymbol()) {
          resetCountdown();
          analyze('popup');
        }
      }
      sendResponse(commandResult());
      return;
    }
    if (command === 'show') {
      state.dismissed = false;
      state.forceMount = true;
      state.detection = OT.detect.detect();
      ensureMounted();
      if (currentSymbol()) {
        resetCountdown();
        analyze('popup');
      }
      sendResponse(commandResult());
      return;
    }
    if (command === 'refresh') {
      if (panel) refreshNow();
      sendResponse(commandResult());
      return;
    }
    if (command === 'setSymbol' && typeof message.symbol === 'string') {
      state.dismissed = false;
      state.forceMount = true;
      state.detection = OT.detect.detect();
      ensureMounted();
      submitManual(message.symbol);
      sendResponse(commandResult());
      return;
    }
    sendResponse({ ok: false, error: 'Unknown panel command.' });
  }

  if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
      if (!message || typeof message !== 'object') return false;
      if (sender && sender.id !== chrome.runtime.id) return false;
      if (message.type === 'ot:mirrorSampleNow') {
        // Viewer-driven DOM sample: runs promptly even when this chart tab is
        // hidden/background-throttled.
        try {
          publishDomLive();
        } catch (_err) {
          /* ignore */
        }
        try {
          sendResponse({ ok: true });
        } catch (_err) {
          /* ignore */
        }
        return false;
      }
      if (message.type !== 'ot:panelCommand') return false;
      try {
        handlePanelCommand(message, sendResponse);
      } catch (_err) {
        sendResponse({ ok: false, error: 'Panel command failed.' });
      }
      return false;
    });
  }

  /* ---------------------------------- init ---------------------------------- */
  async function init() {
    const [resp, stored] = await Promise.all([
      sendToBackground({ type: 'ot:getState' }),
      storageGet([UI_KEY]),
    ]);
    if (resp && resp.ok) {
      state.settings = { ...DEFAULTS, ...(resp.settings || {}) };
      state.authenticated = Boolean(resp.authenticated);
      state.username = resp.username || '';
    }
    const ui = stored && stored[UI_KEY];
    if (ui && typeof ui === 'object') {
      state.ui = {
        collapsed: ui.collapsed === true,
        x: typeof ui.x === 'number' && Number.isFinite(ui.x) ? ui.x : null,
        y: typeof ui.y === 'number' && Number.isFinite(ui.y) ? ui.y : null,
      };
    }
    watchSig = (location.href || '') + '|' + (document.title || '');
    ensureMounted();
    if (panel && currentSymbol()) {
      resetCountdown();
      analyze('init');
    }
    tickTimer = setInterval(tick, 1000);
    watchTimer = setInterval(checkPageChanges, 1200);
    domLiveTimer = setInterval(publishDomLive, 700);
    publishDomLive();
    document.addEventListener('visibilitychange', onVisibilityChange);
    if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.onChanged) {
      chrome.storage.onChanged.addListener(onStorageChanged);
    }
    // Late-rendering SPAs (TradingView etc.) may fill the symbol after load.
    setTimeout(() => {
      if (state.manualSymbol) return;
      const det = OT.detect.detect();
      if (det.symbol && det.symbol !== state.detection.symbol) {
        state.detection = det;
        state.data = null;
        lastSuccessKey = '';
        ensureMounted();
        if (panel) {
          resetCountdown();
          analyze('detect');
        }
      }
    }, 2200);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { init().catch(() => {}); }, { once: true });
  } else {
    init().catch(() => {});
  }
})();
