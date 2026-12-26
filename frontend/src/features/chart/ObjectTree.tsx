import { Eye, EyeOff, Lock, LockOpen, Trash2, X } from 'lucide-react';
import type { Drawing } from './types';
import { TV, formatPrice } from './lib/format';
import { DRAWING_TOOL_INFO, drawingLabel } from './drawing';

interface Props {
  drawings: Drawing[];
  selectedId: string | null;
  precision: number;
  onSelect: (id: string | null) => void;
  onToggleVisible: (d: Drawing) => void;
  onToggleLocked: (d: Drawing) => void;
  onDelete: (id: string) => void;
  onClose: () => void;
}

function typeLabel(type: Drawing['type']): string {
  return DRAWING_TOOL_INFO.find((t) => t.tool === type)?.label ?? type;
}

export default function ObjectTree({
  drawings,
  selectedId,
  precision,
  onSelect,
  onToggleVisible,
  onToggleLocked,
  onDelete,
  onClose,
}: Props) {
  return (
    <div
      className="absolute bottom-2 left-12 top-2 z-30 flex w-64 flex-col overflow-hidden rounded-lg border shadow-2xl"
      style={{ background: TV.glassStrong, borderColor: TV.borderLight, backdropFilter: 'blur(8px)' }}
      data-testid="object-tree"
    >
      <div className="flex flex-shrink-0 items-center justify-between border-b px-2.5 py-1.5" style={{ borderColor: TV.border }}>
        <div className="flex items-center gap-1.5">
          <span className="text-[10px] font-bold uppercase tracking-wider" style={{ color: TV.textDim }}>
            Objects
          </span>
          <span
            className="rounded px-1 py-0.5 text-[9px] font-bold"
            style={{ background: 'rgba(41, 98, 255, 0.18)', color: TV.accentText }}
          >
            {drawings.length}
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close object tree"
          className="flex h-5 w-5 items-center justify-center rounded hover:bg-overlay/10"
          style={{ color: TV.textDim }}
        >
          <X size={13} />
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-1.5" style={{ scrollbarWidth: 'thin' }}>
        {drawings.length === 0 && (
          <div className="px-2 py-6 text-center text-[10px] leading-relaxed" style={{ color: TV.textMuted }}>
            No drawings on this symbol / timeframe yet.
            <br />
            Pick a tool on the left and click the chart.
          </div>
        )}
        {drawings.map((d) => {
          const active = d.id === selectedId;
          const hidden = d.visible === false;
          const locked = !!d.locked;
          return (
            <div
              key={d.id}
              role="button"
              tabIndex={0}
              onClick={() => onSelect(active ? null : d.id)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onSelect(active ? null : d.id);
                }
              }}
              className="group mb-1 flex cursor-pointer items-center gap-1 rounded px-1 py-1 transition-colors hover:bg-overlay/5"
              style={{
                background: active ? 'rgba(41, 98, 255, 0.14)' : 'transparent',
                opacity: hidden ? 0.55 : 1,
                outline: active ? '1px solid rgba(41, 98, 255, 0.35)' : 'none',
              }}
              data-testid={`object-row-${d.id}`}
              data-drawing-type={d.type}
              title={`${typeLabel(d.type)} — ${drawingLabel(d, precision)}`}
            >
              <span
                className="h-2.5 w-1 flex-shrink-0 rounded-full"
                style={{ background: d.color }}
              />
              <div className="min-w-0 flex-1">
                <div className="truncate text-[10px] font-semibold" style={{ color: TV.text }}>
                  {drawingLabel(d, precision)}
                </div>
                <div className="truncate text-[9px]" style={{ color: TV.textMuted }}>
                  {typeLabel(d.type)}
                  {d.points.length > 1 && d.type !== 'text'
                    ? ` · ${d.points.length} pts`
                    : d.points[0] && d.type !== 'text'
                      ? ` · ${formatPrice(d.points[0].price, precision)}`
                      : ''}
                </div>
              </div>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onToggleVisible(d);
                }}
                aria-label={`${hidden ? 'Show' : 'Hide'} ${typeLabel(d.type)}`}
                title={hidden ? 'Show drawing' : 'Hide drawing'}
                className="flex h-5 w-5 flex-shrink-0 items-center justify-center rounded hover:bg-overlay/10"
                style={{ color: hidden ? TV.warning : TV.textDim }}
              >
                {hidden ? <EyeOff size={12} /> : <Eye size={12} />}
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onToggleLocked(d);
                }}
                aria-label={`${locked ? 'Unlock' : 'Lock'} ${typeLabel(d.type)}`}
                title={locked ? 'Unlock drawing' : 'Lock drawing'}
                className="flex h-5 w-5 flex-shrink-0 items-center justify-center rounded hover:bg-overlay/10"
                style={{ color: locked ? TV.warning : TV.textDim }}
              >
                {locked ? <Lock size={12} /> : <LockOpen size={12} />}
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onDelete(d.id);
                }}
                aria-label={`Delete ${typeLabel(d.type)}`}
                title="Delete drawing"
                className="flex h-5 w-5 flex-shrink-0 items-center justify-center rounded hover:bg-overlay/10"
                style={{ color: TV.textDim }}
              >
                <Trash2 size={12} />
              </button>
            </div>
          );
        })}
      </div>

      <div className="flex-shrink-0 border-t px-2 py-1 text-[9px]" style={{ borderColor: TV.border, color: TV.textMuted }}>
        Eye = show/hide · lock = protect · Delete key removes selection
      </div>
    </div>
  );
}
