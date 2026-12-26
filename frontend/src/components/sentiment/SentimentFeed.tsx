import { useState, useEffect, useMemo } from 'react';
import { api } from '../../lib/api';
import { Send, TrendingUp, TrendingDown, Minus, RefreshCw, BrainCircuit } from 'lucide-react';
import { Input } from '../ui/Input';
import { Button } from '../ui/Button';
import { Badge } from '../ui/Badge';
import { errorDetail } from '../../hooks/useLLMProviders';
import toast from 'react-hot-toast';

const ASSET_RE = /^[A-Z0-9][A-Z0-9./=\-]{0,31}$/;

interface SentimentRow {
  text?: string;
  label?: string;
  score?: number;
  compound?: number;
  timestamp?: string | null;
}

function fmtScore(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(3) : '—';
}

export default function SentimentFeed() {
  const [asset, setAsset] = useState('AAPL');
  const [text, setText] = useState('');
  const [results, setResults] = useState<SentimentRow[]>([]);
  const [analyzing, setAnalyzing] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const cleanAsset = asset.trim().toUpperCase();
  const assetValid = ASSET_RE.test(cleanAsset);

  const analyze = async () => {
    if (!text.trim()) {
      toast.error('Enter a headline or text to analyze.');
      return;
    }
    if (!assetValid) {
      toast.error('Asset must be a symbol (e.g. AAPL, BTC/USDT, EURUSD) or GENERAL.');
      return;
    }
    setAnalyzing(true);
    try {
      const res = await api.post('/sentiment/analyze', { asset: cleanAsset, text: text.trim() });
      // Functional update avoids a stale `results` closure overwriting history.
      setResults((prev) => [res.data, ...prev.slice(0, 19)]);
      setText('');
    } catch (err) {
      toast.error(errorDetail(err) || 'Sentiment analysis failed');
    } finally {
      setAnalyzing(false);
    }
  };

  useEffect(() => {
    if (!assetValid) {
      setResults([]);
      setHistoryError('Enter a valid symbol to load its saved sentiment history.');
      return;
    }
    // Guard against out-of-order responses while the asset changes quickly.
    let alive = true;
    setHistoryLoading(true);
    setHistoryError(null);
    api.get(`/sentiment/history/${encodeURIComponent(cleanAsset)}`)
      .then((r) => {
        if (alive) setResults(Array.isArray(r.data) ? r.data : []);
      })
      .catch((err) => {
        if (!alive) return;
        setResults([]);
        setHistoryError(errorDetail(err) || 'Could not load sentiment history.');
      })
      .finally(() => {
        if (alive) setHistoryLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [cleanAsset, assetValid, reloadKey]);

  const latest = results[0];
  const latestCompound =
    typeof latest?.compound === 'number' && Number.isFinite(latest.compound) ? latest.compound : null;
  const gaugePos = latestCompound !== null ? ((Math.max(-1, Math.min(1, latestCompound)) + 1) / 2) * 100 : null;

  const counts = useMemo(() => {
    let pos = 0;
    let neg = 0;
    let neu = 0;
    for (const r of results) {
      if (r.label === 'Positive') pos += 1;
      else if (r.label === 'Negative') neg += 1;
      else neu += 1;
    }
    return { pos, neg, neu };
  }, [results]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
            <BrainCircuit size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="eyebrow">Sentiment</span>
            <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">Sentiment analysis</h2>
            <p className="mt-1 max-w-2xl text-sm text-gray-400">
              Score headlines and text for {cleanAsset || 'an asset'}. Scores are model output, not trade advice.
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          loading={historyLoading}
          onClick={() => setReloadKey((k) => k + 1)}
          disabled={!assetValid}
        >
          <RefreshCw size={13} aria-hidden="true" /> Refresh history
        </Button>
      </div>

      {/* Input console */}
      <form
        className="holo-panel flex flex-col gap-3 p-4 sm:flex-row sm:items-center"
        onSubmit={(e) => {
          e.preventDefault();
          void analyze();
        }}
      >
        <div className="sm:w-44">
          <Input
            value={asset}
            onChange={(e) => setAsset(e.target.value.toUpperCase())}
            placeholder="Asset (e.g. AAPL)"
            aria-label="Asset symbol"
          />
        </div>
        <div className="flex-1">
          <Input
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Enter news headline or text..."
            aria-label="Text to analyze"
            maxLength={5000}
          />
        </div>
        <Button type="submit" loading={analyzing}>
          <Send size={15} aria-hidden="true" /> Analyze
        </Button>
      </form>

      {/* Latest-signal gauge + distribution */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="holo-panel relative overflow-hidden p-4 lg:col-span-2">
          <div className="flex items-center justify-between gap-2">
            <h3 className="panel-title !mb-0 text-[11px] font-semibold uppercase tracking-[0.18em] text-gray-400">
              Latest signal · {cleanAsset || '—'}
            </h3>
            {latest?.label && (
              <Badge
                variant={
                  latest.label === 'Positive' ? 'success' : latest.label === 'Negative' ? 'danger' : 'neutral'
                }
              >
                {latest.label}
              </Badge>
            )}
          </div>
          {latestCompound !== null ? (
            <div className="mt-4">
              <div className="flex items-end justify-between">
                <span className="font-mono text-3xl font-bold leading-none text-gray-50">
                  {latestCompound >= 0 ? '+' : ''}
                  {latestCompound.toFixed(3)}
                </span>
                <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">
                  compound score · −1 to +1
                </span>
              </div>
              <div className="relative mt-4 h-1.5 rounded-full bg-elevated">
                <div
                  className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-base bg-gray-100"
                  style={{ left: `${gaugePos?.toFixed(1)}%` }}
                />
              </div>
              <div className="mt-1.5 flex justify-between font-mono text-[10px] uppercase tracking-wider text-gray-500">
                <span>Bearish</span>
                <span>Neutral</span>
                <span>Bullish</span>
              </div>
              {latest?.text && (
                <p className="mt-3 line-clamp-2 text-xs text-gray-400" title={latest.text}>
                  “{latest.text}”
                </p>
              )}
            </div>
          ) : (
            <div className="holo-grid-bg mt-3 flex h-[92px] items-center justify-center rounded-xl border border-dashed border-border/70 text-sm text-gray-500">
              Analyze a headline for {assetValid ? cleanAsset : 'a valid asset'} to see its compound score here.
            </div>
          )}
        </div>

        <div className="holo-panel p-4">
          <h3 className="panel-title text-[11px] font-semibold uppercase tracking-[0.18em] text-gray-400">
            Saved distribution
          </h3>
          <div className="mt-1 space-y-3">
            {[
              { label: 'Positive', count: counts.pos, bar: 'bg-accent', tone: 'text-accent' },
              { label: 'Neutral', count: counts.neu, bar: 'bg-gray-500', tone: 'text-gray-300' },
              { label: 'Negative', count: counts.neg, bar: 'bg-danger', tone: 'text-danger' },
            ].map((row) => {
              const total = results.length || 1;
              return (
                <div key={row.label}>
                  <div className="mb-1 flex justify-between font-mono text-[11px]">
                    <span className="text-gray-400">{row.label}</span>
                    <span className={row.tone}>{row.count}</span>
                  </div>
                  <div className="progress-track">
                    <div
                      className={`h-full rounded-full ${row.bar}`}
                      style={{ width: `${Math.round((row.count / total) * 100)}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
          <div className="mt-4 font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">
            {results.length} saved {results.length === 1 ? 'analysis' : 'analyses'}
          </div>
        </div>
      </div>

      {historyError && assetValid && (
        <p role="alert" className="text-xs text-danger">
          {historyError}
        </p>
      )}

      <div className="space-y-2 max-h-[30rem] overflow-y-auto pr-1" aria-busy={historyLoading}>
        {historyLoading && results.length === 0 && (
          <div className="space-y-2">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="holo-panel h-16 animate-pulse p-3" />
            ))}
          </div>
        )}
        {!historyLoading && !historyError && results.length === 0 && (
          <div className="holo-panel holo-grid-bg flex flex-col items-center gap-2 py-10 text-center text-sm text-gray-500">
            <BrainCircuit size={22} className="text-gray-500" aria-hidden="true" />
            No saved sentiment for {assetValid ? cleanAsset : 'this asset'} yet — analyze a headline above.
          </div>
        )}
        {results.map((r, i) => {
          const compound = typeof r.compound === 'number' && Number.isFinite(r.compound) ? r.compound : 0;
          return (
            <div
              key={`${r.timestamp ?? 'new'}-${i}`}
              className="holo-panel flex items-center gap-3 p-3 transition hover:border-accent/40"
            >
              <div
                className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border ${
                  r.label === 'Positive'
                    ? 'border-accent/30 bg-accent/10 text-accent'
                    : r.label === 'Negative'
                      ? 'border-danger/30 bg-danger/10 text-danger'
                      : 'border-border/70 bg-elevated/50 text-gray-400'
                }`}
              >
                {r.label === 'Positive' ? (
                  <TrendingUp size={16} aria-hidden="true" />
                ) : r.label === 'Negative' ? (
                  <TrendingDown size={16} aria-hidden="true" />
                ) : (
                  <Minus size={16} aria-hidden="true" />
                )}
              </div>
              <div className="min-w-0 flex-1">
                <div className="truncate text-sm text-gray-100" title={r.text}>
                  {r.text}
                </div>
                <div className="mt-0.5 font-mono text-[10px] text-gray-500">
                  {r.label ?? 'Neutral'} · score {fmtScore(r.score)} · compound {fmtScore(r.compound)}
                  {r.timestamp ? ` · ${new Date(r.timestamp).toLocaleString()}` : ''}
                </div>
              </div>
              <Badge variant={compound > 0.2 ? 'success' : compound < -0.2 ? 'danger' : 'neutral'}>
                {compound > 0.2 ? 'Bullish' : compound < -0.2 ? 'Bearish' : 'Neutral'}
              </Badge>
            </div>
          );
        })}
      </div>
    </div>
  );
}
