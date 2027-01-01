'use strict';

/** Formatting + safe DOM helpers shared by the floating panel. */
(() => {
  const OT = (globalThis.__otAnalyzer = globalThis.__otAnalyzer || {});
  if (OT.fmt) return;

  const SOURCE_LABELS = {
    host_page: 'Host chart page',
    swissquote: 'Swissquote BBO',
    goldapi: 'gold-api',
    cnbc: 'CNBC',
    twelvedata: 'Twelve Data',
    finnhub: 'Finnhub',
    binance: 'Binance',
    bybit: 'Bybit',
    okx: 'OKX',
    yahoo: 'Yahoo',
    ccxt: 'CCXT',
    alpaca: 'Alpaca',
    polygon: 'Polygon',
    tiingo: 'Tiingo',
    alphavantage: 'Alpha Vantage',
    synthetic: 'Offline synthetic',
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function fmtPrice(value, precision) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
    const digits = Number.isInteger(precision) ? Math.max(0, Math.min(8, precision)) : 2;
    return value.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function fmtNumber(value, digits) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
    return value.toLocaleString('en-US', {
      minimumFractionDigits: digits === undefined ? 0 : digits,
      maximumFractionDigits: digits === undefined ? 2 : digits,
    });
  }

  function fmtSigned(value, digits) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
    const d = digits === undefined ? 2 : digits;
    return (value > 0 ? '+' : '') + value.toFixed(d);
  }

  function fmtPct(value, digits) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
    const d = digits === undefined ? 2 : digits;
    return (value > 0 ? '+' : '') + value.toFixed(d) + '%';
  }

  function fmtAge(seconds) {
    if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return '—';
    if (seconds < 1) return 'just now';
    if (seconds < 60) return Math.round(seconds) + 's ago';
    if (seconds < 3600) return Math.floor(seconds / 60) + 'm ' + Math.round(seconds % 60) + 's ago';
    if (seconds < 86400) return Math.floor(seconds / 3600) + 'h ago';
    return Math.floor(seconds / 86400) + 'd ago';
  }

  function fmtTime(iso) {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  function sourceLabel(source) {
    if (!source) return 'unknown';
    const key = String(source).toLowerCase();
    return SOURCE_LABELS[key] || String(source);
  }

  function actionClass(action) {
    const a = String(action || 'HOLD').toUpperCase();
    return a === 'BUY' ? 'buy' : a === 'SELL' ? 'sell' : 'hold';
  }

  function statusClass(status) {
    const s = String(status || 'unknown').toLowerCase();
    return ['live', 'delayed', 'recent', 'stale', 'closed'].includes(s) ? s : 'unknown';
  }

  /** Only http(s) URLs are ever turned into clickable links. */
  function safeHttpUrl(raw) {
    if (typeof raw !== 'string' || !raw.trim()) return null;
    try {
      const url = new URL(raw.trim());
      if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
      return url.href;
    } catch (_err) {
      return null;
    }
  }

  OT.fmt = {
    el,
    clear,
    fmtPrice,
    fmtNumber,
    fmtSigned,
    fmtPct,
    fmtAge,
    fmtTime,
    sourceLabel,
    actionClass,
    statusClass,
    safeHttpUrl,
  };
})();
