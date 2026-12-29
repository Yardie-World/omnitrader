import { useState, useEffect, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../lib/api';
import {
  Search,
  ArrowUp,
  ArrowDown,
  RefreshCw,
  TrendingUp,
  Bitcoin,
  CircleDollarSign,
  Layers,
  Radar,
} from 'lucide-react';
import { Input } from '../ui/Input';
import { Button } from '../ui/Button';
import { Badge } from '../ui/Badge';
import { errorDetail } from '../../hooks/useLLMProviders';
import toast from 'react-hot-toast';

interface MarketScannerProps {
  assetClass: string;
}

interface Quote {
  symbol?: string;
  price?: number;
  change?: number;
  change_pct?: number;
  open?: number;
  high?: number;
  low?: number;
  volume?: number;
  source?: string;
  live?: boolean;
}

interface ClassConfig {
  path: string;
  symbol: string;
  placeholder: string;
  label: string;
  blurb: string;
  quick: string[];
  Icon: typeof TrendingUp;
  poweredBy: string;
}

const CLASS_CONFIG: Record<string, ClassConfig> = {
  crypto: {
    path: '/crypto/price',
    symbol: 'BTC/USDT',
    placeholder: 'BTC/USDT',
    label: 'Crypto',
    blurb: 'Spot crypto quotes routed through the crypto market feed.',
    quick: ['BTC/USDT', 'ETH/USDT', 'SOL/USDT', 'BNB/USDT', 'XRP/USDT'],
    Icon: Bitcoin,
    poweredBy: 'from-accent/20 via-accent/5 to-info/15',
  },
  forex: {
    path: '/forex/quote',
    symbol: 'EURUSD',
    placeholder: 'EURUSD',
    label: 'Forex',
    blurb: 'Major FX pairs validated against the forex universe.',
    quick: ['EURUSD', 'GBPUSD', 'USDJPY', 'AUDUSD', 'USDCAD'],
    Icon: CircleDollarSign,
    poweredBy: 'from-info/20 via-info/5 to-purple/15',
  },
  stock: {
    path: '/stocks/quote',
    symbol: 'AAPL',
    placeholder: 'AAPL',
    label: 'Stocks',
    blurb: 'Equities and ETFs with live or documented fallback quotes.',
    quick: ['AAPL', 'MSFT', 'NVDA', 'TSLA', 'SPY'],
    Icon: TrendingUp,
    poweredBy: 'from-accent/20 via-info/5 to-purple/15',
  },
  stocks: {
    path: '/stocks/quote',
    symbol: 'AAPL',
    placeholder: 'AAPL',
    label: 'Stocks',
    blurb: 'Equities and ETFs with live or documented fallback quotes.',
    quick: ['AAPL', 'MSFT', 'NVDA', 'TSLA', 'SPY'],
    Icon: TrendingUp,
    poweredBy: 'from-accent/20 via-info/5 to-purple/15',
  },
  etf: {
    path: '/stocks/quote',
    symbol: 'SPY',
    placeholder: 'SPY',
    label: 'ETFs',
    blurb: 'Exchange-traded funds quoted through the stocks feed.',
    quick: ['SPY', 'QQQ', 'DIA', 'IWM', 'GLD'],
    Icon: Layers,
    poweredBy: 'from-purple/20 via-info/5 to-accent/15',
  },
};

const CLASS_TABS = [
  { to: '/markets', label: 'Stocks', key: 'stock' },
  { to: '/markets/crypto', label: 'Crypto', key: 'crypto' },
  { to: '/markets/forex', label: 'Forex', key: 'forex' },
  { to: '/markets/etf', label: 'ETFs', key: 'etf' },
];

const SYMBOL_RE = /^[A-Z0-9][A-Z0-9./=\-]{0,19}$/;

function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function fmt(value: unknown): string {
  const n = num(value);
  if (n === null) return 'N/A';
  return n.toLocaleString(undefined, { maximumFractionDigits: n >= 1000 ? 2 : 6 });
}

function clamp01(v: number): number {
  return Math.min(1, Math.max(0, v));
}

export default function MarketScanner({ assetClass }: MarketScannerProps) {
  const config = CLASS_CONFIG[assetClass] ?? CLASS_CONFIG.stock;
  const [symbol, setSymbol] = useState(config.symbol);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fetchedAt, setFetchedAt] = useState<Date | null>(null);

  const fetchData = useCallback(
    async (raw?: string) => {
      const target = (raw ?? config.symbol).trim().toUpperCase();
      if (!SYMBOL_RE.test(target)) {
        setError('Enter a valid symbol, e.g. AAPL, BTC/USDT or EURUSD.');
        return;
      }
      setSymbol(target);
      setLoading(true);
      setError(null);
      try {
        // Use the asset-class-specific route so /markets/forex and /markets/crypto
        // hit the right validator instead of always querying /stocks.
        const res = await api.get(`${config.path}/${target}`);
        setQuote(res.data);
        setFetchedAt(new Date());
      } catch (err) {
        setQuote(null);
        const detail = errorDetail(err) || 'Quote lookup failed';
        setError(detail);
        toast.error(detail);
      } finally {
        setLoading(false);
      }
    },
    [config.path, config.symbol]
  );

  useEffect(() => {
    setQuote(null);
    setError(null);
    setFetchedAt(null);
    void fetchData(config.symbol);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [assetClass]);

  // Keep the quote card live: silent refresh every 5s while the tab is visible
  // (the backend overlays the latest streaming tick on top of its quote cache).
  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.hidden) return;
      const target = symbol.trim().toUpperCase();
      if (!SYMBOL_RE.test(target)) return;
      api
        .get(`${config.path}/${target}`)
        .then((res) => {
          setQuote(res.data);
          setFetchedAt(new Date());
          setError(null);
        })
        .catch(() => undefined);
    }, 5000);
    return () => window.clearInterval(id);
  }, [symbol, config.path]);

  const price = num(quote?.price);
  const change = num(quote?.change);
  const pct = num(quote?.change_pct);
  const open = num(quote?.open);
  const high = num(quote?.high);
  const low = num(quote?.low);
  const prevClose = price !== null && change !== null ? price - change : null;
  const range = high !== null && low !== null ? high - low : null;

  // Where the current price sits inside today's low–high range (0..1).
  const rangePos =
    price !== null && high !== null && low !== null && high > low ? clamp01((price - low) / (high - low)) : null;

  const positive = change !== null ? change >= 0 : null;
  const Icon = config.Icon;
  const activeKey = assetClass === 'stocks' ? 'stock' : assetClass;

  // Radial gauge geometry
  const R = 34;
  const C = 2 * Math.PI * R;

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
            <Icon size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="eyebrow">Markets</span>
            <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">
              {config.label}
            </h2>
            <p className="mt-1 max-w-xl text-sm text-gray-400">{config.blurb}</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1 border-b border-border/70">
          {CLASS_TABS.map((tab) => {
            const active = tab.key === activeKey;
            return (
              <Link
                key={tab.key}
                to={tab.to}
                aria-current={active ? 'page' : undefined}
                className={`-mb-px border-b-2 px-3 py-2 text-[13px] font-medium transition-colors ${
                  active
                    ? 'border-accent text-gray-50'
                    : 'border-transparent text-gray-400 hover:text-gray-200'
                }`}
              >
                {tab.label}
              </Link>
            );
          })}
        </div>
      </div>

      {/* Search + quick picks */}
      <div className="holo-panel p-4">
        <form
          className="flex flex-col gap-2 sm:flex-row"
          onSubmit={(e) => {
            e.preventDefault();
            void fetchData(symbol);
          }}
        >
          <div className="flex-1">
            <Input
              value={symbol}
              onChange={(e) => setSymbol(e.target.value.toUpperCase())}
              placeholder={config.placeholder}
              aria-label="Symbol"
              icon={<Search size={15} aria-hidden="true" />}
              autoComplete="off"
              spellCheck={false}
            />
          </div>
          <Button type="submit" loading={loading} className="sm:w-32">
            <Search size={15} aria-hidden="true" /> Scan
          </Button>
        </form>
        <div className="mt-3 flex flex-wrap items-center gap-1.5">
          <span className="mr-1 font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">Quick</span>
          {config.quick.map((sym) => (
            <button
              key={sym}
              type="button"
              onClick={() => void fetchData(sym)}
              className={`rounded-md border px-2.5 py-1 font-mono text-[11px] transition-colors ${
                symbol === sym && quote?.symbol === sym
                  ? 'border-border bg-elevated text-gray-100'
                  : 'border-border/70 bg-elevated/40 text-gray-400 hover:border-border hover:text-gray-200'
              }`}
            >
              {sym}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-danger/40 bg-danger/10 px-4 py-3 text-sm text-danger"
        >
          <span>{error}</span>
          <Button type="button" variant="secondary" size="sm" onClick={() => void fetchData(symbol)}>
            <RefreshCw size={13} aria-hidden="true" /> Retry
          </Button>
        </div>
      )}

      {loading && !quote && (
        <div className="holo-panel space-y-4 p-5" aria-busy="true" aria-label="Loading quote">
          <div className="flex items-center justify-between">
            <div className="space-y-2">
              <div className="skeleton h-4 w-24 rounded" />
              <div className="skeleton h-10 w-48 rounded-lg" />
            </div>
            <div className="skeleton h-14 w-14 rounded-full" />
          </div>
          <div className="skeleton h-2 w-full rounded-full" />
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="skeleton h-16 rounded-xl" />
            ))}
          </div>
        </div>
      )}

      {!quote && !loading && !error && (
        <div className="holo-panel holo-grid-bg flex flex-col items-center justify-center gap-2 p-10 text-sm text-gray-400">
          <Radar size={22} className="text-gray-500" aria-hidden="true" />
          <span>No quote loaded yet.</span>
        </div>
      )}

      {quote && price !== null && (
        <div aria-live="polite" aria-busy={loading}>
            <div className="holo-panel relative overflow-hidden p-5 md:p-6">
              <div className="relative flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="flex h-10 w-10 items-center justify-center rounded-lg border border-border/70 bg-elevated/60 font-display text-sm font-semibold text-gray-300">
                      {(quote.symbol ?? symbol).replace(/[^A-Z0-9]/g, '').slice(0, 2) || <Icon size={18} />}
                    </span>
                    <div>
                      <div className="font-display text-lg font-semibold leading-none text-gray-50">
                        {quote.symbol ?? symbol}
                      </div>
                      <div className="mt-1 font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">
                        {config.label} · quote
                      </div>
                    </div>
                    <Badge variant={quote.live ? 'success' : 'neutral'}>
                      {quote.live ? 'Live feed' : 'Fallback'}
                    </Badge>
                    {quote.source && <Badge variant="info">{quote.source}</Badge>}
                  </div>

                  <div className="mt-5 flex flex-wrap items-end gap-x-4 gap-y-2">
                    <div className="font-mono text-4xl font-semibold leading-none tracking-tight tabular-nums text-gray-50 md:text-5xl">
                      {fmt(price)}
                    </div>
                    {change !== null && (
                      <div
                        className={`flex items-center gap-1 rounded-lg border px-2.5 py-1 font-mono text-sm font-semibold tabular-nums ${
                          positive
                            ? 'border-accent/30 bg-accent/10 text-accent'
                            : 'border-danger/30 bg-danger/10 text-danger'
                        }`}
                      >
                        {positive ? (
                          <ArrowUp size={15} aria-hidden="true" />
                        ) : (
                          <ArrowDown size={15} aria-hidden="true" />
                        )}
                        {change >= 0 ? '+' : ''}
                        {fmt(change)}
                        {pct !== null && (
                          <span className="opacity-80">
                            ({pct >= 0 ? '+' : ''}
                            {pct.toFixed(2)}%)
                          </span>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Day range gauge */}
                  {low !== null && high !== null && rangePos !== null && (
                    <div className="mt-6">
                      <div className="mb-1.5 flex items-center justify-between font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">
                        <span>Day low {fmt(low)}</span>
                        <span>Day high {fmt(high)}</span>
                      </div>
                      <div className="relative h-1.5 rounded-full bg-elevated">
                        <div
                          className="absolute inset-y-0 left-0 rounded-full bg-accent/70"
                          style={{ width: `${(rangePos * 100).toFixed(1)}%` }}
                        />
                        <div
                          className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-base bg-gray-100"
                          style={{ left: `${(rangePos * 100).toFixed(1)}%` }}
                          title={`Position in day range: ${(rangePos * 100).toFixed(0)}%`}
                        />
                      </div>
                      <div className="mt-1.5 flex justify-between font-mono text-[10px] text-gray-500">
                        <span>Position in range {(rangePos * 100).toFixed(0)}%</span>
                        <span>Range {fmt(range)}</span>
                      </div>
                    </div>
                  )}
                </div>

                {/* Radial range dial */}
                {rangePos !== null && (
                  <div className="relative mx-auto h-[120px] w-[120px] shrink-0 lg:mx-2">
                    <svg viewBox="0 0 88 88" className="h-full w-full -rotate-90" role="img" aria-label={`Price at ${(rangePos * 100).toFixed(0)}% of day range`}>
                      <circle cx="44" cy="44" r={R} fill="none" stroke="rgb(var(--color-border) / 0.55)" strokeWidth="6" />
                      <circle
                        cx="44"
                        cy="44"
                        r={R}
                        fill="none"
                        stroke="rgb(var(--color-accent))"
                        strokeWidth="6"
                        strokeLinecap="round"
                        strokeDasharray={C}
                        strokeDashoffset={C * (1 - rangePos)}
                        style={{ transition: 'stroke-dashoffset 0.7s cubic-bezier(0.22,1,0.36,1)' }}
                      />
                    </svg>
                    <div className="absolute inset-0 flex flex-col items-center justify-center">
                      <span className="font-mono text-2xl font-bold text-gray-50">
                        {(rangePos * 100).toFixed(0)}%
                      </span>
                      <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">
                        of range
                      </span>
                    </div>
                  </div>
                )}
              </div>

              {/* Stat tiles */}
              <div className="relative mt-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
                {[
                  { label: 'Open', value: fmt(open) },
                  { label: 'High', value: fmt(high), tone: 'text-accent' },
                  { label: 'Low', value: fmt(low), tone: 'text-danger' },
                  {
                    label: 'Prev close',
                    value: fmt(prevClose),
                  },
                ].map((tile) => (
                  <div
                    key={tile.label}
                    className="rounded-xl border border-border/60 bg-base/40 px-3.5 py-3 backdrop-blur transition hover:border-accent/30"
                  >
                    <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">
                      {tile.label}
                    </div>
                    <div className={`mt-1 font-mono text-lg font-semibold ${tile.tone ?? 'text-gray-100'}`}>
                      {tile.value}
                    </div>
                  </div>
                ))}
              </div>

              <div className="relative mt-4 flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">
                <span>
                  Quotes are informational, not trade advice · Values as reported by the source
                </span>
                <span className="flex items-center gap-2">
                  {fetchedAt && <span>Updated {fetchedAt.toLocaleTimeString()}</span>}
                  <button
                    type="button"
                    onClick={() => void fetchData(symbol)}
                    disabled={loading}
                    className="inline-flex items-center gap-1 rounded-lg border border-border/70 px-2 py-1 text-gray-300 transition hover:border-accent/40 hover:text-accent disabled:opacity-50"
                    aria-label="Refresh quote"
                  >
                    <RefreshCw size={11} className={loading ? 'animate-spin' : ''} aria-hidden="true" /> Refresh
                  </button>
                </span>
              </div>
            </div>
        </div>
      )}
    </div>
  );
}
