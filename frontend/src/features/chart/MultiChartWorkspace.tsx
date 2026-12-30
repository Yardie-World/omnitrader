import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ComponentType,
  type DragEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import {
  AlignJustify,
  Brush,
  ChevronLeft,
  ChevronRight,
  GripVertical,
  LayoutGrid,
  Maximize2,
  Minus,
  MousePointer2,
  Plus,
  RefreshCw,
  Ruler,
  Square,
  Trash2,
  TrendingUp,
  Undo2,
  Redo2,
  X,
} from 'lucide-react';
import ChartCanvas from './ChartCanvas';
import SymbolSearchModal, { normalizeSymbolInput } from './SymbolSearchModal';
import IndicatorModal from './IndicatorModal';
import { useDrawings } from './hooks/useDrawings';
import { useMarketStream, type LiveTick, type StreamItem } from '../../hooks/useMarketStream';
import { applyTickToPayload } from './lib/liveStream';
import {
  CHART_INTERVALS,
  SOURCE_LABELS,
  TV,
  effectiveAgeSeconds,
  effectiveSource,
  formatPct,
  formatPrice,
  timeAgoFromSeconds,
} from './lib/format';
import { INDICATOR_MAP, computeIndicators, makeIndicatorInstance } from './lib/indicators';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import type {
  ChartCatalog,
  ChartInterval,
  ChartOhlcv,
  ChartSource,
  ChartType,
  DrawingTool,
  IndicatorInstance,
  PlanLine,
  PriceAlert,
} from './types';

export type PanelSource = 'auto' | 'binance' | 'bybit' | 'okx' | 'twelvedata' | 'finnhub' | 'swissquote' | 'keyless';

interface PanelConfig {
  id: string;
  symbol: string;
  interval: ChartInterval;
  chartType: ChartType;
  source: PanelSource;
  indicators: IndicatorInstance[];
}

type LayoutId = 'auto' | '2x1' | '1x2' | '2x2' | '3x2' | '3x3';

interface LayoutDef {
  id: LayoutId;
  label: string;
  title: string;
  cols?: number;
  rows?: number;
}

const MAX_PANELS = 9;
const STORAGE_KEY = 'omnitrader_multichart_v2';
const EMPTY_ALERTS: PriceAlert[] = [];
const EMPTY_PLAN_LINES: PlanLine[] = [];

const CHART_TYPES: { id: ChartType; label: string }[] = [
  { id: 'candles', label: 'Candles' },
  { id: 'bars', label: 'Bars' },
  { id: 'line', label: 'Line' },
  { id: 'area', label: 'Area' },
];

const LAYOUTS: LayoutDef[] = [
  { id: 'auto', label: 'Auto', title: 'Automatic grid sized to the number of panels' },
  { id: '2x1', label: '2 × 1', title: '2 columns × 1 row — side by side', cols: 2, rows: 1 },
  { id: '1x2', label: '1 × 2', title: '1 column × 2 rows — stacked', cols: 1, rows: 2 },
  { id: '2x2', label: '2 × 2', title: '2 columns × 2 rows — four panels', cols: 2, rows: 2 },
  { id: '3x2', label: '3 × 2', title: '3 columns × 2 rows — six panels', cols: 3, rows: 2 },
  { id: '3x3', label: '3 × 3', title: '3 columns × 3 rows — nine panels', cols: 3, rows: 3 },
];

const SOURCE_OPTIONS: Record<string, { id: PanelSource; label: string }[]> = {
  crypto: [
    { id: 'auto', label: 'Auto (best)' },
    { id: 'binance', label: 'Binance · live WS' },
    { id: 'bybit', label: 'Bybit · live WS' },
    { id: 'okx', label: 'OKX · live WS' },
  ],
  forex: [
    { id: 'auto', label: 'Auto (best)' },
    { id: 'swissquote', label: 'Swissquote BBO · real-time (~2s)' },
    { id: 'twelvedata', label: 'Twelve Data · live WS' },
    { id: 'keyless', label: 'Keyless tape (Swissquote/gold-api/CNBC)' },
  ],
  stock: [
    { id: 'auto', label: 'Auto (best)' },
    { id: 'finnhub', label: 'Finnhub · live WS' },
    { id: 'keyless', label: 'Keyless tape (CNBC)' },
  ],
  etf: [
    { id: 'auto', label: 'Auto (best)' },
    { id: 'finnhub', label: 'Finnhub · live WS' },
    { id: 'keyless', label: 'Keyless tape (CNBC)' },
  ],
  index: [
    { id: 'auto', label: 'Auto (best)' },
    { id: 'keyless', label: 'Keyless tape (CNBC)' },
  ],
  commodity: [
    { id: 'auto', label: 'Auto (best)' },
    { id: 'keyless', label: 'Keyless tape (CNBC)' },
  ],
};

const PANEL_TEMPLATES: { symbol: string; interval: ChartInterval; source: PanelSource }[] = [
  { symbol: 'BTC/USDT', interval: '1m', source: 'binance' },
  { symbol: 'XAUUSD', interval: '1m', source: 'swissquote' },
  { symbol: 'EURUSD', interval: '5m', source: 'keyless' },
  { symbol: 'AAPL', interval: '1m', source: 'finnhub' },
  { symbol: 'ETH/USDT', interval: '1m', source: 'bybit' },
  { symbol: 'SOL/USDT', interval: '1m', source: 'okx' },
  { symbol: 'BTC/USDT', interval: '5m', source: 'okx' },
  { symbol: 'XAUUSD', interval: '5m', source: 'keyless' },
  { symbol: 'SPY', interval: '1m', source: 'finnhub' },
];

const VALID_SOURCES = new Set<string>(['auto', 'binance', 'bybit', 'okx', 'twelvedata', 'finnhub', 'swissquote', 'keyless']);
const VALID_TYPES = new Set<string>(['candles', 'bars', 'line', 'area']);
const VALID_INTERVALS = new Set<string>(CHART_INTERVALS.map((c) => c.value));

function newPanelId(): string {
  return `p_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
}

function defaultIndicators(): IndicatorInstance[] {
  const specs: { defId: string; params?: Record<string, number> }[] = [
    { defId: 'ema', params: { length: 20 } },
    { defId: 'sma', params: { length: 50 } },
  ];
  const out: IndicatorInstance[] = [];
  for (const spec of specs) {
    const inst = makeIndicatorInstance(spec.defId, out.length);
    if (!inst) continue;
    out.push({ ...inst, params: { ...inst.params, ...(spec.params ?? {}) } });
  }
  return out;
}

function makePanel(symbol: string, interval: ChartInterval, source: PanelSource, chartType: ChartType = 'candles'): PanelConfig {
  return { id: newPanelId(), symbol, interval, chartType, source, indicators: defaultIndicators() };
}

function assetClassFor(symbol: string, catalog: ChartCatalog | null): string {
  const found = catalog?.symbols.find((s) => s.symbol === symbol);
  if (found?.asset_class) return found.asset_class;
  if (symbol.includes('/')) return 'crypto';
  if (/^[A-Z]{6}$/.test(symbol)) return 'forex';
  if (symbol.startsWith('^')) return 'index';
  if (symbol.endsWith('=F')) return 'commodity';
  return 'stock';
}

function sourceOptionsFor(assetClass: string): { id: PanelSource; label: string }[] {
  return SOURCE_OPTIONS[assetClass] ?? SOURCE_OPTIONS.stock;
}

function sanitizePanel(raw: unknown): PanelConfig | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Record<string, unknown>;
  const symbol = normalizeSymbolInput(String(r.symbol ?? ''));
  if (!symbol) return null;
  const interval = (VALID_INTERVALS.has(String(r.interval)) ? r.interval : '5m') as ChartInterval;
  const chartType = (VALID_TYPES.has(String(r.chartType)) ? r.chartType : 'candles') as ChartType;
  const source = (VALID_SOURCES.has(String(r.source)) ? r.source : 'auto') as PanelSource;
  let indicators: IndicatorInstance[];
  if (Array.isArray(r.indicators)) {
    indicators = r.indicators
      .filter((item): item is Record<string, unknown> => !!item && typeof item === 'object')
      .filter((item) => typeof item.id === 'string' && typeof item.defId === 'string' && !!INDICATOR_MAP[item.defId])
      .map((item) => ({
        id: String(item.id),
        defId: String(item.defId),
        params:
          item.params && typeof item.params === 'object'
            ? (item.params as Record<string, number>)
            : {},
        color: typeof item.color === 'string' ? item.color : '#2962ff',
      }));
  } else {
    indicators = defaultIndicators();
  }
  return {
    id: typeof r.id === 'string' && r.id ? r.id : newPanelId(),
    symbol,
    interval,
    chartType,
    source,
    indicators,
  };
}

function loadInitialState(
  symbol: string,
  interval: ChartInterval,
  chartType: ChartType,
): { panels: PanelConfig[]; layout: LayoutId } {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as { panels?: unknown; layout?: unknown };
      const stored = Array.isArray(parsed?.panels)
        ? (parsed.panels.map(sanitizePanel).filter(Boolean) as PanelConfig[]).slice(0, MAX_PANELS)
        : [];
      if (stored.length > 0) {
        const layout = (LAYOUTS.some((l) => l.id === parsed?.layout) ? parsed.layout : 'auto') as LayoutId;
        return { panels: stored, layout };
      }
    }
  } catch {
    /* ignore corrupt storage */
  }
  const first = makePanel(symbol || 'AAPL', interval || '5m', 'auto', chartType || 'candles');
  const secondTpl =
    first.symbol === 'BTC/USDT'
      ? { symbol: 'XAUUSD', interval: '1m' as ChartInterval, source: 'twelvedata' as PanelSource }
      : { symbol: 'BTC/USDT', interval: '1m' as ChartInterval, source: 'binance' as PanelSource };
  const second = makePanel(secondTpl.symbol, secondTpl.interval, secondTpl.source, 'candles');
  return { panels: [first, second], layout: 'auto' };
}

const QUICK_TOOLS: { id: DrawingTool; icon: ComponentType<{ size?: number | string }>; label: string }[] = [
  { id: 'cursor', icon: MousePointer2, label: 'Cursor (select / move drawings)' },
  { id: 'trend', icon: TrendingUp, label: 'Trend line' },
  { id: 'hline', icon: Minus, label: 'Horizontal line' },
  { id: 'rect', icon: Square, label: 'Rectangle' },
  { id: 'fib', icon: AlignJustify, label: 'Fib retracement' },
  { id: 'measure', icon: Ruler, label: 'Measure' },
  { id: 'brush', icon: Brush, label: 'Brush' },
];

function badgeFor(payload: ChartOhlcv | null): { text: string; tone: string; title: string } {
  if (!payload) return { text: '…', tone: TV.textDim, title: 'Loading' };
  const src = effectiveSource(payload);
  const label = SOURCE_LABELS[src] ?? src;
  if (!payload.live) {
    return { text: 'SYNTHETIC', tone: TV.warning, title: 'No live provider answered — simulated data, never live prices.' };
  }
  if (payload.delayed) {
    return { text: `DELAYED · ${src.toUpperCase()}`, tone: TV.warning, title: `Delayed feed from ${label}.` };
  }
  return {
    text: `LIVE · ${src.toUpperCase()}`,
    tone: TV.up,
    title: payload.live_tick
      ? `Real-time tick from ${label} overlaid on the forming bar (base series: ${payload.source}, venue: ${payload.exchange}).`
      : `Live bars from ${label} (venue: ${payload.exchange}).`,
  };
}

// --------------------------------------------------------------------------- //
// One chart panel
// --------------------------------------------------------------------------- //

interface MultiPanelProps {
  panel: PanelConfig;
  catalog: ChartCatalog | null;
  liveTick: LiveTick | null;
  active: boolean;
  dragOver: boolean;
  onActivate: () => void;
  onPickSymbol: () => void;
  onPatch: (patch: Partial<PanelConfig>) => void;
  onRemove: () => void;
  onMove: (dir: -1 | 1) => void;
  onOpenFull: () => void;
  onOpenIndicators: () => void;
  onDragStart: (e: DragEvent<HTMLElement>) => void;
  onDragEnd: () => void;
  onDragOver: (e: DragEvent<HTMLDivElement>) => void;
  onDrop: (e: DragEvent<HTMLDivElement>) => void;
}

function MultiPanel({
  panel,
  catalog,
  liveTick,
  active,
  dragOver,
  onActivate,
  onPickSymbol,
  onPatch,
  onRemove,
  onMove,
  onOpenFull,
  onOpenIndicators,
  onDragStart,
  onDragEnd,
  onDragOver,
  onDrop,
}: MultiPanelProps) {
  const { id, symbol, interval, chartType, source, indicators } = panel;
  const [payload, setPayload] = useState<ChartOhlcv | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [activeTool, setActiveTool] = useState<DrawingTool>('cursor');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const seqRef = useRef(0);
  const busyRef = useRef(false);

  const drawingsApi = useDrawings(symbol, interval);

  const fetchSeries = useCallback(
    async (mode: 'initial' | 'silent' | 'manual') => {
      const seq = ++seqRef.current;
      busyRef.current = true;
      if (mode === 'manual') setRefreshing(true);
      try {
        const limit = interval === '1d' || interval === '1w' || interval === '1M' ? 800 : 600;
        const res = await apiHelpers.getChartOhlcv(symbol, interval, limit, source);
        if (seq !== seqRef.current) return;
        setPayload(res.data as ChartOhlcv);
        setError(null);
      } catch (e) {
        if (seq !== seqRef.current) return;
        if (mode === 'initial') {
          setPayload(null);
          setError(errorDetail(e) || 'Chart data unavailable');
        }
      } finally {
        if (seq === seqRef.current) {
          setLoading(false);
          setRefreshing(false);
          busyRef.current = false;
        }
      }
    },
    [symbol, interval, source],
  );

  useEffect(() => {
    setPayload(null);
    setLoading(true);
    setError(null);
    setActiveTool('cursor');
    setSelectedId(null);
    void fetchSeries('initial');
    const timer = window.setInterval(() => {
      if (!document.hidden && !busyRef.current) void fetchSeries('silent');
    }, 8000);
    return () => window.clearInterval(timer);
  }, [fetchSeries]);

  useEffect(() => {
    if (!liveTick) return;
    setPayload((prev) => (prev && prev.symbol === liveTick.symbol ? applyTickToPayload(prev, liveTick) : prev));
  }, [liveTick]);

  const indicatorData = useMemo(
    () => (payload ? computeIndicators(indicators, payload.bars, interval, payload.precision) : []),
    [indicators, payload, interval],
  );

  const assetClass = payload?.asset_class ?? assetClassFor(symbol, catalog);
  const sourceOptions = sourceOptionsFor(assetClass);
  const badge = badgeFor(payload);
  const dataAge = payload ? effectiveAgeSeconds(payload) : null;

  const handleKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      setActiveTool('cursor');
      setSelectedId(null);
    } else if ((e.key === 'Delete' || e.key === 'Backspace') && selectedId) {
      e.preventDefault();
      drawingsApi.removeDrawing(selectedId);
      setSelectedId(null);
    }
  };

  const selectCls =
    'h-6 max-w-[110px] rounded border bg-transparent px-1 font-mono text-[10px] outline-none';
  const iconBtn =
    'flex h-6 w-6 flex-shrink-0 items-center justify-center rounded transition-colors hover:bg-overlay/10 disabled:opacity-30';

  return (
    <div
      className="flex min-h-0 min-w-0 flex-col overflow-hidden rounded-lg border"
      style={{
        background: TV.bg,
        borderColor: dragOver ? TV.accentText : active ? 'rgba(41, 98, 255, 0.65)' : TV.border,
        boxShadow: active ? '0 0 0 1px rgba(41, 98, 255, 0.35)' : undefined,
        opacity: dragOver ? 0.85 : 1,
      }}
      data-testid={`multi-panel-${id}`}
      data-panel-symbol={symbol}
      data-panel-source={source}
      onDragOver={onDragOver}
      onDrop={onDrop}
    >
      {/* Panel header */}
      <div
        className="flex flex-wrap items-center gap-1 border-b px-1.5 py-1"
        style={{ background: TV.panel, borderColor: TV.border }}
      >
        <span
          draggable
          onDragStart={onDragStart}
          onDragEnd={onDragEnd}
          title="Drag to rearrange this chart in the grid"
          data-testid={`multi-drag-${id}`}
          className="flex h-6 w-4 flex-shrink-0 cursor-grab items-center justify-center active:cursor-grabbing"
          style={{ color: TV.textMuted }}
        >
          <GripVertical size={13} />
        </span>

        <button
          type="button"
          onClick={onPickSymbol}
          title={`${symbol} — click to change symbol`}
          data-testid={`multi-symbol-${id}`}
          className="flex h-6 min-w-0 max-w-[190px] items-center gap-1.5 rounded px-1 text-left hover:bg-overlay/5"
        >
          <span className="flex-shrink-0 text-[12px] font-bold tracking-wide" style={{ color: TV.text }}>
            {symbol}
          </span>
          <span className="hidden truncate text-[10px] sm:inline" style={{ color: TV.textDim }}>
            {payload?.name ?? ''}
          </span>
        </button>

        <select
          value={interval}
          onChange={(e) => onPatch({ interval: e.target.value as ChartInterval })}
          aria-label={`Interval for ${symbol}`}
          data-testid={`multi-interval-${id}`}
          className={selectCls}
          style={{ borderColor: TV.border, color: TV.text }}
        >
          {CHART_INTERVALS.map((c) => (
            <option key={c.value} value={c.value} style={{ background: TV.panel }}>
              {c.label}
            </option>
          ))}
        </select>

        <select
          value={chartType}
          onChange={(e) => onPatch({ chartType: e.target.value as ChartType })}
          aria-label={`Chart type for ${symbol}`}
          data-testid={`multi-type-${id}`}
          className={selectCls}
          style={{ borderColor: TV.border, color: TV.text }}
        >
          {CHART_TYPES.map((c) => (
            <option key={c.id} value={c.id} style={{ background: TV.panel }}>
              {c.label}
            </option>
          ))}
        </select>

        <select
          value={source}
          onChange={(e) => onPatch({ source: e.target.value as PanelSource })}
          aria-label={`Live data source for ${symbol}`}
          title="Live data source for this chart"
          data-testid={`multi-source-${id}`}
          className={`${selectCls} max-w-[150px]`}
          style={{ borderColor: TV.border, color: TV.text }}
        >
          {sourceOptions.map((o) => (
            <option key={o.id} value={o.id} style={{ background: TV.panel }}>
              {o.label}
            </option>
          ))}
        </select>

        <div className="ml-auto flex flex-shrink-0 items-center gap-1">
          {payload && (
            <span className="flex items-baseline gap-1 whitespace-nowrap">
              <span
                className="text-[12px] font-bold tabular-nums"
                style={{ color: payload.quote.change >= 0 ? TV.up : TV.down }}
                data-testid={`multi-price-${id}`}
              >
                {formatPrice(payload.quote.price, payload.precision)}
              </span>
              <span
                className="hidden text-[10px] font-medium tabular-nums xl:inline"
                style={{ color: payload.quote.change >= 0 ? TV.up : TV.down }}
              >
                {formatPct(payload.quote.change_pct)}
              </span>
            </span>
          )}
          <span
            className="whitespace-nowrap rounded px-1.5 py-0.5 text-[8px] font-bold tracking-wider"
            style={{
              background: payload?.live && !payload.delayed ? 'rgba(38, 166, 154, 0.16)' : 'rgba(245, 158, 11, 0.16)',
              color: badge.tone,
              border: `1px solid ${payload?.live && !payload.delayed ? 'rgba(38, 166, 154, 0.4)' : 'rgba(245, 158, 11, 0.35)'}`,
            }}
            title={badge.title}
            data-testid={`multi-badge-${id}`}
          >
            {badge.text}
          </span>
          {payload?.live_tick && (
            <span
              className="hidden whitespace-nowrap items-center gap-1 text-[9px] font-medium 2xl:inline-flex"
              style={{ color: TV.up }}
              title={`Live tick from ${payload.tick_source ?? payload.source} · ${timeAgoFromSeconds(dataAge)}`}
            >
              <span className="inline-block h-1.5 w-1.5 animate-pulse rounded-full" style={{ background: TV.up }} />
              {payload.tick_source ?? 'tick'}
            </span>
          )}
          <button
            type="button"
            onClick={onOpenIndicators}
            title={`Indicators (${indicators.length})`}
            data-testid={`multi-indicators-${id}`}
            className="flex h-6 items-center gap-1 rounded px-1.5 font-mono text-[10px] hover:bg-overlay/10"
            style={{ color: indicators.length ? TV.accentText : TV.textDim }}
          >
            ƒx {indicators.length}
          </button>
          <button type="button" onClick={() => onMove(-1)} title="Move earlier" aria-label="Move panel earlier" className={iconBtn} style={{ color: TV.textDim }}>
            <ChevronLeft size={13} />
          </button>
          <button type="button" onClick={() => onMove(1)} title="Move later" aria-label="Move panel later" className={iconBtn} style={{ color: TV.textDim }}>
            <ChevronRight size={13} />
          </button>
          <button
            type="button"
            onClick={() => void fetchSeries('manual')}
            title="Refresh this chart"
            aria-label="Refresh chart"
            className={iconBtn}
            style={{ color: TV.textDim }}
          >
            <RefreshCw size={12} className={refreshing ? 'animate-spin' : ''} />
          </button>
          <button
            type="button"
            onClick={onOpenFull}
            title="Open this chart in the full single-chart workspace"
            aria-label="Open in full chart view"
            data-testid={`multi-full-${id}`}
            className={iconBtn}
            style={{ color: TV.textDim }}
          >
            <Maximize2 size={12} />
          </button>
          <button
            type="button"
            onClick={onRemove}
            title="Close this chart panel"
            aria-label="Close chart panel"
            data-testid={`multi-close-${id}`}
            className={iconBtn}
            style={{ color: TV.textDim }}
          >
            <X size={13} />
          </button>
        </div>
      </div>

      {/* Drawing quick tools */}
      <div
        className="flex flex-wrap items-center gap-0.5 border-b px-1.5 py-0.5"
        style={{ background: TV.panelAlt, borderColor: TV.border }}
      >
        {QUICK_TOOLS.map((t) => {
          const Icon = t.icon;
          const on = activeTool === t.id;
          return (
            <button
              key={t.id}
              type="button"
              title={t.label}
              aria-label={t.label}
              aria-pressed={on}
              data-testid={`multi-tool-${t.id}-${id}`}
              onClick={() => setActiveTool(t.id)}
              className="flex h-5 w-5 items-center justify-center rounded transition-colors hover:bg-overlay/10"
              style={{
                background: on ? 'rgba(41, 98, 255, 0.22)' : 'transparent',
                color: on ? TV.accentText : TV.textDim,
              }}
            >
              <Icon size={12} />
            </button>
          );
        })}
        <span className="mx-0.5 h-3 w-px" style={{ background: TV.border }} />
        <button
          type="button"
          title="Undo drawing"
          aria-label="Undo drawing"
          disabled={!drawingsApi.canUndo}
          onClick={drawingsApi.undo}
          className={iconBtn}
          style={{ color: TV.textDim, height: 20, width: 20 }}
        >
          <Undo2 size={11} />
        </button>
        <button
          type="button"
          title="Redo drawing"
          aria-label="Redo drawing"
          disabled={!drawingsApi.canRedo}
          onClick={drawingsApi.redo}
          className={iconBtn}
          style={{ color: TV.textDim, height: 20, width: 20 }}
        >
          <Redo2 size={11} />
        </button>
        <button
          type="button"
          title="Delete selected drawing"
          aria-label="Delete selected drawing"
          disabled={!selectedId}
          onClick={() => {
            if (selectedId) {
              drawingsApi.removeDrawing(selectedId);
              setSelectedId(null);
            }
          }}
          className={iconBtn}
          style={{ color: TV.textDim, height: 20, width: 20 }}
        >
          <Trash2 size={11} />
        </button>
        <span className="ml-auto truncate font-mono text-[9px] uppercase tracking-wider" style={{ color: TV.textMuted }}>
          {source !== 'auto'
            ? `source: ${sourceOptions.find((o) => o.id === source)?.label ?? source}`
            : 'source: auto'}
          {payload?.live_tick && payload.tick_source ? ` · tick ${payload.tick_source}` : ''}
        </span>
      </div>

      {/* Chart body */}
      <div
        tabIndex={0}
        onPointerDown={(e) => {
          e.currentTarget.focus({ preventScroll: true });
          onActivate();
        }}
        onKeyDown={handleKeyDown}
        className="relative min-h-0 flex-1 outline-none"
        style={{ background: TV.bg }}
      >
        {loading && !payload && (
          <div
            className="absolute inset-0 z-10 flex items-center justify-center gap-2 text-[11px]"
            style={{ background: TV.bg, color: TV.textDim }}
          >
            <RefreshCw size={14} className="animate-spin" /> Loading {symbol}…
          </div>
        )}
        {error && !payload && !loading && (
          <div
            className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 p-3 text-center text-[11px]"
            style={{ background: TV.bg, color: TV.warning }}
            role="alert"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={() => void fetchSeries('manual')}
              className="rounded px-2 py-1 text-[10px] font-semibold"
              style={{ background: 'rgba(41, 98, 255, 0.2)', color: TV.accentText }}
            >
              Retry
            </button>
          </div>
        )}
        {payload && (
          <ChartCanvas
            payload={payload}
            chartType={chartType}
            indicatorData={indicatorData}
            precision={payload.precision}
            alerts={EMPTY_ALERTS}
            planLines={EMPTY_PLAN_LINES}
            drawings={drawingsApi.drawings}
            activeTool={activeTool}
            drawingColor="#2962ff"
            drawingLineWidth={1.5}
            magnet={false}
            selectedId={selectedId}
            onSelectDrawing={setSelectedId}
            onAddDrawing={drawingsApi.addDrawing}
            onUpdateDrawing={drawingsApi.updateDrawing}
            onBeginChange={drawingsApi.beginChange}
            onToolDone={() => setActiveTool('cursor')}
            onHoverBar={() => undefined}
          />
        )}
        {payload && payload.market_closed && (
          <span
            className="pointer-events-none absolute bottom-2 left-2 z-10 rounded px-1.5 py-0.5 text-[9px] font-semibold"
            style={{ background: 'rgba(0,0,0,0.45)', color: TV.textDim }}
          >
            Market closed · last session close
          </span>
        )}
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------- //
// Multi-chart workspace
// --------------------------------------------------------------------------- //

interface Props {
  catalog: ChartCatalog | null;
  loadingCatalog: boolean;
  sources: ChartSource[];
  initialSymbol: string;
  initialInterval: ChartInterval;
  initialChartType: ChartType;
  onExit: () => void;
  onOpenFull: (panel: { symbol: string; interval: ChartInterval; chartType: ChartType }) => void;
}

export default function MultiChartWorkspace({
  catalog,
  loadingCatalog,
  sources,
  initialSymbol,
  initialInterval,
  initialChartType,
  onExit,
  onOpenFull,
}: Props) {
  const [initial] = useState(() => loadInitialState(initialSymbol, initialInterval, initialChartType));
  const [panels, setPanels] = useState<PanelConfig[]>(initial.panels);
  const [layout, setLayout] = useState<LayoutId>(initial.layout);
  const [activeId, setActiveId] = useState<string | null>(initial.panels[0]?.id ?? null);
  const [pickerFor, setPickerFor] = useState<string | null>(null);
  const [indicatorFor, setIndicatorFor] = useState<string | null>(null);
  const [dragOverId, setDragOverId] = useState<string | null>(null);
  const dragIdRef = useRef<string | null>(null);

  // Persist panel configuration + layout locally (like drawings).
  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({ panels, layout }));
    } catch {
      /* storage full / private mode */
    }
  }, [panels, layout]);

  // One shared live socket for every panel, with per-panel source pinning.
  const streamItems = useMemo<StreamItem[]>(
    () => panels.map((p) => ({ symbol: p.symbol, source: p.source })),
    [panels],
  );
  const [ticks, setTicks] = useState<Record<string, LiveTick>>({});
  const onLiveTick = useCallback((tick: LiveTick) => {
    const key = `${tick.for_source || 'auto'}|${tick.symbol}`;
    setTicks((prev) => {
      const old = prev[key];
      if (old && old.ts === tick.ts && old.price === tick.price) return prev;
      return { ...prev, [key]: tick };
    });
  }, []);
  const { connected: streamConnected } = useMarketStream(streamItems, onLiveTick);

  const patchPanel = useCallback(
    (id: string, patch: Partial<PanelConfig>) => {
      setPanels((prev) =>
        prev.map((p) => {
          if (p.id !== id) return p;
          const next = { ...p, ...patch };
          // Selecting a symbol of another asset class can invalidate the chosen
          // live source (e.g. Binance → AAPL). Reset it to Auto when so.
          if (patch.symbol !== undefined && patch.source === undefined) {
            const ac = assetClassFor(next.symbol, catalog);
            if (!sourceOptionsFor(ac).some((o) => o.id === next.source)) next.source = 'auto';
          }
          return next;
        }),
      );
    },
    [catalog],
  );

  const addPanel = () => {
    if (panels.length >= MAX_PANELS) return;
    const used = new Set(panels.map((p) => `${p.symbol}|${p.source}`));
    const tpl =
      PANEL_TEMPLATES.find((t) => !used.has(`${t.symbol}|${t.source}`)) ??
      PANEL_TEMPLATES[panels.length % PANEL_TEMPLATES.length];
    const panel = makePanel(tpl.symbol, tpl.interval, tpl.source, 'candles');
    setPanels((prev) => (prev.length >= MAX_PANELS ? prev : [...prev, panel]));
    setActiveId(panel.id);
  };

  const removePanel = (id: string) => {
    if (panels.length <= 1) {
      onExit();
      return;
    }
    setPanels((prev) => prev.filter((p) => p.id !== id));
    setTicks((prev) => {
      const next: Record<string, LiveTick> = {};
      const gone = panels.find((p) => p.id === id);
      const stillUsed = gone
        ? panels.some((p) => p.id !== id && p.symbol === gone.symbol && p.source === gone.source)
        : false;
      if (gone && stillUsed) return prev;
      for (const [k, v] of Object.entries(prev)) {
        if (gone && k === `${gone.source}|${gone.symbol}`) continue;
        next[k] = v;
      }
      return next;
    });
    if (activeId === id) setActiveId(null);
  };

  const movePanel = (id: string, dir: -1 | 1) => {
    setPanels((prev) => {
      const idx = prev.findIndex((p) => p.id === id);
      if (idx < 0) return prev;
      const swap = idx + dir;
      if (swap < 0 || swap >= prev.length) return prev;
      const next = [...prev];
      [next[idx], next[swap]] = [next[swap], next[idx]];
      return next;
    });
  };

  const handleDragStart = (e: DragEvent<HTMLElement>, id: string) => {
    dragIdRef.current = id;
    try {
      e.dataTransfer.effectAllowed = 'move';
      e.dataTransfer.setData('text/plain', id);
    } catch {
      /* ignore */
    }
  };

  const handleDragEnd = () => {
    dragIdRef.current = null;
    setDragOverId(null);
  };

  const handleDragOver = (e: DragEvent<HTMLDivElement>, id: string) => {
    e.preventDefault();
    try {
      e.dataTransfer.dropEffect = 'move';
    } catch {
      /* ignore */
    }
    if (dragOverId !== id) setDragOverId(id);
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>, targetId: string) => {
    e.preventDefault();
    let sourceId = dragIdRef.current;
    if (!sourceId) {
      try {
        sourceId = e.dataTransfer.getData('text/plain');
      } catch {
        sourceId = null;
      }
    }
    dragIdRef.current = null;
    setDragOverId(null);
    if (!sourceId || sourceId === targetId) return;
    setPanels((prev) => {
      const from = prev.findIndex((p) => p.id === sourceId);
      const to = prev.findIndex((p) => p.id === targetId);
      if (from < 0 || to < 0) return prev;
      const next = [...prev];
      const [moved] = next.splice(from, 1);
      next.splice(to, 0, moved);
      return next;
    });
  };

  const pickerPanel = pickerFor ? panels.find((p) => p.id === pickerFor) ?? null : null;
  const indicatorPanel = indicatorFor ? panels.find((p) => p.id === indicatorFor) ?? null : null;

  const addIndicator = (defId: string) => {
    if (!indicatorFor) return;
    setPanels((prev) =>
      prev.map((p) => {
        if (p.id !== indicatorFor) return p;
        const inst = makeIndicatorInstance(defId, p.indicators.length);
        return inst ? { ...p, indicators: [...p.indicators, inst] } : p;
      }),
    );
  };
  const removeIndicator = (instId: string) => {
    if (!indicatorFor) return;
    setPanels((prev) =>
      prev.map((p) =>
        p.id === indicatorFor ? { ...p, indicators: p.indicators.filter((i) => i.id !== instId) } : p,
      ),
    );
  };
  const updateIndicator = (instId: string, patch: Partial<IndicatorInstance>) => {
    if (!indicatorFor) return;
    setPanels((prev) =>
      prev.map((p) =>
        p.id === indicatorFor
          ? {
              ...p,
              indicators: p.indicators.map((i) =>
                i.id === instId
                  ? { ...i, ...patch, params: patch.params ? { ...i.params, ...patch.params } : i.params }
                  : i,
              ),
            }
          : p,
      ),
    );
  };

  const layoutDef = LAYOUTS.find((l) => l.id === layout) ?? LAYOUTS[0];
  const count = panels.length;
  const autoCols = count <= 1 ? 1 : count <= 4 ? 2 : 3;
  const cols = layoutDef.cols ?? autoCols;
  const rows = layoutDef.rows;
  const gridStyle: CSSProperties = {
    display: 'grid',
    gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))`,
    gridTemplateRows: rows ? `repeat(${rows}, minmax(260px, 1fr))` : undefined,
    gridAutoRows: rows ? 'minmax(260px, 1fr)' : 'minmax(280px, 1fr)',
    gap: 6,
    minHeight: '100%',
  };

  return (
    <div
      className="flex h-full min-h-0 flex-col"
      style={{ background: TV.bg, color: TV.text }}
      data-testid="multi-chart-workspace"
    >
      {/* Workspace toolbar */}
      <div
        className="flex flex-shrink-0 flex-wrap items-center gap-1.5 border-b px-2 py-1.5"
        style={{ background: TV.panel, borderColor: TV.border }}
      >
        <LayoutGrid size={14} style={{ color: TV.accentText }} aria-hidden="true" />
        <span className="text-[12px] font-bold tracking-wide" style={{ color: TV.text }}>
          Multi-chart workspace
        </span>
        <span className="font-mono text-[10px]" style={{ color: TV.textDim }}>
          {panels.length}/{MAX_PANELS} panels
        </span>

        <div className="ml-2 flex flex-wrap items-center gap-1" role="group" aria-label="Grid layout">
          <span className="font-mono text-[9px] uppercase tracking-[0.14em]" style={{ color: TV.textMuted }}>
            Layout
          </span>
          {LAYOUTS.map((l) => {
            const active = layout === l.id;
            return (
              <button
                key={l.id}
                type="button"
                title={l.title}
                aria-pressed={active}
                data-testid={`multi-layout-${l.id}`}
                onClick={() => setLayout(l.id)}
                className="rounded px-1.5 py-0.5 text-[10px] font-semibold transition-colors"
                style={{
                  background: active ? 'rgba(41, 98, 255, 0.22)' : TV.bg,
                  color: active ? TV.accentText : TV.textDim,
                  border: `1px solid ${active ? 'rgba(41, 98, 255, 0.5)' : TV.border}`,
                }}
              >
                {l.label}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={addPanel}
          disabled={panels.length >= MAX_PANELS}
          title={panels.length >= MAX_PANELS ? `Maximum ${MAX_PANELS} panels` : 'Add another chart panel'}
          data-testid="multi-add-panel"
          className="flex h-6 items-center gap-1 rounded px-2 text-[10px] font-semibold transition-colors disabled:opacity-40"
          style={{ background: 'rgba(41, 98, 255, 0.18)', color: TV.accentText, border: '1px solid rgba(41, 98, 255, 0.45)' }}
        >
          <Plus size={12} aria-hidden="true" /> Add chart
        </button>

        <span
          className="inline-flex items-center gap-1 whitespace-nowrap text-[10px] font-medium"
          style={{ color: streamConnected ? TV.up : TV.textDim }}
          title="Shared /ws/market stream for every panel (per-panel source pinning)"
        >
          <span
            className="inline-block h-1.5 w-1.5 rounded-full"
            style={{ background: streamConnected ? TV.up : TV.textDim }}
          />
          {streamConnected ? 'stream live' : 'polling'}
        </span>

        <span className="hidden font-mono text-[9px] uppercase tracking-wider xl:inline" style={{ color: TV.textMuted }}>
          Drag ⠿ or use ‹ › to rearrange · each panel keeps its own symbol, source, indicators &amp; drawings
        </span>

        <button
          type="button"
          onClick={onExit}
          data-testid="multi-single-view"
          className="ml-auto flex h-6 items-center gap-1 rounded px-2 text-[10px] font-semibold transition-colors"
          style={{ background: TV.bg, color: TV.textDim, border: `1px solid ${TV.border}` }}
          title="Return to the full single-chart workspace"
        >
          Single chart view
        </button>
      </div>

      {/* Panels grid */}
      <div className="min-h-0 flex-1 overflow-y-auto p-1.5" style={{ background: TV.bg }}>
        <div style={gridStyle} data-testid="multi-chart-grid">
          {panels.map((panel) => (
            <MultiPanel
              key={panel.id}
              panel={panel}
              catalog={catalog}
              liveTick={ticks[`${panel.source}|${panel.symbol}`] ?? null}
              active={activeId === panel.id}
              dragOver={dragOverId === panel.id}
              onActivate={() => setActiveId(panel.id)}
              onPickSymbol={() => setPickerFor(panel.id)}
              onPatch={(patch) => patchPanel(panel.id, patch)}
              onRemove={() => removePanel(panel.id)}
              onMove={(dir) => movePanel(panel.id, dir)}
              onOpenFull={() =>
                onOpenFull({ symbol: panel.symbol, interval: panel.interval, chartType: panel.chartType })
              }
              onOpenIndicators={() => setIndicatorFor(panel.id)}
              onDragStart={(e) => handleDragStart(e, panel.id)}
              onDragEnd={handleDragEnd}
              onDragOver={(e) => handleDragOver(e, panel.id)}
              onDrop={(e) => handleDrop(e, panel.id)}
            />
          ))}
        </div>
      </div>

      <SymbolSearchModal
        open={pickerPanel !== null}
        catalog={catalog}
        loadingCatalog={loadingCatalog}
        activeSymbol={pickerPanel?.symbol ?? ''}
        sources={sources}
        onSelect={(sym) => {
          if (pickerPanel) {
            const norm = normalizeSymbolInput(sym) ?? sym;
            patchPanel(pickerPanel.id, { symbol: norm });
          }
          setPickerFor(null);
        }}
        onClose={() => setPickerFor(null)}
      />
      <IndicatorModal
        open={indicatorPanel !== null}
        instances={indicatorPanel?.indicators ?? []}
        onClose={() => setIndicatorFor(null)}
        onAdd={addIndicator}
        onRemove={removeIndicator}
        onUpdate={updateIndicator}
      />
    </div>
  );
}
