import { useEffect, useMemo, useRef, useState } from 'react';
import { Plus, Search, X } from 'lucide-react';
import type { IndicatorInstance } from './types';
import { TV } from './lib/format';
import {
  INDICATOR_DEFS,
  INDICATOR_MAP,
  INDICATOR_PALETTE,
  sanitizeParams,
  type IndicatorCategory,
} from './lib/indicators';

interface Props {
  open: boolean;
  instances: IndicatorInstance[];
  onClose: () => void;
  onAdd: (defId: string) => void;
  onRemove: (id: string) => void;
  onUpdate: (id: string, patch: Partial<IndicatorInstance>) => void;
}

type FilterCat = 'All' | IndicatorCategory;
const CATEGORIES: FilterCat[] = ['All', 'Trend', 'Momentum', 'Volatility', 'Volume'];

const CATEGORY_COLOR: Record<string, string> = {
  Trend: '#2962ff',
  Momentum: '#d97706',
  Volatility: '#9333ea',
  Volume: '#0d9488',
};

export default function IndicatorModal({ open, instances, onClose, onAdd, onRemove, onUpdate }: Props) {
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState<FilterCat>('All');
  const searchRef = useRef<HTMLInputElement>(null);
  // Live ticks re-render the chart constantly; never reset the modal's filter
  // or search just because the parent passed a new onClose function identity.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    setSearch('');
    setCategory('All');
    const t = window.setTimeout(() => searchRef.current?.focus(), 20);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onCloseRef.current();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.clearTimeout(t);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return INDICATOR_DEFS.filter((d) => {
      if (category !== 'All' && d.category !== category) return false;
      if (!q) return true;
      return d.name.toLowerCase().includes(q) || d.id.includes(q) || d.description.toLowerCase().includes(q);
    });
  }, [search, category]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[60] flex items-start justify-center bg-black/60 p-4 pt-[6vh]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      data-testid="indicator-modal"
    >
      <div
        className="flex max-h-[78vh] w-[780px] max-w-full flex-col overflow-hidden rounded-lg border shadow-2xl"
        style={{ background: TV.panel, borderColor: TV.borderLight }}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b px-4 py-2.5" style={{ borderColor: TV.border }}>
          <div className="text-sm font-semibold" style={{ color: TV.text }}>
            Indicators &amp; Strategies
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close indicators"
            className="flex h-7 w-7 items-center justify-center rounded hover:bg-overlay/10"
            style={{ color: TV.textDim }}
          >
            <X size={16} />
          </button>
        </div>

        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          {/* Left: picker */}
          <div className="flex min-h-0 flex-1 flex-col border-b md:border-b-0 md:border-r" style={{ borderColor: TV.border }}>
            <div className="p-3 pb-2">
              <div className="relative">
                <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2" style={{ color: TV.textMuted }} />
                <input
                  ref={searchRef}
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && filtered.length > 0) onAdd(filtered[0].id);
                  }}
                  placeholder="Search indicators..."
                  className="h-8 w-full rounded border pl-8 pr-8 text-xs outline-none focus:border-blue-500"
                  style={{ background: TV.bg, borderColor: TV.border, color: TV.text }}
                />
                {search && (
                  <button
                    type="button"
                    onClick={() => setSearch('')}
                    className="absolute right-2 top-1/2 -translate-y-1/2"
                    style={{ color: TV.textMuted }}
                    aria-label="Clear search"
                  >
                    <X size={13} />
                  </button>
                )}
              </div>
              <div className="mt-2 flex flex-wrap gap-1">
                {CATEGORIES.map((c) => {
                  const active = category === c;
                  return (
                    <button
                      key={c}
                      type="button"
                      onClick={() => setCategory(c)}
                      className="rounded-full px-2.5 py-1 text-[10px] font-semibold transition-colors"
                      style={{
                        background: active ? 'rgba(41, 98, 255, 0.22)' : TV.bg,
                        color: active ? TV.accentText : TV.textDim,
                        border: `1px solid ${active ? 'rgba(41, 98, 255, 0.5)' : TV.border}`,
                      }}
                    >
                      {c}
                    </button>
                  );
                })}
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
              {filtered.length === 0 && (
                <div className="px-3 py-6 text-center text-xs" style={{ color: TV.textMuted }}>
                  No indicators match “{search}”.
                </div>
              )}
              {filtered.map((def) => (
                <button
                  key={def.id}
                  type="button"
                  onClick={() => onAdd(def.id)}
                  className="group mb-1 flex w-full items-center gap-3 rounded-md px-3 py-2 text-left transition-colors hover:bg-overlay/5"
                  title={`Add ${def.name}`}
                >
                  <span
                    className="mt-0.5 h-2 w-2 flex-shrink-0 rounded-full"
                    style={{ background: CATEGORY_COLOR[def.category] ?? TV.textDim }}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2 text-xs font-semibold" style={{ color: TV.text }}>
                      {def.name}
                      <span
                        className="rounded px-1 py-px text-[9px] font-bold uppercase tracking-wide"
                        style={{ background: TV.bg, color: TV.textMuted }}
                      >
                        {def.category} · {def.pane === 'main' ? 'overlay' : 'pane'}
                      </span>
                    </span>
                    <span className="mt-0.5 block text-[11px] leading-snug" style={{ color: TV.textDim }}>
                      {def.description}
                    </span>
                  </span>
                  <span
                    className="flex h-6 w-6 flex-shrink-0 items-center justify-center rounded opacity-70 transition-opacity group-hover:opacity-100"
                    style={{ background: 'rgba(41, 98, 255, 0.2)', color: TV.accentText }}
                  >
                    <Plus size={14} />
                  </span>
                </button>
              ))}
            </div>
          </div>

          {/* Right: active indicators */}
          <div className="flex w-full flex-col md:w-[290px]">
            <div
              className="border-b px-3 py-2 text-[10px] font-bold uppercase tracking-wider"
              style={{ borderColor: TV.border, color: TV.textMuted }}
            >
              On chart ({instances.length})
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto p-2">
              {instances.length === 0 && (
                <div className="px-2 py-4 text-center text-[11px]" style={{ color: TV.textMuted }}>
                  No indicators added yet. Pick one on the left.
                </div>
              )}
              {instances.map((inst) => {
                const def = INDICATOR_MAP[inst.defId];
                if (!def) return null;
                const params = sanitizeParams(def, inst.params);
                return (
                  <div
                    key={inst.id}
                    className="mb-2 rounded-md border p-2"
                    style={{ background: TV.bg, borderColor: TV.border }}
                  >
                    <div className="mb-1.5 flex items-center gap-2">
                      <span className="h-2.5 w-2.5 flex-shrink-0 rounded-sm" style={{ background: inst.color }} />
                      <span className="min-w-0 flex-1 truncate text-xs font-semibold" style={{ color: TV.text }}>
                        {def.label(params)}
                      </span>
                      <button
                        type="button"
                        onClick={() => onRemove(inst.id)}
                        aria-label={`Remove ${def.label(params)}`}
                        title="Remove from chart"
                        className="flex h-5 w-5 items-center justify-center rounded hover:bg-overlay/10"
                        style={{ color: TV.textDim }}
                      >
                        <X size={13} />
                      </button>
                    </div>
                    {def.params.length > 0 && (
                      <div className="mb-1.5 flex flex-wrap gap-2">
                        {def.params.map((p) => (
                          <label key={p.key} className="flex items-center gap-1 text-[10px]" style={{ color: TV.textDim }}>
                            <span>{p.label}</span>
                            <input
                              type="number"
                              min={p.min}
                              max={p.max}
                              step={p.step}
                              value={params[p.key]}
                              onChange={(e) => {
                                const v = Number(e.target.value);
                                if (!Number.isFinite(v)) return;
                                const clamped = Math.min(p.max, Math.max(p.min, v));
                                onUpdate(inst.id, { params: { ...params, [p.key]: clamped } });
                              }}
                              className="h-6 w-16 rounded border px-1.5 text-[11px] tabular-nums outline-none focus:border-blue-500"
                              style={{ background: TV.panel, borderColor: TV.border, color: TV.text }}
                            />
                          </label>
                        ))}
                      </div>
                    )}
                    <div className="flex flex-wrap items-center gap-1">
                      {INDICATOR_PALETTE.slice(0, 8).map((c) => (
                        <button
                          key={c}
                          type="button"
                          aria-label={`Set colour ${c}`}
                          onClick={() => onUpdate(inst.id, { color: c })}
                          className="h-3.5 w-3.5 rounded-sm"
                          style={{
                            background: c,
                            boxShadow: c === inst.color ? `0 0 0 1.5px ${TV.ringStrong}` : `0 0 0 1px ${TV.ringSoft}`,
                          }}
                        />
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
