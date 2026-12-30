import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Box, RefreshCw } from 'lucide-react';
import ChartCanvas, { type ChartCanvasHandle } from './ChartCanvas';
import type { Chart3DHandle } from './Chart3DView';
import { supportsWebGL } from '../../components/fx/three/env';
import ChartTopBar from './ChartTopBar';
import DrawingToolbar from './DrawingToolbar';
import ObjectTree from './ObjectTree';
import IndicatorModal from './IndicatorModal';
import SymbolSearchModal, { normalizeSymbolInput } from './SymbolSearchModal';
import WatchlistPanel from './WatchlistPanel';
import BottomPanel, { type BottomTab } from './BottomPanel';
import MultiChartWorkspace from './MultiChartWorkspace';
import { makeAlert } from './AlertsPanel';
import { useDrawings } from './hooks/useDrawings';
import type {
  ChartCatalog,
  ChartInterval,
  ChartOhlcv,
  ChartSource,
  ChartType,
  Drawing,
  DrawingTool,
  EdgeResult,
  IndicatorInstance,
  MultiTimeframePlan,
  PlanLine,
  PriceAlert,
  ScreenerResponse,
  TradePlan,
  WatchQuote,
} from './types';
import {
  CHART_INTERVALS,
  TV,
  effectiveAgeSeconds,
  effectiveSource,
  formatBarTime,
  formatCompact,
  formatPct,
  formatPrice,
  formatSigned,
  loadJSON,
  saveJSON,
  timeAgoFromSeconds,
} from './lib/format';
import {
  INDICATOR_MAP,
  computeIndicators,
  computeTechnicals,
  makeIndicatorInstance,
} from './lib/indicators';
import { TOOL_HINT } from './drawing';
import { applyTickToPayload, applyTickToWatchQuote } from './lib/liveStream';
import { apiHelpers } from '../../lib/api';
import { useAuthStore } from '../../stores/authStore';
import { useMarketStream, type LiveTick } from '../../hooks/useMarketStream';

const Chart3DView = lazy(() => import('./Chart3DView'));

const WATCHLIST_KEY = 'omnitrader_watchlist_v1';
const STATE_KEY = 'omnitrader_chart_state_v1';
const ALERTS_KEY = 'omnitrader_chart_alerts_v1';

const DEFAULT_WATCHLIST = [
  'AAPL', 'MSFT', 'NVDA', 'TSLA', 'BTC/USDT', 'ETH/USDT', 'SPY', 'QQQ', 'EURUSD', '^GSPC', 'GC=F',
];
const MAX_WATCHLIST = 40;
const CHART_TYPES: ChartType[] = ['candles', 'bars', 'line', 'area'];
// Real-time prices and the forming candle arrive over /ws/market (Binance /
// Bybit / OKX, Finnhub, Twelve Data, Swissquote/CNBC/gold-api). REST polling is now only
// the reconciliation/backfill path, so it can be gentler on the providers.
const POLL_MS = 8000;
const POLL_INTRADAY_MS = 6000;
const POLL_DAILY_MS = 15000;
const ALERT_POLL_MS = 15000;
// Max repaint rate for WebSocket ticks merged into the full chart payload.
const TICK_APPLY_MS = 400;

interface SavedState {
  symbol?: string;
  interval?: ChartInterval;
  chartType?: ChartType;
}

function defaultIndicators(): IndicatorInstance[] {
  const specs: { defId: string; params?: Record<string, number> }[] = [
    { defId: 'ema', params: { length: 20 } },
    { defId: 'sma', params: { length: 50 } },
    { defId: 'rsi', params: { length: 14 } },
  ];
  const out: IndicatorInstance[] = [];
  for (const spec of specs) {
    const inst = makeIndicatorInstance(spec.defId, out.length);
    if (!inst) continue;
    out.push({ ...inst, params: { ...inst.params, ...(spec.params ?? {}) } });
  }
  return out;
}

function loadWatchlist(): string[] {
  const raw = loadJSON<unknown>(WATCHLIST_KEY, null);
  if (Array.isArray(raw)) {
    const clean = raw
      .map((s) => (typeof s === 'string' ? normalizeSymbolInput(s) : null))
      .filter((s): s is string => !!s);
    const uniq = Array.from(new Set(clean)).slice(0, MAX_WATCHLIST);
    if (uniq.length > 0) return uniq;
  }
  return DEFAULT_WATCHLIST;
}

function loadAlerts(): PriceAlert[] {
  const raw = loadJSON<unknown>(ALERTS_KEY, []);
  if (!Array.isArray(raw)) return [];
  return raw.filter((a): a is PriceAlert => {
    if (!a || typeof a !== 'object') return false;
    const x = a as PriceAlert;
    return (
      typeof x.id === 'string' &&
      typeof x.symbol === 'string' &&
      (x.condition === 'above' || x.condition === 'below') &&
      typeof x.price === 'number' &&
      Number.isFinite(x.price) &&
      typeof x.createdAt === 'number'
    );
  });
}

function apiError(e: unknown, fallback: string): string {
  const err = e as { response?: { data?: { detail?: unknown } }; message?: string };
  const detail = err?.response?.data?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown };
    if (typeof first?.msg === 'string') return first.msg;
  }
  return err?.message || fallback;
}

export default function ChartWorkspace() {
  // Telegram alert symbols/timeframes are process-wide (shared bot) and only
  // admin accounts may edit them via PUT; other users get a read-only view.
  const isSuperuser = useAuthStore((state) => state.user?.is_superuser ?? false);
  // ------------------------------------------------------------------ //
  // Instrument state (persisted + URL-synced)
  // ------------------------------------------------------------------ //
  const [initial] = useState<SavedState>(() => loadJSON<SavedState>(STATE_KEY, {}));
  const [searchParams, setSearchParams] = useSearchParams();
  const urlSymbol = normalizeSymbolInput(searchParams.get('symbol') ?? '');

  const [symbol, setSymbol] = useState<string>(
    () => urlSymbol ?? normalizeSymbolInput(initial.symbol ?? '') ?? 'AAPL',
  );
  const [interval, setIntervalValue] = useState<ChartInterval>(() =>
    initial.interval && CHART_INTERVALS.some((c) => c.value === initial.interval) ? initial.interval : '1d',
  );
  const [chartType, setChartType] = useState<ChartType>(() =>
    initial.chartType && CHART_TYPES.includes(initial.chartType) ? initial.chartType : 'candles',
  );
  // Photorealistic WebGL 3D candlestick view (real bars; lazy three.js chunk).
  const [view3d, setView3d] = useState(false);
  const [can3d] = useState<boolean>(() => supportsWebGL());
  const handle3dRef = useRef<Chart3DHandle | null>(null);
  // Multi-chart split mode survives reloads; single-chart polling/streaming is
  // paused while split view is active (each panel has its own subscriptions).
  const [multi, setMulti] = useState<boolean>(() => {
    try {
      return localStorage.getItem('omnitrader_multichart_mode') === '1';
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      if (multi) localStorage.setItem('omnitrader_multichart_mode', '1');
      else localStorage.removeItem('omnitrader_multichart_mode');
    } catch {
      /* ignore */
    }
  }, [multi]);

  // URL <-> state sync. `lastUrlSymbolRef` remembers the symbol the URL was
  // last synchronised with, so each side only reacts to *external* changes.
  // Without it, selecting a symbol updated state, the URL->state effect reset
  // it to the stale URL value, and the state->URL effect wrote the new value
  // back: an endless ping-pong that hammered /api/chart/ohlcv in a loop.
  const lastUrlSymbolRef = useRef<string | null>(urlSymbol);

  // URL -> state (TopBar search, browser back/forward, pasted links).
  useEffect(() => {
    if (urlSymbol && urlSymbol !== lastUrlSymbolRef.current) {
      lastUrlSymbolRef.current = urlSymbol;
      setSymbol(urlSymbol);
    }
  }, [urlSymbol]);

  // state -> URL (symbol picker, watchlist, screener rows).
  useEffect(() => {
    saveJSON(STATE_KEY, { symbol, interval, chartType } satisfies SavedState);
    if (urlSymbol !== symbol) {
      lastUrlSymbolRef.current = symbol;
      setSearchParams({ symbol }, { replace: true });
    }
  }, [symbol, interval, chartType, urlSymbol, setSearchParams]);

  // ------------------------------------------------------------------ //
  // OHLCV data + polling
  // ------------------------------------------------------------------ //
  const [payload, setPayload] = useState<ChartOhlcv | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const seriesSeq = useRef(0);
  const seriesBusy = useRef(false);

  const fetchSeries = useCallback(
    async (sym: string, iv: ChartInterval, mode: 'initial' | 'refresh' | 'silent') => {
      const seq = ++seriesSeq.current;
      seriesBusy.current = true;
      if (mode === 'initial') {
        setLoading(true);
        setError(null);
        setPayload(null);
      } else if (mode === 'refresh') {
        setRefreshing(true);
      }
      try {
        // Request the backend's full chart cap (3000 bars) so daily/weekly
        // charts can show a multi-year history when the provider has it.
        const res = await apiHelpers.getChartOhlcv(sym, iv, 3000);
        if (seq !== seriesSeq.current) return;
        setPayload(res.data as ChartOhlcv);
        setError(null);
      } catch (e) {
        if (seq !== seriesSeq.current) return;
        const msg = apiError(e, 'Chart data request failed');
        if (mode === 'silent') {
          /* transient poll failure - keep showing the last good snapshot */
        } else if (mode === 'refresh') {
          toast.error(msg);
        } else {
          setPayload(null);
          setError(msg);
        }
      } finally {
        if (seq === seriesSeq.current) {
          setLoading(false);
          setRefreshing(false);
          seriesBusy.current = false;
        }
      }
    },
    [],
  );

  useEffect(() => {
    if (multi) return;
    fetchSeries(symbol, interval, 'initial');
    const intraday = interval !== '1d' && interval !== '1w' && interval !== '1M';
    const id = window.setInterval(() => {
      if (!document.hidden && !seriesBusy.current) fetchSeries(symbol, interval, 'silent');
    }, intraday ? POLL_INTRADAY_MS : POLL_DAILY_MS);
    return () => window.clearInterval(id);
  }, [symbol, interval, fetchSeries, multi]);

  const handleRefresh = useCallback(() => {
    fetchSeries(symbol, interval, 'refresh');
  }, [fetchSeries, symbol, interval]);

  const selectSymbol = useCallback((raw: string) => {
    const norm = normalizeSymbolInput(raw);
    if (!norm) {
      toast.error('Invalid symbol');
      return;
    }
    setSymbol(norm);
  }, []);

  const precision = payload?.precision ?? 2;
  const intervalLabel = CHART_INTERVALS.find((c) => c.value === interval)?.label ?? interval;

  // ------------------------------------------------------------------ //
  // Catalog
  // ------------------------------------------------------------------ //
  const [catalog, setCatalog] = useState<ChartCatalog | null>(null);
  const [catalogLoading, setCatalogLoading] = useState(true);
  // Global feed inventory (which upstreams this install can actually use).
  const [sources, setSources] = useState<ChartSource[]>([]);

  useEffect(() => {
    let alive = true;
    apiHelpers
      .getChartCatalog()
      .then((res) => {
        if (alive) setCatalog(res.data as ChartCatalog);
      })
      .catch(() => undefined)
      .finally(() => {
        if (alive) setCatalogLoading(false);
      });
    apiHelpers
      .getChartSources()
      .then((res) => {
        if (alive && Array.isArray(res.data?.sources)) setSources(res.data.sources as ChartSource[]);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  // ------------------------------------------------------------------ //
  // Indicators
  // ------------------------------------------------------------------ //
  const [indicators, setIndicators] = useState<IndicatorInstance[]>(() => defaultIndicators());
  const [indicatorModalOpen, setIndicatorModalOpen] = useState(false);

  const addIndicator = useCallback((defId: string) => {
    const def = INDICATOR_MAP[defId];
    if (!def) return;
    setIndicators((prev) => {
      const inst = makeIndicatorInstance(defId, prev.length);
      return inst ? [...prev, inst] : prev;
    });
    toast.success(`${def.name} added to chart`);
  }, []);

  const removeIndicator = useCallback((id: string) => {
    setIndicators((prev) => prev.filter((x) => x.id !== id));
  }, []);

  const updateIndicator = useCallback((id: string, patch: Partial<IndicatorInstance>) => {
    setIndicators((prev) =>
      prev.map((x) =>
        x.id === id
          ? { ...x, ...patch, params: patch.params ? { ...x.params, ...patch.params } : x.params }
          : x,
      ),
    );
  }, []);

  const indicatorData = useMemo(
    () => (payload ? computeIndicators(indicators, payload.bars, interval, payload.precision) : []),
    [indicators, payload, interval],
  );

  const technicals = useMemo(
    () => (payload ? computeTechnicals(payload.bars, interval, payload.precision) : null),
    [payload, interval],
  );

  // Hovered-bar indicator values (recomputed on the slice up to the hovered bar
  // so the legend tracks the crosshair exactly like a desktop terminal).
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  useEffect(() => {
    setHoverIdx(null);
  }, [symbol, interval]);

  const hoverBar =
    payload && payload.bars.length > 0
      ? payload.bars[
          hoverIdx != null && hoverIdx >= 0 && hoverIdx < payload.bars.length
            ? hoverIdx
            : payload.bars.length - 1
        ]
      : null;
  const hoverBarIndex =
    payload && payload.bars.length > 0
      ? hoverIdx != null && hoverIdx >= 0 && hoverIdx < payload.bars.length
        ? hoverIdx
        : payload.bars.length - 1
      : -1;

  const legendIndicators = useMemo(() => {
    if (!payload) return [];
    if (hoverIdx == null || hoverIdx < 0 || hoverIdx >= payload.bars.length - 1) return indicatorData;
    return computeIndicators(indicators, payload.bars.slice(0, hoverIdx + 1), interval, payload.precision);
  }, [payload, hoverIdx, indicators, interval, indicatorData]);

  // ------------------------------------------------------------------ //
  // Watchlist + quotes
  // ------------------------------------------------------------------ //
  const [watchlist, setWatchlist] = useState<string[]>(() => loadWatchlist());
  const [quotes, setQuotes] = useState<Record<string, WatchQuote>>({});
  const [quotesLoading, setQuotesLoading] = useState(false);
  const quoteSeq = useRef(0);
  const quotesBusy = useRef(false);

  useEffect(() => {
    saveJSON(WATCHLIST_KEY, watchlist);
  }, [watchlist]);

  const fetchQuotes = useCallback(async (syms: string[], showLoading: boolean) => {
    const seq = ++quoteSeq.current;
    if (syms.length === 0) {
      quotesBusy.current = false;
      setQuotes({});
      setQuotesLoading(false);
      return;
    }
    quotesBusy.current = true;
    if (showLoading) setQuotesLoading(true);
    try {
      const res = await apiHelpers.getChartQuotes(syms.slice(0, MAX_WATCHLIST));
      if (seq !== quoteSeq.current) return;
      const rows = (res.data?.quotes ?? []) as WatchQuote[];
      const map: Record<string, WatchQuote> = {};
      for (const q of rows) map[q.symbol] = q;
      setQuotes(map);
    } catch {
      /* keep previous quotes on transient failure */
    } finally {
      if (seq === quoteSeq.current) {
        setQuotesLoading(false);
        quotesBusy.current = false;
      }
    }
  }, []);

  useEffect(() => {
    if (multi) return;
    fetchQuotes(watchlist, true);
    const id = window.setInterval(() => {
      if (!document.hidden && !quotesBusy.current) fetchQuotes(watchlist, false);
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [watchlist, fetchQuotes, multi]);

  // Refresh immediately when the tab becomes visible, regains focus or comes
  // back online instead of waiting for the next poll tick.
  useEffect(() => {
    const refreshNow = () => {
      if (document.hidden) return;
      if (!seriesBusy.current) fetchSeries(symbol, interval, 'silent');
      if (!quotesBusy.current) fetchQuotes(watchlist, false);
    };
    const onVisibility = () => {
      if (!document.hidden) refreshNow();
    };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('focus', refreshNow);
    window.addEventListener('online', refreshNow);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('focus', refreshNow);
      window.removeEventListener('online', refreshNow);
    };
  }, [symbol, interval, watchlist, fetchSeries, fetchQuotes]);

  // ------------------------------------------------------------------ //
  // Real-time WebSocket stream (/ws/market)
  // ------------------------------------------------------------------ //
  const symbolRef = useRef(symbol);
  symbolRef.current = symbol;
  const pendingTickRef = useRef<LiveTick | null>(null);
  const tickTimerRef = useRef<number | null>(null);
  const lastTickApplyRef = useRef(0);

  const streamSymbols = useMemo(() => {
    const list = [symbol, ...watchlist].filter(Boolean);
    return Array.from(new Set(list)).slice(0, 20);
  }, [symbol, watchlist]);

  const applyLiveTick = useCallback((tick: LiveTick) => {
    // Watchlist rows update immediately on every tick (cheap state update).
    setQuotes((prev) => {
      const row = prev[tick.symbol];
      if (!row) return prev;
      return { ...prev, [tick.symbol]: applyTickToWatchQuote(row, tick) };
    });
    if (tick.symbol !== symbolRef.current) return;
    // The chart payload (bars + indicators) is heavier: coalesce ticks so the
    // forming candle still feels live (~2.5 repaints/sec) without thrashing.
    pendingTickRef.current = tick;
    const flush = () => {
      tickTimerRef.current = null;
      const latest = pendingTickRef.current;
      pendingTickRef.current = null;
      if (!latest) return;
      lastTickApplyRef.current = Date.now();
      setPayload((prev) => (prev && prev.symbol === latest.symbol ? applyTickToPayload(prev, latest) : prev));
    };
    const wait = TICK_APPLY_MS - (Date.now() - lastTickApplyRef.current);
    if (wait <= 0) flush();
    else if (tickTimerRef.current == null) tickTimerRef.current = window.setTimeout(flush, wait);
  }, []);

  const { connected: streamConnected } = useMarketStream(streamSymbols, applyLiveTick, !multi);

  // Switching symbol discards any queued tick for the previous instrument.
  useEffect(() => {
    pendingTickRef.current = null;
    if (tickTimerRef.current != null) {
      window.clearTimeout(tickTimerRef.current);
      tickTimerRef.current = null;
    }
  }, [symbol]);

  useEffect(
    () => () => {
      if (tickTimerRef.current != null) window.clearTimeout(tickTimerRef.current);
    },
    [],
  );

  const addToWatchlist = useCallback((raw: string): boolean => {
    const norm = normalizeSymbolInput(raw);
    if (!norm) return false;
    // Decide from the current state (not from inside the updater, whose result
    // is unavailable when another update is already queued).
    if (watchlist.includes(norm)) return false;
    if (watchlist.length >= MAX_WATCHLIST) {
      toast.error(`Watchlist is limited to ${MAX_WATCHLIST} symbols`);
      return false;
    }
    setWatchlist((prev) => (prev.includes(norm) ? prev : [...prev, norm]));
    return true;
  }, [watchlist]);

  const removeFromWatchlist = useCallback((sym: string) => {
    setWatchlist((prev) => prev.filter((s) => s !== sym));
  }, []);

  // ------------------------------------------------------------------ //
  // Drawings
  // ------------------------------------------------------------------ //
  const {
    drawings,
    addDrawing,
    updateDrawing,
    patchDrawing,
    removeDrawing,
    clearDrawings,
    undo,
    redo,
    canUndo,
    canRedo,
    beginChange,
  } = useDrawings(symbol, interval);

  const [activeTool, setActiveTool] = useState<DrawingTool>('cursor');
  const [drawingColor, setDrawingColor] = useState('#2962ff');
  const [drawingLineWidth, setDrawingLineWidth] = useState(1.5);
  const [magnet, setMagnet] = useState(false);
  const [colorOpen, setColorOpen] = useState(false);
  const [objectsOpen, setObjectsOpen] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const canvasRef = useRef<ChartCanvasHandle>(null);

  useEffect(() => {
    setSelectedId(null);
  }, [symbol, interval]);

  // Changing colour/width with a drawing selected restyles that drawing
  // (TradingView behaviour) and also sets the default for new drawings.
  // Uses patchDrawing so rapid consecutive changes merge into the latest state.
  const applyStyleToSelected = useCallback(
    (patch: Partial<Pick<Drawing, 'color' | 'lineWidth'>>) => {
      if (!selectedId) return;
      const target = drawings.find((d) => d.id === selectedId);
      if (!target || target.locked) return;
      patchDrawing(selectedId, patch, true);
    },
    [selectedId, drawings, patchDrawing],
  );

  const toggleDrawingVisible = useCallback(
    (d: Drawing) => {
      updateDrawing({ ...d, visible: d.visible === false }, true);
    },
    [updateDrawing],
  );

  const toggleDrawingLocked = useCallback(
    (d: Drawing) => {
      updateDrawing({ ...d, locked: !d.locked }, true);
    },
    [updateDrawing],
  );

  const deleteObject = useCallback(
    (id: string) => {
      removeDrawing(id);
      setSelectedId((prev) => (prev === id ? null : prev));
    },
    [removeDrawing],
  );

  // ------------------------------------------------------------------ //
  // Alerts
  // ------------------------------------------------------------------ //
  const [alerts, setAlerts] = useState<PriceAlert[]>(() => loadAlerts());

  useEffect(() => {
    saveJSON(ALERTS_KEY, alerts);
  }, [alerts]);

  const alertsRef = useRef<PriceAlert[]>(alerts);
  alertsRef.current = alerts;

  const pricesRef = useRef<Record<string, number>>({});
  useEffect(() => {
    const prices: Record<string, number> = {};
    for (const [s, q] of Object.entries(quotes)) prices[s] = q.price;
    if (payload) prices[payload.symbol] = payload.quote.price;
    pricesRef.current = prices;
  }, [quotes, payload]);

  useEffect(() => {
    const id = window.setInterval(() => {
      const prices = pricesRef.current;
      const now = Date.now();
      const triggered: PriceAlert[] = [];
      let changed = false;
      const next = alertsRef.current.map((a) => {
        if (!a.active) return a;
        const px = prices[a.symbol];
        if (px == null) return a;
        const hit = a.condition === 'above' ? px >= a.price : px <= a.price;
        if (!hit) return a;
        changed = true;
        const updated: PriceAlert = { ...a, active: false, triggeredAt: now, triggeredPrice: px };
        triggered.push(updated);
        return updated;
      });
      if (!changed) return;
      setAlerts(next);
      for (const a of triggered) {
        const msg = `${a.symbol} ${a.condition === 'above' ? 'crossed above' : 'dropped below'} ${formatPrice(
          a.price,
          a.precision,
        )} — last ${formatPrice(a.triggeredPrice ?? a.price, a.precision)}${a.note ? ` · ${a.note}` : ''}`;
        toast.success(msg, { duration: 8000, icon: '🔔' });
        try {
          if (typeof Notification !== 'undefined' && Notification.permission === 'granted') {
            new Notification(`OmniTrader alert: ${a.symbol}`, { body: msg });
          }
        } catch {
          /* notifications unavailable */
        }
      }
    }, ALERT_POLL_MS);
    return () => window.clearInterval(id);
  }, []);

  const createAlert = useCallback(
    (condition: 'above' | 'below', price: number, note: string): boolean => {
      const px = payload?.quote.price;
      if (!payload || px == null) {
        toast.error('No price loaded for this symbol yet.');
        return false;
      }
      if (condition === 'above' && price <= px) {
        toast.error(`"Crossing above" price must be above the current price (${formatPrice(px, payload.precision)}).`);
        return false;
      }
      if (condition === 'below' && price >= px) {
        toast.error(`"Crossing below" price must be below the current price (${formatPrice(px, payload.precision)}).`);
        return false;
      }
      const alert = makeAlert(payload.symbol, condition, price, note, payload.precision, payload.name);
      setAlerts((prev) => [...prev, alert]);
      try {
        if (typeof Notification !== 'undefined' && Notification.permission === 'default') {
          Notification.requestPermission().catch(() => undefined);
        }
      } catch {
        /* notifications unavailable */
      }
      toast.success(
        `Alert set: ${payload.symbol} ${condition} ${formatPrice(price, payload.precision)}`,
      );
      return true;
    },
    [payload],
  );

  const removeAlert = useCallback((id: string) => {
    setAlerts((prev) => prev.filter((a) => a.id !== id));
  }, []);

  const clearInactiveAlerts = useCallback(() => {
    setAlerts((prev) => prev.filter((a) => a.active));
  }, []);

  const activeAlertCount = alerts.filter((a) => a.active && a.symbol === symbol).length;

  // ------------------------------------------------------------------ //
  // Bottom panel + screener
  // ------------------------------------------------------------------ //
  const [panelOpen, setPanelOpen] = useState(true);
  const [panelTab, setPanelTab] = useState<BottomTab>('technicals');
  const [screenerCategory, setScreenerCategory] = useState('stocks');

  // Structure-based trade plan (levels, stops/targets, best hours).
  const [plan, setPlan] = useState<TradePlan | null>(null);
  const [planLoading, setPlanLoading] = useState(true);
  const [planError, setPlanError] = useState<string | null>(null);
  const [riskPct, setRiskPct] = useState(1);
  const [accountSize, setAccountSize] = useState(100000);
  const [showPlanLines, setShowPlanLines] = useState(false);
  const [multiPlan, setMultiPlan] = useState<MultiTimeframePlan | null>(null);

  // Multi-timeframe confluence (1m…1M) — independent of risk/account (those only
  // affect sizing), so it is fetched per symbol.
  useEffect(() => {
    let alive = true;
    setMultiPlan(null);
    apiHelpers
      .getChartPlanMulti(symbol)
      .then((res) => {
        if (alive) setMultiPlan(res.data as MultiTimeframePlan);
      })
      .catch(() => {
        if (alive) setMultiPlan(null);
      });
    return () => {
      alive = false;
    };
  }, [symbol]);

  // Keep the backend alert list in sync with the watchlist, so adding a market
  // automatically starts Telegram alerts for it (no code changes). Only admin
  // accounts may write the shared Telegram alert config.
  useEffect(() => {
    if (!isSuperuser) return;
    const id = window.setTimeout(() => {
      apiHelpers.setAlertSymbols(watchlist).catch(() => undefined);
    }, 800);
    return () => window.clearTimeout(id);
  }, [watchlist, isSuperuser]);

  // Alert timeframes: which plan timeframes drive Telegram level alerts.
  const [alertTimeframes, setAlertTimeframes] = useState<string[]>(['1d']);
  useEffect(() => {
    apiHelpers
      .getAlertConfig()
      .then((res) => {
        if (Array.isArray(res.data?.timeframes) && res.data.timeframes.length) {
          setAlertTimeframes(res.data.timeframes);
        }
      })
      .catch(() => undefined);
  }, []);

  const toggleAlertTimeframe = useCallback(
    (tf: string) => {
      if (!isSuperuser) {
        toast.error('Alert timeframes are shared with the admin Telegram bot — read-only for your account.');
        return;
      }
      setAlertTimeframes((prev) => {
        const next = prev.includes(tf) ? prev.filter((x) => x !== tf) : [...prev, tf];
        const final = next.length ? next : ['1d'];
        apiHelpers.updateAlertConfig(watchlist, final).catch(() => undefined);
        return final;
      });
    },
    [watchlist, isSuperuser],
  );

  useEffect(() => {
    let alive = true;
    setPlanLoading(true);
    setPlanError(null);
    apiHelpers
      .getChartPlan(symbol, interval, riskPct, accountSize)
      .then((res) => {
        if (alive) setPlan(res.data as TradePlan);
      })
      .catch((e) => {
        if (alive) setPlanError(apiError(e, 'Trade plan request failed'));
      })
      .finally(() => {
        if (alive) setPlanLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [symbol, interval, riskPct, accountSize]);

  // Entry/stop/TP lines drawn on the candles when the Plan tab toggle is on.
  const planLines = useMemo<PlanLine[]>(() => {
    if (!showPlanLines || !plan) return [];
    const p = plan.plan;
    return [
      { price: p.entry, color: TV.textDim, title: `Entry ${p.entry}` },
      { price: p.stop, color: TV.down, title: `Stop ${p.stop}` },
      { price: p.tp1, color: TV.up, title: `TP1 ${p.tp1}` },
      { price: p.tp2, color: TV.up, title: `TP2 ${p.tp2}`, dashed: false },
    ];
  }, [showPlanLines, plan]);
  const [screener, setScreener] = useState<ScreenerResponse | null>(null);
  const [screenerLoading, setScreenerLoading] = useState(false);
  const [screenerError, setScreenerError] = useState<string | null>(null);
  const screenerSeq = useRef(0);

  useEffect(() => {
    if (!panelOpen || panelTab !== 'screener') return;
    const seq = ++screenerSeq.current;
    setScreenerLoading(true);
    setScreenerError(null);
    setScreener((prev) => (prev && prev.category === screenerCategory ? prev : null));
    apiHelpers
      .getChartScreener(screenerCategory, 60)
      .then((res) => {
        if (seq !== screenerSeq.current) return;
        setScreener(res.data as ScreenerResponse);
        setScreenerError(null);
      })
      .catch((e) => {
        if (seq !== screenerSeq.current) return;
        setScreenerError(apiError(e, 'Screener unavailable'));
      })
      .finally(() => {
        if (seq === screenerSeq.current) setScreenerLoading(false);
      });
  }, [panelOpen, panelTab, screenerCategory]);

  // High-conviction multi-timeframe filter + historical hit rate (AI Edge tab).
  const [edge, setEdge] = useState<EdgeResult | null>(null);
  const [edgeLoading, setEdgeLoading] = useState(false);
  const [edgeError, setEdgeError] = useState<string | null>(null);
  const edgeSeq = useRef(0);

  const loadEdge = useCallback(() => {
    const seq = ++edgeSeq.current;
    setEdgeLoading(true);
    setEdgeError(null);
    apiHelpers
      .getChartEdge(symbol, interval, 5)
      .then((res) => {
        if (seq !== edgeSeq.current) return;
        setEdge(res.data as EdgeResult);
        setEdgeError(null);
      })
      .catch((e) => {
        if (seq !== edgeSeq.current) return;
        setEdgeError(apiError(e, 'Edge analysis unavailable'));
      })
      .finally(() => {
        if (seq === edgeSeq.current) setEdgeLoading(false);
      });
  }, [symbol, interval]);

  useEffect(() => {
    if (!panelOpen || panelTab !== 'edge') return;
    setEdge(null);
    loadEdge();
  }, [panelOpen, panelTab, symbol, interval, loadEdge]);

  // ------------------------------------------------------------------ //
  // Modals, fullscreen, keyboard shortcuts
  // ------------------------------------------------------------------ //
  const [searchOpen, setSearchOpen] = useState(false);
  const modalOpen = searchOpen || indicatorModalOpen;
  // Stable close handlers: modals key their open/reset effect on `open` only,
  // but stable callbacks also avoid needless prop churn on live-tick renders.
  const closeSearch = useCallback(() => setSearchOpen(false), []);
  const closeIndicatorModal = useCallback(() => setIndicatorModalOpen(false), []);
  const modalOpenRef = useRef(modalOpen);
  modalOpenRef.current = modalOpen;

  const rootRef = useRef<HTMLDivElement>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);

  useEffect(() => {
    const onFs = () => setIsFullscreen(!!document.fullscreenElement);
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, []);

  const toggleFullscreen = useCallback(() => {
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => undefined);
    } else {
      rootRef.current?.requestFullscreen().catch(() => {
        toast.error('Fullscreen is not available in this browser.');
      });
    }
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // Shortcuts target the single-chart workspace only; while the split
      // multi-chart view is open they must not delete/undo hidden drawings.
      if (multi) return;
      const target = e.target as HTMLElement | null;
      const typing =
        !!target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable);
      if (typing || modalOpenRef.current) return;
      const mod = e.ctrlKey || e.metaKey;
      const key = e.key.toLowerCase();
      if (mod && key === 'z') {
        e.preventDefault();
        if (e.shiftKey) redo();
        else undo();
        return;
      }
      if (mod && key === 'y') {
        e.preventDefault();
        redo();
        return;
      }
      if (key === 'delete' || key === 'backspace') {
        if (selectedId) {
          e.preventDefault();
          const target = drawings.find((d) => d.id === selectedId);
          if (target?.locked) {
            toast.error('Drawing is locked — unlock it in the object tree first.');
            return;
          }
          deleteObject(selectedId);
          toast('Drawing deleted');
        }
        return;
      }
      if (key === 'escape') {
        if (activeTool !== 'cursor') setActiveTool('cursor');
        else if (selectedId) setSelectedId(null);
        return;
      }
      if (key === 'o' && !mod && !e.altKey) {
        e.preventDefault();
        setObjectsOpen((v) => !v);
        return;
      }
      if (key === 'f' && !mod && !e.altKey) {
        e.preventDefault();
        toggleFullscreen();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selectedId, activeTool, drawings, deleteObject, undo, redo, toggleFullscreen, multi]);

  // ------------------------------------------------------------------ //
  // Multi-chart split workspace
  // ------------------------------------------------------------------ //
  const openMulti = useCallback(() => setMulti(true), []);
  const openFromMulti = useCallback(
    (p: { symbol: string; interval: ChartInterval; chartType: ChartType }) => {
      setSymbol(p.symbol);
      setIntervalValue(p.interval);
      setChartType(p.chartType);
      setMulti(false);
    },
    [],
  );

  if (multi) {
    return (
      <div
        ref={rootRef}
        className="flex h-full min-h-0 flex-col"
        style={{ background: TV.bg, color: TV.text }}
        data-testid="chart-workspace"
      >
        <MultiChartWorkspace
          catalog={catalog}
          loadingCatalog={catalogLoading}
          sources={sources}
          initialSymbol={payload?.symbol ?? symbol}
          initialInterval={interval}
          initialChartType={chartType}
          onExit={() => setMulti(false)}
          onOpenFull={openFromMulti}
        />
      </div>
    );
  }

  // ------------------------------------------------------------------ //
  // Render
  // ------------------------------------------------------------------ //
  const legendColor = hoverBar ? (hoverBar.close >= hoverBar.open ? TV.up : TV.down) : TV.text;
  const showHint = activeTool !== 'cursor' && !!payload;
  const dataSource = payload ? effectiveSource(payload) : '';
  const dataAge = payload ? effectiveAgeSeconds(payload) : null;

  return (
    <div
      ref={rootRef}
      className="flex h-full min-h-0 flex-col"
      style={{ background: TV.bg, color: TV.text }}
      data-testid="chart-workspace"
    >
      <ChartTopBar
        payload={payload}
        symbol={payload?.symbol ?? symbol}
        interval={interval}
        onIntervalChange={setIntervalValue}
        chartType={chartType}
        onChartTypeChange={setChartType}
        indicatorCount={indicators.length}
        activeAlertCount={activeAlertCount}
        onOpenIndicators={() => setIndicatorModalOpen(true)}
        onOpenSearch={() => setSearchOpen(true)}
        onOpenAlert={() => {
          setPanelOpen(true);
          setPanelTab('alerts');
        }}
        onScreenshot={() => (view3d ? handle3dRef.current?.screenshot() : canvasRef.current?.screenshot())}
        onFitAll={() => (view3d ? handle3dRef.current?.fitContent() : canvasRef.current?.fitContent())}
        onRefresh={handleRefresh}
        refreshing={refreshing}
        isFullscreen={isFullscreen}
        onToggleFullscreen={toggleFullscreen}
        streamConnected={streamConnected}
        onToggleMulti={openMulti}
      />

      <div className="flex min-h-0 flex-1">
        {!view3d && (
        <DrawingToolbar
          activeTool={activeTool}
          onToolChange={(t) => {
            setActiveTool(t);
            setColorOpen(false);
          }}
          drawingColor={drawingColor}
          onColorChange={(color) => {
            setDrawingColor(color);
            applyStyleToSelected({ color });
          }}
          drawingLineWidth={drawingLineWidth}
          onLineWidthChange={(width) => {
            setDrawingLineWidth(width);
            applyStyleToSelected({ lineWidth: width });
          }}
          magnet={magnet}
          onToggleMagnet={() => setMagnet((m) => !m)}
          onClear={clearDrawings}
          hasDrawings={drawings.length > 0}
          canUndo={canUndo}
          canRedo={canRedo}
          onUndo={undo}
          onRedo={redo}
          colorOpen={colorOpen}
          onToggleColor={() => setColorOpen((v) => !v)}
          objectsOpen={objectsOpen}
          objectCount={drawings.length}
          onToggleObjects={() => setObjectsOpen((v) => !v)}
        />
        )}

        {/* Chart + bottom panel column */}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          <div className="relative min-h-0 flex-1" style={{ background: TV.bg }}>
            {payload &&
              (view3d ? (
                <Suspense
                  fallback={
                    <div
                      className="absolute inset-0 z-10 flex items-center justify-center gap-2 text-xs"
                      style={{ background: TV.bg, color: TV.textDim }}
                    >
                      <RefreshCw size={18} className="animate-spin" style={{ color: TV.accent }} />
                      Loading 3D surface…
                    </div>
                  }
                >
                  <Chart3DView
                    payload={payload}
                    precision={precision}
                    interval={payload.interval}
                    onHoverBar={setHoverIdx}
                    registerHandle={(handle) => {
                      handle3dRef.current = handle;
                    }}
                    onError={() => {
                      handle3dRef.current = null;
                      setView3d(false);
                      setHoverIdx(null);
                      toast.error('3D view unavailable — using the standard chart');
                    }}
                  />
                </Suspense>
              ) : (
                <ChartCanvas
                  ref={canvasRef}
                  payload={payload}
                  chartType={chartType}
                  indicatorData={indicatorData}
                  precision={precision}
                  alerts={alerts}
                  planLines={planLines}
                  drawings={drawings}
                  activeTool={activeTool}
                  drawingColor={drawingColor}
                  drawingLineWidth={drawingLineWidth}
                  magnet={magnet}
                  selectedId={selectedId}
                  onSelectDrawing={setSelectedId}
                  onAddDrawing={addDrawing}
                  onUpdateDrawing={updateDrawing}
                  onBeginChange={beginChange}
                  onToolDone={() => setActiveTool('cursor')}
                  onHoverBar={setHoverIdx}
                />
              ))}

            {/* View toggles (3D surface + trade-plan lines) */}
            <div className="absolute right-2 top-2 z-20 flex items-center gap-1.5">
              {can3d && (
                <button
                  type="button"
                  onClick={() => {
                    setView3d((v) => !v);
                    setHoverIdx(null);
                    if (view3d) handle3dRef.current = null;
                  }}
                  aria-pressed={view3d}
                  data-testid="toggle-chart-3d"
                  title="Toggle the photorealistic 3D surface view (real OHLCV bars)"
                  className="inline-flex items-center gap-1 rounded border px-2 py-1 text-[10px] font-semibold"
                  style={{
                    borderColor: view3d ? TV.accent : TV.border,
                    color: view3d ? TV.accentText : TV.textDim,
                    background: view3d ? 'rgba(56, 189, 248, 0.18)' : 'rgba(0, 0, 0, 0.28)',
                  }}
                >
                  <Box size={12} aria-hidden="true" />
                  {view3d ? 'Exit 3D' : '3D View'}
                </button>
              )}
              {!view3d && (
                <button
                  type="button"
                  onClick={() => setShowPlanLines((v) => !v)}
                  aria-pressed={showPlanLines}
                  data-testid="toggle-plan-lines"
                  title="Toggle entry / stop / TP lines from the trade plan"
                  className="rounded border px-2 py-1 text-[10px] font-semibold"
                  style={{
                    borderColor: showPlanLines ? TV.accent : TV.border,
                    color: showPlanLines ? TV.accentText : TV.textDim,
                    background: showPlanLines ? 'rgba(41, 98, 255, 0.18)' : 'rgba(0, 0, 0, 0.28)',
                  }}
                >
                  {showPlanLines ? 'Hide plan lines' : 'Show plan lines'}
                </button>
              )}
            </div>

            {/* Legend overlay */}
            {payload && hoverBar && (
              <div
                className="pointer-events-none absolute left-2 top-2 z-10 flex flex-col gap-0.5 text-[11px] leading-tight"
                style={{ maxWidth: view3d ? 'calc(100% - 150px)' : 'calc(100% - 88px)' }}
              >
                <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                  <span className="text-[12px] font-bold tracking-wide" style={{ color: TV.text }}>
                    {payload.symbol}
                  </span>
                  <span style={{ color: TV.textDim }}>
                    {intervalLabel} · {payload.name}
                  </span>
                  <span
                    className="rounded px-1 py-px text-[9px] font-bold tracking-wider"
                    style={{
                      background: payload.live ? 'rgba(38, 166, 154, 0.16)' : 'rgba(245, 158, 11, 0.16)',
                      color: payload.live ? TV.up : TV.warning,
                    }}
                  >
                    {payload.live
                      ? payload.delayed
                        ? `DELAYED · ${dataSource.toUpperCase()}`
                        : `LIVE · ${dataSource.toUpperCase()}`
                      : 'SYNTHETIC'}
                  </span>
                  {payload.live_tick && (
                    <span
                      className="inline-flex items-center gap-1 text-[9px] font-medium"
                      style={{ color: TV.up }}
                      data-testid="legend-live-tick"
                    >
                      <span
                        className="inline-block h-1.5 w-1.5 animate-pulse rounded-full"
                        style={{ background: TV.up }}
                      />
                      live tick · {dataSource} · {timeAgoFromSeconds(dataAge)}
                    </span>
                  )}
                  {payload.market_closed && (
                    <span
                      className="rounded px-1 py-px text-[9px] font-semibold tracking-wide"
                      style={{ background: 'rgba(139, 149, 167, 0.16)', color: TV.textDim }}
                      title="Market session closed — showing the latest session close"
                      data-testid="legend-market-closed"
                    >
                      MARKET CLOSED
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-medium tabular-nums" style={{ color: legendColor }}>
                  <span>O {formatPrice(hoverBar.open, precision)}</span>
                  <span>H {formatPrice(hoverBar.high, precision)}</span>
                  <span>L {formatPrice(hoverBar.low, precision)}</span>
                  <span>C {formatPrice(hoverBar.close, precision)}</span>
                  <span>
                    {formatSigned(hoverBar.close - hoverBar.open, precision)} (
                    {formatPct(hoverBar.open !== 0 ? ((hoverBar.close - hoverBar.open) / hoverBar.open) * 100 : 0)}
                    )
                  </span>
                  <span style={{ color: TV.textDim }}>Vol {formatCompact(hoverBar.volume)}</span>
                </div>
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px]" style={{ color: TV.textMuted }}>
                  <span>{formatBarTime(hoverBar.time, interval)}</span>
                  <span>
                    bar {hoverBarIndex + 1}/{payload.bars.length}
                  </span>
                  <span>source: {dataSource}</span>
                  <span>age: {timeAgoFromSeconds(dataAge)}</span>
                </div>
                {legendIndicators.length > 0 && (
                  <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5">
                    {legendIndicators.map((ind) => (
                      <span key={ind.id} className="inline-flex items-center gap-1 tabular-nums">
                        <span
                          className="inline-block h-1.5 w-1.5 rounded-full"
                          style={{ background: ind.values[0]?.color ?? ind.plots[0]?.color ?? TV.accent }}
                        />
                        <span className="font-semibold" style={{ color: ind.values[0]?.color ?? ind.plots[0]?.color ?? TV.accent }}>
                          {ind.label}
                        </span>
                        {ind.values.map((v, i) => (
                          <span key={i} style={{ color: TV.text }}>
                            {v.value}
                          </span>
                        ))}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Tool hint */}
            {showHint && !view3d && (
              <div
                className="pointer-events-none absolute bottom-3 left-1/2 z-10 -translate-x-1/2 whitespace-nowrap rounded-md border px-3 py-1 text-[11px] shadow-lg"
                style={{ background: TV.glass, borderColor: TV.borderLight, color: TV.text }}
              >
                {TOOL_HINT[activeTool] ?? 'Click on the chart'} · <span style={{ color: TV.textDim }}>Esc / right-click to cancel</span>
              </div>
            )}

            {/* Object manager */}
            {objectsOpen && (
              <ObjectTree
                drawings={drawings}
                selectedId={selectedId}
                precision={precision}
                onSelect={setSelectedId}
                onToggleVisible={toggleDrawingVisible}
                onToggleLocked={toggleDrawingLocked}
                onDelete={deleteObject}
                onClose={() => setObjectsOpen(false)}
              />
            )}

            {/* Loading state */}
            {loading && !payload && (
              <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 text-xs" style={{ background: TV.bg, color: TV.textDim }}>
                <RefreshCw size={20} className="animate-spin" style={{ color: TV.accent }} />
                Loading {symbol} · {intervalLabel}…
              </div>
            )}

            {/* Error state */}
            {error && !payload && !loading && (
              <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-3 px-6 text-center" style={{ background: TV.bg }}>
                <div className="text-sm font-semibold" style={{ color: TV.down }}>
                  Could not load chart data
                </div>
                <div className="max-w-md text-xs" style={{ color: TV.textDim }}>
                  {error}
                </div>
                <button
                  type="button"
                  onClick={handleRefresh}
                  className="rounded px-3 py-1.5 text-xs font-semibold text-white"
                  style={{ background: TV.accent }}
                >
                  Retry
                </button>
              </div>
            )}
          </div>

          <BottomPanel
            open={panelOpen}
            onToggle={() => setPanelOpen((v) => !v)}
            tab={panelTab}
            onTabChange={setPanelTab}
            activeAlertCount={activeAlertCount}
            screener={{
              categories: catalog?.categories ?? [],
              category: screenerCategory,
              onCategoryChange: setScreenerCategory,
              data: screener,
              loading: screenerLoading,
              error: screenerError,
              onSelectSymbol: selectSymbol,
            }}
            technicals={{
              summary: technicals,
              symbol: payload?.symbol ?? symbol,
              interval,
              loading: loading && !payload,
              bars: payload?.bars ?? [],
              precision: payload?.precision ?? 2,
            }}
            edge={{
              data: edge,
              loading: edgeLoading,
              error: edgeError,
              onRefresh: loadEdge,
              symbol: payload?.symbol ?? symbol,
              interval,
            }}
            council={{
              symbol: payload?.symbol ?? symbol,
              interval,
            }}
            plan={{
              data: plan,
              loading: planLoading,
              error: planError,
              riskPct,
              onRiskChange: setRiskPct,
              accountSize,
              onAccountChange: setAccountSize,
              showLines: showPlanLines,
              onToggleLines: setShowPlanLines,
              multi: multiPlan,
              alertTimeframes,
              onToggleAlertTimeframe: toggleAlertTimeframe,
            }}
            alerts={{
              alerts,
              activeSymbol: payload?.symbol ?? symbol,
              currentPrice: payload?.quote.price ?? null,
              precision,
              onCreate: createAlert,
              onRemove: removeAlert,
              onClearInactive: clearInactiveAlerts,
            }}
            forecast={{
              symbol: payload?.symbol ?? symbol,
              interval,
            }}
          />
        </div>

        <WatchlistPanel
          symbols={watchlist}
          quotes={quotes}
          activeSymbol={payload?.symbol ?? symbol}
          activePayload={payload}
          quotesLoading={quotesLoading}
          sources={sources}
          onSelect={selectSymbol}
          onAdd={addToWatchlist}
          onRemove={removeFromWatchlist}
        />
      </div>

      <SymbolSearchModal
        open={searchOpen}
        catalog={catalog}
        loadingCatalog={catalogLoading}
        activeSymbol={payload?.symbol ?? symbol}
        sources={sources}
        onSelect={selectSymbol}
        onClose={closeSearch}
      />
      <IndicatorModal
        open={indicatorModalOpen}
        instances={indicators}
        onClose={closeIndicatorModal}
        onAdd={addIndicator}
        onRemove={removeIndicator}
        onUpdate={updateIndicator}
      />
    </div>
  );
}
