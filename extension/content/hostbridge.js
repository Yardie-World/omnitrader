'use strict';

/**
 * OmniTrader host-page feed bridge (MAIN world, document_start).
 *
 * Captures the host chart page's OWN live feed so the floating panel can
 * analyse what the page actually shows instead of OmniTrader's backend feed:
 *   - WebSocket: TradingView `~m~len~m~payload` frames (qsd / du /
 *     timescale_update / series_completed, with create_series / resolve_symbol /
 *     quote_add_symbols session mapping) and generic JSON OHLCV/quote frames.
 *   - fetch() and XMLHttpRequest: JSON OHLCV bars (array, object, or columnar
 *     UDF-style t/o/h/l/c arrays) and quote objects, with symbol/timeframe
 *     hints read from the request URL / body.
 *
 * Everything captured is bounded in memory and treated as untrusted page data
 * by the isolated content script + backend validator.  Nothing is sent
 * anywhere from this script; it only answers same-window snapshot requests
 * (`window.postMessage` with `__otHostBridge: 'request'`).  It never blocks or
 * modifies page traffic (fetch/XHR results are only cloned/read).
 */
(() => {
  const W = typeof window !== 'undefined' ? window : null;
  if (!W) return;
  // `__otHostFeedBridgeLive` marks a bridge build that emits the live mirror
  // events. Older builds only set `__otHostFeedBridgeV1`; the popup uses this
  // marker to decide whether the tab needs a fresh page load to update the
  // MAIN-world hooks (existing page sockets cannot be re-hooked in place).
  if (W.__otHostFeedBridgeLive) return;
  W.__otHostFeedBridgeLive = true;
  W.__otHostFeedBridgeV1 = true;

  const ALLOWED_TFS = ['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M'];
  const MIN_TS = 946684800; // 2000-01-01T00:00:00Z
  const MAX_FUTURE_SKEW = 300;
  const MAX_STORED_BARS = 1200;
  const MAX_OUT_BARS = 900;
  const MAX_SERIES_ENTRIES = 96;
  const MAX_QUOTES = 64;
  const MAX_SYMBOLS = 100;
  const MAX_NODES = 6000;
  const MAX_DEPTH = 12;
  const MAX_WS_TEXT = 1500000;
  const MAX_HTTP_TEXT = 800000;
  const MAX_JSON_FETCH_TEXT = 800000;

  function nowSec() {
    return Math.floor(Date.now() / 1000);
  }

  /* ------------------------------- adapter -------------------------------- */
  function detectAdapter() {
    let host = '';
    try {
      host = String((W.location && W.location.hostname) || '').toLowerCase();
    } catch (_err) {
      host = '';
    }
    const has = (domain) => host === domain || host.endsWith('.' + domain);
    if (has('tradingview.com')) return { id: 'tradingview', label: 'TradingView' };
    if (has('hfm.com') || has('hfmarkets.com') || has('hmarkets.com')) return { id: 'hfm', label: 'HFM' };
    if (has('exness.com')) return { id: 'exness', label: 'Exness' };
    if (
      has('mt5.com') || has('mql5.com') || has('metatrader') ||
      host.indexOf('webterminal') !== -1 ||
      ((W.location && W.location.pathname) || '').toLowerCase().indexOf('webterminal') !== -1
    ) {
      return { id: 'mt5', label: 'MT5 WebTrader' };
    }
    if (has('heatcharting.com')) return { id: 'heatcharting', label: 'HeatCharting' };
    try {
      const u = String((W.location && W.location.href) || '').toLowerCase();
      const p = String((W.location && W.location.pathname) || '').toLowerCase();
      if (
        p.indexOf('/chart') !== -1 &&
        (u.indexOf('127.0.0.1:8000') !== -1 || u.indexOf('localhost:8000') !== -1 ||
          u.indexOf('127.0.0.1:5173') !== -1 || u.indexOf('localhost:5173') !== -1)
      ) {
        return { id: 'omnitrader', label: 'OmniTrader' };
      }
    } catch (_err) {
      /* ignore */
    }
    return { id: 'generic', label: 'Host page' };
  }

  const adapter = detectAdapter();

  /* ------------------------------- helpers -------------------------------- */
  function num(value) {
    if (typeof value === 'number') return Number.isFinite(value) ? value : null;
    if (typeof value === 'string') {
      const text = value.trim();
      if (!text) return null;
      const n = Number(text.replace(/,/g, ''));
      return Number.isFinite(n) ? n : null;
    }
    return null;
  }

  function pos(value) {
    const n = num(value);
    return n !== null && n > 0 ? n : null;
  }

  function firstDefined(obj, keys) {
    for (let i = 0; i < keys.length; i++) {
      const v = obj[keys[i]];
      if (v !== undefined && v !== null) return v;
    }
    return undefined;
  }

  function normTs(raw) {
    if (raw === null || raw === undefined || typeof raw === 'boolean') return null;
    if (typeof raw === 'string') {
      const text = raw.trim();
      if (!text) return null;
      if (/^\d+(\.\d+)?$/.test(text)) return normTs(Number(text));
      const ms = Date.parse(text);
      if (!Number.isFinite(ms)) return null;
      return normTs(ms / 1000);
    }
    let n = num(raw);
    if (n === null || n <= 0) return null;
    if (n > 1e11) n = n / 1000; // milliseconds
    if (n < MIN_TS || n > 4102444800) return null; // 2000 .. 2100
    return Math.floor(n);
  }

  function isSymbolLike(raw) {
    if (typeof raw !== 'string') return false;
    const text = raw.trim();
    if (!text || text.length > 48) return false;
    if (!/[A-Za-z]/.test(text)) return false;
    if (!/^[A-Za-z0-9^][A-Za-z0-9.:/_\-\^=!]{0,47}$/.test(text)) return false;
    if (text.indexOf('..') !== -1) return false;
    return true;
  }

  const SYMBOL_KEYS = ['symbol', 'ticker', 'instrument', 'pair', 'pro_name', 'full_name', 'symbolName', 'security'];
  function symbolFromObject(obj) {
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return '';
    for (let i = 0; i < SYMBOL_KEYS.length; i++) {
      const v = obj[SYMBOL_KEYS[i]];
      if (typeof v === 'string' && isSymbolLike(v)) return v.trim();
    }
    return '';
  }

  function resolveSymbolParam(value) {
    if (typeof value === 'string') {
      let text = value.trim();
      if (!text) return '';
      if (text.charAt(0) === '=') text = text.slice(1).trim();
      if (text.charAt(0) === '{') {
        try {
          const obj = JSON.parse(text);
          return symbolFromObject(obj);
        } catch (_err) {
          const m = text.match(/"symbol"\s*:\s*"([^"]{1,48})"/);
          return m && isSymbolLike(m[1]) ? m[1].trim() : '';
        }
      }
      return isSymbolLike(text) ? text : '';
    }
    if (value && typeof value === 'object' && !Array.isArray(value)) return symbolFromObject(value);
    return '';
  }

  /* --------------------------- timeframe mapping -------------------------- */
  function tfFromResolutionNumber(n) {
    if (!Number.isFinite(n) || n <= 0) return '';
    const v = Math.round(n);
    // TradingView-style minute resolutions.
    if (v === 1) return '1m';
    if (v === 5) return '5m';
    if (v === 15) return '15m';
    if (v === 30) return '30m';
    if (v === 45) return '45m';
    if (v === 60) return '1h';
    if (v === 240) return '4h';
    if (v === 1440) return '1d';
    if (v === 10080) return '1w';
    // Second-style values used by generic feeds.
    if (v === 300) return '5m';
    if (v === 900) return '15m';
    if (v === 1800) return '30m';
    if (v === 2700) return '45m';
    if (v === 3600) return '1h';
    if (v === 14400) return '4h';
    if (v === 86400) return '1d';
    if (v === 604800) return '1w';
    return '';
  }

  function tfFromSecondsNumber(n) {
    if (!Number.isFinite(n) || n <= 0) return '';
    const v = Math.round(n);
    if (v === 60) return '1m';
    if (v === 300) return '5m';
    if (v === 900) return '15m';
    if (v === 1800) return '30m';
    if (v === 2700) return '45m';
    if (v === 3600) return '1h';
    if (v === 14400) return '4h';
    if (v === 86400) return '1d';
    if (v === 604800) return '1w';
    if (v >= 2419200 && v <= 2678400) return '1M'; // 28-31 days
    return '';
  }

  function tfFromLabel(raw) {
    if (raw === null || raw === undefined || typeof raw === 'boolean') return '';
    if (typeof raw === 'number') return tfFromResolutionNumber(raw);
    const text = String(raw).trim();
    if (!text) return '';
    if (text === 'M') return '1M';
    if (text === 'm') return '1m';
    if (text === 'W' || text === '1W') return '1w';
    if (text === 'D' || text === '1D') return '1d';
    const lower = text.toLowerCase();
    if (lower === '1m' || lower === 'm1' || lower === '1min' || lower === 'min') return '1m';
    if (lower === '5m' || lower === 'm5' || lower === '5min') return '5m';
    if (lower === '15m' || lower === 'm15' || lower === '15min') return '15m';
    if (lower === '30m' || lower === 'm30' || lower === '30min') return '30m';
    if (lower === '45m' || lower === 'm45' || lower === '45min') return '45m';
    if (lower === '1h' || lower === 'h1' || lower === '60m' || lower === '1hr' || lower === '1hour') return '1h';
    if (lower === '4h' || lower === 'h4' || lower === '240m' || lower === '4hour' || lower === '4hours') return '4h';
    if (lower === '1d' || lower === 'd1' || lower === '1day' || lower === 'daily' || lower === 'day') return '1d';
    if (lower === '1w' || lower === 'w1' || lower === '1week' || lower === 'weekly' || lower === 'week') return '1w';
    if (lower === '1month' || lower === 'monthly' || lower === 'month' || lower === 'mn' || lower === 'mn1' || lower === '1mo') return '1M';
    if (/^\d+$/.test(text)) return tfFromResolutionNumber(Number(text));
    return '';
  }

  function tfFromSeconds(raw) {
    if (raw === null || raw === undefined || typeof raw === 'boolean') return '';
    if (typeof raw === 'number') return tfFromSecondsNumber(raw);
    const text = String(raw).trim();
    if (/^\d+(\.\d+)?$/.test(text)) return tfFromSecondsNumber(Number(text));
    return tfFromLabel(text);
  }

  function tfFromObject(obj) {
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return '';
    if (obj.resolution !== undefined && obj.resolution !== null) {
      const tf = tfFromLabel(obj.resolution);
      if (tf) return tf;
    }
    if (obj.interval !== undefined && obj.interval !== null) {
      const tf = tfFromLabel(obj.interval);
      if (tf) return tf;
    }
    if (obj.timeframe !== undefined && obj.timeframe !== null) {
      const tf = tfFromLabel(obj.timeframe);
      if (tf) return tf;
    }
    if (obj.tf !== undefined && obj.tf !== null) {
      const tf = tfFromLabel(obj.tf);
      if (tf) return tf;
    }
    if (obj.granularity !== undefined && obj.granularity !== null) {
      const tf = tfFromSeconds(obj.granularity);
      if (tf) return tf;
    }
    if (obj.period !== undefined && obj.period !== null) {
      const tf = tfFromSeconds(obj.period);
      if (tf) return tf;
    }
    return '';
  }

  function inferTfFromRows(rows) {
    if (!rows || rows.length < 2) return '';
    const ts = [];
    for (let i = 0; i < rows.length; i++) ts.push(rows[i][0]);
    ts.sort((a, b) => a - b);
    let minDiff = Infinity;
    for (let i = 1; i < ts.length; i++) {
      const d = ts[i] - ts[i - 1];
      if (d > 0 && d < minDiff) minDiff = d;
    }
    if (!Number.isFinite(minDiff)) return '';
    return tfFromSecondsNumber(minDiff);
  }

  function tfForBars(tf, rows) {
    if (tf && ALLOWED_TFS.indexOf(tf) !== -1) return tf;
    return inferTfFromRows(rows);
  }

  /* ------------------------------ bar parsing ----------------------------- */
  function checkBar(tsRaw, oRaw, hRaw, lRaw, cRaw, vRaw) {
    const ts = normTs(tsRaw);
    if (ts === null) return null;
    const o = pos(oRaw);
    const h = pos(hRaw);
    const l = pos(lRaw);
    const c = pos(cRaw);
    if (o === null || h === null || l === null || c === null) return null;
    const tol = Math.max(1e-9, Math.abs(c) * 1e-9);
    if (h + tol < Math.max(o, c, l) || l - tol > Math.min(o, c, h)) return null;
    let v = num(vRaw);
    if (v === null || v < 0 || v > 1e15) v = 0;
    return [ts, o, h, l, c, v];
  }

  function barFromArray(arr) {
    if (!Array.isArray(arr) || arr.length < 5 || arr.length > 8) return null;
    return checkBar(arr[0], arr[1], arr[2], arr[3], arr[4], arr.length > 5 ? arr[5] : 0);
  }

  function barFromObject(obj) {
    const timeRaw = firstDefined(obj, ['time', 't', 'ts', 'timestamp', 'date', 'datetime', 'openTime', 'open_time', 'start', 'startTime', 'bucket', 'k']);
    if (timeRaw === undefined || timeRaw === null || typeof timeRaw === 'object') return null;
    const oRaw = firstDefined(obj, ['open', 'o', 'Open']);
    const hRaw = firstDefined(obj, ['high', 'h', 'High']);
    const lRaw = firstDefined(obj, ['low', 'l', 'Low']);
    const cRaw = firstDefined(obj, ['close', 'c', 'Close']);
    if (oRaw === undefined || hRaw === undefined || lRaw === undefined || cRaw === undefined) return null;
    const vRaw = firstDefined(obj, ['volume', 'v', 'Volume', 'vol', 'baseVolume', 'base_volume']);
    return checkBar(timeRaw, oRaw, hRaw, lRaw, cRaw, vRaw === undefined ? 0 : vRaw);
  }

  function pickColumnArray(obj, keys) {
    for (let i = 0; i < keys.length; i++) {
      const v = obj[keys[i]];
      if (Array.isArray(v) && v.length > 0) return v;
    }
    return null;
  }

  function barsFromColumns(obj) {
    const t = pickColumnArray(obj, ['t', 'time', 'times', 'timestamp', 'timestamps']);
    if (!t) return null;
    const o = pickColumnArray(obj, ['o', 'open', 'opens']);
    const h = pickColumnArray(obj, ['h', 'high', 'highs']);
    const l = pickColumnArray(obj, ['l', 'low', 'lows']);
    const c = pickColumnArray(obj, ['c', 'close', 'closes']);
    if (!o || !h || !l || !c) return null;
    const n = t.length;
    if (n < 1 || o.length !== n || h.length !== n || l.length !== n || c.length !== n) return null;
    if (n > 6000) return null;
    const v = pickColumnArray(obj, ['v', 'volume', 'volumes']);
    const vLen = v && v.length === n ? n : 0;
    const out = [];
    for (let i = 0; i < n; i++) {
      const row = checkBar(t[i], o[i], h[i], l[i], c[i], vLen ? v[i] : 0);
      if (row) out.push(row);
    }
    if (!out.length) return null;
    return out;
  }

  /* ----------------------------- quote parsing ---------------------------- */
  function quoteFieldsFrom(obj) {
    if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return null;
    const f = {};
    const setPos = (key, names) => {
      for (let i = 0; i < names.length; i++) {
        const raw = obj[names[i]];
        if (raw === undefined || raw === null || typeof raw === 'object') continue;
        const x = pos(raw);
        if (x !== null) {
          f[key] = x;
          return;
        }
      }
    };
    setPos('price', ['lp', 'price', 'last', 'last_price', 'lastPrice', 'last_trade_price', 'lastprice', 'mark_price', 'markPrice']);
    setPos('bid', ['bid', 'bid_price', 'bidPrice', 'best_bid', 'bestBid']);
    setPos('ask', ['ask', 'ask_price', 'askPrice', 'best_ask', 'bestAsk']);
    setPos('open', ['open', 'open_price', 'openPrice']);
    setPos('high', ['high', 'high_price', 'highPrice']);
    setPos('low', ['low', 'low_price', 'lowPrice']);
    setPos('prev_close', ['prev_close', 'prev_close_price', 'prevClose', 'prevClosePrice', 'previous_close', 'previousClose']);
    const setSigned = (key, names) => {
      for (let i = 0; i < names.length; i++) {
        const raw = obj[names[i]];
        if (raw === undefined || raw === null || typeof raw === 'object') continue;
        const x = num(raw);
        if (x !== null) {
          f[key] = x;
          return;
        }
      }
    };
    setSigned('change', ['ch', 'change', 'change_abs', 'changeAbs']);
    setSigned('change_pct', ['chp', 'change_pct', 'changePct', 'change_percent', 'changePercent', 'percent_change', 'pct_change']);
    const volRaw = firstDefined(obj, ['volume', 'vol', 'base_volume', 'baseVolume']);
    if (volRaw !== undefined && volRaw !== null && typeof volRaw !== 'object') {
      const v = num(volRaw);
      if (v !== null && v >= 0) f.volume = v;
    }
    const tsRaw = firstDefined(obj, ['lp_time', 'ts', 'time', 'timestamp', 'updated_at', 'updatedAt', 'quote_time', 'quoteTime', 't']);
    const ts = normTs(tsRaw);
    if (ts !== null) f.ts = ts;
    if (f.price === undefined && !(f.bid !== undefined && f.ask !== undefined)) return null;
    // Too many unrelated money fields on one object usually means it is not a
    // single-instrument quote (e.g. an order/portfolio row); still accept when
    // it carries explicit quote markers.
    return f;
  }

  /* ------------------------------- storage -------------------------------- */
  const store = {
    series: new Map(), // key sym|tf|sourceKey -> { symbol, tf, sourceKey, rows: Map, via, sourceText, updatedAt, priority }
    quotes: new Map(), // key symbol -> { symbol, fields, priority, via, sourceText, updatedAt }
    symbols: new Map(), // raw symbol -> last seen ms
    chart: { symbol: '', tf: '' },
  };
  const qsSymbols = new Map(); // TV quote session id -> [raw symbols]
  const csMap = new Map(); // TV chart series session id -> { symbol, tf } (main series)
  const tvAliases = new Map(); // TV chart session id -> { symbol alias -> resolved symbol }
  const tvSeries = new Map(); // TV "csId|seriesId" -> { alias, symbol, tf }
  const tvMainSeries = new Map(); // TV chart session id -> main seriesId
  const liveState = { queue: [], timer: null, lastQuote: '', lastBar: Object.create(null) };
  let socketSeq = 0;

  function noteSymbol(symbol) {
    if (!symbol) return;
    store.symbols.delete(symbol);
    store.symbols.set(symbol, Date.now());
    while (store.symbols.size > MAX_SYMBOLS) store.symbols.delete(store.symbols.keys().next().value);
  }

  function trimRowsMap(rows) {
    if (rows.size <= MAX_STORED_BARS) return;
    const keys = Array.from(rows.keys()).sort((a, b) => a - b);
    const drop = keys.length - MAX_STORED_BARS;
    for (let i = 0; i < drop; i++) rows.delete(keys[i]);
  }

  function capMap(map, max) {
    while (map.size > max) map.delete(map.keys().next().value);
  }

  /* ---------------------------- live stream ------------------------------- */
  // Live feed events for the OmniTrader extension mirror. These are emitted
  // from the host page's own streaming traffic as it arrives (websocket
  // quotes/bars, fetch/XHR updates) — never from historical snapshots or from
  // OmniTrader's backend. Batched every ~120ms and posted to the isolated
  // relay script (content/mirror.js), which forwards them to the extension's
  // stream hub.
  /** Best-effort instrument symbol from the page URL (e.g. /chart/CF:XAUUSD
   * -> XAUUSD). Used only to label otherwise unlabelled host-page payloads
   * (HeatCharting-style APIs omit the symbol because it is in the session /
   * path). Labelled payloads and TradingView resolution keep precedence. */
  function pageFallbackSymbol() {
    try {
      const loc = W.location || {};
      const path = String(loc.pathname || '');
      const m = path.match(/\/(?:chart|symbol|instrument|market)\/([^?#]+)/i);
      if (m) {
        let seg = '';
        try {
          seg = decodeURIComponent(m[1]).replace(/\/+$/, '');
        } catch (_err) {
          seg = String(m[1]).replace(/\/+$/, '');
        }
        if (seg.indexOf('/') !== -1) seg = seg.slice(seg.lastIndexOf('/') + 1);
        if (seg.indexOf(':') !== -1) seg = seg.slice(seg.lastIndexOf(':') + 1);
        seg = seg.trim();
        if (seg && seg.length <= 24 && isSymbolLike(seg) && /[A-Za-z]/.test(seg)) return seg;
      }
      if (loc.search) {
        const q = new URLSearchParams(String(loc.search));
        const raw = pickParamSymbol(q);
        if (raw) {
          let seg = raw.trim();
          if (seg.indexOf(':') !== -1) seg = seg.slice(seg.lastIndexOf(':') + 1);
          if (seg && isSymbolLike(seg) && /[A-Za-z]/.test(seg)) return seg;
        }
      }
    } catch (_err) {
      /* ignore */
    }
    return '';
  }

  function liveContext() {
    let host = '';
    let url = '';
    try {
      host = String((W.location && W.location.hostname) || '');
      url = String((W.location && W.location.origin) || '') + String((W.location && W.location.pathname) || '');
    } catch (_err) {
      host = '';
      url = '';
    }
    return {
      adapter: adapter.id,
      adapter_label: adapter.label,
      page_host: host,
      page_url: url,
      chart_symbol: store.chart.symbol || '',
      chart_tf: store.chart.tf || '',
      ts: Date.now(),
    };
  }

  function flushLive() {
    liveState.timer = null;
    if (!liveState.queue.length) return;
    const events = liveState.queue.splice(0, liveState.queue.length);
    try {
      if (W && typeof W.postMessage === 'function') {
        W.postMessage(Object.assign({ __otHostBridge: 'live', events: events }, liveContext()), '*');
      }
    } catch (_err) {
      /* mirroring must never disturb the host page */
    }
  }

  function enqueueLive(event) {
    if (!event) return;
    if (liveState.queue.length >= 240) liveState.queue.shift();
    liveState.queue.push(event);
    if (!liveState.timer) {
      try {
        liveState.timer = setTimeout(flushLive, 120);
      } catch (_err) {
        liveState.timer = null;
        flushLive();
      }
    }
  }

  function emitLiveQuote(sym, q) {
    if (!sym || !q || sym !== store.chart.symbol) return;
    const f = q.fields || {};
    const out = {};
    const keys = ['price', 'bid', 'ask', 'open', 'high', 'low', 'prev_close', 'change', 'change_pct', 'volume', 'ts', 'updated_at'];
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (f[k] !== undefined && f[k] !== null) out[k] = f[k];
    }
    out.via = q.via || 'unknown';
    out.source_text = q.sourceText || '';
    const dedupe = sym + '|' + out.price + '|' + out.bid + '|' + out.ask + '|' + out.ts + '|' + out.updated_at + '|' + out.change + '|' + out.change_pct;
    if (dedupe === liveState.lastQuote) return;
    liveState.lastQuote = dedupe;
    enqueueLive({ kind: 'quote', symbol: sym, quote: out });
  }

  function emitLiveBars(sym, tf, rows, meta) {
    if (!sym || !tf || sym !== store.chart.symbol || !rows || !rows.length) return;
    const last = rows[rows.length - 1];
    const barKey = sym + '|' + tf;
    const dedupe = last[0] + '|' + last[1] + '|' + last[2] + '|' + last[3] + '|' + last[4] + '|' + last[5];
    if (liveState.lastBar[barKey] === dedupe) return;
    liveState.lastBar[barKey] = dedupe;
    const keep = rows.length > 3 ? rows.slice(-3) : rows;
    const outRows = [];
    for (let i = 0; i < keep.length; i++) {
      const r = keep[i];
      if (!r || r.length < 5) continue;
      outRows.push([r[0], r[1], r[2], r[3], r[4], r.length > 5 ? r[5] : 0]);
    }
    if (!outRows.length) return;
    enqueueLive({
      kind: 'bars',
      symbol: sym,
      tf: tf,
      rows: outRows,
      via: (meta && meta.via) || 'unknown',
      source_text: (meta && meta.sourceText) || '',
    });
  }

  /* TradingView symbol references: create_series/modify_series point at an
   * alias (sds_sym_1, ss_1, sds_1, s1) resolved by resolve_symbol /
   * symbol_resolved. Aliases are NOT tickers and must never be stored as the
   * chart symbol. */
  function isTvAliasRef(value) {
    return typeof value === 'string' && /^(sds_sym_\d+|ss_\d+|sym_\d+|sds_\d+|s\d+)$/i.test(value.trim());
  }

  function isTvInternalSymbol(value) {
    return typeof value === 'string' && /^(INTERNAL|SEASONALS):/i.test(value.trim());
  }

  function tvAliasMap(csId) {
    let m = tvAliases.get(csId);
    if (!m) {
      m = Object.create(null);
      tvAliases.set(csId, m);
      capMap(tvAliases, 64);
    }
    return m;
  }

  function tvSetChart(csId, ctx) {
    if (!ctx || !ctx.symbol) return;
    if (isTvAliasRef(ctx.symbol) || isTvInternalSymbol(ctx.symbol)) return;
    const cur = csMap.get(csId) || { symbol: '', tf: '' };
    cur.symbol = ctx.symbol;
    if (ctx.tf) cur.tf = ctx.tf;
    csMap.set(csId, cur);
    // Only the main series of the chart session drives the chart symbol:
    // studies (create_study), seasonality/compare auxiliary series and other
    // panels on the page never overwrite what the chart is showing.
    store.chart.symbol = ctx.symbol;
    if (ctx.tf) store.chart.tf = ctx.tf;
    // Announce the chart symbol's already-captured live quote once it is
    // known (qsd frames can arrive before resolve_symbol is processed).
    const existing = store.quotes.get(ctx.symbol);
    if (existing) emitLiveQuote(ctx.symbol, existing);
  }

  function tvApplyAlias(csId, alias, symbol) {
    if (!csId || !alias || !symbol) return;
    if (isTvAliasRef(symbol) || isTvInternalSymbol(symbol)) return;
    tvAliasMap(csId)[alias] = symbol;
    noteSymbol(symbol);
    for (const [key, ctx] of tvSeries) {
      if (key.indexOf(csId + '|') === 0 && (ctx.alias === alias || !ctx.symbol || isTvAliasRef(ctx.symbol))) {
        if (!ctx.alias || ctx.alias === alias) {
          ctx.symbol = symbol;
          if (tvMainSeries.get(csId) === key.slice(csId.length + 1)) tvSetChart(csId, ctx);
        }
      }
    }
  }

  function tvRegisterSeries(csId, seriesId, alias, symbol, tf) {
    if (!csId) return;
    const sid = seriesId || 'sds_1';
    const key = csId + '|' + sid;
    const prev = tvSeries.get(key) || {};
    let sym = symbol || '';
    if (!sym && alias && tvAliasMap(csId)[alias]) sym = tvAliasMap(csId)[alias];
    if (!sym && prev.symbol && !isTvAliasRef(prev.symbol)) sym = prev.symbol;
    const entry = {
      alias: alias || prev.alias || '',
      symbol: sym,
      tf: tf || prev.tf || '',
    };
    tvSeries.set(key, entry);
    capMap(tvSeries, 128);
    if (!tvMainSeries.has(csId)) tvMainSeries.set(csId, sid);
    if (tvMainSeries.get(csId) === sid) {
      // Resolve through the alias map if it arrives later (symbol_resolved).
      if (!entry.symbol || isTvAliasRef(entry.symbol)) {
        const a = entry.alias && tvAliasMap(csId)[entry.alias];
        if (a) entry.symbol = a;
      }
      tvSetChart(csId, entry);
    }
  }

  function tvSeriesCtx(csId, seriesId) {
    const cs = csMap.get(csId) || null;
    if (csId && seriesId) {
      const s = tvSeries.get(csId + '|' + seriesId);
      if (s && s.symbol) {
        return { symbol: s.symbol, tf: s.tf || (cs && cs.tf) || '' };
      }
    }
    return { symbol: cs && cs.symbol ? cs.symbol : '', tf: cs && cs.tf ? cs.tf : '' };
  }

  function capSeriesStore() {
    if (store.series.size <= MAX_SERIES_ENTRIES) return;
    const entries = Array.from(store.series.values()).sort((a, b) => (a.priority - b.priority) || (a.updatedAt - b.updatedAt));
    const drop = store.series.size - MAX_SERIES_ENTRIES;
    for (let i = 0; i < drop; i++) {
      store.series.delete(entries[i].symbol + '|' + entries[i].tf + '|' + entries[i].sourceKey);
    }
  }

  function addBars(symbol, tf, rows, meta) {
    if (!rows || !rows.length) return;
    const finalTf = tf || inferTfFromRows(rows);
    if (!finalTf || ALLOWED_TFS.indexOf(finalTf) === -1) return;
    let sym = String(symbol || '').slice(0, 48);
    if (!sym) sym = String(store.chart.symbol || '').slice(0, 48) || pageFallbackSymbol();
    if (sym && !store.chart.symbol && !isTvAliasRef(sym) && !isTvInternalSymbol(sym)) {
      store.chart.symbol = sym;
      if (finalTf) store.chart.tf = finalTf;
    }
    const sourceKey = meta.sourceKey || 'unknown';
    const key = sym + '|' + finalTf + '|' + sourceKey;
    let entry = store.series.get(key);
    if (!entry) {
      if (store.series.size >= MAX_SERIES_ENTRIES * 2) capSeriesStore();
      entry = {
        symbol: sym,
        tf: finalTf,
        sourceKey,
        rows: new Map(),
        via: meta.via || 'unknown',
        sourceText: meta.sourceText || '',
        updatedAt: 0,
        priority: meta.priority || 1,
      };
      store.series.set(key, entry);
    }
    const now = nowSec();
    const maxTs = now + MAX_FUTURE_SKEW;
    const start = Math.max(0, rows.length - 6000);
    let added = 0;
    const accepted = [];
    for (let i = start; i < rows.length; i++) {
      const row = rows[i];
      if (!row || row[0] > maxTs || row[0] < MIN_TS) continue;
      entry.rows.set(row[0], row);
      added += 1;
      accepted.push(row);
      if (accepted.length > 5) accepted.shift();
    }
    if (!added) return;
    entry.via = meta.via || entry.via;
    entry.sourceText = meta.sourceText || entry.sourceText;
    entry.priority = Math.max(entry.priority, meta.priority || 1);
    entry.updatedAt = now;
    if (sym) noteSymbol(sym);
    trimRowsMap(entry.rows);
    capSeriesStore();
    emitLiveBars(sym, finalTf, accepted, { via: entry.via, sourceText: entry.sourceText });
  }

  function evictQuote() {
    let victimKey = null;
    let victim = null;
    for (const [key, q] of store.quotes) {
      if (!victim || q.priority < victim.priority || (q.priority === victim.priority && q.updatedAt < victim.updatedAt)) {
        victim = q;
        victimKey = key;
      }
    }
    if (victimKey !== null) store.quotes.delete(victimKey);
  }

  function upsertQuote(symbol, fields, meta) {
    if (!fields) return;
    const hasPrice = fields.price !== undefined && fields.price > 0;
    const hasBbo = fields.bid !== undefined && fields.bid > 0 && fields.ask !== undefined && fields.ask > 0;
    if (!hasPrice && !hasBbo) return;
    const sym = String(symbol || '').slice(0, 48);
    let q = store.quotes.get(sym);
    if (!q) {
      if (store.quotes.size >= MAX_QUOTES) evictQuote();
      q = { symbol: sym, fields: {}, priority: 0, via: 'unknown', sourceText: '', updatedAt: 0, tsBased: false };
      store.quotes.set(sym, q);
    }
    const keys = ['price', 'bid', 'ask', 'open', 'high', 'low', 'prev_close', 'change', 'change_pct', 'volume'];
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      if (fields[k] !== undefined && fields[k] !== null) q.fields[k] = fields[k];
    }
    const now = nowSec();
    // A payload with its own timestamp drives freshness; otherwise the
    // receive time is used, so a later snapshot can age the quote honestly.
    if (fields.ts !== undefined) {
      if (q.fields.ts === undefined || fields.ts >= q.fields.ts) q.fields.ts = fields.ts;
      if (!q.tsBased || q.fields.updated_at === undefined || fields.ts >= q.fields.updated_at) {
        q.fields.updated_at = fields.ts;
      }
      q.tsBased = true;
    } else {
      q.fields.updated_at = now;
      q.tsBased = false;
    }
    const prio = meta.priority || 1;
    if (prio >= q.priority) {
      q.priority = prio;
      q.via = meta.via || q.via;
      q.sourceText = meta.sourceText || q.sourceText;
    }
    q.updatedAt = now;
    if (sym) noteSymbol(sym);
    emitLiveQuote(sym, q);
  }

  /* --------------------------- generic payload walk ----------------------- */
  function ingestPayload(root, baseCtx, meta) {
    if (root === null || root === undefined || typeof root !== 'object') return;
    let baseSym = baseCtx && typeof baseCtx.symbol === 'string' ? baseCtx.symbol.slice(0, 48) : '';
    const baseTf = baseCtx && typeof baseCtx.tf === 'string' && ALLOWED_TFS.indexOf(baseCtx.tf) !== -1 ? baseCtx.tf : '';
    if (!baseSym) baseSym = String(store.chart.symbol || '').slice(0, 48) || pageFallbackSymbol();
    if (!store.chart.symbol && baseSym && !isTvAliasRef(baseSym) && !isTvInternalSymbol(baseSym)) {
      store.chart.symbol = baseSym;
      if (baseTf) store.chart.tf = baseTf;
    }
    const barItems = [];
    const quoteItems = [];
    let budget = MAX_NODES;
    const stack = [{ node: root, sym: baseSym, tf: baseTf, depth: 0 }];
    while (stack.length && budget > 0) {
      budget -= 1;
      const fr = stack.pop();
      const node = fr.node;
      if (node === null || node === undefined) continue;
      if (typeof node !== 'object') continue;
      if (Array.isArray(node)) {
        const single = barFromArray(node);
        if (single) {
          barItems.push({ sym: fr.sym, tf: fr.tf, row: single });
          continue;
        }
        if (fr.depth >= MAX_DEPTH) continue;
        const len = Math.min(node.length, 3000);
        for (let i = len - 1; i >= 0; i--) {
          const child = node[i];
          if (child !== null && typeof child === 'object') {
            stack.push({ node: child, sym: fr.sym, tf: fr.tf, depth: fr.depth + 1 });
          }
        }
        continue;
      }
      if (fr.depth > MAX_DEPTH) continue;
      const cols = barsFromColumns(node);
      if (cols && cols.length) {
        for (let i = 0; i < cols.length; i++) barItems.push({ sym: fr.sym, tf: fr.tf, row: cols[i] });
        continue;
      }
      const objBar = barFromObject(node);
      if (objBar) {
        barItems.push({ sym: fr.sym, tf: fr.tf, row: objBar });
        continue;
      }
      let sym = fr.sym;
      let tf = fr.tf;
      const hs = symbolFromObject(node);
      if (hs) sym = hs;
      const ht = tfFromObject(node);
      if (ht) tf = ht;
      const qf = quoteFieldsFrom(node);
      if (qf) quoteItems.push({ sym, fields: qf });
      if (fr.depth >= MAX_DEPTH) continue;
      const keys = Object.keys(node);
      const maxKeys = Math.min(keys.length, 160);
      for (let i = maxKeys - 1; i >= 0; i--) {
        const child = node[keys[i]];
        if (child !== null && typeof child === 'object') {
          stack.push({ node: child, sym, tf, depth: fr.depth + 1 });
        }
      }
    }

    if (!barItems.length && !quoteItems.length) return;

    const groups = new Map();
    const untagged = new Map();
    for (let i = 0; i < barItems.length; i++) {
      const item = barItems[i];
      if (item.tf && ALLOWED_TFS.indexOf(item.tf) !== -1) {
        const key = item.sym + '\u0000' + item.tf;
        let arr = groups.get(key);
        if (!arr) {
          arr = [];
          groups.set(key, arr);
        }
        arr.push(item.row);
      } else {
        let arr = untagged.get(item.sym);
        if (!arr) {
          arr = [];
          untagged.set(item.sym, arr);
        }
        arr.push(item.row);
      }
    }
    for (const [sym, rows] of untagged) {
      const tf = tfForBars('', rows);
      if (!tf) continue;
      const key = sym + '\u0000' + tf;
      let arr = groups.get(key);
      if (!arr) {
        arr = [];
        groups.set(key, arr);
      }
      for (let i = 0; i < rows.length; i++) arr.push(rows[i]);
    }
    for (const [key, rows] of groups) {
      const idx = key.lastIndexOf('\u0000');
      const sym = key.slice(0, idx);
      const tf = key.slice(idx + 1);
      addBars(sym, tf, rows, meta);
    }
    for (let i = 0; i < quoteItems.length; i++) {
      const q = quoteItems[i];
      upsertQuote(q.sym, q.fields, meta);
    }
  }

  function scanHints(node, budget) {
    const out = { symbol: '', tf: '' };
    if (!node || typeof node !== 'object') return out;
    let left = budget || 150;
    const stack = [{ node, depth: 0 }];
    while (stack.length && left > 0) {
      left -= 1;
      const fr = stack.pop();
      const cur = fr.node;
      if (!cur || typeof cur !== 'object') continue;
      if (Array.isArray(cur)) {
        if (fr.depth >= 4) continue;
        const len = Math.min(cur.length, 40);
        for (let i = len - 1; i >= 0; i--) {
          const c = cur[i];
          if (c !== null && typeof c === 'object') stack.push({ node: c, depth: fr.depth + 1 });
        }
        continue;
      }
      if (!out.symbol) {
        const s = symbolFromObject(cur);
        if (s) out.symbol = s;
      }
      if (!out.tf) {
        const t = tfFromObject(cur);
        if (t) out.tf = t;
      }
      if (out.symbol && out.tf) break;
      if (fr.depth >= 4) continue;
      const keys = Object.keys(cur);
      const maxKeys = Math.min(keys.length, 30);
      for (let i = maxKeys - 1; i >= 0; i--) {
        const c = cur[cur[keys[i]]];
        if (c !== null && typeof c === 'object') stack.push({ node: c, depth: fr.depth + 1 });
      }
    }
    return out;
  }

  /* --------------------- TradingView framed protocol ---------------------- */
  function parseFramed(text) {
    const out = [];
    const n = text.length;
    let i = text.indexOf('~m~');
    let guard = 0;
    while (i !== -1 && i < n && guard < 400) {
      guard += 1;
      const lenStart = i + 3;
      const lenEnd = text.indexOf('~m~', lenStart);
      if (lenEnd === -1) break;
      const lenStr = text.slice(lenStart, lenEnd);
      if (!/^\d{1,8}$/.test(lenStr)) {
        i = text.indexOf('~m~', lenStart);
        continue;
      }
      const len = Number(lenStr);
      const start = lenEnd + 3;
      const end = Math.min(n, start + len);
      const body = text.slice(start, end);
      if (body && (body.charAt(0) === '{' || body.charAt(0) === '[')) {
        try {
          out.push(JSON.parse(body));
        } catch (_err) {
          /* ignore malformed frame */
        }
      }
      i = end < n ? text.indexOf('~m~', end) : -1;
    }
    return out;
  }

  function looksInteresting(text) {
    const tokens = [
      '"lp"', '"bid"', '"ask"', '"ohlc"', '"ohlcv"', '"candles"', '"klines"',
      '"bars"', '"quotes"', '"ticker"', '"symbol"', '"resolution"', '"interval"',
      '"timeframe"', '"granularity"', '"price"', '"close"', '"timestamp"',
    ];
    for (let i = 0; i < tokens.length; i++) {
      if (text.indexOf(tokens[i]) !== -1) return true;
    }
    // Columnar arrays like {"t":[...],"o":[...],"h":[...],"l":[...],"c":[...]}.
    const head = text.slice(0, 2000);
    return /"(t|o|h|l|c)":\s*\[/.test(head);
  }

  function extractSeriesOptions(p) {
    const out = { symbol: '', tf: '' };
    for (let i = 0; i < p.length; i++) {
      const item = p[i];
      if (item && typeof item === 'object' && !Array.isArray(item)) {
        if (!out.symbol) out.symbol = symbolFromObject(item);
        if (!out.tf) out.tf = tfFromObject(item);
        continue;
      }
      if (typeof item === 'string' && item.length > 60 && item.indexOf('{') !== -1) {
        const idx = item.indexOf('{');
        if (!out.symbol || !out.tf) {
          try {
            const obj = JSON.parse(item.slice(idx));
            if (!out.symbol) out.symbol = symbolFromObject(obj);
            if (!out.tf) out.tf = tfFromObject(obj);
          } catch (_err) {
            /* ignore */
          }
        }
      }
    }
    if (!out.symbol) {
      for (let i = 1; i < p.length; i++) {
        const item = p[i];
        if (typeof item !== 'string') continue;
        if (/^(s\d+|cs_[\w-]+)$/i.test(item)) continue;
        if (isSymbolLike(item) && /[A-Za-z]/.test(item)) {
          out.symbol = item.trim();
          break;
        }
      }
    }
    return out;
  }

  function tvResolveSeriesSymbol(csId, p, found) {
    const aliases = tvAliasMap(csId);
    const consider = (item) => {
      if (item === null || item === undefined) return '';
      if (typeof item === 'string') {
        const t = item.trim();
        if (!t) return '';
        if (aliases[t]) return aliases[t];
        if (isTvAliasRef(t)) return '';
        if (/^(cs_[\w-]+|\d+[A-Za-z]?)$/i.test(t)) return '';
        if (t.charAt(0) === '=' || t.charAt(0) === '{') return resolveSymbolParam(t);
        if (isSymbolLike(t)) return resolveSymbolParam(t);
        return '';
      }
      if (typeof item === 'object') return symbolFromObject(item);
      return '';
    };
    // TradingView create_series/modify_series: p = [csId, seriesId, type,
    // symbolRef(alias or object), resolution, bars, ...].
    let sym = consider(p.length > 3 ? p[3] : '');
    if (!sym && found && found.symbol && !isTvAliasRef(found.symbol)) sym = found.symbol;
    if (!sym) {
      for (let i = 2; i < p.length && !sym; i++) sym = consider(p[i]);
    }
    return sym;
  }

  function handleTvOutgoing(obj) {
    const m = obj.m;
    const p = Array.isArray(obj.p) ? obj.p : [];
    if (m === 'quote_create_session') {
      const id = typeof p[0] === 'string' ? p[0] : '';
      if (id && !qsSymbols.has(id)) qsSymbols.set(id, []);
      return;
    }
    if (m === 'quote_add_symbols' || m === 'quote_fast_symbols' || m === 'quote_remove_symbols') {
      const id = typeof p[0] === 'string' ? p[0] : '';
      if (!id) return;
      let list = qsSymbols.get(id);
      if (!list) {
        list = [];
        qsSymbols.set(id, list);
      }
      for (let i = 1; i < p.length; i++) {
        const raw = resolveSymbolParam(p[i]);
        if (!raw) continue;
        if (m === 'quote_remove_symbols') {
          const idx = list.indexOf(raw);
          if (idx !== -1) list.splice(idx, 1);
        } else if (list.indexOf(raw) === -1) {
          list.push(raw);
        }
      }
      capMap(qsSymbols, 32);
      return;
    }
    if (m === 'resolve_symbol') {
      // resolve_symbol p = [csId, alias, "={...symbol...}" | "EXCHANGE:TICKER"].
      const csId = typeof p[0] === 'string' ? p[0] : '';
      if (!csId) return;
      const alias = typeof p[1] === 'string' ? p[1].trim() : '';
      const sym = resolveSymbolParam(p[2] !== undefined ? p[2] : p[1]);
      if (alias && sym && alias !== sym) tvAliasMap(csId)[alias] = sym;
      if (sym && !isTvAliasRef(sym)) {
        noteSymbol(sym);
        // If a series in this session already referenced this alias (e.g.
        // create_series arrived first), backfill its resolved symbol.
        for (const [key, ctx] of tvSeries) {
          if (key.indexOf(csId + '|') !== 0) continue;
          if ((alias && ctx.alias === alias) || (ctx.alias && tvAliasMap(csId)[ctx.alias] === sym)) {
            if (!ctx.symbol || isTvAliasRef(ctx.symbol) || ctx.alias === alias) {
              ctx.symbol = sym;
              if (tvMainSeries.get(csId) === key.slice(csId.length + 1)) tvSetChart(csId, ctx);
            }
          }
        }
      }
      return;
    }
    if (m === 'create_study') {
      // Studies/indicators (e.g. study id "ST1") are overlays on the chart's
      // symbol — never treat their ids or inputs as the chart symbol/tf.
      return;
    }
    if (m === 'create_series' || m === 'modify_series') {
      const csId = typeof p[0] === 'string' ? p[0] : '';
      if (!csId) return;
      const seriesId = typeof p[1] === 'string' ? p[1] : '';
      const found = extractSeriesOptions(p);
      const sym = tvResolveSeriesSymbol(csId, p, found);
      // Resolution: p[4] for create_series/modify_series (e.g. "D", "15", "60").
      let tf = '';
      const resRaw = p.length > 4 ? p[4] : undefined;
      if (resRaw !== undefined && resRaw !== null && (typeof resRaw === 'string' || typeof resRaw === 'number')) {
        tf = tfFromLabel(resRaw);
      }
      if (!tf) tf = found.tf;
      if (!tf) {
        for (let i = 2; i < p.length && !tf; i++) {
          if (typeof p[i] === 'string' || typeof p[i] === 'number') tf = tfFromLabel(p[i]);
        }
      }
      const aliasRef = typeof p[3] === 'string' && isTvAliasRef(p[3]) ? p[3].trim() : '';
      tvRegisterSeries(csId, seriesId, aliasRef, sym, tf);
      capMap(csMap, 64);
      return;
    }
    if (m === 'remove_series') {
      const csId = typeof p[0] === 'string' ? p[0] : '';
      const seriesId = typeof p[1] === 'string' ? p[1] : '';
      if (csId && seriesId) tvSeries.delete(csId + '|' + seriesId);
      if (csId && (!seriesId || tvMainSeries.get(csId) === seriesId)) {
        csMap.delete(csId);
        tvMainSeries.delete(csId);
      }
    }
  }

  function handleQsd(p, socketInfo) {
    const src = adapter.label + ' WebSocket';
    const sessionId = typeof p[0] === 'string' && p[0].indexOf('qs_') === 0 ? p[0] : '';
    const mapped = (sessionId && qsSymbols.get(sessionId)) || [];
    const items = [];
    for (let i = sessionId ? 1 : 0; i < p.length; i++) items.push(p[i]);
    for (let i = 0; i < items.length; i++) {
      const item = items[i];
      if (!item || typeof item !== 'object') continue;
      if (Array.isArray(item)) {
        for (let j = 0; j < item.length; j++) {
          if (item[j] && typeof item[j] === 'object') items.push(item[j]);
        }
        continue;
      }
      let sym = '';
      const nameKeys = ['n', 'name', 'symbol', 'ticker', 'pro_name', 'full_name'];
      for (let k = 0; k < nameKeys.length; k++) {
        const raw = item[nameKeys[k]];
        if (typeof raw === 'string' && isSymbolLike(raw)) {
          sym = raw.trim();
          break;
        }
      }
      const v = item.v && typeof item.v === 'object' && !Array.isArray(item.v) ? item.v : null;
      const f = quoteFieldsFrom(v || item);
      if (!f) continue;
      if (!sym) {
        if (v) sym = symbolFromObject(v);
        if (!sym && mapped.length === 1) sym = mapped[0];
      }
      upsertQuote(sym, f, { via: 'websocket', sourceText: src, sourceKey: socketInfo.sourceKey, priority: 3 });
    }
  }

  function handleTvIncoming(obj, socketInfo) {
    const m = obj.m;
    const p = Array.isArray(obj.p) ? obj.p : [];
    const src = adapter.label + ' WebSocket';
    if (m === 'qsd') {
      handleQsd(p, socketInfo);
      return true;
    }
    if (m === 'symbol_resolved') {
      // TradingView sends p = [csId, alias, {resolved symbol info}].
      const csId = typeof p[0] === 'string' ? p[0] : '';
      const alias = typeof p[1] === 'string' ? p[1].trim() : '';
      let sym = resolveSymbolParam(p.length > 2 ? p[2] : p[1]);
      if (sym && isTvAliasRef(sym)) {
        sym = '';
        for (let i = 2; i < p.length; i++) {
          const s = resolveSymbolParam(p[i]);
          if (s && !isTvAliasRef(s)) {
            sym = s;
            break;
          }
        }
      }
      if (csId && sym && !isTvAliasRef(sym)) tvApplyAlias(csId, alias, sym);
      return true;
    }
    if (m === 'du' || m === 'timescale_update' || m === 'series_completed' || m === 'series' || m === 'quote_fast_symbols') {
      const csId = typeof p[0] === 'string' ? p[0] : '';
      const cs = csMap.get(csId) || null;
      const ingestSeries = (seriesId, body) => {
        const ctx = tvSeriesCtx(csId, seriesId);
        const known = Boolean(cs || (seriesId && tvSeries.get(csId + '|' + seriesId)));
        const priority = m === 'du' ? (ctx.symbol ? 4 : 2) : (known ? 3 : 2);
        ingestPayload(body, ctx, { via: 'websocket', sourceText: src, sourceKey: socketInfo.sourceKey, priority });
      };
      // series_completed: p = [csId, seriesId, {s: [...]}]
      if (m === 'series_completed' && typeof p[1] === 'string' && p[2] && typeof p[2] === 'object') {
        ingestSeries(p[1], p[2]);
        return true;
      }
      // timescale_update / du / series: p = [csId, {seriesId: {...}, ...}]
      if ((m === 'timescale_update' || m === 'du' || m === 'series' || m === 'quote_fast_symbols')
          && p[1] && typeof p[1] === 'object' && !Array.isArray(p[1])) {
        let handled = 0;
        const ids = Object.keys(p[1]);
        for (let i = 0; i < ids.length; i++) {
          const val = p[1][ids[i]];
          if (val && typeof val === 'object') {
            ingestSeries(ids[i], val);
            handled += 1;
          }
        }
        if (handled > 0) return true;
      }
      const ctx = tvSeriesCtx(csId, typeof p[1] === 'string' ? p[1] : '');
      const priority = m === 'du' ? (ctx.symbol ? 4 : 2) : (cs ? 3 : 2);
      const body = p.length > 1 ? p.slice(1) : p;
      ingestPayload(body, ctx, { via: 'websocket', sourceText: src, sourceKey: socketInfo.sourceKey, priority });
      return true;
    }
    return false;
  }

  function ctxFromWsUrl(rawUrl) {
    const out = { symbol: '', tf: '' };
    let parsed;
    try {
      parsed = new URL(String(rawUrl || ''), (W.location && W.location.href) || 'https://localhost/');
    } catch (_err) {
      return out;
    }
    if (parsed.protocol !== 'ws:' && parsed.protocol !== 'wss:') return out;
    try {
      const q = parsed.searchParams;
      out.symbol = pickParamSymbol(q);
      out.tf = pickParamTf(q);
    } catch (_err) {
      /* ignore */
    }
    return out;
  }

  function handleWsIncoming(socketInfo, text) {
    if (typeof text !== 'string' || text.length < 8 || text.length > MAX_WS_TEXT) return;
    const framed = text.indexOf('~m~') !== -1;
    let frames;
    if (framed) {
      frames = parseFramed(text);
    } else {
      if (text.charAt(0) !== '{' && text.charAt(0) !== '[') return;
      if (!looksInteresting(text)) {
        const barArrayHint = text.charAt(0) === '[' && /^\[\s*\[?\s*"?\d{9,13}/.test(text.slice(0, 200));
        if (!barArrayHint) return;
      }
      try {
        frames = [JSON.parse(text)];
      } catch (_err) {
        return;
      }
    }
    if (!frames.length) return;
    for (let i = 0; i < frames.length; i++) {
      const obj = frames[i];
      if (!obj || typeof obj !== 'object') continue;
      if (!Array.isArray(obj) && typeof obj.m === 'string') {
        if (handleTvIncoming(obj, socketInfo)) continue;
      }
      // Non-TV payload; if it arrived inside TV framing it may still carry
      // chart data (some charting-library variants), so ingest it too.
      ingestPayload(obj, socketInfo.ctx, {
        via: 'websocket',
        sourceText: adapter.label + ' WebSocket',
        sourceKey: socketInfo.sourceKey,
        priority: socketInfo.mapped ? 3 : 2,
      });
    }
  }

  function handleWsOutgoing(socketInfo, text) {
    if (typeof text !== 'string' || text.length < 8 || text.length > 65536) return;
    const framed = text.indexOf('~m~') !== -1;
    let frames;
    if (framed) {
      frames = parseFramed(text);
    } else {
      if (text.charAt(0) !== '{' && text.charAt(0) !== '[') return;
      if (!looksInteresting(text)) return;
      try {
        frames = [JSON.parse(text)];
      } catch (_err) {
        return;
      }
    }
    for (let i = 0; i < frames.length; i++) {
      const obj = frames[i];
      if (!obj || typeof obj !== 'object' || Array.isArray(obj)) continue;
      if (typeof obj.m === 'string') {
        handleTvOutgoing(obj);
        continue;
      }
      const hints = scanHints(obj, 120);
      if (hints.symbol) socketInfo.ctx.symbol = hints.symbol;
      if (hints.tf) socketInfo.ctx.tf = hints.tf;
    }
  }

  /* ------------------------------- fetch/XHR ------------------------------ */
  function isOwnBackend(urlObj) {
    if (!urlObj) return false;
    const host = urlObj.hostname;
    const port = urlObj.port || (urlObj.protocol === 'https:' ? '443' : '80');
    return (host === '127.0.0.1' || host === 'localhost') && (port === '8000' || port === '5173');
  }

  function pickParamSymbol(params) {
    const keys = ['symbol', 'ticker', 'instrument', 'pair', 'symbolName', 'code'];
    for (let i = 0; i < keys.length; i++) {
      const raw = params.get(keys[i]);
      if (raw && isSymbolLike(raw)) return raw.trim();
    }
    return '';
  }

  function pickParamTf(params) {
    const res = params.get('resolution') || params.get('res');
    if (res) {
      const tf = tfFromLabel(res);
      if (tf) return tf;
    }
    const iv = params.get('interval') || params.get('timeframe') || params.get('tf');
    if (iv) {
      const tf = tfFromLabel(iv);
      if (tf) return tf;
    }
    const g = params.get('granularity') || params.get('period');
    if (g) {
      const tf = tfFromSeconds(g);
      if (tf) return tf;
    }
    return '';
  }

  function parseUrlCtx(rawUrl) {
    const out = { symbol: '', tf: '', pathKey: '' };
    let parsed;
    try {
      parsed = new URL(String(rawUrl || ''), (W.location && W.location.href) || 'https://localhost/');
    } catch (_err) {
      return out;
    }
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return out;
    out.pathKey = (parsed.hostname || '') + (parsed.pathname || '/');
    try {
      out.symbol = pickParamSymbol(parsed.searchParams);
      out.tf = pickParamTf(parsed.searchParams);
    } catch (_err) {
      /* ignore */
    }
    return out;
  }

  function contextFromBody(body) {
    const out = { symbol: '', tf: '' };
    if (typeof body !== 'string' || !body || body.length > 8192) return out;
    const text = body.trim();
    if (!text) return out;
    if (text.charAt(0) === '{' || text.charAt(0) === '[') {
      try {
        const obj = JSON.parse(text);
        const hints = scanHints(obj, 150);
        out.symbol = hints.symbol;
        out.tf = hints.tf;
      } catch (_err) {
        /* ignore */
      }
    } else if (text.indexOf('=') !== -1 && text.indexOf('\n') === -1) {
      try {
        const p = new URLSearchParams(text);
        out.symbol = pickParamSymbol(p);
        out.tf = pickParamTf(p);
      } catch (_err) {
        /* ignore */
      }
    }
    return out;
  }

  function ingestHttpText(text, rawUrl, ctx, via) {
    if (typeof text !== 'string' || !text || text.length > MAX_HTTP_TEXT) return;
    let first = 0;
    while (first < text.length && first < 64 && /\s/.test(text.charAt(first))) first += 1;
    const head = text.charAt(first);
    if (head !== '{' && head !== '[') return;
    if (!looksInteresting(text)) {
      const barArrayHint = head === '[' && /\[\s*\[?\s*"?\d{9,13}/.test(text.slice(first, first + 200));
      if (!barArrayHint) return;
    }
    let payload;
    try {
      payload = JSON.parse(text);
    } catch (_err) {
      return;
    }
    const urlCtx = parseUrlCtx(rawUrl);
    ingestPayload(
      payload,
      {
        symbol: (ctx && ctx.symbol) || urlCtx.symbol || '',
        tf: (ctx && ctx.tf) || urlCtx.tf || '',
      },
      {
        via: via || 'fetch',
        sourceText: adapter.label + ' ' + (via === 'xhr' ? 'XHR' : 'fetch'),
        sourceKey: 'http:' + (urlCtx.pathKey || 'endpoint'),
        priority: 2,
      }
    );
  }

  function inspectFetchResponse(res, reqUrl, ctx, via) {
    if (!res || res.type === 'opaque' || res.type === 'opaqueredirect') return;
    if (typeof res.ok === 'boolean' && !res.ok) return;
    let urlCtx;
    try {
      urlCtx = new URL(String(reqUrl || ''), (W.location && W.location.href) || 'https://localhost/');
    } catch (_err) {
      return;
    }
    if (urlCtx.protocol !== 'http:' && urlCtx.protocol !== 'https:') return;
    if (isOwnBackend(urlCtx)) return;
    let ct = '';
    try {
      ct = String((res.headers && typeof res.headers.get === 'function' && res.headers.get('content-type')) || '').toLowerCase();
    } catch (_err) {
      ct = '';
    }
    if (ct && ct.indexOf('json') === -1 && ct.indexOf('text/plain') === -1) return;
    let lenHeader = 0;
    try {
      lenHeader = Number((res.headers && typeof res.headers.get === 'function' && res.headers.get('content-length')) || 0) || 0;
    } catch (_err) {
      lenHeader = 0;
    }
    if (lenHeader > MAX_JSON_FETCH_TEXT) return;
    let copy;
    try {
      copy = res.clone();
    } catch (_err) {
      return;
    }
    Promise.resolve()
      .then(() => copy.text())
      .then((text) => {
        try {
          ingestHttpText(text, urlCtx.href, ctx, via || 'fetch');
        } catch (_err) {
          /* never disturb the host page */
        }
      })
      .catch(() => {});
  }

  function inspectXhr(xhr, req, bodyCtx) {
    if (!xhr || xhr.status < 200 || xhr.status >= 300) return;
    const rawUrl = req.url || (xhr.responseURL || '');
    if (!rawUrl) return;
    let urlCtx;
    try {
      urlCtx = new URL(String(rawUrl), (W.location && W.location.href) || 'https://localhost/');
    } catch (_err) {
      return;
    }
    if (urlCtx.protocol !== 'http:' && urlCtx.protocol !== 'https:') return;
    if (isOwnBackend(urlCtx)) return;
    let ct = '';
    try {
      ct = String(xhr.getResponseHeader('content-type') || '').toLowerCase();
    } catch (_err) {
      ct = '';
    }
    if (ct && ct.indexOf('json') === -1 && ct.indexOf('text/plain') === -1) return;
    const ctx = { symbol: (bodyCtx && bodyCtx.symbol) || '', tf: (bodyCtx && bodyCtx.tf) || '' };
    const type = xhr.responseType || '';
    if (type === '' || type === 'text') {
      let text = '';
      try {
        text = xhr.responseText;
      } catch (_err) {
        return;
      }
      try {
        ingestHttpText(text, urlCtx.href, ctx, 'xhr');
      } catch (_err) {
        /* ignore */
      }
      return;
    }
    if (type === 'json') {
      try {
        const resp = xhr.response;
        if (resp && typeof resp === 'object') {
          ingestPayload(resp, { symbol: ctx.symbol || parseUrlCtx(urlCtx.href).symbol, tf: ctx.tf || parseUrlCtx(urlCtx.href).tf }, {
            via: 'xhr',
            sourceText: adapter.label + ' XHR',
            sourceKey: 'http:' + parseUrlCtx(urlCtx.href).pathKey,
            priority: 2,
          });
        }
      } catch (_err) {
        /* ignore */
      }
    }
  }

  const xhrRequests = new WeakMap();
  const socketInfos = new WeakMap();

  /* --------------------------------- hooks -------------------------------- */
  function installWebSocketHook() {
    const NativeWS = W.WebSocket;
    if (typeof NativeWS !== 'function') return;
    function PatchedWebSocket(url, protocols) {
      const ws = arguments.length > 1 && protocols !== undefined
        ? new NativeWS(url, protocols)
        : new NativeWS(url);
      try {
        attachSocket(ws, url);
      } catch (_err) {
        /* keep page working even if capture fails */
      }
      return ws;
    }
    PatchedWebSocket.prototype = NativeWS.prototype;
    const statics = ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED'];
    for (let i = 0; i < statics.length; i++) {
      try {
        Object.defineProperty(PatchedWebSocket, statics[i], { value: NativeWS[statics[i]], enumerable: true });
      } catch (_err) {
        /* ignore */
      }
    }
    try {
      W.WebSocket = PatchedWebSocket;
    } catch (_err) {
      /* ignore */
    }
  }

  function attachSocket(ws, rawUrl) {
    if (!ws || socketInfos.has(ws)) return;
    socketSeq += 1;
    let urlText = '';
    try {
      urlText = new URL(String(rawUrl || ''), (W.location && W.location.href) || 'https://localhost/').href;
    } catch (_err) {
      urlText = String(rawUrl || '');
    }
    const info = {
      id: socketSeq,
      url: urlText,
      sourceKey: 'ws:' + adapter.id + ':' + socketSeq,
      ctx: ctxFromWsUrl(urlText),
      mapped: false,
    };
    socketInfos.set(ws, info);
    try {
      const origSend = ws.send;
      ws.send = function otHostSend(data) {
        try {
          if (typeof data === 'string') handleWsOutgoing(info, data);
        } catch (_err) {
          /* ignore */
        }
        return origSend.apply(this, arguments);
      };
    } catch (_err) {
      /* ignore */
    }
    try {
      ws.addEventListener('message', (ev) => {
        try {
          if (ev && typeof ev.data === 'string') {
            if (info.ctx.symbol || info.ctx.tf) info.mapped = true;
            handleWsIncoming(info, ev.data);
          }
        } catch (_err) {
          /* ignore */
        }
      });
    } catch (_err) {
      /* ignore */
    }
  }

  function installFetchHook() {
    const nativeFetch = W.fetch;
    if (typeof nativeFetch !== 'function') return;
    W.fetch = function otHostFetch(input, init) {
      const promise = nativeFetch.apply(this, arguments);
      try {
        const reqUrl = typeof input === 'string'
          ? input
          : (input && typeof input.url === 'string' ? input.url : String(input || ''));
        if (reqUrl) {
          const bodyCtx = init ? contextFromBody(init.body) : { symbol: '', tf: '' };
          promise.then(
            (res) => {
              try {
                inspectFetchResponse(res, reqUrl, bodyCtx, 'fetch');
              } catch (_err) {
                /* ignore */
              }
            },
            () => {}
          );
        }
      } catch (_err) {
        /* ignore */
      }
      return promise;
    };
  }

  function installXhrHook() {
    const XHR = W.XMLHttpRequest;
    if (!XHR || !XHR.prototype) return;
    const origOpen = XHR.prototype.open;
    const origSend = XHR.prototype.send;
    if (typeof origOpen !== 'function' || typeof origSend !== 'function') return;
    XHR.prototype.open = function otHostOpen(method, url) {
      try {
        xhrRequests.set(this, { method: String(method || 'GET'), url: String(url || '') });
      } catch (_err) {
        /* ignore */
      }
      return origOpen.apply(this, arguments);
    };
    XHR.prototype.send = function otHostSend(body) {
      try {
        const req = xhrRequests.get(this);
        if (req) {
          const bodyCtx = contextFromBody(body);
          this.addEventListener('load', () => {
            try {
              inspectXhr(this, req, bodyCtx);
            } catch (_err) {
              /* ignore */
            }
          });
        }
      } catch (_err) {
        /* ignore */
      }
      return origSend.apply(this, arguments);
    };
  }

  /* ------------------------------- snapshot ------------------------------- */
  function buildSnapshot() {
    const now = nowSec();
    const grouped = new Map(); // symbol -> Map(tf -> [entries])
    for (const entry of store.series.values()) {
      if (!entry.rows.size) continue;
      let tfMap = grouped.get(entry.symbol);
      if (!tfMap) {
        tfMap = new Map();
        grouped.set(entry.symbol, tfMap);
      }
      let list = tfMap.get(entry.tf);
      if (!list) {
        list = [];
        tfMap.set(entry.tf, list);
      }
      list.push(entry);
    }
    const series = [];
    for (const [sym, tfMap] of grouped) {
      for (const tf of tfMap.keys()) {
        const list = tfMap.get(tf).slice().sort((a, b) => (b.priority - a.priority) || (b.updatedAt - a.updatedAt) || (b.rows.size - a.rows.size));
        const merged = new Map();
        for (let i = 0; i < list.length; i++) {
          const rows = list[i].rows;
          for (const [ts, row] of rows) {
            if (!merged.has(ts)) merged.set(ts, row);
          }
        }
        const keys = Array.from(merged.keys()).sort((a, b) => a - b);
        const keep = keys.slice(-MAX_OUT_BARS);
        const bars = [];
        for (let i = 0; i < keep.length; i++) bars.push(merged.get(keep[i]));
        if (!bars.length) continue;
        const top = list[0];
        series.push({
          symbol: sym,
          tf,
          bars,
          via: top.via,
          source_text: top.sourceText || (adapter.label + ' feed'),
          updated_at: top.updatedAt || now,
        });
      }
    }
    series.sort((a, b) => {
      if (a.symbol !== b.symbol) return a.symbol < b.symbol ? -1 : 1;
      return ALLOWED_TFS.indexOf(a.tf) - ALLOWED_TFS.indexOf(b.tf);
    });

    const quotesOut = [];
    for (const q of store.quotes.values()) {
      const f = q.fields;
      const hasPrice = f.price !== undefined && f.price > 0;
      const hasBbo = f.bid !== undefined && f.bid > 0 && f.ask !== undefined && f.ask > 0;
      if (!hasPrice && !hasBbo) continue;
      const item = {
        symbol: q.symbol,
        bid: f.bid,
        ask: f.ask,
        open: f.open,
        high: f.high,
        low: f.low,
        prev_close: f.prev_close,
        change: f.change,
        change_pct: f.change_pct,
        volume: f.volume,
        ts: f.ts,
        updated_at: f.updated_at || q.updatedAt || now,
        via: q.via || 'unknown',
        source_text: q.sourceText || (adapter.label + ' feed'),
        priority: q.priority || 1,
      };
      if (hasPrice) item.price = f.price;
      quotesOut.push(item);
    }
    // Keep the chart symbol's own quote first: TradingView's quote multiplexer
    // also streams the watchlist/market-overview symbols, and the per-symbol
    // snapshot cap must never push the on-screen instrument's quote out.
    const chartSym = store.chart.symbol || '';
    quotesOut.sort((a, b) => {
      const ac = chartSym && a.symbol === chartSym ? 1 : 0;
      const bc = chartSym && b.symbol === chartSym ? 1 : 0;
      if (ac !== bc) return bc - ac;
      return (b.priority - a.priority) || ((b.updated_at || 0) - (a.updated_at || 0));
    });
    let loc = {};
    try {
      loc = {
        host: String((W.location && W.location.hostname) || ''),
        url: String((W.location && W.location.origin) || '') + String((W.location && W.location.pathname) || ''),
      };
    } catch (_err) {
      loc = { host: '', url: '' };
    }
    return {
      bridge: 'ot-hostbridge',
      version: 1,
      adapter: adapter.id,
      adapter_label: adapter.label,
      page_host: loc.host,
      page_url: loc.url,
      captured_at: Date.now(),
      chart: { symbol: store.chart.symbol || '', tf: store.chart.tf || '' },
      symbols: Array.from(store.symbols.keys()).slice(0, 60),
      quotes: quotesOut.slice(0, 24),
      series: series.slice(0, 60),
      stats: {
        series_stored: store.series.size,
        quotes_stored: store.quotes.size,
        ws_sockets: socketSeq,
      },
    };
  }

  /* ------------------------------- messaging ------------------------------ */
  W.addEventListener('message', (event) => {
    try {
      if (!event) return;
      if (event.source && event.source !== W) return;
      const data = event.data;
      if (!data || typeof data !== 'object' || data.__otHostBridge !== 'request') return;
      const id = typeof data.requestId === 'string' ? data.requestId.slice(0, 80) : '';
      if (!id) return;
      let payload;
      try {
        payload = data.op === 'snapshot' ? buildSnapshot() : { bridge: 'ot-hostbridge', version: 1 };
      } catch (_err) {
        W.postMessage({ __otHostBridge: 'response', requestId: id, ok: false, error: 'Host feed bridge could not build a snapshot.' }, '*');
        return;
      }
      W.postMessage({ __otHostBridge: 'response', requestId: id, ok: true, payload }, '*');
    } catch (_err) {
      /* ignore */
    }
  });

  try {
    installWebSocketHook();
  } catch (_err) {
    /* ignore */
  }
  try {
    installFetchHook();
  } catch (_err) {
    /* ignore */
  }
  try {
    installXhrHook();
  } catch (_err) {
    /* ignore */
  }
})();
