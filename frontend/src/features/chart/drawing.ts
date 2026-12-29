// Canvas overlay rendering + hit testing for chart drawings.
// All geometry works in pixel space via the Viewport adapter, which maps
// logical bar offsets <-> x and prices <-> y using the live chart scales.

import type { ChartInterval, Drawing, DrawingShape, DrawPoint } from './types';
import { formatPct, formatPrice, getTV, type ChartPalette } from './lib/format';

export interface Viewport {
  width: number;
  height: number;
  lastLogical: number;
  toX: (logical: number) => number | null;
  toY: (price: number) => number | null;
  xToLogical: (x: number) => number | null;
  yToPrice: (y: number) => number | null;
}

export interface DrawingBarLike {
  open?: number;
  high?: number;
  low?: number;
  close: number;
}

export interface DrawOptions {
  draft?: boolean;
  selected?: boolean;
  /** Cursor anchor used to preview the next segment while placing a drawing. */
  cursor?: DrawPoint | null;
  interval: ChartInterval;
  precision: number;
  palette?: ChartPalette;
  /** Chart bars used by range-aware tools (order blocks, FVG, regression). */
  bars?: DrawingBarLike[];
}

function parseHex(value: string): [number, number, number] | null {
  const h = (value || '').replace('#', '');
  const full = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
  if (full.length !== 6 || /[^0-9a-fA-F]/.test(full)) return null;
  const n = parseInt(full, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** On a white canvas near-white drawing colours become invisible; map them to ink. */
function resolveDrawingColor(color: string, palette: ChartPalette): string {
  if (!palette.isLight) return color;
  const rgb = parseHex(color);
  if (!rgb) return color;
  const luminance = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255;
  return luminance > 0.72 ? '#334155' : color;
}
export const FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1, 1.272, 1.618];

export const DRAWING_TOOL_INFO: { tool: DrawingShape; label: string; hint: string; group: string }[] = [
  { tool: 'trend', label: 'Trend Line', hint: 'Click two points, or drag from A to B, to draw a trend line', group: 'lines' },
  { tool: 'ray', label: 'Ray', hint: 'Click two points or drag — the line extends to the right', group: 'lines' },
  { tool: 'extended', label: 'Extended Line', hint: 'Click two points or drag — the line extends both ways', group: 'lines' },
  { tool: 'hray', label: 'Horizontal Ray', hint: 'Click a price level — the ray extends to the right', group: 'lines' },
  { tool: 'arrow', label: 'Arrow', hint: 'Click two points or drag to draw a directional arrow', group: 'lines' },
  { tool: 'hline', label: 'Horizontal Line', hint: 'Click to place a horizontal price level', group: 'lines' },
  { tool: 'vline', label: 'Vertical Line', hint: 'Click to place a vertical time marker', group: 'lines' },
  { tool: 'fib', label: 'Fib Retracement', hint: 'Click two points or drag from swing high to swing low (or vice versa)', group: 'fib' },
  { tool: 'fibext', label: 'Trend Fib Extension', hint: 'Click swing A, swing B, then the retracement C — levels project from C', group: 'fib' },
  { tool: 'fibchannel', label: 'Fib Channel', hint: 'Click two points or drag for the base line, then click a third point to set the width', group: 'fib' },
  { tool: 'fibtime', label: 'Fib Time Zones', hint: 'Click two points or drag — vertical Fibonacci time lines project from the first point', group: 'fib' },
  { tool: 'gann', label: 'Gann Fan', hint: 'Click the origin, then drag to set the 1×1 scale — Gann ratio rays project to the right', group: 'fib' },
  { tool: 'rect', label: 'Rectangle', hint: 'Click two corners or drag to draw a zone', group: 'shapes' },
  { tool: 'ellipse', label: 'Ellipse', hint: 'Click two corners or drag to draw an ellipse', group: 'shapes' },
  { tool: 'channel', label: 'Parallel Channel', hint: 'Click two points or drag for the base line, then click a third point to set the width', group: 'shapes' },
  { tool: 'regchannel', label: 'Regression Channel', hint: 'Click two points or drag across a range — linear regression with ±1σ / ±2σ bands', group: 'shapes' },
  { tool: 'pitchfork', label: "Andrew's Pitchfork", hint: "Click or drag the handle, then the two reaction lows/highs", group: 'shapes' },
  { tool: 'brush', label: 'Brush', hint: 'Click and drag to draw freehand', group: 'shapes' },
  { tool: 'text', label: 'Text Note', hint: 'Click to place a text note (double-click to edit)', group: 'shapes' },
  { tool: 'orderblock', label: 'Order Block', hint: 'Click two corners or drag to mark an order block zone (demand/supply from the range direction)', group: 'smart' },
  { tool: 'fvg', label: 'Fair Value Gap', hint: 'Click two corners or drag to mark a fair-value-gap imbalance zone', group: 'smart' },
  { tool: 'longpos', label: 'Long Position', hint: 'Click entry, target, then stop — shows reward/risk', group: 'positions' },
  { tool: 'shortpos', label: 'Short Position', hint: 'Click entry, target, then stop — shows reward/risk', group: 'positions' },
  { tool: 'measure', label: 'Measure', hint: 'Click two points or drag to measure price change, % and bars', group: 'positions' },
];

export const DRAWING_GROUPS: { id: string; label: string }[] = [
  { id: 'lines', label: 'Lines' },
  { id: 'fib', label: 'Fibonacci & Gann' },
  { id: 'shapes', label: 'Shapes & channels' },
  { id: 'smart', label: 'Smart money zones' },
  { id: 'positions', label: 'Positions & measure' },
];

export const TOOL_HINT: Record<string, string> = Object.fromEntries(DRAWING_TOOL_INFO.map((t) => [t.tool, t.hint]));

export function drawingLabel(drawing: Drawing, precision = 2): string {
  if (drawing.type === 'text') return drawing.text?.trim() || 'Text note';
  const info = DRAWING_TOOL_INFO.find((t) => t.tool === drawing.type);
  const base = info?.label ?? drawing.type;
  if (drawing.type === 'hline' && drawing.points[0]) {
    return `${base} · ${formatPrice(drawing.points[0].price, precision)}`;
  }
  if (drawing.type === 'hray' && drawing.points[0]) {
    return `${base} · ${formatPrice(drawing.points[0].price, precision)}`;
  }
  return base;
}

export function requiredPoints(type: DrawingShape): number {
  if (type === 'hline' || type === 'hray' || type === 'vline' || type === 'text') return 1;
  if (
    type === 'channel' || type === 'fibext' || type === 'fibchannel' ||
    type === 'pitchfork' || type === 'longpos' || type === 'shortpos'
  ) {
    return 3;
  }
  return 2;
}

/** Gann fan ratios: price-per-time multiplier relative to the 1×1 anchor. */
const GANN_RATIOS: { label: string; mult: number }[] = [
  { label: '1×8', mult: 8 },
  { label: '1×4', mult: 4 },
  { label: '1×3', mult: 3 },
  { label: '1×2', mult: 2 },
  { label: '2×3', mult: 1.5 },
  { label: '1×1', mult: 1 },
  { label: '3×2', mult: 2 / 3 },
  { label: '2×1', mult: 0.5 },
  { label: '3×1', mult: 1 / 3 },
  { label: '4×1', mult: 0.25 },
  { label: '8×1', mult: 0.125 },
];

const FIB_TIME_SEQ = [1, 2, 3, 5, 8, 13, 21, 34, 55, 89];

function barIndexFor(vp: Viewport, offset: number, count: number): number | null {
  if (!Number.isFinite(count) || count <= 0) return null;
  const idx = Math.round(vp.lastLogical + offset);
  if (!Number.isFinite(idx)) return null;
  return Math.max(0, Math.min(count - 1, idx));
}

function barForOffset(
  opts: DrawOptions, vp: Viewport, offset: number,
): DrawingBarLike | null {
  const bars = opts.bars;
  if (!bars || bars.length === 0) return null;
  const idx = barIndexFor(vp, offset, bars.length);
  return idx == null ? null : bars[idx] ?? null;
}

function rectBox(a: Px, b: Px) {
  return {
    x: Math.min(a.x, b.x),
    y: Math.min(a.y, b.y),
    w: Math.abs(b.x - a.x),
    h: Math.abs(b.y - a.y),
  };
}

/** Dashed/tinted zone used by order blocks and fair-value gaps. */
function drawZone(
  ctx: CanvasRenderingContext2D,
  vp: Viewport,
  box: { x: number; y: number; w: number; h: number },
  color: string,
  label: string,
  sub: string,
  palette: ChartPalette,
  fillAlpha = 0.14,
) {
  ctx.save();
  ctx.globalAlpha = fillAlpha;
  ctx.fillStyle = color;
  ctx.fillRect(box.x, box.y, box.w, box.h);
  ctx.restore();
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.2;
  ctx.setLineDash([6, 4]);
  ctx.strokeRect(box.x, box.y, box.w, box.h);
  ctx.restore();
  // Left accent bar so the zone stays readable on light and dark canvases.
  ctx.save();
  ctx.globalAlpha = 0.8;
  ctx.fillStyle = color;
  ctx.fillRect(box.x, box.y, 3, box.h);
  ctx.restore();
  drawTag(ctx, vp, label, box.x + 6, box.y - 9, color, '#ffffff', 'left');
  drawTag(ctx, vp, sub, box.x + 6, box.y + box.h + 9, palette.tagBg, color, 'left');
}

/** Linear regression over the bar range between two anchor offsets. */
function regressionStats(bars: DrawingBarLike[], i0: number, i1: number) {
  const a = Math.max(0, Math.min(i0, i1));
  const b = Math.min(bars.length - 1, Math.max(i0, i1));
  if (b - a < 2) return null;
  const n = b - a + 1;
  let sumX = 0;
  let sumY = 0;
  for (let i = a; i <= b; i++) {
    sumX += i;
    sumY += bars[i].close;
  }
  const meanX = sumX / n;
  const meanY = sumY / n;
  let sxx = 0;
  let sxy = 0;
  for (let i = a; i <= b; i++) {
    const dx = i - meanX;
    sxx += dx * dx;
    sxy += dx * (bars[i].close - meanY);
  }
  if (sxx < 1e-9) return null;
  const slope = sxy / sxx;
  const intercept = meanY - slope * meanX;
  let ssRes = 0;
  let ssTot = 0;
  for (let i = a; i <= b; i++) {
    const fitted = intercept + slope * i;
    const resid = bars[i].close - fitted;
    ssRes += resid * resid;
    ssTot += (bars[i].close - meanY) ** 2;
  }
  const sigma = Math.sqrt(ssRes / n);
  const r2 = ssTot > 1e-12 ? Math.max(0, Math.min(1, 1 - ssRes / ssTot)) : 1;
  return { a, b, slope, intercept, sigma, r2 };
}

interface Px {
  x: number;
  y: number;
}

function toPx(pt: DrawPoint, vp: Viewport): Px | null {
  const x = vp.toX(vp.lastLogical + pt.offset);
  const y = vp.toY(pt.price);
  if (x == null || y == null || !Number.isFinite(x) || !Number.isFinite(y)) return null;
  return { x, y };
}

function extendLine(a: Px, b: Px, forward: boolean, backward: boolean): [number, number, number, number] {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy);
  if (len < 1e-6) return [a.x, a.y, b.x, b.y];
  const ux = dx / len;
  const uy = dy / len;
  const far = 8000;
  return [
    backward ? a.x - ux * far : a.x,
    backward ? a.y - uy * far : a.y,
    forward ? b.x + ux * far : b.x,
    forward ? b.y + uy * far : b.y,
  ];
}

function strokeLine(ctx: CanvasRenderingContext2D, x1: number, y1: number, x2: number, y2: number) {
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.stroke();
}

function arrowHead(ctx: CanvasRenderingContext2D, fromX: number, fromY: number, tipX: number, tipY: number, size = 9) {
  const angle = Math.atan2(tipY - fromY, tipX - fromX);
  ctx.beginPath();
  ctx.moveTo(tipX, tipY);
  ctx.lineTo(tipX - size * Math.cos(angle - Math.PI / 7), tipY - size * Math.sin(angle - Math.PI / 7));
  ctx.lineTo(tipX - size * Math.cos(angle + Math.PI / 7), tipY - size * Math.sin(angle + Math.PI / 7));
  ctx.closePath();
  ctx.fill();
}

function roundedRect(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r = 3) {
  const rr = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.lineTo(x + w - rr, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
  ctx.lineTo(x + w, y + h - rr);
  ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
  ctx.lineTo(x + rr, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
  ctx.lineTo(x, y + rr);
  ctx.quadraticCurveTo(x, y, x + rr, y);
  ctx.closePath();
}

function drawTag(
  ctx: CanvasRenderingContext2D, vp: Viewport, text: string, x: number, y: number,
  bg: string, fg = '#ffffff', align: 'left' | 'right' | 'center' = 'left',
) {
  ctx.save();
  ctx.font = '600 11px Inter, system-ui, sans-serif';
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  const w = ctx.measureText(text).width + 10;
  const h = 17;
  let bx = align === 'left' ? x : align === 'right' ? x - w : x - w / 2;
  bx = Math.max(2, Math.min(vp.width - w - 2, bx));
  const by = Math.max(2, Math.min(vp.height - h - 2, y - h / 2));
  ctx.fillStyle = bg;
  roundedRect(ctx, bx, by, w, h, 3);
  ctx.fill();
  ctx.fillStyle = fg;
  ctx.fillText(text, bx + 5, by + h / 2 + 0.5);
  ctx.restore();
}

function hitHandle(ctx: CanvasRenderingContext2D, p: Px, color: string, fill: string) {
  ctx.save();
  ctx.fillStyle = fill;
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.fillRect(p.x - 4, p.y - 4, 8, 8);
  ctx.strokeRect(p.x - 4, p.y - 4, 8, 8);
  ctx.restore();
}

export function drawDrawing(
  ctx: CanvasRenderingContext2D, drawing: Drawing, vp: Viewport, opts: DrawOptions,
) {
  const { draft = false, selected = false, precision, cursor = null } = opts;
  const palette = opts.palette ?? getTV();
  const upColor = palette.up;
  const downColor = palette.down;
  const color = resolveDrawingColor(drawing.color, palette);
  const rawPx = drawing.points.map((p) => toPx(p, vp));
  const px = rawPx.filter((p): p is Px => p != null);
  if (px.length === 0) return;
  const cursorPx = cursor ? toPx(cursor, vp) : null;
  const allPx = draft && cursorPx ? [...px, cursorPx] : px;

  ctx.save();
  ctx.lineWidth = drawing.lineWidth || 1.5;
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  if (draft) ctx.setLineDash([5, 4]);

  const p0 = allPx[0];
  const p1 = allPx[1];
  const p2 = allPx[2];

  switch (drawing.type) {
    case 'trend': {
      if (p0 && p1) strokeLine(ctx, p0.x, p0.y, p1.x, p1.y);
      break;
    }
    case 'ray': {
      if (p0 && p1) {
        const [x1, y1, x2, y2] = extendLine(p0, p1, true, false);
        strokeLine(ctx, x1, y1, x2, y2);
      }
      break;
    }
    case 'extended': {
      if (p0 && p1) {
        const [x1, y1, x2, y2] = extendLine(p0, p1, true, true);
        strokeLine(ctx, x1, y1, x2, y2);
      }
      break;
    }
    case 'arrow': {
      if (p0 && p1) {
        strokeLine(ctx, p0.x, p0.y, p1.x, p1.y);
        arrowHead(ctx, p0.x, p0.y, p1.x, p1.y, 10);
      }
      break;
    }
    case 'hline': {
      if (p0) {
        strokeLine(ctx, 0, p0.y, vp.width, p0.y);
        drawTag(ctx, vp, formatPrice(drawing.points[0].price, precision), vp.width - 64, p0.y, color, '#ffffff', 'right');
      }
      break;
    }
    case 'hray': {
      if (p0) {
        strokeLine(ctx, p0.x, p0.y, vp.width, p0.y);
        drawTag(ctx, vp, formatPrice(drawing.points[0].price, precision), vp.width - 64, p0.y, color, '#ffffff', 'right');
      }
      break;
    }
    case 'vline': {
      if (p0) {
        strokeLine(ctx, p0.x, 0, p0.x, vp.height);
      }
      break;
    }
    case 'rect': {
      if (p0 && p1) {
        const x = Math.min(p0.x, p1.x);
        const y = Math.min(p0.y, p1.y);
        const w = Math.abs(p1.x - p0.x);
        const h = Math.abs(p1.y - p0.y);
        ctx.save();
        ctx.globalAlpha = 0.14;
        ctx.fillRect(x, y, w, h);
        ctx.restore();
        ctx.strokeRect(x, y, w, h);
      }
      break;
    }
    case 'ellipse': {
      if (p0 && p1) {
        const cx = (p0.x + p1.x) / 2;
        const cy = (p0.y + p1.y) / 2;
        const rx = Math.abs(p1.x - p0.x) / 2;
        const ry = Math.abs(p1.y - p0.y) / 2;
        if (rx > 0.5 && ry > 0.5) {
          ctx.beginPath();
          ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2);
          ctx.save();
          ctx.globalAlpha = 0.11;
          ctx.fill();
          ctx.restore();
          ctx.stroke();
        }
      }
      break;
    }
    case 'channel': {
      if (p0 && p1) {
        const dx = p1.x - p0.x;
        const dy = p1.y - p0.y;
        let offset = 0;
        if (p2) {
          const t = Math.abs(dx) < 1e-6 ? 0 : (p2.x - p0.x) / dx;
          const baseY = p0.y + dy * t;
          offset = p2.y - baseY;
        }
        ctx.save();
        ctx.globalAlpha = 0.1;
        ctx.beginPath();
        ctx.moveTo(p0.x, p0.y);
        ctx.lineTo(p1.x, p1.y);
        ctx.lineTo(p1.x, p1.y + offset);
        ctx.lineTo(p0.x, p0.y + offset);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
        strokeLine(ctx, p0.x, p0.y, p1.x, p1.y);
        strokeLine(ctx, p0.x, p0.y + offset, p1.x, p1.y + offset);
      }
      break;
    }
    case 'pitchfork': {
      if (p0 && p1 && p2) {
        const mid = { x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2 };
        const dx = mid.x - p0.x;
        const dy = mid.y - p0.y;
        const [mx1, my1, mx2, my2] = extendLine(p0, mid, true, false);
        const [t1x1, t1y1, t1x2, t1y2] = extendLine(p1, { x: p1.x + dx, y: p1.y + dy }, true, false);
        const [t2x1, t2y1, t2x2, t2y2] = extendLine(p2, { x: p2.x + dx, y: p2.y + dy }, true, false);
        ctx.save();
        ctx.globalAlpha = 0.055;
        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        ctx.lineTo(p2.x, p2.y);
        ctx.lineTo(t2x2, t2y2);
        ctx.lineTo(t1x2, t1y2);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
        ctx.save();
        ctx.setLineDash([2, 3]);
        ctx.globalAlpha = 0.75;
        strokeLine(ctx, t1x1, t1y1, t1x2, t1y2);
        strokeLine(ctx, t2x1, t2y1, t2x2, t2y2);
        ctx.restore();
        strokeLine(ctx, mx1, my1, mx2, my2);
      }
      break;
    }
    case 'fib': {
      if (p0 && p1 && drawing.points.length >= 2) {
        const price0 = drawing.points[0].price;
        const price1 = drawing.points[1].price;
        const xa = Math.min(p0.x, p1.x);
        const xb = Math.max(p0.x, p1.x);
        const ys = FIB_LEVELS.map((lv) => {
          const price = price1 + (price0 - price1) * lv;
          return { lv, price, y: vp.toY(price) };
        }).filter((l): l is { lv: number; price: number; y: number } => l.y != null);
        // Shaded bands between consecutive levels.
        for (let i = 0; i < ys.length - 1; i++) {
          const yA = ys[i].y;
          const yB = ys[i + 1].y;
          if (Math.abs(yB - yA) < 0.5) continue;
          ctx.save();
          ctx.globalAlpha = i % 2 === 0 ? 0.09 : 0.045;
          ctx.fillStyle = color;
          ctx.fillRect(xa, Math.min(yA, yB), xb - xa, Math.abs(yB - yA));
          ctx.restore();
        }
        ctx.save();
        ctx.font = '600 10px Inter, system-ui, sans-serif';
        for (const lv of ys) {
          ctx.globalAlpha = lv.lv === 0 || lv.lv === 1 ? 0.95 : 0.7;
          ctx.beginPath();
          ctx.moveTo(xa, lv.y);
          ctx.lineTo(xb, lv.y);
          ctx.stroke();
        }
        ctx.restore();
        for (const lv of ys) {
          const text = `${lv.lv} (${formatPrice(lv.price, precision)})`;
          drawTag(ctx, vp, text, xb + 4, lv.y, palette.tagBg, color, 'left');
        }
      }
      break;
    }
    case 'fibext': {
      if (p0 && p1 && p2 && drawing.points.length >= 3) {
        const swing = drawing.points[1].price - drawing.points[0].price;
        const base = drawing.points[2].price;
        const levels = [0, 0.618, 1, 1.618, 2.618];
        const xa = Math.min(p1.x, p2.x);
        const xb = Math.max(vp.width - 4, xa + 12);
        const ys = levels
          .map((lv) => ({ lv, price: base + swing * lv, y: vp.toY(base + swing * lv) }))
          .filter((l): l is { lv: number; price: number; y: number } => l.y != null);
        for (let i = 0; i < ys.length - 1; i++) {
          const yA = ys[i].y;
          const yB = ys[i + 1].y;
          if (Math.abs(yB - yA) < 0.5) continue;
          ctx.save();
          ctx.globalAlpha = i % 2 === 0 ? 0.08 : 0.04;
          ctx.fillStyle = color;
          ctx.fillRect(xa, Math.min(yA, yB), xb - xa, Math.abs(yB - yA));
          ctx.restore();
        }
        ctx.save();
        ctx.globalAlpha = 0.45;
        ctx.setLineDash([4, 4]);
        strokeLine(ctx, p0.x, p0.y, p1.x, p1.y);
        strokeLine(ctx, p1.x, p1.y, p2.x, p2.y);
        ctx.restore();
        for (const lv of ys) {
          ctx.save();
          ctx.globalAlpha = lv.lv === 0 || lv.lv === 1 ? 0.95 : 0.7;
          strokeLine(ctx, xa, lv.y, xb, lv.y);
          ctx.restore();
          drawTag(ctx, vp, `${lv.lv} (${formatPrice(lv.price, precision)})`, xb - 4, lv.y, palette.tagBg, color, 'right');
        }
      }
      break;
    }
    case 'fibchannel': {
      if (p0 && p1 && p2 && drawing.points.length >= 3) {
        const dx = p1.x - p0.x;
        if (Math.abs(dx) < 1e-6) break;
        const t2 = (p2.x - p0.x) / dx;
        const baseAt2 = drawing.points[0].price + (drawing.points[1].price - drawing.points[0].price) * t2;
        const priceOffset = drawing.points[2].price - baseAt2;
        const levels = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
        const xa = p0.x;
        const xb = Math.max(vp.width - 4, xa + 12);
        const tRight = (xb - p0.x) / dx;
        const baseRight = drawing.points[0].price + (drawing.points[1].price - drawing.points[0].price) * tRight;
        const lines = levels
          .map((lv) => {
            const y0 = vp.toY(drawing.points[0].price + priceOffset * lv);
            const y1 = vp.toY(baseRight + priceOffset * lv);
            return y0 != null && y1 != null ? { lv, y0, y1 } : null;
          })
          .filter((l): l is { lv: number; y0: number; y1: number } => l != null);
        for (let i = 0; i < lines.length - 1; i++) {
          const a = lines[i];
          const b = lines[i + 1];
          ctx.save();
          ctx.globalAlpha = i % 2 === 0 ? 0.07 : 0.035;
          ctx.fillStyle = color;
          ctx.beginPath();
          ctx.moveTo(xa, a.y0);
          ctx.lineTo(xb, a.y1);
          ctx.lineTo(xb, b.y1);
          ctx.lineTo(xa, b.y0);
          ctx.closePath();
          ctx.fill();
          ctx.restore();
        }
        for (const line of lines) {
          ctx.save();
          ctx.globalAlpha = line.lv === 0 || line.lv === 1 ? 0.95 : 0.7;
          strokeLine(ctx, xa, line.y0, xb, line.y1);
          ctx.restore();
          const price = baseRight + priceOffset * line.lv;
          drawTag(ctx, vp, `${line.lv} (${formatPrice(price, precision)})`, xb - 4, line.y1, palette.tagBg, color, 'right');
        }
      }
      break;
    }
    case 'fibtime': {
      if (p0 && p1 && drawing.points.length >= 2) {
        const rawSpan = drawing.points[1].offset - drawing.points[0].offset;
        const dir = rawSpan >= 0 ? 1 : -1;
        const step = Math.max(1, Math.abs(rawSpan));
        const xa = Math.min(p0.x, p1.x);
        const xb = Math.max(p0.x, p1.x);
        ctx.save();
        ctx.globalAlpha = 0.08;
        ctx.fillStyle = color;
        ctx.fillRect(xa, 0, Math.max(1, xb - xa), vp.height);
        ctx.restore();
        ctx.save();
        FIB_TIME_SEQ.forEach((f, i) => {
          const x = vp.toX(vp.lastLogical + drawing.points[0].offset + dir * f * step);
          if (x == null || !Number.isFinite(x) || x < -2 || x > vp.width + 2) return;
          ctx.save();
          ctx.globalAlpha = Math.max(0.3, 0.85 - i * 0.05);
          ctx.lineWidth = f === 1 ? 1.4 : 1;
          ctx.setLineDash(f === 1 ? [] : [4, 3]);
          strokeLine(ctx, x, 0, x, vp.height);
          ctx.restore();
          drawTag(ctx, vp, `Fib ${f}`, x + 4, 10, palette.tagBg, color, 'left');
        });
        ctx.restore();
        ctx.save();
        ctx.globalAlpha = 0.7;
        ctx.setLineDash([4, 4]);
        strokeLine(ctx, p0.x, p0.y, p1.x, p1.y);
        ctx.restore();
      }
      break;
    }
    case 'gann': {
      if (p0 && p1) {
        const baseDx = p1.x - p0.x;
        const baseDy = p1.y - p0.y;
        if (Math.abs(baseDx) < 1e-6 || Math.abs(baseDy) < 1e-6) {
          strokeLine(ctx, p0.x, p0.y, p1.x, p1.y);
        } else {
          const baseSlope = baseDy / baseDx;
          const right = Math.max(vp.width - 4, p0.x + 40);
          ctx.save();
          ctx.font = '600 10px Inter, system-ui, sans-serif';
          for (const ratio of GANN_RATIOS) {
            const slope = baseSlope * ratio.mult;
            const yEnd = p0.y + slope * (right - p0.x);
            ctx.save();
            ctx.globalAlpha = ratio.mult === 1 ? 0.95 : 0.5;
            ctx.lineWidth = ratio.mult === 1 ? 1.6 : 1;
            ctx.setLineDash(ratio.mult === 1 ? [] : [4, 3]);
            strokeLine(ctx, p0.x, p0.y, right, yEnd);
            ctx.restore();
            const labelX = Math.max(p0.x + 24, right - 34);
            const labelY = Math.max(8, Math.min(vp.height - 8, p0.y + slope * (labelX - p0.x)));
            ctx.save();
            ctx.globalAlpha = ratio.mult === 1 ? 0.95 : 0.7;
            ctx.fillStyle = color;
            ctx.fillText(ratio.label, Math.min(vp.width - 26, labelX), labelY);
            ctx.restore();
          }
          ctx.save();
          ctx.setLineDash([]);
          strokeLine(ctx, p0.x, p0.y, p1.x, p1.y);
          ctx.restore();
          drawTag(ctx, vp, 'Gann 1×1', p1.x + 4, p1.y, palette.tagBg, color, 'left');
        }
      }
      break;
    }
    case 'regchannel': {
      if (p0 && p1 && drawing.points.length >= 2) {
        const bars = opts.bars;
        const i0 = bars ? barIndexFor(vp, drawing.points[0].offset, bars.length) : null;
        const i1 = bars ? barIndexFor(vp, drawing.points[1].offset, bars.length) : null;
        const stats = bars && i0 != null && i1 != null ? regressionStats(bars, i0, i1) : null;
        const xL = stats ? vp.toX(stats.a) : null;
        const xR = stats ? vp.toX(stats.b) : null;
        if (stats && xL != null && xR != null) {
          const yAt = (idx: number, shift: number) => vp.toY(stats.intercept + stats.slope * idx + shift);
          const cL = yAt(stats.a, 0);
          const cR = yAt(stats.b, 0);
          const p2L = yAt(stats.a, 2 * stats.sigma);
          const p2R = yAt(stats.b, 2 * stats.sigma);
          const m2L = yAt(stats.a, -2 * stats.sigma);
          const m2R = yAt(stats.b, -2 * stats.sigma);
          if (cL != null && cR != null && p2L != null && p2R != null && m2L != null && m2R != null) {
            ctx.save();
            ctx.globalAlpha = 0.09;
            ctx.fillStyle = color;
            ctx.beginPath();
            ctx.moveTo(xL, p2L);
            ctx.lineTo(xR, p2R);
            ctx.lineTo(xR, m2R);
            ctx.lineTo(xL, m2L);
            ctx.closePath();
            ctx.fill();
            ctx.restore();
            for (const [mult, dash, alpha] of [
              [2, [6, 4], 0.45],
              [1, [3, 3], 0.55],
              [-1, [3, 3], 0.55],
              [-2, [6, 4], 0.45],
            ] as const) {
              const yL = yAt(stats.a, mult * stats.sigma);
              const yR = yAt(stats.b, mult * stats.sigma);
              if (yL == null || yR == null) continue;
              ctx.save();
              ctx.globalAlpha = alpha;
              ctx.setLineDash([...dash]);
              strokeLine(ctx, xL, yL, xR, yR);
              ctx.restore();
            }
            strokeLine(ctx, xL, cL, xR, cR);
            drawTag(
              ctx, vp, `Regression · R² ${stats.r2.toFixed(2)}`,
              xL + 4, Math.min(cL, cR) - 12, palette.tagBg, color, 'left',
            );
            drawTag(
              ctx, vp, `±2σ ${formatPrice(2 * stats.sigma, precision)}`,
              xR - 4, p2R - 10, palette.tagBg, color, 'right',
            );
          }
        } else {
          const [x1, y1, x2, y2] = extendLine(p0, p1, true, true);
          ctx.save();
          ctx.globalAlpha = 0.75;
          ctx.setLineDash([6, 4]);
          strokeLine(ctx, x1, y1, x2, y2);
          ctx.restore();
          drawTag(ctx, vp, 'Regression (needs ≥3 bars)', p1.x + 4, p1.y, palette.tagBg, color, 'left');
        }
      }
      break;
    }
    case 'orderblock': {
      if (p0 && p1 && drawing.points[0]) {
        const box = rectBox(p0, p1);
        const anchorB = drawing.points[1] ?? (draft ? cursor : null);
        const rightBar = anchorB ? barForOffset(opts, vp, anchorB.offset) : null;
        const bull = rightBar
          ? rightBar.close >= (rightBar.open ?? rightBar.close)
          : anchorB
            ? anchorB.price >= drawing.points[0].price
            : true;
        const zoneColor = bull ? upColor : downColor;
        const pa = drawing.points[0].price;
        const pb = anchorB ? anchorB.price : pa;
        const hi = Math.max(pa, pb);
        const lo = Math.min(pa, pb);
        drawZone(
          ctx, vp, box, zoneColor,
          bull ? 'Bullish order block' : 'Bearish order block',
          `${formatPrice(lo, precision)} – ${formatPrice(hi, precision)}`,
          palette,
        );
      }
      break;
    }
    case 'fvg': {
      if (p0 && p1 && drawing.points[0]) {
        const box = rectBox(p0, p1);
        const anchorB = drawing.points[1] ?? (draft ? cursor : null);
        const pa = drawing.points[0].price;
        const pb = anchorB ? anchorB.price : pa;
        const bull = pb >= pa;
        const zoneColor = bull ? upColor : downColor;
        const hi = Math.max(pa, pb);
        const lo = Math.min(pa, pb);
        drawZone(
          ctx, vp, box, zoneColor,
          bull ? 'Bullish fair value gap' : 'Bearish fair value gap',
          `${formatPrice(lo, precision)} – ${formatPrice(hi, precision)}`,
          palette, 0.1,
        );
      }
      break;
    }
    case 'longpos':
    case 'shortpos': {
      if (p0 && p1 && p2 && drawing.points.length >= 3) {
        const entry = drawing.points[0].price;
        const target = drawing.points[1].price;
        const stop = drawing.points[2].price;
        const x = Math.min(p0.x, p1.x, p2.x);
        const w = Math.max(64, Math.max(p0.x, p1.x, p2.x) - x + 36);
        const risk = Math.abs(entry - stop);
        const reward = Math.abs(target - entry);
        const rr = risk > 0 ? reward / risk : 0;
        const targetPct = entry !== 0 ? ((target - entry) / entry) * 100 : 0;
        const stopPct = entry !== 0 ? ((stop - entry) / entry) * 100 : 0;
        ctx.save();
        ctx.globalAlpha = 0.17;
        ctx.fillStyle = upColor;
        ctx.fillRect(x, Math.min(p0.y, p1.y), w, Math.abs(p1.y - p0.y));
        ctx.fillStyle = downColor;
        ctx.fillRect(x, Math.min(p0.y, p2.y), w, Math.abs(p2.y - p0.y));
        ctx.restore();
        ctx.save();
        ctx.setLineDash([5, 3]);
        ctx.globalAlpha = 0.8;
        ctx.strokeStyle = upColor;
        strokeLine(ctx, x, p1.y, x + w, p1.y);
        ctx.strokeStyle = downColor;
        strokeLine(ctx, x, p2.y, x + w, p2.y);
        ctx.restore();
        ctx.strokeStyle = color;
        strokeLine(ctx, x, p0.y, x + w, p0.y);
        drawTag(ctx, vp, `Target ${formatPrice(target, precision)} (${formatPct(targetPct)})`, x + 4, p1.y - 10, upColor, '#ffffff', 'left');
        drawTag(ctx, vp, `Stop ${formatPrice(stop, precision)} (${formatPct(stopPct)})`, x + 4, p2.y + 10, downColor, '#ffffff', 'left');
        drawTag(ctx, vp, `Entry ${formatPrice(entry, precision)} · R:R ${rr ? rr.toFixed(2) : '—'}`, x + 4, p0.y - 10, palette.tagBg, color, 'left');
      }
      break;
    }
    case 'measure': {
      if (p0 && p1 && drawing.points.length >= 2) {
        const price0 = drawing.points[0].price;
        const price1 = drawing.points[1].price;
        const up = price1 >= price0;
        const mColor = up ? upColor : downColor;
        const delta = price1 - price0;
        const pct = price0 !== 0 ? (delta / price0) * 100 : 0;
        const bars = Math.round(drawing.points[1].offset - drawing.points[0].offset);
        ctx.strokeStyle = mColor;
        ctx.fillStyle = mColor;
        strokeLine(ctx, p0.x, p0.y, p1.x, p1.y);
        arrowHead(ctx, p1.x, p1.y, p0.x, p0.y, 8);
        arrowHead(ctx, p0.x, p0.y, p1.x, p1.y, 8);
        const midX = (p0.x + p1.x) / 2;
        const midY = (p0.y + p1.y) / 2;
        drawTag(ctx, vp, `${delta >= 0 ? '+' : '−'}${formatPrice(Math.abs(delta), precision)} (${formatPct(pct)})`, midX, midY - 12, mColor, '#ffffff', 'center');
        drawTag(ctx, vp, `${Math.abs(bars)} bars`, midX, midY + 8, palette.tagBg, mColor, 'center');
      }
      break;
    }
    case 'brush': {
      if (px.length >= 2) {
        ctx.beginPath();
        ctx.moveTo(px[0].x, px[0].y);
        for (let i = 1; i < px.length; i++) ctx.lineTo(px[i].x, px[i].y);
        ctx.stroke();
      } else if (p0) {
        ctx.beginPath();
        ctx.arc(p0.x, p0.y, 2, 0, Math.PI * 2);
        ctx.fill();
      }
      break;
    }
    case 'text': {
      if (p0) {
        const text = drawing.text || 'Text';
        ctx.save();
        ctx.font = '600 12px Inter, system-ui, sans-serif';
        ctx.textBaseline = 'middle';
        const w = ctx.measureText(text).width + 12;
        const h = 22;
        ctx.fillStyle = palette.tagBg;
        roundedRect(ctx, p0.x - 4, p0.y - h / 2, w, h, 4);
        ctx.fill();
        ctx.strokeStyle = draft ? palette.ringSoft : color;
        ctx.lineWidth = 1;
        ctx.setLineDash([]);
        ctx.stroke();
        ctx.fillStyle = palette.textStrong;
        ctx.fillText(text, p0.x + 2, p0.y + 0.5);
        ctx.restore();
      }
      break;
    }
    default:
      break;
  }

  // Selection handles
  if (selected && !draft) {
    const handles =
      drawing.type === 'hline' || drawing.type === 'hray' || drawing.type === 'vline' || drawing.type === 'text'
        ? px.slice(0, 1)
        : drawing.type === 'brush'
          ? [px[0], px[px.length - 1]]
          : px;
    for (const p of handles) hitHandle(ctx, p, color, palette.handleFill);
  }

  ctx.restore();
}

// --------------------------------------------------------------------------- //
// Hit testing
// --------------------------------------------------------------------------- //
function distToSegment(mx: number, my: number, a: Px, b: Px): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len2 = dx * dx + dy * dy;
  if (len2 < 1e-6) return Math.hypot(mx - a.x, my - a.y);
  let t = ((mx - a.x) * dx + (my - a.y) * dy) / len2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(mx - (a.x + t * dx), my - (a.y + t * dy));
}

function distToInfiniteLine(mx: number, my: number, a: Px, b: Px): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy);
  if (len < 1e-6) return Math.hypot(mx - a.x, my - a.y);
  return Math.abs((mx - a.x) * dy - (my - a.y) * dx) / len;
}

export function hitTestDrawing(drawing: Drawing, mx: number, my: number, vp: Viewport, tolerance = 6): boolean {
  const pts = drawing.points.map((p) => toPx(p, vp));
  if (pts.some((p) => !p)) {
    const valid = pts.filter((p): p is Px => p != null);
    if (valid.length === 0) return false;
  }
  const px = pts.filter((p): p is Px => p != null);
  if (px.length === 0) return false;
  const p0 = px[0];
  const p1 = px[1];
  const p2 = px[2];
  const tol = tolerance;

  switch (drawing.type) {
    case 'hline':
      return Math.abs(my - p0.y) <= tol;
    case 'hray':
      return Math.abs(my - p0.y) <= tol && mx >= p0.x - tol;
    case 'vline':
      return Math.abs(mx - p0.x) <= tol;
    case 'rect': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const x1 = Math.min(p0.x, p1.x) - 3;
      const x2 = Math.max(p0.x, p1.x) + 3;
      const y1 = Math.min(p0.y, p1.y) - 3;
      const y2 = Math.max(p0.y, p1.y) + 3;
      return mx >= x1 && mx <= x2 && my >= y1 && my <= y2;
    }
    case 'ellipse': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const cx = (p0.x + p1.x) / 2;
      const cy = (p0.y + p1.y) / 2;
      const rx = Math.abs(p1.x - p0.x) / 2;
      const ry = Math.abs(p1.y - p0.y) / 2;
      if (rx < 2 || ry < 2) return Math.hypot(mx - cx, my - cy) <= tol;
      const norm = ((mx - cx) / rx) ** 2 + ((my - cy) / ry) ** 2;
      return norm <= 1.08;
    }
    case 'channel': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      let offset = 0;
      if (p2) {
        const dx = p1.x - p0.x;
        const t = Math.abs(dx) < 1e-6 ? 0 : (p2.x - p0.x) / dx;
        offset = p2.y - (p0.y + (p1.y - p0.y) * t);
      }
      const a2 = { x: p0.x, y: p0.y + offset };
      const b2 = { x: p1.x, y: p1.y + offset };
      if (distToSegment(mx, my, p0, p1) <= tol || distToSegment(mx, my, a2, b2) <= tol) return true;
      // Inside the parallelogram
      const minX = Math.min(p0.x, p1.x) - 2;
      const maxX = Math.max(p0.x, p1.x) + 2;
      if (mx < minX || mx > maxX) return false;
      const dx = p1.x - p0.x;
      const t = Math.abs(dx) < 1e-6 ? 0 : (mx - p0.x) / dx;
      const yBase = p0.y + (p1.y - p0.y) * t;
      const lo = Math.min(yBase, yBase + offset);
      const hi = Math.max(yBase, yBase + offset);
      return my >= lo - 2 && my <= hi + 2;
    }
    case 'pitchfork': {
      if (!p1 || !p2) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const mid = { x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2 };
      const dx = mid.x - p0.x;
      const dy = mid.y - p0.y;
      if (distToInfiniteLine(mx, my, p0, mid) <= tol) return true;
      if (distToInfiniteLine(mx, my, p1, { x: p1.x + dx, y: p1.y + dy }) <= tol) return true;
      if (distToInfiniteLine(mx, my, p2, { x: p2.x + dx, y: p2.y + dy }) <= tol) return true;
      return false;
    }
    case 'fib': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const x1 = Math.min(p0.x, p1.x) - tol;
      const x2 = Math.max(p0.x, p1.x) + tol;
      if (mx < x1 || mx > x2) return false;
      // Bounding y range of all plotted levels (0 .. 1.618).
      const pa = drawing.points[0].price;
      const pb = drawing.points[1].price;
      const ys = FIB_LEVELS.map((lv) => vp.toY(pb + (pa - pb) * lv)).filter((y): y is number => y != null);
      if (ys.length === 0) return false;
      return my >= Math.min(...ys) - tol && my <= Math.max(...ys) + tol;
    }
    case 'fibext': {
      if (!p1 || !p2) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const swing = drawing.points[1].price - drawing.points[0].price;
      const base = drawing.points[2].price;
      const xa = Math.min(p1.x, p2.x) - tol;
      if (mx < xa) return false;
      return [0, 0.618, 1, 1.618, 2.618].some((lv) => {
        const y = vp.toY(base + swing * lv);
        return y != null && Math.abs(my - y) <= tol;
      });
    }
    case 'fibchannel': {
      if (!p1 || !p2) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const dx = p1.x - p0.x;
      if (Math.abs(dx) < 1e-6) return false;
      const t = (mx - p0.x) / dx;
      const basePrice = drawing.points[0].price + (drawing.points[1].price - drawing.points[0].price) * t;
      const t2 = (p2.x - p0.x) / dx;
      const baseAt2 = drawing.points[0].price + (drawing.points[1].price - drawing.points[0].price) * t2;
      const offset = drawing.points[2].price - baseAt2;
      return [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1].some((lv) => {
        const y = vp.toY(basePrice + offset * lv);
        return y != null && Math.abs(my - y) <= tol;
      });
    }
    case 'fibtime': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const rawSpan = drawing.points[1].offset - drawing.points[0].offset;
      const dir = rawSpan >= 0 ? 1 : -1;
      const step = Math.max(1, Math.abs(rawSpan));
      for (const f of FIB_TIME_SEQ) {
        const x = vp.toX(vp.lastLogical + drawing.points[0].offset + dir * f * step);
        if (x != null && Math.abs(mx - x) <= tol) return true;
      }
      const x1 = Math.min(p0.x, p1.x) - tol;
      const x2 = Math.max(p0.x, p1.x) + tol;
      return mx >= x1 && mx <= x2 && my >= 0 && my <= vp.height;
    }
    case 'gann': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const baseDx = p1.x - p0.x;
      const baseDy = p1.y - p0.y;
      if (Math.abs(baseDx) < 1e-6) return Math.abs(mx - p0.x) <= tol;
      const baseSlope = baseDy / baseDx;
      if (mx < p0.x - tol) return false;
      return GANN_RATIOS.some((ratio) => {
        const slope = baseSlope * ratio.mult;
        // Distance from (mx, my) to the ray from p0 with this slope.
        const dist = Math.abs(my - p0.y - slope * (mx - p0.x)) / Math.sqrt(1 + slope * slope);
        return dist <= tol;
      });
    }
    case 'regchannel': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const x1 = Math.min(p0.x, p1.x) - tol;
      const x2 = Math.max(p0.x, p1.x) + tol;
      const y1 = Math.min(p0.y, p1.y) - tol;
      const y2 = Math.max(p0.y, p1.y) + tol;
      if (mx >= x1 && mx <= x2 && my >= y1 && my <= y2) return true;
      return distToSegment(mx, my, p0, p1) <= tol;
    }
    case 'orderblock':
    case 'fvg': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const x1 = Math.min(p0.x, p1.x) - 3;
      const x2 = Math.max(p0.x, p1.x) + 3;
      const y1 = Math.min(p0.y, p1.y) - 3;
      const y2 = Math.max(p0.y, p1.y) + 3;
      return mx >= x1 && mx <= x2 && my >= y1 && my <= y2;
    }
    case 'longpos':
    case 'shortpos': {
      if (!p1 || !p2) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const x1 = Math.min(p0.x, p1.x, p2.x) - 4;
      const x2 = Math.max(p0.x, p1.x, p2.x) + 40;
      const y1 = Math.min(p0.y, p1.y, p2.y) - 20;
      const y2 = Math.max(p0.y, p1.y, p2.y) + 20;
      return mx >= x1 && mx <= x2 && my >= y1 && my <= y2;
    }
    case 'brush': {
      if (px.length < 2) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      for (let i = 1; i < px.length; i++) {
        if (distToSegment(mx, my, px[i - 1], px[i]) <= tol) return true;
      }
      return false;
    }
    case 'text': {
      const text = drawing.text || 'Text';
      const w = text.length * 7.2 + 20;
      const h = 24;
      return mx >= p0.x - 6 && mx <= p0.x + w && my >= p0.y - h / 2 - 3 && my <= p0.y + h / 2 + 3;
    }
    case 'ray': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const dx = p1.x - p0.x;
      const dy = p1.y - p0.y;
      const dot = (mx - p0.x) * dx + (my - p0.y) * dy;
      if (dot < 0) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      return distToInfiniteLine(mx, my, p0, p1) <= tol;
    }
    case 'extended': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      return distToInfiniteLine(mx, my, p0, p1) <= tol;
    }
    case 'measure': {
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      const minX = Math.min(p0.x, p1.x) - 6;
      const maxX = Math.max(p0.x, p1.x) + 6;
      const minY = Math.min(p0.y, p1.y) - 18;
      const maxY = Math.max(p0.y, p1.y) + 18;
      return distToSegment(mx, my, p0, p1) <= tol || (mx >= minX && mx <= maxX && my >= minY && my <= maxY);
    }
    default: {
      // trend / arrow
      if (!p1) return Math.hypot(mx - p0.x, my - p0.y) <= tol;
      return distToSegment(mx, my, p0, p1) <= tol;
    }
  }
}

/** Topmost drawing under the cursor (last drawn wins). */
export function findHitDrawing(drawings: Drawing[], mx: number, my: number, vp: Viewport): Drawing | null {
  for (let i = drawings.length - 1; i >= 0; i--) {
    const d = drawings[i];
    if (d.visible === false || d.locked) continue;
    if (hitTestDrawing(d, mx, my, vp)) return d;
  }
  return null;
}

/**
 * Index of an editable endpoint handle under the cursor for a selected drawing
 * (the handles drawn by ``drawDrawing`` when ``selected`` is true).
 */
export function findHitHandle(drawing: Drawing, mx: number, my: number, vp: Viewport, tolerance = 8): number | null {
  if (drawing.type === 'brush') {
    // Only the first and last brush points are shown as handles.
    const indices = drawing.points.length > 1 ? [0, drawing.points.length - 1] : [0];
    let best: number | null = null;
    let bestDist = tolerance;
    for (const i of indices) {
      const p = toPx(drawing.points[i], vp);
      if (!p) continue;
      const d = Math.hypot(mx - p.x, my - p.y);
      if (d <= bestDist) {
        bestDist = d;
        best = i;
      }
    }
    return best;
  }
  const limit =
    drawing.type === 'hline' || drawing.type === 'hray' || drawing.type === 'vline' || drawing.type === 'text'
      ? 1
      : drawing.points.length;
  let best: number | null = null;
  let bestDist = tolerance;
  for (let i = 0; i < limit; i++) {
    const p = toPx(drawing.points[i], vp);
    if (!p) continue;
    const d = Math.hypot(mx - p.x, my - p.y);
    if (d <= bestDist) {
      bestDist = d;
      best = i;
    }
  }
  return best;
}

/** Dashed price guide + price tag shown while placing a drawing. */
export function drawDraftCursor(
  ctx: CanvasRenderingContext2D, vp: Viewport, cursor: DrawPoint, precision: number, color: string,
  _palette?: ChartPalette,
) {
  const px = toPx(cursor, vp);
  if (!px) return;
  ctx.save();
  ctx.strokeStyle = color;
  ctx.globalAlpha = 0.45;
  ctx.setLineDash([4, 4]);
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, px.y);
  ctx.lineTo(vp.width, px.y);
  ctx.stroke();
  ctx.restore();
  drawTag(ctx, vp, formatPrice(cursor.price, precision), vp.width - 64, px.y, color, '#ffffff', 'right');
}
