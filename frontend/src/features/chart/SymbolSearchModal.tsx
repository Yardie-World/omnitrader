import { useEffect, useMemo, useRef, useState } from 'react';
import { Loader2, Search, X } from 'lucide-react';
import { useDebounce } from 'use-debounce';
import { api } from '../../lib/api';
import type { ChartCatalog, CatalogSymbol, ChartSource, SymbolSearchResponse } from './types';
import { TV } from './lib/format';

const SYMBOL_RE = /^[A-Z0-9^][A-Z0-9./=\-^]{0,23}$/;

const CAT_COLOR: Record<string, string> = {
  stocks: '#2962ff',
  etf: '#ab47bc',
  crypto: '#f59e0b',
  forex: '#26a69a',
  indices: '#f472b6',
  commodities: '#fb923c',
};

export function normalizeSymbolInput(raw: string): string | null {
  const s = raw.trim().toUpperCase();
  if (!s || s.length > 24 || s.includes('..') || !SYMBOL_RE.test(s)) return null;
  return s;
}

/** Strip punctuation/case so XAU/USD, XAU-USD and XAUUSD compare equal. */
function alphaNumeric(value: string): string {
  return value.toUpperCase().replace(/[^A-Z0-9]/g, '');
}

interface Props {
  open: boolean;
  catalog: ChartCatalog | null;
  loadingCatalog: boolean;
  activeSymbol: string;
  sources?: ChartSource[];
  onSelect: (symbol: string) => void;
  onClose: () => void;
}

export default function SymbolSearchModal({
  open,
  catalog,
  loadingCatalog,
  activeSymbol,
  sources = [],
  onSelect,
  onClose,
}: Props) {
  const [query, setQuery] = useState('');
  const [debouncedQuery] = useDebounce(query, 250);
  const [category, setCategory] = useState<string>('all');
  const [activeIndex, setActiveIndex] = useState(0);
  const [remoteRows, setRemoteRows] = useState<CatalogSymbol[] | null>(null);
  const [remoteTotal, setRemoteTotal] = useState<number | null>(null);
  const [remoteLoading, setRemoteLoading] = useState(false);
  const [remoteError, setRemoteError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  // Keep the latest onClose without making it an effect dependency: the parent
  // re-renders on live ticks/polls, and a changed onClose identity must never
  // reset the modal (query, selected category, results) while it is open.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setCategory('all');
    setActiveIndex(0);
    setRemoteRows(null);
    setRemoteTotal(null);
    setRemoteError(null);
    setRemoteLoading(false);
    const t = window.setTimeout(() => inputRef.current?.focus(), 20);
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

  const categories = useMemo(() => {
    const fromCatalog = catalog?.categories ?? [
      { id: 'stocks', label: 'Stocks', count: 0 },
      { id: 'etf', label: 'ETFs', count: 0 },
      { id: 'crypto', label: 'Crypto', count: 0 },
      { id: 'forex', label: 'Forex', count: 0 },
      { id: 'indices', label: 'Indices', count: 0 },
      { id: 'commodities', label: 'Commodities', count: 0 },
    ];
    return [{ id: 'all', label: 'All', count: catalog?.symbols.length ?? 0 }, ...fromCatalog];
  }, [catalog]);

  const localResults: CatalogSymbol[] = useMemo(() => {
    const q = query.trim().toUpperCase();
    const symbols = catalog?.symbols ?? [];
    return symbols.filter((s) => {
      if (category !== 'all' && s.category !== category) return false;
      if (!q) return true;
      return s.symbol.includes(q) || s.name.toUpperCase().includes(q);
    });
  }, [catalog, query, category]);

  const remoteActive = debouncedQuery.trim().length >= 1 || category !== 'all';
  const results: CatalogSymbol[] = remoteActive && remoteRows !== null ? remoteRows : localResults;

  useEffect(() => {
    if (!open) return;
    const q = debouncedQuery.trim();
    if (!q && category === 'all') {
      setRemoteRows(null);
      setRemoteTotal(null);
      setRemoteLoading(false);
      setRemoteError(null);
      return;
    }
    let alive = true;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 14000);
    // Clear stale rows/total immediately so tab counts and rows never show the
    // previous category while the new request is in flight.
    setRemoteRows(null);
    setRemoteTotal(null);
    setRemoteLoading(true);
    setRemoteError(null);
    api
      .get('/chart/search', { params: { q, category, limit: 400 }, signal: controller.signal })
      .then((res) => {
        if (!alive) return;
        const data = res.data as SymbolSearchResponse;
        setRemoteRows(Array.isArray(data.results) ? data.results : []);
        setRemoteTotal(typeof data.total === 'number' ? data.total : null);
      })
      .catch(() => {
        if (!alive) return;
        setRemoteRows([]);
        setRemoteTotal(null);
        setRemoteError('Live global search is unavailable — showing popular catalog matches.');
      })
      .finally(() => {
        window.clearTimeout(timer);
        if (alive) setRemoteLoading(false);
      });
    return () => {
      alive = false;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [open, debouncedQuery, category]);

  const customSymbol = useMemo(() => {
    const q = normalizeSymbolInput(query);
    if (!q) return null;
    if ((catalog?.symbols ?? []).some((s) => s.symbol === q)) return null;
    // Don't offer "custom XAU/USD" (or "custom TENCENT") when live results
    // already contain the same instrument under its platform ticker (XAUUSD,
    // 0700.HK, ...). Compare alphanumerically so punctuation in the typed
    // query (XAU/USD, BTC-USD) still matches the listed ticker.
    const qa = alphaNumeric(q);
    if (
      results.some((s) => {
        const sa = alphaNumeric(s.symbol);
        return sa === qa || sa.startsWith(qa);
      })
    ) {
      return null;
    }
    return q;
  }, [query, catalog, results]);

  // Flat selectable list: custom entry first when present.
  const selectable = useMemo(() => {
    const rows: { symbol: string; name: string; category: string; exchange?: string; custom?: boolean }[] = [];
    if (customSymbol) rows.push({ symbol: customSymbol, name: `Open custom symbol ${customSymbol}`, category: 'custom', custom: true });
    for (const s of results.slice(0, 500)) {
      rows.push({ symbol: s.symbol, name: s.name, category: s.category, exchange: s.exchange });
    }
    return rows;
  }, [customSymbol, results]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query, category]);

  useEffect(() => {
    if (!open) return;
    const el = listRef.current?.querySelector<HTMLElement>(`[data-idx="${activeIndex}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex, open]);

  if (!open) return null;

  const choose = (sym: string) => {
    onSelect(sym);
    onClose();
  };

  return (
    <div
      className="fixed inset-0 z-[60] flex items-start justify-center bg-black/60 p-4 pt-[6vh]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      data-testid="symbol-search-modal"
    >
      <div
        className="flex max-h-[76vh] w-[620px] max-w-full flex-col overflow-hidden rounded-lg border shadow-2xl"
        style={{ background: TV.panel, borderColor: TV.borderLight }}
      >
        <div className="flex items-center gap-2 border-b px-3 py-2.5" style={{ borderColor: TV.border }}>
          <Search size={15} style={{ color: TV.textMuted }} />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                setActiveIndex((i) => Math.min(selectable.length - 1, i + 1));
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setActiveIndex((i) => Math.max(0, i - 1));
              } else if (e.key === 'Enter') {
                e.preventDefault();
                const pick = selectable[activeIndex];
                if (pick) choose(pick.symbol);
              }
            }}
            placeholder="Search any global symbol or company — AAPL, SAP.DE, RELIANCE.NS, 0700.HK, BTC/USD, EURUSD, ^GSPC, GC=F"
            className="h-7 flex-1 bg-transparent text-sm outline-none"
            style={{ color: TV.text }}
            aria-label="Search symbol"
          />
          <button
            type="button"
            onClick={onClose}
            aria-label="Close symbol search"
            className="flex h-7 w-7 items-center justify-center rounded hover:bg-overlay/10"
            style={{ color: TV.textDim }}
          >
            <X size={16} />
          </button>
        </div>

        <div className="flex flex-wrap gap-1 border-b px-3 py-2" style={{ borderColor: TV.border }}>
          {categories.map((c) => {
            const active = category === c.id;
            const count = c.count;
            return (
              <button
                key={c.id}
                type="button"
                onClick={() => setCategory(c.id)}
                className="rounded-full px-2.5 py-1 text-[10px] font-semibold transition-colors"
                style={{
                  background: active ? 'rgba(41, 98, 255, 0.22)' : TV.bg,
                  color: active ? TV.accentText : TV.textDim,
                  border: `1px solid ${active ? 'rgba(41, 98, 255, 0.5)' : TV.border}`,
                }}
              >
                {c.label}
                {count > 0 && <span className="ml-1 opacity-60">{count.toLocaleString()}</span>}
              </button>
            );
          })}
        </div>

        <div ref={listRef} className="min-h-0 flex-1 overflow-y-auto p-1.5">
          {loadingCatalog && !catalog && (
            <div className="px-3 py-6 text-center text-xs" style={{ color: TV.textMuted }}>
              Loading symbol catalog…
            </div>
          )}
          {remoteLoading && (
            <div className="flex items-center gap-2 px-3 py-2 text-[11px]" style={{ color: TV.textMuted }}>
              <Loader2 size={13} className="animate-spin" />
              Searching global markets…
            </div>
          )}
          {remoteError && !remoteLoading && (
            <div className="px-3 py-2 text-[11px]" style={{ color: TV.warning }}>
              {remoteError}
            </div>
          )}
          {!loadingCatalog && !remoteLoading && selectable.length === 0 && (
            <div className="px-3 py-6 text-center text-xs" style={{ color: TV.textMuted }}>
              No symbols found. Type a valid ticker (e.g. NVDA, SAP.DE, RELIANCE.NS, BTC/USD, EURUSD) to open it directly.
            </div>
          )}
          {selectable.map((row, idx) => {
            const active = idx === activeIndex;
            const isCurrent = row.symbol === activeSymbol;
            return (
              <button
                key={`${row.category}:${row.symbol}`}
                type="button"
                data-idx={idx}
                onMouseEnter={() => setActiveIndex(idx)}
                onClick={() => choose(row.symbol)}
                className="flex w-full items-center gap-3 rounded-md px-3 py-2 text-left transition-colors"
                style={{ background: active ? TV.rowHover : 'transparent' }}
              >
                <span
                  className="w-[92px] flex-shrink-0 truncate text-xs font-bold"
                  style={{ color: isCurrent ? TV.accentText : TV.text }}
                >
                  {row.symbol}
                </span>
                <span className="flex min-w-0 flex-1 items-center gap-2">
                  <span className="min-w-0 truncate text-xs" style={{ color: TV.textDim }}>
                    {row.name}
                  </span>
                  {row.exchange && !row.custom && (
                    <span
                      className="flex-shrink-0 rounded border px-1 py-0.5 text-[9px] font-medium uppercase tracking-wide"
                      style={{ borderColor: TV.border, color: TV.textMuted }}
                    >
                      {row.exchange}
                    </span>
                  )}
                </span>
                <span
                  className="flex-shrink-0 rounded px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide"
                  style={{
                    background: CAT_COLOR[row.category] ? `${CAT_COLOR[row.category]}22` : TV.accentSoft,
                    color: row.custom ? TV.accentText : CAT_COLOR[row.category] ?? TV.textDim,
                  }}
                >
                  {row.category === 'custom' ? 'custom' : row.category}
                </span>
              </button>
            );
          })}
        </div>

        {sources.length > 0 && (
          <div
            className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-t px-3 py-1.5 text-[9px]"
            style={{ borderColor: TV.border, color: TV.textMuted }}
            data-testid="symbol-modal-feeds"
          >
            <span className="font-bold uppercase tracking-wider" style={{ color: TV.textDim }}>
              Global feeds
            </span>
            {sources
              .filter((s) => s.kind !== 'fallback')
              .map((s) => {
                const blocked = Boolean(s.policy_blocked);
                const on = s.enabled && !blocked;
                return (
                  <span
                    key={s.id}
                    className="inline-flex items-center gap-1"
                    title={
                      blocked
                        ? s.note || 'Excluded by DATA_FEED_POLICY=official (unofficial keyless feed)'
                        : `${s.coverage} (${s.asset_classes.join(', ')})`
                    }
                  >
                    <span
                      className="inline-block h-1.5 w-1.5 rounded-full"
                      style={{ background: on ? TV.up : blocked ? TV.warning : s.configured ? TV.warning : TV.textMuted }}
                    />
                    <span style={{ color: on ? TV.text : TV.textDim }}>
                      {s.label}
                      {blocked && <span style={{ color: TV.warning }}> · blocked</span>}
                    </span>
                  </span>
                );
              })}
          </div>
        )}

        <div
          className="flex items-center justify-between border-t px-3 py-1.5 text-[10px]"
          style={{ borderColor: TV.border, color: TV.textMuted }}
        >
          <span>↑↓ navigate · Enter open · Esc close</span>
          <span>
            {remoteActive
              ? remoteLoading
                ? 'Searching global markets…'
                : remoteTotal != null && remoteTotal > results.length
                  ? `${results.length.toLocaleString()} of ${remoteTotal.toLocaleString()} symbols${remoteError ? ' · partial' : ''}`
                  : `${results.length.toLocaleString()} symbols${remoteError ? ' · partial' : ''}`
              : `${localResults.length} popular symbols · type to search global markets`}
          </span>
        </div>
      </div>
    </div>
  );
}
