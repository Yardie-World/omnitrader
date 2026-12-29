import { Fragment } from 'react';
import {
  AlignJustify,
  ArrowLeftRight,
  ArrowUpRight,
  Box,
  Brush,
  ChartLine,
  Circle,
  Clock,
  Columns2,
  GitBranch,
  Layers,
  Magnet,
  Minus,
  MousePointer2,
  MoveRight,
  MoveUpRight,
  Radar,
  Ruler,
  ScanLine,
  SeparatorVertical,
  Square,
  SquareDashed,
  Target,
  Trash2,
  TrendingDown,
  TrendingUp,
  Type,
  Waypoints,
} from 'lucide-react';
import type { DrawingTool } from './types';
import { TV } from './lib/format';
import { DRAWING_GROUPS, DRAWING_TOOL_INFO } from './drawing';

const TOOL_ICONS: Record<DrawingTool, React.ComponentType<{ size?: number | string }>> = {
  cursor: MousePointer2,
  trend: TrendingUp,
  ray: MoveUpRight,
  extended: ArrowLeftRight,
  hray: MoveRight,
  arrow: ArrowUpRight,
  hline: Minus,
  vline: SeparatorVertical,
  rect: Square,
  ellipse: Circle,
  channel: Columns2,
  pitchfork: GitBranch,
  fib: AlignJustify,
  fibext: Waypoints,
  fibchannel: ScanLine,
  fibtime: Clock,
  gann: Radar,
  regchannel: ChartLine,
  orderblock: Box,
  fvg: SquareDashed,
  brush: Brush,
  longpos: Target,
  shortpos: TrendingDown,
  measure: Ruler,
  text: Type,
};

const COLOR_SWATCHES = [
  '#2962ff',
  '#26a69a',
  '#ef5350',
  '#f59e0b',
  '#ab47bc',
  '#06b6d4',
  '#e5e9f0',
  '#f472b6',
];

interface Props {
  activeTool: DrawingTool;
  onToolChange: (tool: DrawingTool) => void;
  drawingColor: string;
  onColorChange: (color: string) => void;
  drawingLineWidth: number;
  onLineWidthChange: (width: number) => void;
  magnet: boolean;
  onToggleMagnet: () => void;
  onClear: () => void;
  hasDrawings: boolean;
  canUndo: boolean;
  canRedo: boolean;
  onUndo: () => void;
  onRedo: () => void;
  colorOpen: boolean;
  onToggleColor: () => void;
  objectsOpen: boolean;
  objectCount: number;
  onToggleObjects: () => void;
}

export default function DrawingToolbar({
  activeTool,
  onToolChange,
  drawingColor,
  onColorChange,
  drawingLineWidth,
  onLineWidthChange,
  magnet,
  onToggleMagnet,
  onClear,
  hasDrawings,
  canUndo,
  canRedo,
  onUndo,
  onRedo,
  colorOpen,
  onToggleColor,
  objectsOpen,
  objectCount,
  onToggleObjects,
}: Props) {
  const toolBtn = (tool: DrawingTool, label: string) => {
    const Icon = TOOL_ICONS[tool];
    const active = activeTool === tool;
    return (
      <button
        key={tool}
        type="button"
        title={label}
        aria-label={label}
        aria-pressed={active}
        data-testid={`chart-tool-${tool}`}
        onClick={() => onToolChange(tool)}
        className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-md transition-colors hover:bg-overlay/5"
        style={{
          background: active ? 'rgba(41, 98, 255, 0.22)' : 'transparent',
          color: active ? TV.accentText : TV.textDim,
          boxShadow: active ? 'inset 0 0 0 1px rgba(41, 98, 255, 0.55)' : undefined,
        }}
      >
        <Icon size={16} />
      </button>
    );
  };

  const divider = (label?: string) => (
    <div
      key={label ? `divider-${label}` : undefined}
      className="my-0.5 h-px w-6 flex-shrink-0"
      style={{ background: TV.border }}
      title={label}
    />
  );

  return (
    <div
      className="relative z-20 flex w-10 flex-shrink-0 flex-col border-r"
      style={{ background: TV.panel, borderColor: TV.border }}
      data-testid="drawing-toolbar"
    >
      <div
        className="flex min-h-0 flex-1 flex-col items-center gap-0.5 overflow-y-auto overflow-x-hidden py-1.5"
        style={{ scrollbarWidth: 'thin' }}
        data-testid="drawing-tools-scroll"
      >
        {toolBtn('cursor', 'Cursor (Esc)')}
        {DRAWING_GROUPS.map((group) => (
          <Fragment key={group.id}>
            {divider(group.label)}
            {DRAWING_TOOL_INFO.filter((t) => t.group === group.id).map((t) =>
              toolBtn(t.tool as DrawingTool, t.label),
            )}
          </Fragment>
        ))}

        {divider()}

        <button
          type="button"
          title={magnet ? 'Magnet mode ON (snaps to OHLC)' : 'Magnet mode OFF'}
          aria-label="Magnet mode"
          aria-pressed={magnet}
          data-testid="chart-magnet"
          onClick={onToggleMagnet}
          className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-md transition-colors hover:bg-overlay/5"
          style={{
            background: magnet ? 'rgba(41, 98, 255, 0.22)' : 'transparent',
            color: magnet ? TV.accentText : TV.textDim,
          }}
        >
          <Magnet size={16} />
        </button>

        <button
          type="button"
          title={`Drawing colour: ${drawingColor}`}
          aria-label="Drawing colour"
          data-testid="chart-color"
          onClick={onToggleColor}
          className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-md hover:bg-overlay/5"
        >
          <span
            className="block h-4 w-4 rounded-sm border"
            style={{ background: drawingColor, borderColor: TV.ringStrong }}
          />
        </button>
      </div>

      <div
        className="flex flex-shrink-0 flex-col items-center gap-0.5 border-t py-1"
        style={{ borderColor: TV.border }}
      >
        <button
          type="button"
          title={`Object tree${objectCount ? ` (${objectCount})` : ''} — O`}
          aria-label="Object tree"
          aria-pressed={objectsOpen}
          data-testid="chart-objects"
          onClick={onToggleObjects}
          className="relative flex h-8 w-8 items-center justify-center rounded-md transition-colors hover:bg-overlay/5"
          style={{
            background: objectsOpen ? 'rgba(41, 98, 255, 0.22)' : 'transparent',
            color: objectsOpen ? TV.accentText : TV.textDim,
          }}
        >
          <Layers size={16} />
          {objectCount > 0 && (
            <span
              className="absolute right-0 top-0.5 flex h-3 min-w-3 items-center justify-center rounded-full px-0.5 text-[8px] font-bold"
              style={{ background: TV.accent, color: '#fff' }}
            >
              {objectCount > 99 ? '99' : objectCount}
            </span>
          )}
        </button>
        {divider()}
        <button
          type="button"
          title="Undo (Ctrl+Z)"
          aria-label="Undo drawing change"
          disabled={!canUndo}
          onClick={onUndo}
          className="flex h-7 w-8 flex-shrink-0 items-center justify-center rounded-md text-[11px] font-semibold transition-colors hover:bg-overlay/5 disabled:opacity-30"
          style={{ color: TV.textDim }}
        >
          ↶
        </button>
        <button
          type="button"
          title="Redo (Ctrl+Y)"
          aria-label="Redo drawing change"
          disabled={!canRedo}
          onClick={onRedo}
          className="flex h-7 w-8 flex-shrink-0 items-center justify-center rounded-md text-[11px] font-semibold transition-colors hover:bg-overlay/5 disabled:opacity-30"
          style={{ color: TV.textDim }}
        >
          ↷
        </button>
        <button
          type="button"
          title={hasDrawings ? 'Remove all drawings' : 'No drawings to remove'}
          aria-label="Remove all drawings"
          disabled={!hasDrawings}
          onClick={() => {
            if (hasDrawings && window.confirm('Remove all drawings on this chart?')) onClear();
          }}
          className="flex h-7 w-8 flex-shrink-0 items-center justify-center rounded-md transition-colors hover:bg-overlay/5 disabled:opacity-30"
          style={{ color: TV.textDim }}
        >
          <Trash2 size={15} />
        </button>
      </div>

      {colorOpen && (
        <div
          className="absolute left-11 top-1/2 z-50 w-40 -translate-y-1/2 rounded-lg border p-2 shadow-2xl"
          style={{ background: TV.panelAlt, borderColor: TV.borderLight }}
          data-testid="chart-color-popover"
        >
          <div className="mb-2 grid grid-cols-4 gap-1.5">
            {COLOR_SWATCHES.map((c) => (
              <button
                key={c}
                type="button"
                title={c}
                onClick={() => onColorChange(c)}
                className="h-6 w-full rounded"
                style={{
                  background: c,
                  boxShadow: c === drawingColor ? `0 0 0 2px ${TV.ringStrong}` : `0 0 0 1px ${TV.ringSoft}`,
                }}
              />
            ))}
          </div>
          <div className="mb-2 flex items-center justify-between gap-1">
            <span className="text-[10px]" style={{ color: TV.textDim }}>Width</span>
            {[1, 1.5, 2, 3].map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => onLineWidthChange(w)}
                className="flex h-6 flex-1 items-center justify-center rounded"
                style={{
                  background: drawingLineWidth === w ? 'rgba(41, 98, 255, 0.25)' : TV.panel,
                  color: drawingLineWidth === w ? TV.accentText : TV.textDim,
                }}
                title={`Line width ${w}px`}
              >
                <span className="block w-4 rounded-full" style={{ height: Math.max(1, w), background: 'currentColor' }} />
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={onToggleColor}
            className="w-full rounded py-1 text-[11px] font-medium"
            style={{ background: TV.accent, color: '#fff' }}
          >
            Done
          </button>
        </div>
      )}
    </div>
  );
}
