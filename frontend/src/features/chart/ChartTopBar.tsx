import {
  Bell,
  CalendarRange,
  Camera,
  ChartCandlestick,
  ChevronDown,
  LayoutGrid,
  Maximize2,
  Minimize2,
  Plus,
  RefreshCw,
  SlidersHorizontal,
} from 'lucide-react';
import type { ChartInterval, ChartOhlcv, ChartType } from './types';
import {
  CHART_INTERVALS,
  SOURCE_LABELS,
  TV,
  effectiveAgeSeconds,
  effectiveSource,
  formatPrice,
  formatSigned,
  formatPct,
  timeAgoFromSeconds,
} from './lib/format';

interface Props {
  payload: ChartOhlcv | null;
  symbol: string;
  interval: ChartInterval;
  onIntervalChange: (interval: ChartInterval) => void;
  chartType: ChartType;
  onChartTypeChange: (type: ChartType) => void;
  indicatorCount: number;
  activeAlertCount: number;
  onOpenIndicators: () => void;
  onOpenSearch: () => void;
  onOpenAlert: () => void;
  onScreenshot: () => void;
  onFitAll: () => void;
  onRefresh: () => void;
  refreshing: boolean;
  isFullscreen: boolean;
  onToggleFullscreen: () => void;
  /** True while the /ws/market real-time stream is connected. */
  streamConnected?: boolean;
  /** Switch to the multi-chart split workspace. */
  onToggleMulti?: () => void;
}

const btnBase =
  'flex h-7 items-center gap-1 rounded px-2 text-[11px] font-medium transition-colors whitespace-nowrap';

export default function ChartTopBar({
  payload,
  symbol,
  interval,
  onIntervalChange,
  chartType,
  onChartTypeChange,
  indicatorCount,
  activeAlertCount,
  onOpenIndicators,
  onOpenSearch,
  onOpenAlert,
  onScreenshot,
  onFitAll,
  onRefresh,
  refreshing,
  isFullscreen,
  onToggleFullscreen,
  streamConnected = false,
  onToggleMulti,
}: Props) {
  const quote = payload?.quote;
  const up = (quote?.change ?? 0) >= 0;
  const priceColor = up ? TV.up : TV.down;
  const dataSource = payload ? effectiveSource(payload) : '';
  const dataAge = payload ? effectiveAgeSeconds(payload) : null;
  const dataSourceLabel = dataSource ? SOURCE_LABELS[dataSource] ?? dataSource : '';

  return (
    <div
      className="flex min-h-11 flex-shrink-0 flex-wrap items-center gap-x-1 gap-y-1 border-b px-2 py-1"
      style={{ background: TV.panel, borderColor: TV.border }}
      data-testid="chart-topbar"
    >
      {/* Symbol picker */}
      <button
        type="button"
        onClick={onOpenSearch}
        title="Search or switch symbol"
        className="flex h-8 flex-shrink-0 items-center gap-2 rounded-md px-2 text-left transition-colors hover:bg-overlay/5"
        data-testid="symbol-picker"
      >
        <span className="text-[13px] font-bold tracking-wide" style={{ color: TV.text }}>
          {symbol}
        </span>
        <span
          className="hidden max-w-[130px] truncate text-[11px] min-[1500px]:inline"
          style={{ color: TV.textDim }}
        >
          {payload?.name ?? ''}
        </span>
        <ChartCandlestick size={14} style={{ color: TV.textDim }} />
        <ChevronDown size={12} style={{ color: TV.textDim }} />
      </button>

      <div className="mx-1 h-5 w-px flex-shrink-0" style={{ background: TV.border }} />

      {/* Timeframes: never squeezed out by the right-hand readout. Items wrap to
          a second row instead, and this group scrolls only if the row itself is
          narrower than the full set of buttons. */}
      <div
        className="flex max-w-full flex-shrink-0 items-center gap-0.5 overflow-x-auto rounded"
        role="group"
        aria-label="Timeframe"
        style={{ scrollbarWidth: 'none' }}
        data-testid="chart-timeframes"
      >
        {CHART_INTERVALS.map((tf) => {
          const active = tf.value === interval;
          return (
            <button
              key={tf.value}
              type="button"
              onClick={() => onIntervalChange(tf.value)}
              aria-pressed={active}
              title={`${tf.label} timeframe`}
              className="h-7 min-w-[30px] flex-shrink-0 rounded px-1.5 text-[11px] font-semibold transition-colors"
              style={{
                background: active ? 'rgba(41, 98, 255, 0.22)' : 'transparent',
                color: active ? TV.accentText : TV.textDim,
              }}
            >
              {tf.label}
            </button>
          );
        })}
      </div>

      <div className="mx-1 h-5 w-px flex-shrink-0" style={{ background: TV.border }} />

      {/* Chart type */}
      <div className="relative flex-shrink-0">
        <select
          aria-label="Chart type"
          value={chartType}
          onChange={(e) => onChartTypeChange(e.target.value as ChartType)}
          className="h-7 cursor-pointer appearance-none rounded pl-2 pr-6 text-[11px] font-medium outline-none"
          style={{ background: TV.bg, color: TV.text, border: `1px solid ${TV.border}` }}
        >
          <option value="candles">Candles</option>
          <option value="bars">Bars</option>
          <option value="line">Line</option>
          <option value="area">Area</option>
        </select>
        <ChevronDown
          size={12}
          className="pointer-events-none absolute right-1.5 top-1/2 -translate-y-1/2"
          style={{ color: TV.textDim }}
        />
      </div>

      {/* Indicators */}
      <button
        type="button"
        onClick={onOpenIndicators}
        className={`${btnBase} flex-shrink-0`}
        style={{ color: TV.text }}
        data-testid="open-indicators"
      >
        <SlidersHorizontal size={14} style={{ color: TV.textDim }} />
        <span className="hidden md:inline">Indicators</span>
        {indicatorCount > 0 && (
          <span
            className="ml-0.5 rounded-full px-1.5 text-[10px] font-bold"
            style={{ background: 'rgba(41, 98, 255, 0.25)', color: TV.accentText }}
          >
            {indicatorCount}
          </span>
        )}
      </button>

      {/* Alert */}
      <button
        type="button"
        onClick={onOpenAlert}
        className={`${btnBase} flex-shrink-0`}
        style={{ color: TV.text }}
        title="Create price alert for this symbol"
        data-testid="open-alert"
      >
        <Bell size={14} style={{ color: TV.textDim }} />
        <span className="hidden sm:inline">Alert</span>
        {activeAlertCount > 0 && (
          <span
            className="ml-0.5 rounded-full px-1.5 text-[10px] font-bold"
            style={{ background: 'rgba(245, 158, 11, 0.22)', color: TV.warning }}
          >
            {activeAlertCount}
          </span>
        )}
        <Plus size={11} style={{ color: TV.textDim }} />
      </button>

      <div className="ml-auto flex max-w-full flex-shrink-0 flex-wrap items-center justify-end gap-1.5">
        {/* Price readout */}
        {payload && quote && (
          <div className="mr-1 flex items-baseline gap-2 whitespace-nowrap">
            <span className="text-[14px] font-bold tabular-nums" style={{ color: priceColor }} data-testid="topbar-price">
              {formatPrice(quote.price, payload.precision)}
            </span>
            <span className="hidden text-[11px] font-medium tabular-nums xl:inline" style={{ color: priceColor }}>
              {formatSigned(quote.change, payload.precision)} ({formatPct(quote.change_pct)})
            </span>
            <span
              className="hidden rounded px-1.5 py-0.5 text-[9px] font-bold tracking-wider lg:inline"
              title={
                payload.live
                  ? payload.live_tick
                    ? `Real-time tick from ${dataSourceLabel} overlaid on the forming bar (base series: ${SOURCE_LABELS[payload.source] ?? payload.source}, venue: ${payload.exchange}).`
                    : `Live bars from ${dataSourceLabel} (venue: ${payload.exchange}). Feed order: keyed providers -> Yahoo -> CCXT -> simulator (Yahoo is skipped when DATA_FEED_POLICY=official).`
                  : 'No live provider answered for this symbol/timeframe - showing deterministic simulated data, never live prices.'
              }
              style={{
                background: payload.live ? 'rgba(38, 166, 154, 0.16)' : 'rgba(245, 158, 11, 0.16)',
                color: payload.live ? TV.up : TV.warning,
                border: `1px solid ${payload.live ? 'rgba(38, 166, 154, 0.4)' : 'rgba(245, 158, 11, 0.4)'}`,
              }}
              data-testid="data-badge"
            >
              {payload.live
                ? payload.delayed
                  ? `DELAYED · ${dataSource.toUpperCase()}`
                  : `LIVE · ${dataSource.toUpperCase()}`
                : 'SYNTHETIC DATA'}
            </span>
            {payload.live_tick && (
              <span
                className="hidden items-center gap-1 whitespace-nowrap text-[10px] font-medium 2xl:inline-flex"
                style={{ color: TV.up }}
                title={`Live tick from ${dataSourceLabel} · ${timeAgoFromSeconds(dataAge)}`}
                data-testid="tick-indicator"
              >
                <span
                  className="inline-block h-1.5 w-1.5 animate-pulse rounded-full"
                  style={{ background: TV.up }}
                />
                live tick · {dataSource} · {timeAgoFromSeconds(dataAge)}
              </span>
            )}
            <span
              className="hidden items-center gap-1 whitespace-nowrap text-[10px] font-medium min-[1700px]:inline-flex"
              style={{ color: streamConnected ? TV.up : TV.textDim }}
              title={
                streamConnected
                  ? 'Real-time /ws/market stream connected (Binance/Bybit/OKX crypto, Finnhub stocks, Swissquote FX/metals, Twelve Data, keyless CNBC/gold-api tape)'
                  : 'Real-time stream reconnecting — prices still refresh via REST polling'
              }
              data-testid="stream-indicator"
            >
              <span
                className="inline-block h-1.5 w-1.5 rounded-full"
                style={{ background: streamConnected ? TV.up : TV.textDim }}
              />
              {streamConnected ? 'stream live' : 'polling'}
            </span>
            {payload.market_closed && (
              <span
                className="hidden rounded px-1.5 py-0.5 text-[9px] font-bold tracking-wider sm:inline"
                style={{
                  background: 'rgba(139, 149, 167, 0.16)',
                  color: TV.textDim,
                  border: '1px solid rgba(139, 149, 167, 0.3)',
                }}
                title="Market session closed — showing the latest session close"
                data-testid="market-closed-badge"
              >
                CLOSED
              </span>
            )}
          </div>
        )}

        <button
          type="button"
          onClick={onFitAll}
          title="Fit all loaded history"
          aria-label="Fit all loaded history"
          className="flex h-7 w-7 items-center justify-center rounded transition-colors hover:bg-overlay/5"
          style={{ color: TV.textDim }}
        >
          <CalendarRange size={14} />
        </button>
        {onToggleMulti && (
          <button
            type="button"
            onClick={onToggleMulti}
            title="Multi-chart split workspace — several symbols & live sources (Binance, Bybit, OKX, Twelve Data, Finnhub, keyless tape) side by side"
            aria-label="Open multi-chart split workspace"
            data-testid="open-multi-chart"
            className="flex h-7 items-center gap-1 rounded px-1.5 text-[10px] font-semibold transition-colors hover:bg-overlay/5"
            style={{ color: TV.textDim }}
          >
            <LayoutGrid size={14} />
            <span className="hidden xl:inline">Split</span>
          </button>
        )}
        <button
          type="button"
          onClick={onRefresh}
          title="Refresh chart data"
          aria-label="Refresh chart data"
          className="flex h-7 w-7 items-center justify-center rounded transition-colors hover:bg-overlay/5"
          style={{ color: TV.textDim }}
        >
          <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
        </button>
        <button
          type="button"
          onClick={onScreenshot}
          title="Save chart snapshot (PNG)"
          aria-label="Save chart snapshot"
          className="hidden h-7 w-7 items-center justify-center rounded transition-colors hover:bg-overlay/5 sm:flex"
          style={{ color: TV.textDim }}
        >
          <Camera size={14} />
        </button>
        <button
          type="button"
          onClick={onToggleFullscreen}
          title={isFullscreen ? 'Exit fullscreen' : 'Fullscreen (F)'}
          aria-label="Toggle fullscreen"
          className="flex h-7 w-7 items-center justify-center rounded transition-colors hover:bg-overlay/5"
          style={{ color: TV.textDim }}
        >
          {isFullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
        </button>
      </div>
    </div>
  );
}
