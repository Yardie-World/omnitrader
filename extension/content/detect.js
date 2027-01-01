'use strict';

/**
 * OmniTrader Floating AI Analyzer - symbol / site detection helpers.
 *
 * Runs in the extension's isolated world.  Everything read from the host page
 * is treated as untrusted text: we only extract a normalized ticker and an
 * approximate displayed price, nothing is ever evaluated or injected.
 */
(() => {
  const OT = (globalThis.__otAnalyzer = globalThis.__otAnalyzer || {});
  if (OT.detect) return;

  const FX_CODES = [
    'XAU', 'XAG', 'XPT', 'XPD', 'EUR', 'GBP', 'USD', 'JPY', 'CHF', 'CAD',
    'AUD', 'NZD', 'SEK', 'NOK', 'DKK', 'PLN', 'MXN', 'CNY', 'HKD', 'SGD',
    'ZAR', 'TRY', 'INR', 'BRL', 'KRW', 'CZK', 'HUF',
  ];
  const FX_SET = new Set(FX_CODES);
  const CRYPTO_BASES = [
    'BTC', 'ETH', 'SOL', 'BNB', 'XRP', 'ADA', 'DOGE', 'AVAX', 'DOT', 'LINK',
    'LTC', 'MATIC', 'ATOM', 'UNI', 'ARB', 'OP', 'NEAR', 'APT', 'INJ', 'SUI',
    'FIL', 'TRX', 'SHIB', 'PEPE',
  ];
  const CRYPTO_SET = new Set(CRYPTO_BASES);

  const ALIASES = {
    GOLD: 'XAUUSD',
    GOLDUSD: 'XAUUSD',
    GOLDSPOT: 'XAUUSD',
    XAU: 'XAUUSD',
    SILVER: 'XAGUSD',
    SILVERUSD: 'XAGUSD',
    XAG: 'XAGUSD',
    PLATINUM: 'XPTUSD',
    PALLADIUM: 'XPDUSD',
    US30: '^DJI',
    DOW: '^DJI',
    DJI: '^DJI',
    WS30: '^DJI',
    US500: '^GSPC',
    SPX500: '^GSPC',
    SPX: '^GSPC',
    SPX500USD: '^GSPC',
    NAS100: '^NDX',
    USTEC: '^NDX',
    NDX100: '^NDX',
    US100: '^NDX',
    GER40: '^GDAXI',
    DAX40: '^GDAXI',
    DAX: '^GDAXI',
    DE40: '^GDAXI',
    UK100: '^FTSE',
    FTSE100: '^FTSE',
    JP225: '^N225',
    JPN225: '^N225',
    NIKKEI: '^N225',
    HK50: '^HSI',
    AUS200: '^AXJO',
  };

  const SYMBOL_RE = /^[A-Z0-9^][A-Z0-9./=\-^]{0,23}$/;

  function lookupAlias(text) {
    const compactKey = String(text || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
    if (!compactKey) return null;
    if (ALIASES[compactKey]) return ALIASES[compactKey];
    // Common broker prefixes/suffixes around aliases: "XAUUSD.cash", "GOLD!"
    if (compactKey.length > 5 && ALIASES[compactKey.slice(0, 5)]) {
      return ALIASES[compactKey.slice(0, 5)];
    }
    return null;
  }

  /**
   * Normalize a raw ticker/broker/venue spelling into the app's chart symbol.
   * Mirrors backend `ai_analyzer.normalize_symbol`; returns null if invalid.
   */
  function normalizeSymbol(raw) {
    let s = String(raw == null ? '' : raw).trim().toUpperCase();
    if (!s) return null;
    if (s.includes(':')) s = s.slice(s.lastIndexOf(':') + 1).trim();
    s = s.replace(/\s+/g, '');
    if (!s) return null;
    if (ALIASES[s]) return ALIASES[s];

    let head = s.split('.')[0].split('_')[0].split('-')[0];
    if (head.endsWith('=X')) head = head.slice(0, -2);
    const compact = head.replace(/\//g, '');
    if (
      /^[A-Z]{6,}$/.test(compact) && compact.length > 6 &&
      FX_SET.has(compact.slice(0, 3)) && FX_SET.has(compact.slice(3, 6))
    ) {
      return compact.slice(0, 6);
    }
    if (
      /^[A-Z]{6}$/.test(compact) &&
      FX_SET.has(compact.slice(0, 3)) && FX_SET.has(compact.slice(3, 6))
    ) {
      return compact;
    }
    for (const suffix of ['USDT', 'USDC', 'USD']) {
      if (head.endsWith(suffix)) {
        const base = head.slice(0, -suffix.length);
        if (CRYPTO_SET.has(base)) return base + '/USDT';
      }
    }
    const candidate = s.includes('/') && s.indexOf('/') === s.lastIndexOf('/')
      ? s
      : s.split('.')[0];
    if (!candidate || candidate.length > 24 || candidate.includes('..') || !SYMBOL_RE.test(candidate)) {
      return null;
    }
    return candidate;
  }

  const PAIR_RE = new RegExp(
    '\\b(' + FX_CODES.join('|') + ')\\s*[\\/\\-]?\\s*(' + FX_CODES.join('|') + ')\\b',
    'g'
  );
  const CRYPTO_RE = new RegExp(
    '\\b(' + CRYPTO_BASES.join('|') + ')\\s*[\\/\\-]?\\s*(USDT|USDC|USD)\\b',
    'g'
  );
  const ALIAS_RE = new RegExp('\\b(' + Object.keys(ALIASES).join('|') + ')\\b', 'g');

  /** Extract the most likely instrument from free text (title, URL, label). */
  function symbolFromText(text, allowAliases) {
    const raw = String(text || '').toUpperCase();
    if (!raw) return null;

    // 1) explicit crypto pair, e.g. BTCUSDT / ETH/USD
    let m;
    CRYPTO_RE.lastIndex = 0;
    while ((m = CRYPTO_RE.exec(raw)) !== null) {
      const out = normalizeSymbol(m[1] + '/' + m[2]);
      if (out) return out;
    }
    // 2) FX or spot-metal pair, e.g. XAUUSD, EUR/USD, GBP-JPY
    PAIR_RE.lastIndex = 0;
    while ((m = PAIR_RE.exec(raw)) !== null) {
      if (m[1] !== m[2]) {
        const out = normalizeSymbol(m[1] + m[2]);
        if (out) return out;
      }
    }
    // 3) venue-prefixed tickers (NASDAQ:AAPL, FX:EURUSD) or caret indices
    const prefixed = raw.match(/\b[A-Z]{2,12}:([A-Z0-9.^=\-\/]{1,16})\b/);
    if (prefixed) {
      const out = normalizeSymbol(prefixed[1]);
      if (out) return out;
    }
    const caret = raw.match(/\^[A-Z0-9]{1,10}\b/);
    if (caret) {
      const out = normalizeSymbol(caret[0]);
      if (out) return out;
    }
    if (allowAliases) {
      if (/\bGOLD\s*(SPOT)?\b/.test(raw)) return 'XAUUSD';
      if (/\bSILVER\s*(SPOT)?\b/.test(raw)) return 'XAGUSD';
      ALIAS_RE.lastIndex = 0;
      while ((m = ALIAS_RE.exec(raw)) !== null) {
        const out = ALIASES[m[1]];
        if (out) return out;
      }
    }
    return null;
  }

  function safeQueryParam(name) {
    try {
      const params = new URLSearchParams(window.location.search || '');
      const value = params.get(name);
      return value ? String(value).slice(0, 48) : '';
    } catch (_err) {
      return '';
    }
  }

  function parsePriceText(text) {
    const raw = String(text || '');
    const match = raw.match(/(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?/);
    if (!match) return null;
    const num = Number(match[0].replace(/,/g, ''));
    return Number.isFinite(num) && num > 0 ? num : null;
  }

  function firstText(selectors) {
    for (const selector of selectors) {
      let nodes;
      try {
        nodes = document.querySelectorAll(selector);
      } catch (_err) {
        continue;
      }
      for (const node of nodes) {
        const text = (node.textContent || '').trim();
        if (text && text.length <= 80) return text;
      }
    }
    return '';
  }

  function firstPrice(selectors) {
    for (const selector of selectors) {
      let nodes;
      try {
        nodes = document.querySelectorAll(selector);
      } catch (_err) {
        continue;
      }
      for (const node of nodes) {
        const text = (node.textContent || '').trim();
        if (!text || text.length > 24) continue;
        const price = parsePriceText(text);
        if (price !== null) return price;
      }
    }
    return null;
  }

  function hostMatches(host, list) {
    return list.some((domain) => host === domain || host.endsWith('.' + domain));
  }

  /* ------------------------------------------------------------------ */
  /* Site adapters: URL/query/DOM/title probes, most specific first.      */
  /* ------------------------------------------------------------------ */
  const ADAPTERS = [
    {
      id: 'tradingview',
      label: 'TradingView',
      match: (host) => hostMatches(host, ['tradingview.com']),
      symbol: () => {
        const path = window.location.pathname || '';
        const m = path.match(/\/symbols\/([^/]+)\/?/i);
        if (m) {
          let part = decodeURIComponent(m[1]);
          if (part.includes(':')) part = part.slice(part.lastIndexOf(':') + 1);
          else if (/^[A-Z0-9]+-[A-Z0-9.^=\-]+$/i.test(part) && !/^\^/.test(part)) {
            part = part.slice(part.indexOf('-') + 1);
          }
          const sym = normalizeSymbol(part);
          if (sym) return sym;
        }
        const q = safeQueryParam('symbol');
        if (q) {
          const sym = normalizeSymbol(q);
          if (sym) return sym;
        }
        return null;
      },
      domSymbol: () => firstText([
        '[data-name="legend-source-title"]',
        '#header-toolbar-symbol-search',
        '[class*="symbolName"]',
      ]),
      price: () => firstPrice([
        '[class*="lastPrice"]',
        '[data-name="legend-last-value"]',
        '[class*="valueValue"]',
      ]),
    },
    {
      id: 'hfm',
      label: 'HFM',
      match: (host) => hostMatches(host, ['hfm.com', 'hfmarkets.com', 'hmarkets.com']),
      symbol: () => {
        for (const key of ['symbol', 'instrument', 'ticker', 'pair']) {
          const q = safeQueryParam(key);
          if (q) {
            const sym = normalizeSymbol(q);
            if (sym) return sym;
          }
        }
        const m = (window.location.pathname || '').match(/\/(?:symbol|instrument|charts?)\/([A-Za-z0-9._\/-]{2,24})/i);
        return m ? normalizeSymbol(decodeURIComponent(m[1])) : null;
      },
      domSymbol: () => firstText([
        '[data-testid*="symbol"]',
        '[class*="symbol-name"]',
        '[class*="instrument-name"]',
        '[class*="active-symbol"]',
      ]),
      price: () => firstPrice([
        '[data-testid*="bid"]',
        '[class*="bid-price"]',
        '[class*="current-price"]',
      ]),
    },
    {
      id: 'exness',
      label: 'Exness',
      match: (host) => hostMatches(host, ['exness.com']),
      symbol: () => {
        for (const key of ['symbol', 'instrument', 'ticker', 'pair']) {
          const q = safeQueryParam(key);
          if (q) {
            const sym = normalizeSymbol(q);
            if (sym) return sym;
          }
        }
        const m = (window.location.pathname || '').match(/\/(?:symbol|instrument|chart|terminal)\/([A-Za-z0-9._\/-]{2,24})/i);
        return m ? normalizeSymbol(decodeURIComponent(m[1])) : null;
      },
      domSymbol: () => firstText([
        '[data-testid*="symbol"]',
        '[class*="symbol"]',
        '[class*="instrument"]',
      ]),
      price: () => firstPrice([
        '[data-testid*="bid"]',
        '[data-testid*="price"]',
        '[class*="current-price"]',
      ]),
    },
    {
      id: 'mt5',
      label: 'MT5 WebTrader',
      match: (host, path) => /(^|\.)mt5\.com$|(^|\.)mql5\.com$|webterminal/i.test(host + path) || host.includes('metatrader'),
      symbol: () => {
        for (const key of ['symbol', 'instrument', 'ticker']) {
          const q = safeQueryParam(key);
          if (q) {
            const sym = normalizeSymbol(q);
            if (sym) return sym;
          }
        }
        return null;
      },
      domSymbol: () => firstText([
        '#symbolName',
        '[class*="symbolName"]',
        '[class*="symbol-name"]',
        '[class*="instrument"]',
      ]),
      price: () => firstPrice([
        '#bidPrice',
        '[class*="bid"]',
        '[class*="price"]',
      ]),
    },
    {
      // HeatCharting requires a login, so its exact DOM/URL layout is
      // best-effort: URL/query symbol first, then a visible symbol label and
      // displayed price. The host feed bridge supplies the real bars/quotes.
      id: 'heatcharting',
      label: 'HeatCharting',
      match: (host) => hostMatches(host, ['heatcharting.com']),
      symbol: () => {
        for (const key of ['symbol', 'instrument', 'ticker', 'pair', 'market']) {
          const q = safeQueryParam(key);
          if (q) {
            const sym = normalizeSymbol(q);
            if (sym) return sym;
          }
        }
        const m = (window.location.pathname || '').match(/\/(?:chart|symbol|instrument|market)\/([A-Za-z0-9._:\/%\-]{2,48})/i);
        return m ? normalizeSymbol(decodeURIComponent(m[1])) : null;
      },
      domSymbol: () => firstText([
        '[data-testid*="symbol"]',
        '[class*="symbol-name"]',
        '[class*="symbolName"]',
        '[class*="instrument-name"]',
        '[class*="ticker"]',
      ]),
      price: () => firstPrice([
        '[data-testid*="price"]',
        '[class*="last-price"]',
        '[class*="current-price"]',
        '[class*="price-value"]',
        'header [class*="price"]',
      ]),
    },
    {
      id: 'omnitrader',
      label: 'OmniTrader',
      match: (host, path) => {
        const url = (window.location.href || '').toLowerCase();
        return path.toLowerCase().includes('/chart') && (
          url.includes('127.0.0.1:8000') || url.includes('localhost:8000') ||
          url.includes('127.0.0.1:5173') || url.includes('localhost:5173')
        );
      },
      symbol: () => {
        const q = safeQueryParam('symbol');
        return q ? normalizeSymbol(q) : null;
      },
      domSymbol: () => '',
      price: () => null,
    },
  ];

  const GENERIC_ADAPTER = {
    id: 'generic',
    label: 'Generic page',
    match: () => true,
    symbol: () => {
      for (const key of ['symbol', 'ticker', 'instrument', 'pair', 'epic', 'sym']) {
        const q = safeQueryParam(key);
        if (q) {
          const sym = normalizeSymbol(q);
          if (sym) return sym;
        }
      }
      return null;
    },
    domSymbol: () => '',
    price: () => null,
  };

  function currentAdapter() {
    const host = (window.location.hostname || '').toLowerCase();
    const path = window.location.pathname || '';
    for (const adapter of ADAPTERS) {
      try {
        if (adapter.match(host, path)) return adapter;
      } catch (_err) {
        /* keep probing */
      }
    }
    return null;
  }

  function pagePriceFromTitle() {
    const title = String(document.title || '');
    // e.g. "XAUUSD 3,550.38 ▼ -0.12% — TradingView" -> grab the number after a ticker.
    const match = title.match(/\b(?:XAU|XAG|EUR|GBP|USD|BTC|ETH)[A-Z\/]{0,6}\s+([0-9][0-9,]*\.?[0-9]*)/);
    return match ? parsePriceText(match[1]) : null;
  }

  /**
   * Inspect the host page and return a detection snapshot (pure read).
   * Never throws; returns { isTradingSite: false } on unsupported pages.
   */
  function detect() {
    let adapter = null;
    try {
      adapter = currentAdapter();
    } catch (_err) {
      adapter = null;
    }
    const host = (window.location.hostname || '').toLowerCase();
    const isKnownSite = Boolean(adapter && adapter.id !== 'omnitrader');

    let symbol = null;
    let source = 'none';
    if (adapter) {
      try {
        symbol = adapter.symbol();
        if (symbol) source = 'url';
      } catch (_err) {
        symbol = null;
      }
      if (!symbol) {
        try {
          const domText = adapter.domSymbol();
          symbol = symbolFromText(domText, true);
          if (symbol) source = 'dom';
        } catch (_err) {
          symbol = null;
        }
      }
    }
    if (!symbol) {
      const titleSymbol = symbolFromText(document.title || '', isKnownSite);
      if (titleSymbol) {
        symbol = titleSymbol;
        source = 'title';
      }
    }
    if (!symbol) {
      const generic = adapter || GENERIC_ADAPTER;
      try {
        symbol = generic.symbol();
        if (symbol) source = 'url';
      } catch (_err) {
        symbol = null;
      }
      if (!symbol) {
        const domText = generic.domSymbol ? generic.domSymbol() : '';
        symbol = symbolFromText(domText, false);
        if (symbol) source = 'dom';
      }
    }
    if (!symbol) {
      symbol = symbolFromText(window.location.pathname || '', false);
      if (symbol) source = 'url';
    }

    let pagePrice = null;
    if (adapter && adapter.price) {
      try {
        pagePrice = adapter.price();
      } catch (_err) {
        pagePrice = null;
      }
    }
    if (pagePrice === null) pagePrice = pagePriceFromTitle();

    const matched = adapter || (symbol ? GENERIC_ADAPTER : null);
    return {
      host,
      path: window.location.pathname || '',
      adapterId: matched ? matched.id : 'generic',
      siteLabel: matched ? matched.label : 'Generic page',
      isKnownSite,
      // Known trading sites (or any page with an explicit ?symbol= ticker)
      // mount the panel by default; other pages wait for "show on all sites"
      // or the popup's "Analyze this tab" button.
      isTradingSite: isKnownSite || (Boolean(symbol) && source === 'url'),
      symbol: symbol || '',
      symbolSource: source,
      pagePrice,
    };
  }

  /** True when the extension should consider mounting without "all sites". */
  function isTradingSite() {
    try {
      return detect().isTradingSite;
    } catch (_err) {
      return false;
    }
  }

  OT.detect = { normalizeSymbol, symbolFromText, detect, isTradingSite, pagePriceFromTitle };
})();
