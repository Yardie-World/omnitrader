import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react';
import {
  AreaSeries,
  BarSeries,
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  LineType,
  TickMarkType,
  createChart,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type Logical,
  type LogicalRange,
  type MouseEventParams,
  type SeriesType,
  type Time,
} from 'lightweight-charts';
import type {
  BarTime,
  ChartInterval,
  ChartOhlcv,
  ChartType,
  Drawing,
  DrawingShape,
  DrawingTool,
  DrawPoint,
  PlanLine,
  PriceAlert,
} from './types';
import type { ComputedIndicator, IndicatorPlot } from './lib/indicators';
import { TV, getTV, formatPrice, isIntradayInterval, newId, type ChartPalette } from './lib/format';
import { useThemeStore } from '../../stores/themeStore';
import {
  drawDraftCursor,
  drawDrawing,
  findHitDrawing,
  findHitHandle,
  requiredPoints,
  type Viewport,
} from './drawing';

export interface ChartCanvasHandle {
  screenshot: () => void;
  resetView: () => void;
  fitContent: () => void;
}

interface Props {
  payload: ChartOhlcv | null;
  chartType: ChartType;
  indicatorData: ComputedIndicator[];
  precision: number;
  alerts: PriceAlert[];
  planLines: PlanLine[];
  drawings: Drawing[];
  activeTool: DrawingTool;
  drawingColor: string;
  drawingLineWidth: number;
  magnet: boolean;
  selectedId: string | null;
  onSelectDrawing: (id: string | null) => void;
  onAddDrawing: (d: Drawing) => void;
  onUpdateDrawing: (d: Drawing, pushHistory: boolean) => void;
  onBeginChange: () => void;
  onToolDone: () => void;
  onHoverBar: (index: number | null) => void;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const toTime = (t: BarTime): Time => t as unknown as Time;

interface DateParts {
  y: number;
  m: number;
  d: number;
  hh?: number;
  mm?: number;
}

function toDateParts(time: Time): DateParts | null {
  if (typeof time === 'number') {
    const dt = new Date(time * 1000);
    return { y: dt.getUTCFullYear(), m: dt.getUTCMonth(), d: dt.getUTCDate(), hh: dt.getUTCHours(), mm: dt.getUTCMinutes() };
  }
  if (typeof time === 'string') {
    const [y, m, d] = time.split('-').map(Number);
    if (!y || !m || !d) return null;
    return { y, m: m - 1, d };
  }
  const bd = time as unknown as { year?: number; month?: number; day?: number };
  if (bd && typeof bd.year === 'number' && typeof bd.month === 'number' && typeof bd.day === 'number') {
    return { y: bd.year, m: bd.month - 1, d: bd.day };
  }
  return null;
}

function crosshairTimeFormatter() {
  return (time: Time): string => {
    const p = toDateParts(time);
    if (!p) return '';
    const date = `${String(p.d).padStart(2, '0')} ${MONTHS[p.m]} ${p.y}`;
    if (p.hh != null) return `${date} ${String(p.hh).padStart(2, '0')}:${String(p.mm).padStart(2, '0')}`;
    return date;
  };
}

function makeTickFormatter(interval: ChartInterval) {
  return (time: Time, tickMarkType: TickMarkType): string => {
    const p = toDateParts(time);
    if (!p) return '';
    if (p.hh != null && interval !== '1d' && interval !== '1w' && interval !== '1M') {
      const hm = `${String(p.hh).padStart(2, '0')}:${String(p.mm).padStart(2, '0')}`;
      if (tickMarkType === TickMarkType.Time) return hm;
      if (tickMarkType === TickMarkType.Month) return MONTHS[p.m];
      if (tickMarkType === TickMarkType.DayOfMonth) return `${p.d} ${MONTHS[p.m]}`;
      return String(p.y);
    }
    if (interval === '1M') return tickMarkType === TickMarkType.Year ? String(p.y) : MONTHS[p.m];
    if (tickMarkType === TickMarkType.Year || (p.m === 0 && p.d <= 5)) return String(p.y);
    if (tickMarkType === TickMarkType.Month) return MONTHS[p.m];
    return `${p.d} ${MONTHS[p.m]}`;
  };
}

function priceFormatFor(precision: number) {
  return { type: 'price' as const, precision, minMove: Math.pow(10, -precision) };
}

function applyMainData(series: ISeriesApi<SeriesType>, data: ChartOhlcv, type: ChartType) {
  const bars = data.bars;
  if (type === 'line') {
    (series as ISeriesApi<'Line'>).setData(bars.map((b) => ({ time: toTime(b.time), value: b.close })));
  } else if (type === 'area') {
    (series as ISeriesApi<'Area'>).setData(bars.map((b) => ({ time: toTime(b.time), value: b.close })));
  } else if (type === 'bars') {
    (series as ISeriesApi<'Bar'>).setData(bars.map((b) => ({ time: toTime(b.time), open: b.open, high: b.high, low: b.low, close: b.close })));
  } else {
    (series as ISeriesApi<'Candlestick'>).setData(bars.map((b) => ({ time: toTime(b.time), open: b.open, high: b.high, low: b.low, close: b.close })));
  }
}

function volumeData(bars: ChartOhlcv['bars'], palette: ChartPalette) {
  return bars.map((b) => ({
    time: toTime(b.time),
    value: b.volume,
    color: b.close >= b.open ? palette.upSoft : palette.downSoft,
  }));
}

function applyPlotData(series: ISeriesApi<SeriesType>, plot: IndicatorPlot) {
  if (plot.type === 'histogram') {
    (series as ISeriesApi<'Histogram'>).setData(
      plot.data.map((d) => ({ time: toTime(d.time), value: d.value, color: d.color ?? plot.color })),
    );
  } else if (plot.type === 'dots') {
    (series as ISeriesApi<'Line'>).setData(plot.data.map((d) => ({ time: toTime(d.time), value: d.value })));
  } else {
    (series as ISeriesApi<'Line'>).setData(
      plot.data.map((d) => ({ time: toTime(d.time), value: d.value, color: d.color })),
    );
  }
}

function buildStructKey(chartType: ChartType, indicatorData: ComputedIndicator[], precision: number, theme: string): string {
  return `${theme}|${chartType}|${precision}|${indicatorData
    .map((ind) => `${ind.id}:${ind.label}:${ind.plots
      .map((pl) => `${pl.key}:${pl.type}:${pl.color}:${pl.lineWidth ?? ''}:${pl.priceFormat ?? ''}:${pl.levels ? pl.levels.length : 0}`)
      .join('+')}`)
    .join(',')}`;
}

const ChartCanvas = forwardRef<ChartCanvasHandle, Props>(function ChartCanvas(props, ref) {
  const { payload, chartType, indicatorData, precision, alerts, drawings, activeTool, drawingColor, drawingLineWidth, magnet, selectedId } = props;
  const theme = useThemeStore((s) => s.theme);
  const palette = getTV(theme);

  const containerRef = useRef<HTMLDivElement>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);

  const chartRef = useRef<IChartApi | null>(null);
  const mainSeriesRef = useRef<ISeriesApi<SeriesType> | null>(null);
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const plotSeriesRef = useRef<Map<string, ISeriesApi<SeriesType>>>(new Map());
  const alertLinesRef = useRef<IPriceLine[]>([]);
  const planLinesRef = useRef<IPriceLine[]>([]);
  const wheelHandlerRef = useRef<((e: WheelEvent) => void) | null>(null);
  const structRef = useRef<string>('');
  const viewKeyRef = useRef<string>('');
  const savedRangeRef = useRef<LogicalRange | null>(null);
  const lastHoverRef = useRef<number | null>(null);

  const payloadRef = useRef<ChartOhlcv | null>(payload);
  const propsRef = useRef(props);
  propsRef.current = props;

  const draftRef = useRef<{ points: DrawPoint[] } | null>(null);
  // Remembers where the last draft point was placed so a press-drag-release
  // gesture can finish a multi-point drawing in one motion (TradingView-style).
  const draftDragRef = useRef<{
    clientX: number;
    clientY: number;
    tool: DrawingShape;
  } | null>(null);
  const brushActiveRef = useRef(false);
  const cursorRef = useRef<DrawPoint | null>(null);
  const dragRef = useRef<{
    original: Drawing;
    /** When set, only this endpoint handle is dragged (not the whole drawing). */
    handleIndex: number | null;
    startLogical: number;
    startPrice: number;
    startClientX: number;
    startClientY: number;
    moved: boolean;
  } | null>(null);
  const rafRef = useRef<number | null>(null);
  const redrawTimerRef = useRef<number | null>(null);
  // Latest redraw callback, read by the ResizeObserver so a theme/palette change
  // is honoured after a pure resize (the observer closure is created once).
  const redrawRef = useRef<() => void>(() => {});

  // ------------------------------------------------------------------ //
  // Viewport + overlay redraw
  // ------------------------------------------------------------------ //
  const getViewport = (): Viewport | null => {
    const chart = chartRef.current;
    const main = mainSeriesRef.current;
    const canvas = canvasRef.current;
    const data = payloadRef.current;
    if (!chart || !main || !canvas || !data || data.bars.length === 0) return null;
    const ts = chart.timeScale();
    return {
      width: canvas.clientWidth,
      height: canvas.clientHeight,
      lastLogical: data.bars.length - 1,
      toX: (logical: number) => {
        const c = ts.logicalToCoordinate(logical as unknown as Logical);
        return c == null ? null : (c as unknown as number);
      },
      toY: (price: number) => {
        const c = main.priceToCoordinate(price);
        return c == null ? null : (c as unknown as number);
      },
      xToLogical: (x: number) => {
        const l = ts.coordinateToLogical(x);
        return l == null ? null : (l as unknown as number);
      },
      yToPrice: (y: number) => {
        const p = main.coordinateToPrice(y);
        return p == null ? null : (p as unknown as number);
      },
    };
  };

  const redraw = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (w === 0 || h === 0) return;
    const bw = Math.round(w * dpr);
    const bh = Math.round(h * dpr);
    if (canvas.width !== bw || canvas.height !== bh) {
      canvas.width = bw;
      canvas.height = bh;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const vp = getViewport();
    const data = payloadRef.current;
    if (!vp || !data) return;
    const p = propsRef.current;
    for (const d of p.drawings) {
      if (d.visible === false) continue;
      drawDrawing(ctx, d, vp, {
        selected: d.id === p.selectedId,
        interval: data.interval,
        precision: data.precision,
        palette,
        bars: data.bars,
      });
    }
    if (p.activeTool !== 'cursor') {
      const tool = p.activeTool as DrawingShape;
      const cursor = cursorRef.current;
      const points = draftRef.current?.points ?? [];
      const ghost: Drawing = {
        id: 'draft',
        type: tool,
        points,
        color: p.drawingColor,
        lineWidth: p.drawingLineWidth,
        text: tool === 'text' ? 'Text' : undefined,
      };
      if (points.length === 0) {
        if (cursor) {
          drawDrawing(ctx, { ...ghost, points: [cursor] }, vp, {
            draft: true, cursor: null, interval: data.interval, precision: data.precision, palette, bars: data.bars,
          });
        }
      } else {
        drawDrawing(ctx, ghost, vp, {
          draft: true,
          cursor: requiredPoints(tool) > 1 ? cursor : null,
          interval: data.interval,
          precision: data.precision,
          palette,
          bars: data.bars,
        });
      }
      if (cursor) drawDraftCursor(ctx, vp, cursor, data.precision, p.drawingColor, palette);
    }
  };

  const scheduleRedraw = () => {
    if (rafRef.current != null) return;
    const rafId = requestAnimationFrame(() => {
      if (rafRef.current !== rafId) return;
      rafRef.current = null;
      if (redrawTimerRef.current != null) {
        window.clearTimeout(redrawTimerRef.current);
        redrawTimerRef.current = null;
      }
      redraw();
    });
    rafRef.current = rafId;
    // Fallback for occluded/background tabs and embedded webviews where
    // requestAnimationFrame is throttled or paused: still repaint promptly.
    redrawTimerRef.current = window.setTimeout(() => {
      if (rafRef.current !== rafId) return;
      try {
        cancelAnimationFrame(rafId);
      } catch {
        /* ignore */
      }
      rafRef.current = null;
      redrawTimerRef.current = null;
      redraw();
    }, 80);
  };

  // ------------------------------------------------------------------ //
  // Alert price lines
  // ------------------------------------------------------------------ //
  const syncAlertLines = () => {
    const main = mainSeriesRef.current;
    const data = payloadRef.current;
    if (!main) return;
    for (const line of alertLinesRef.current) {
      try {
        main.removePriceLine(line);
      } catch {
        /* series already disposed */
      }
    }
    alertLinesRef.current = [];
    if (!data) return;
    for (const a of propsRef.current.alerts.filter((x) => x.symbol === data.symbol)) {
      try {
        const line = main.createPriceLine({
          price: a.price,
          color: a.condition === 'above' ? palette.up : palette.down,
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          axisLabelVisible: true,
          title: a.note ? `Alert: ${a.note}` : `Alert ${a.condition}`,
        });
        alertLinesRef.current.push(line);
      } catch {
        /* ignore */
      }
    }
  };

  // ------------------------------------------------------------------ //
  // Trade-plan price lines (entry / stop / TP1 / TP2)
  // ------------------------------------------------------------------ //
  const syncPlanLines = () => {
    const main = mainSeriesRef.current;
    if (!main) return;
    for (const line of planLinesRef.current) {
      try {
        main.removePriceLine(line);
      } catch {
        /* series already disposed */
      }
    }
    planLinesRef.current = [];
    for (const pl of propsRef.current.planLines || []) {
      try {
        const line = main.createPriceLine({
          price: pl.price,
          color: pl.color,
          lineWidth: 1,
          lineStyle: pl.dashed === false ? LineStyle.Solid : LineStyle.Dashed,
          axisLabelVisible: true,
          title: pl.title,
        });
        planLinesRef.current.push(line);
      } catch {
        /* ignore */
      }
    }
  };

  // ------------------------------------------------------------------ //
  // Chart build / data sync
  // ------------------------------------------------------------------ //
  const disposeChart = () => {
    const host = hostRef.current;
    if (host && wheelHandlerRef.current) {
      try {
        host.removeEventListener('wheel', wheelHandlerRef.current);
      } catch {
        /* ignore */
      }
      wheelHandlerRef.current = null;
    }
    const chart = chartRef.current;
    chartRef.current = null;
    mainSeriesRef.current = null;
    volumeSeriesRef.current = null;
    plotSeriesRef.current.clear();
    alertLinesRef.current = [];
    planLinesRef.current = [];
    if (chart) {
      try {
        chart.remove();
      } catch {
        /* ignore */
      }
    }
  };

  const fitBars = (chart: IChartApi, n: number) => {
    if (n <= 0) return;
    // Show a normal, readable recent window (not all 3000 loaded bars, which
    // compresses bar spacing below 1px and makes wheel-zoom crawl). Users can
    // still scroll/zoom out into the full history.
    const window = Math.min(n, 240);
    try {
      chart.timeScale().setVisibleLogicalRange({ from: n - window, to: n + 4 });
    } catch {
      /* ignore */
    }
  };

  const buildChart = (fit: boolean) => {
    const host = hostRef.current;
    const data = payloadRef.current;
    const p = propsRef.current;
    if (!host || !data) return;
    let savedRange: LogicalRange | null = savedRangeRef.current;
    if (!fit && chartRef.current) {
      try {
        savedRange = chartRef.current.timeScale().getVisibleLogicalRange() ?? savedRange;
      } catch {
        /* ignore */
      }
    }
    disposeChart();
    // The chart host is replaced with a fresh node so the library starts clean.
    while (host.firstChild) host.removeChild(host.firstChild);
    const chart = createChart(host, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: palette.bg },
        textColor: palette.textDim,
        fontSize: 11,
        fontFamily: "Inter, system-ui, sans-serif",
        attributionLogo: false,
        panes: { enableResize: true, separatorColor: palette.border, separatorHoverColor: 'rgba(41, 98, 255, 0.25)' },
      },
      grid: { vertLines: { color: palette.grid }, horzLines: { color: palette.grid } },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: palette.crosshair, width: 1, style: LineStyle.LargeDashed, labelBackgroundColor: palette.accent },
        horzLine: { color: palette.crosshair, width: 1, style: LineStyle.LargeDashed, labelBackgroundColor: palette.accent },
      },
      rightPriceScale: {
        borderColor: palette.border,
        scaleMargins: { top: 0.07, bottom: 0.22 },
        entireTextOnly: true,
      },
      leftPriceScale: { visible: false, borderColor: palette.border },
      timeScale: {
        borderColor: palette.border,
        rightOffset: 6,
        barSpacing: 7,
        minBarSpacing: 0.3,
        lockVisibleTimeRangeOnResize: true,
        timeVisible: isIntradayInterval(data.interval),
        secondsVisible: false,
        tickMarkFormatter: makeTickFormatter(data.interval),
      },
      localization: { timeFormatter: crosshairTimeFormatter(), locale: 'en-US' },
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { axisPressedMouseMove: true, axisDoubleClickReset: true, mouseWheel: false, pinch: true },
      kineticScroll: { mouse: false, touch: true },
    });
    chartRef.current = chart;

    // Faster, cursor-anchored wheel zoom (the library's fixed step feels slow).
    const wheelHandler = (event: WheelEvent) => {
      const ch = chartRef.current;
      if (!ch) return;
      const ts = ch.timeScale();
      let range: LogicalRange | null = null;
      try {
        range = ts.getVisibleLogicalRange();
      } catch {
        range = null;
      }
      if (!range) return;
      event.preventDefault();
      const span = Math.max(1, range.to - range.from);
      const rect = host.getBoundingClientRect();
      const x = Math.min(Math.max(event.clientX - rect.left, 0), rect.width || 1);
      let anchor = range.to;
      try {
        anchor = ts.coordinateToLogical(x) ?? range.to;
      } catch {
        anchor = range.to;
      }
      const ratio = Math.min(Math.max((anchor - range.from) / span, 0), 1);
      // Moderate zoom: ~12% per mouse notch (0.88), scaled by the wheel delta
      // so trackpads stay smooth. Fast enough to feel snappy, not so fast that
      // a couple of notches collapse the whole chart.
      const intensity = Math.min(1.5, Math.max(0.5, Math.abs(event.deltaY) / 100));
      const factor = event.deltaY < 0 ? Math.pow(0.88, intensity) : Math.pow(1 / 0.88, intensity);
      const newSpan = Math.min(20000, Math.max(6, span * factor));
      const newFrom = anchor - newSpan * ratio;
      try {
        ts.setVisibleLogicalRange({ from: newFrom, to: newFrom + newSpan });
      } catch {
        /* ignore */
      }
    };
    host.addEventListener('wheel', wheelHandler, { passive: false });
    wheelHandlerRef.current = wheelHandler;

    const pf = priceFormatFor(data.precision);
    let main: ISeriesApi<SeriesType>;
    if (p.chartType === 'bars') {
      main = chart.addSeries(BarSeries, {
        upColor: palette.up, downColor: palette.down, thinBars: false, priceFormat: pf,
        lastValueVisible: true, priceLineVisible: true, priceLineColor: palette.accent,
      }, 0);
    } else if (p.chartType === 'line') {
      main = chart.addSeries(LineSeries, {
        color: palette.accent, lineWidth: 2, priceFormat: pf,
        lastValueVisible: true, priceLineVisible: true, priceLineColor: palette.accent, crosshairMarkerVisible: true, crosshairMarkerRadius: 4,
      }, 0);
    } else if (p.chartType === 'area') {
      main = chart.addSeries(AreaSeries, {
        lineColor: palette.accent, topColor: palette.areaTop, bottomColor: palette.areaBottom, lineWidth: 2, priceFormat: pf,
        lastValueVisible: true, priceLineVisible: true, priceLineColor: palette.accent, crosshairMarkerVisible: true, crosshairMarkerRadius: 4,
      }, 0);
    } else {
      main = chart.addSeries(CandlestickSeries, {
        upColor: palette.up, downColor: palette.down, borderUpColor: palette.up, borderDownColor: palette.down,
        wickUpColor: palette.up, wickDownColor: palette.down, priceFormat: pf,
        lastValueVisible: true, priceLineVisible: true, priceLineColor: palette.up,
      }, 0);
    }
    mainSeriesRef.current = main;

    const volume = chart.addSeries(HistogramSeries, {
      priceScaleId: 'volume',
      priceFormat: { type: 'volume' },
      lastValueVisible: false,
      priceLineVisible: false,
      base: 0,
    }, 0);
    volumeSeriesRef.current = volume;

    // Indicator series
    let subPane = 0;
    for (const ind of p.indicatorData) {
      let paneIndex = 0;
      if (ind.pane === 'sub') {
        subPane += 1;
        paneIndex = subPane;
      }
      ind.plots.forEach((plot, idx) => {
        const isFirstSub = ind.pane === 'sub' && idx === 0;
        const lvv = plot.lastValueVisible ?? (ind.pane === 'sub');
        const plv = plot.priceLineVisible ?? false;
        const plotFormat = plot.priceFormat === 'volume'
          ? { type: 'volume' as const }
          : plot.priceFormat === 'plain'
            ? { type: 'price' as const, precision: 2, minMove: 0.01 }
            : pf;
        const title = isFirstSub ? (plot.paneTitle ?? ind.label) : '';
        let series: ISeriesApi<SeriesType>;
        if (plot.type === 'histogram') {
          series = chart.addSeries(HistogramSeries, {
            color: plot.color, base: plot.base ?? 0, priceLineVisible: false, lastValueVisible: lvv,
            title, priceFormat: plotFormat,
          }, paneIndex);
        } else if (plot.type === 'dots') {
          series = chart.addSeries(LineSeries, {
            color: plot.color, lineWidth: 1, lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 2.4,
            crosshairMarkerVisible: false, priceLineVisible: false, lastValueVisible: lvv, title, priceFormat: plotFormat,
          }, paneIndex);
        } else {
          series = chart.addSeries(LineSeries, {
            color: plot.color,
            lineWidth: plot.lineWidth ?? 2,
            lineStyle: LineStyle.Solid,
            lineType: plot.lineType === 'steps' ? LineType.WithSteps : LineType.Simple,
            crosshairMarkerVisible: false,
            priceLineVisible: plv,
            lastValueVisible: lvv,
            title,
            priceFormat: plotFormat,
          }, paneIndex);
        }
        plotSeriesRef.current.set(`${ind.id}:${plot.key}`, series);
        if (isFirstSub && plot.levels) {
          for (const lv of plot.levels) {
            try {
              series.createPriceLine({
                price: lv.price, color: lv.color, lineWidth: 1,
                lineStyle: LineStyle.Dotted, axisLabelVisible: false, title: lv.title ?? '',
              });
            } catch {
              /* ignore */
            }
          }
        }
      });
    }

    // Scale margins: volume tucked into the bottom of the main pane.
    try {
      chart.priceScale('volume', 0).applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      main.priceScale().applyOptions({ scaleMargins: { top: 0.07, bottom: 0.22 } });
    } catch {
      /* ignore */
    }
    const panes = chart.panes();
    if (panes.length > 1) {
      try {
        panes[0].setStretchFactor(3.4);
        for (let i = 1; i < panes.length; i++) panes[i].setStretchFactor(1);
      } catch {
        /* ignore */
      }
    }

    // Data
    applyMainData(main, data, p.chartType);
    volume.setData(volumeData(data.bars, palette));
    for (const ind of p.indicatorData) {
      for (const plot of ind.plots) {
        const s = plotSeriesRef.current.get(`${ind.id}:${plot.key}`);
        if (s) applyPlotData(s, plot);
      }
    }

    // Restore / set view
    if (fit) {
      fitBars(chart, data.bars.length);
    } else if (savedRange) {
      try {
        chart.timeScale().setVisibleLogicalRange(savedRange);
      } catch {
        fitBars(chart, data.bars.length);
      }
    } else {
      fitBars(chart, data.bars.length);
    }

    chart.subscribeCrosshairMove((param: MouseEventParams<Time>) => {
      const d = payloadRef.current;
      let idx: number | null = null;
      if (d && param.point && param.logical != null) {
        const logical = param.logical as unknown as number;
        const i = Math.round(logical);
        if (i >= 0 && i < d.bars.length) idx = i;
      }
      if (idx !== lastHoverRef.current) {
        lastHoverRef.current = idx;
        propsRef.current.onHoverBar(idx);
      }
      scheduleRedraw();
    });
    try {
      chart.timeScale().subscribeVisibleLogicalRangeChange(() => scheduleRedraw());
    } catch {
      /* ignore */
    }

    syncAlertLines();
    syncPlanLines();
    scheduleRedraw();
  };

  const updateChartData = () => {
    const data = payloadRef.current;
    const p = propsRef.current;
    const main = mainSeriesRef.current;
    const chart = chartRef.current;
    if (!data || !main || !chart) return;
    applyMainData(main, data, p.chartType);
    volumeSeriesRef.current?.setData(volumeData(data.bars, palette));
    for (const ind of p.indicatorData) {
      for (const plot of ind.plots) {
        const s = plotSeriesRef.current.get(`${ind.id}:${plot.key}`);
        if (s) applyPlotData(s, plot);
      }
    }
    syncAlertLines();
    syncPlanLines();
    scheduleRedraw();
  };

  // Main sync effect: rebuild on structure / symbol / interval change, otherwise
  // just push fresh data (live polling) into the existing series.
  useEffect(() => {
    payloadRef.current = payload;
    if (!payload) return;
    const structKey = buildStructKey(chartType, indicatorData, precision, theme);
    const viewKey = `${payload.symbol}|${payload.interval}`;
    const viewChanged = viewKeyRef.current !== viewKey;
    const needRebuild = !chartRef.current || structRef.current !== structKey || viewChanged;
    if (needRebuild) {
      if (viewChanged) savedRangeRef.current = null;
      structRef.current = structKey;
      viewKeyRef.current = viewKey;
      buildChart(viewChanged);
    } else {
      updateChartData();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [payload, chartType, indicatorData, precision, theme]);

  // Alerts -> price lines only
  useEffect(() => {
    syncAlertLines();
    scheduleRedraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [alerts]);

  // Trade-plan lines -> price lines only (entry/stop/TP toggled from the Plan tab)
  useEffect(() => {
    syncPlanLines();
    scheduleRedraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.planLines]);

  // Redraw overlay when drawings / tool state changes
  useEffect(() => {
    scheduleRedraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drawings, selectedId, activeTool, drawingColor, drawingLineWidth, magnet]);

  // Switching tools cancels any in-progress draft
  useEffect(() => {
    draftRef.current = null;
    draftDragRef.current = null;
    brushActiveRef.current = false;
    cursorRef.current = null;
    scheduleRedraw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTool]);

  useEffect(() => {
    redrawRef.current = scheduleRedraw;
  });

  useEffect(() => {
    const canvas = canvasRef.current;
    const host = containerRef.current;
    if (!canvas || !host) return;
    const ro = new ResizeObserver(() => redrawRef.current());
    ro.observe(host);
    return () => ro.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Unmount cleanup
  useEffect(() => {
    return () => {
      if (rafRef.current != null) {
        try {
          cancelAnimationFrame(rafRef.current);
        } catch {
          /* ignore */
        }
      }
      if (redrawTimerRef.current != null) window.clearTimeout(redrawTimerRef.current);
      disposeChart();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ------------------------------------------------------------------ //
  // Drawing interactions
  // ------------------------------------------------------------------ //
  const clientToCanvas = (clientX: number, clientY: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    return { x: clientX - rect.left, y: clientY - rect.top };
  };

  const makePoint = (x: number, y: number): DrawPoint | null => {
    const vp = getViewport();
    const data = payloadRef.current;
    if (!vp || !data) return null;
    const logical = vp.xToLogical(x);
    const price = vp.yToPrice(y);
    if (logical == null || price == null) return null;
    let targetLogical = logical;
    let targetPrice = price;
    if (propsRef.current.magnet && data.bars.length > 0) {
      const rounded = Math.round(logical);
      if (rounded >= 0 && rounded < data.bars.length && Math.abs(logical - rounded) <= 0.45) {
        targetLogical = rounded;
        const b = data.bars[rounded];
        const candidates = [b.open, b.high, b.low, b.close];
        let bestDist = Infinity;
        let best = price;
        for (const c of candidates) {
          const cy = vp.toY(c);
          if (cy == null) continue;
          const dist = Math.abs(cy - y);
          if (dist < bestDist) {
            bestDist = dist;
            best = c;
          }
        }
        if (bestDist <= 20) targetPrice = best;
      }
    }
    return { offset: targetLogical - vp.lastLogical, price: targetPrice };
  };

  /** Like makePoint but clamps the pointer to the canvas bounds (drag release). */
  const clampPoint = (clientX: number, clientY: number): DrawPoint | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const x = Math.max(0, Math.min(rect.width, clientX - rect.left));
    const y = Math.max(0, Math.min(rect.height, clientY - rect.top));
    return makePoint(x, y);
  };

  const completeDraft = (tool: DrawingShape, points: DrawPoint[], text?: string) => {
    const p = propsRef.current;
    draftRef.current = null;
    draftDragRef.current = null;
    cursorRef.current = null;
    p.onAddDrawing({
      id: newId('drw'),
      type: tool,
      points,
      color: p.drawingColor,
      lineWidth: p.drawingLineWidth,
      text,
    });
    p.onToolDone();
    scheduleRedraw();
  };

  const selectedEditable = (p: typeof props): Drawing | null => {
    if (!p.selectedId) return null;
    const d = p.drawings.find((x) => x.id === p.selectedId);
    return d && d.visible !== false && !d.locked ? d : null;
  };

  // Cursor-tool interactions: select / drag drawings and endpoint handles
  // (capture phase so the chart does not start panning when a drawing is grabbed).
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const onDown = (ev: PointerEvent) => {
      const p = propsRef.current;
      if (p.activeTool !== 'cursor' || ev.button !== 0) return;
      const pos = clientToCanvas(ev.clientX, ev.clientY);
      const vp = getViewport();
      const data = payloadRef.current;
      if (!pos || !vp || !data) return;
      // A handle of the already-selected drawing takes priority over the body.
      const selected = selectedEditable(p);
      const selectedHandle = selected ? findHitHandle(selected, pos.x, pos.y, vp) : null;
      const grabbingHandle = selectedHandle != null && selected != null;
      const hit = grabbingHandle ? selected : findHitDrawing(p.drawings, pos.x, pos.y, vp);
      if (hit) {
        ev.stopPropagation();
        ev.preventDefault();
        p.onSelectDrawing(hit.id);
        dragRef.current = {
          original: hit,
          handleIndex: grabbingHandle ? selectedHandle : null,
          startLogical: vp.xToLogical(pos.x) ?? 0,
          startPrice: vp.yToPrice(pos.y) ?? 0,
          startClientX: ev.clientX,
          startClientY: ev.clientY,
          moved: false,
        };
        scheduleRedraw();
      } else if (p.selectedId) {
        p.onSelectDrawing(null);
      }
    };
    // Hover cursor feedback: crosshair over an endpoint handle, move over a body.
    const onHover = (ev: PointerEvent) => {
      const p = propsRef.current;
      if (p.activeTool !== 'cursor') return;
      const pos = clientToCanvas(ev.clientX, ev.clientY);
      const vp = getViewport();
      if (!pos || !vp) return;
      const selected = selectedEditable(p);
      const handleIndex = selected ? findHitHandle(selected, pos.x, pos.y, vp) : null;
      const hit = handleIndex != null || findHitDrawing(p.drawings, pos.x, pos.y, vp);
      el.style.cursor = handleIndex != null ? 'crosshair' : hit ? 'move' : '';
    };
    el.addEventListener('pointerdown', onDown, true);
    el.addEventListener('pointermove', onHover, true);
    return () => {
      el.removeEventListener('pointerdown', onDown, true);
      el.removeEventListener('pointermove', onHover, true);
      el.style.cursor = '';
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const onMove = (ev: PointerEvent) => {
      if (brushActiveRef.current) {
        const pos = clientToCanvas(ev.clientX, ev.clientY);
        const pt = pos ? makePoint(pos.x, pos.y) : null;
        const points = draftRef.current?.points;
        if (pt && points) {
          const prev = points[points.length - 1];
          if (
            !prev ||
            Math.abs(prev.offset - pt.offset) > 0.02 ||
            Math.abs(prev.price - pt.price) > 1e-9
          ) {
            if (points.length < 900) points.push(pt);
          }
          cursorRef.current = pt;
          scheduleRedraw();
        }
        return;
      }
      if (dragRef.current) {
        const drag = dragRef.current;
        if (!drag.moved) {
          if (Math.hypot(ev.clientX - drag.startClientX, ev.clientY - drag.startClientY) <= 3) return;
          drag.moved = true;
          propsRef.current.onBeginChange();
        }
        const pos = clientToCanvas(ev.clientX, ev.clientY);
        const vp = getViewport();
        if (!pos || !vp) return;
        const logical = vp.xToLogical(pos.x);
        const price = vp.yToPrice(pos.y);
        if (logical == null || price == null) return;
        const dLogical = logical - drag.startLogical;
        const dPrice = price - drag.startPrice;
        const next: Drawing = {
          ...drag.original,
          points: drag.original.points.map((pt, i) => {
            if (drag.handleIndex != null && i !== drag.handleIndex) return pt;
            return { offset: pt.offset + dLogical, price: pt.price + dPrice };
          }),
        };
        propsRef.current.onUpdateDrawing(next, false);
        return;
      }
      // Placing a multi-point drawing: keep the ghost preview following the
      // pointer even when it leaves the canvas during a press-drag gesture.
      if (draftRef.current && propsRef.current.activeTool !== 'cursor') {
        const pt = clampPoint(ev.clientX, ev.clientY);
        if (pt) {
          cursorRef.current = pt;
          scheduleRedraw();
        }
      }
    };
    const onUp = (ev: PointerEvent) => {
      if (brushActiveRef.current) {
        brushActiveRef.current = false;
        const points = draftRef.current?.points ?? [];
        draftRef.current = null;
        draftDragRef.current = null;
        cursorRef.current = null;
        const p = propsRef.current;
        if (points.length >= 2) {
          p.onAddDrawing({
            id: newId('drw'),
            type: 'brush',
            points,
            color: p.drawingColor,
            lineWidth: p.drawingLineWidth,
          });
        }
        if (points.length > 0) p.onToolDone();
        scheduleRedraw();
        return;
      }
      if (dragRef.current) {
        dragRef.current = null;
        scheduleRedraw();
        return;
      }
      const dd = draftDragRef.current;
      if (!dd) return;
      draftDragRef.current = null;
      const p = propsRef.current;
      const draft = draftRef.current;
      if (ev.type === 'pointercancel' || !draft || p.activeTool !== dd.tool) return;
      // A release without meaningful movement is a normal click: wait for the
      // next click (classic click-point-1 / click-point-2 placement).
      if (Math.hypot(ev.clientX - dd.clientX, ev.clientY - dd.clientY) < 5) return;
      const pt = clampPoint(ev.clientX, ev.clientY);
      if (!pt) return;
      draft.points.push(pt);
      cursorRef.current = pt;
      if (draft.points.length >= requiredPoints(dd.tool)) {
        completeDraft(dd.tool, draft.points);
      } else {
        scheduleRedraw();
      }
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onUp);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onUp);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Escape cancels an in-progress draft
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        draftRef.current = null;
        draftDragRef.current = null;
        brushActiveRef.current = false;
        cursorRef.current = null;
        scheduleRedraw();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleCanvasMouseDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const p = propsRef.current;
    if (p.activeTool === 'cursor') return;
    if (e.button !== 0 && e.pointerType === 'mouse') {
      draftRef.current = null;
      scheduleRedraw();
      return;
    }
    e.preventDefault();
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      /* pointer capture is best-effort (older browsers / synthetic events) */
    }
    const pos = clientToCanvas(e.clientX, e.clientY);
    if (!pos) return;
    const pt = makePoint(pos.x, pos.y);
    if (!pt) return;
    const tool = p.activeTool as DrawingShape;
    if (tool === 'brush') {
      // Freehand: collect points until pointerup commits the stroke.
      draftRef.current = { points: [pt] };
      draftDragRef.current = null;
      brushActiveRef.current = true;
      cursorRef.current = pt;
      scheduleRedraw();
      return;
    }
    const need = requiredPoints(tool);
    const draft = draftRef.current ?? { points: [] as DrawPoint[] };
    draft.points.push(pt);
    if (draft.points.length >= need) {
      let text: string | undefined;
      if (tool === 'text') {
        const input = window.prompt('Text note', 'Text');
        if (input === null) {
          draftRef.current = null;
          draftDragRef.current = null;
          scheduleRedraw();
          return;
        }
        text = input.trim().slice(0, 120) || 'Text';
      }
      completeDraft(tool, draft.points, text);
    } else {
      draftRef.current = draft;
      // Allow press-drag-release to place the next point (TradingView-style).
      draftDragRef.current = { clientX: e.clientX, clientY: e.clientY, tool };
    }
    scheduleRedraw();
  };

  const handleCanvasMouseMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (propsRef.current.activeTool === 'cursor') return;
    const pos = clientToCanvas(e.clientX, e.clientY);
    if (!pos) return;
    cursorRef.current = makePoint(pos.x, pos.y);
    scheduleRedraw();
  };

  const handleCanvasMouseLeave = () => {
    if (brushActiveRef.current) return;
    cursorRef.current = null;
    scheduleRedraw();
  };

  const handleContainerDoubleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const p = propsRef.current;
    if (p.activeTool !== 'cursor') return;
    const pos = clientToCanvas(e.clientX, e.clientY);
    const vp = getViewport();
    if (!pos || !vp) return;
    const hit = findHitDrawing(p.drawings, pos.x, pos.y, vp);
    if (hit && hit.type === 'text') {
      const input = window.prompt('Edit text note', hit.text || 'Text');
      if (input !== null) {
        p.onUpdateDrawing({ ...hit, text: input.trim().slice(0, 120) || 'Text' }, true);
      }
    }
  };

  // ------------------------------------------------------------------ //
  // Imperative API
  // ------------------------------------------------------------------ //
  useImperativeHandle(ref, () => ({
    resetView: () => {
      const chart = chartRef.current;
      const data = payloadRef.current;
      if (chart && data) fitBars(chart, data.bars.length);
    },
    fitContent: () => {
      const chart = chartRef.current;
      const data = payloadRef.current;
      if (!chart || !data) return;
      try {
        chart.timeScale().setVisibleLogicalRange({ from: -0.5, to: data.bars.length + 4 });
      } catch {
        /* ignore */
      }
    },
    screenshot: () => {
      const chart = chartRef.current;
      const canvas = canvasRef.current;
      const data = payloadRef.current;
      if (!chart || !canvas || !data) return;
      const shot = chart.takeScreenshot(true, false);
      const out = document.createElement('canvas');
      out.width = Math.max(1, shot.width);
      out.height = Math.max(1, shot.height);
      const ctx = out.getContext('2d');
      if (!ctx) return;
      const shotPalette = getTV();
      ctx.fillStyle = shotPalette.bg;
      ctx.fillRect(0, 0, out.width, out.height);
      ctx.drawImage(shot, 0, 0, out.width, out.height);
      ctx.drawImage(canvas, 0, 0, out.width, out.height);
      const scale = out.width / Math.max(1, canvas.clientWidth || out.width);
      ctx.font = `700 ${Math.round(15 * scale)}px Inter, system-ui, sans-serif`;
      ctx.textBaseline = 'middle';
      const title = `${data.symbol} · ${data.interval} · ${data.name}`;
      const sub = `Last ${formatPrice(data.quote.price, data.precision)}  ${data.quote.change_pct >= 0 ? '+' : ''}${data.quote.change_pct.toFixed(2)}%  ·  Source: ${data.source}${data.live ? '' : ' (synthetic fallback)'}  ·  OmniTrader AI`;
      const tw = ctx.measureText(title).width + 26 * scale;
      const sw = ctx.measureText(sub).width + 26 * scale;
      const boxW = Math.max(tw, sw);
      const boxH = 52 * scale;
      ctx.fillStyle = shotPalette.tagBg;
      ctx.fillRect(12 * scale, 12 * scale, boxW, boxH);
      ctx.fillStyle = shotPalette.textStrong;
      ctx.fillText(title, 24 * scale, 30 * scale);
      ctx.font = `500 ${Math.round(11 * scale)}px Inter, system-ui, sans-serif`;
      ctx.fillStyle = shotPalette.textDim;
      ctx.fillText(sub, 24 * scale, 48 * scale);
      out.toBlob((blob) => {
        if (!blob) return;
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `OmniTrader_${data.symbol.replace(/[^A-Za-z0-9]/g, '_')}_${data.interval}.png`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 3000);
      }, 'image/png');
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), []);

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full overflow-hidden"
      style={{ background: TV.bg }}
      onDoubleClick={handleContainerDoubleClick}
      data-testid="chart-surface"
    >
      <div ref={hostRef} className="absolute inset-0" />
      <canvas
        ref={canvasRef}
        className="absolute inset-0 h-full w-full"
        data-testid="chart-drawing-canvas"
        style={{
          // Must sit ABOVE lightweight-charts' internal pane/crosshair canvases
          // (which use z-index 1-2), otherwise pointer events hit the chart and
          // every drawing is painted hidden underneath the candles.
          zIndex: 5,
          pointerEvents: activeTool === 'cursor' ? 'none' : 'auto',
          cursor: activeTool === 'cursor' ? 'default' : 'crosshair',
          touchAction: activeTool === 'cursor' ? 'auto' : 'none',
        }}
        onPointerDown={handleCanvasMouseDown}
        onPointerMove={handleCanvasMouseMove}
        onPointerLeave={handleCanvasMouseLeave}
        onContextMenu={(e) => {
          if (activeTool !== 'cursor') {
            e.preventDefault();
            draftRef.current = null;
            draftDragRef.current = null;
            scheduleRedraw();
          }
        }}
      />
    </div>
  );
});

export default ChartCanvas;
