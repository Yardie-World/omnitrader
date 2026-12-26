import { useMemo, useState } from 'react';
import { Activity, Radar, TrendingDown, TrendingUp, Minus } from 'lucide-react';
import { api } from '../../lib/api';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Input } from '../ui/Input';
import { errorDetail } from '../../hooks/useLLMProviders';
import toast from 'react-hot-toast';

const DEFAULT_UNIVERSE = 'AAPL,MSFT,NVDA,TSLA,SPY,BTC/USDT,ETH/USDT,EURUSD,XAUUSD';

interface MacroCoverage {
  usable_instruments?: number;
  universe?: number;
  usable_groups?: number;
  groups_total?: number;
}

interface MacroResearch {
  available?: boolean;
  status?: string;
  regime?: string;
  regime_score?: number;
  bias?: number;
  bias_confidence?: number;
  bias_profile?: string;
  drivers?: string[];
  coverage?: MacroCoverage;
  insufficient_reason?: string | null;
}

interface Row {
  symbol: string;
  action?: string;
  confidence?: number;
  score?: number;
  price?: number;
  components?: Record<string, number>;
  macro_research?: MacroResearch;
  macro_score?: number;
  macro_delta?: number;
  macro_applied?: boolean;
  macro_weight?: number;
  error?: string;
}

function actionVariant(action?: string) {
  if (action === 'BUY') return 'success';
  if (action === 'SELL') return 'danger';
  return 'neutral';
}

function regimeVariant(regime?: string): 'success' | 'danger' | 'neutral' {
  if (regime === 'risk_on') return 'success';
  if (regime === 'risk_off') return 'danger';
  return 'neutral';
}

function regimeLabel(regime?: string) {
  return (regime || 'unknown').replace(/_/g, ' ').toUpperCase();
}

function macroTooltip(macro?: MacroResearch): string | undefined {
  if (!macro) return undefined;
  const lines: string[] = [];
  if (!macro.available && macro.insufficient_reason) lines.push(`Insufficient: ${macro.insufficient_reason}`);
  if (macro.bias_profile) lines.push(`Bias profile: ${macro.bias_profile}`);
  if (macro.drivers && macro.drivers.length > 0) lines.push(...macro.drivers);
  return lines.length > 0 ? lines.join('\n') : undefined;
}

function MacroCell({ macro }: { macro?: MacroResearch }) {
  if (!macro) return <span className="text-gray-500">—</span>;
  const cov = macro.coverage;
  const covText =
    typeof cov?.usable_instruments === 'number' && typeof cov?.universe === 'number'
      ? `${cov.usable_instruments}/${cov.universe}`
      : '—';
  if (!macro.available) {
    return (
      <div className="space-y-1" title={macroTooltip(macro)}>
        <Badge variant="warning">N/A</Badge>
        <div className="font-mono text-[10px] text-gray-500">coverage {covText}</div>
      </div>
    );
  }
  const bias = macro.bias ?? 0;
  const biasConf =
    typeof macro.bias_confidence === 'number' ? ` · conf ${(macro.bias_confidence * 100).toFixed(0)}%` : '';
  return (
    <div className="space-y-1" title={macroTooltip(macro)}>
      <Badge variant={regimeVariant(macro.regime)}>{regimeLabel(macro.regime)}</Badge>
      <div className="font-mono text-[10px] text-gray-400">
        bias {bias >= 0 ? '+' : ''}
        {bias.toFixed(2)}
        {biasConf} · cov {covText}
      </div>
    </div>
  );
}

export default function SignalScanner() {
  const [symbols, setSymbols] = useState(DEFAULT_UNIVERSE);
  const [rows, setRows] = useState<Row[]>([]);
  const [loading, setLoading] = useState(false);

  const scan = async () => {
    if (!symbols.trim()) {
      toast.error('Enter at least one symbol (comma separated).');
      return;
    }
    setLoading(true);
    try {
      const res = await api.get(`/signals/scan?symbols=${encodeURIComponent(symbols.trim())}`);
      const results: Record<string, Row> = res.data.results || {};
      const ordered = Object.values(results).sort(
        (a, b) => (b.confidence ?? 0) - (a.confidence ?? 0)
      );
      setRows(ordered);
      if (ordered.length === 0) toast.error('No valid symbols in the universe.');
    } catch (err) {
      toast.error(errorDetail(err) || 'Scan failed');
    } finally {
      setLoading(false);
    }
  };

  const summary = useMemo(() => {
    const buys = rows.filter((r) => !r.error && r.action === 'BUY').length;
    const sells = rows.filter((r) => !r.error && r.action === 'SELL').length;
    const holds = rows.filter((r) => !r.error && r.action !== 'BUY' && r.action !== 'SELL').length;
    const confs = rows
      .map((r) => r.confidence)
      .filter((c): c is number => typeof c === 'number' && Number.isFinite(c));
    const avg = confs.length ? confs.reduce((a, b) => a + b, 0) / confs.length : null;
    return { buys, sells, holds, avg };
  }, [rows]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
            <Radar size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="eyebrow">Signals</span>
            <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">Signal scanner</h2>
            <p className="mt-1 max-w-2xl text-sm text-gray-400">
              Volatility-scaled ensemble signals with a macro overlay across your universe.
            </p>
          </div>
        </div>
      </div>

      <div className="holo-panel p-4">
        <form
          className="flex flex-col gap-2 md:flex-row md:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            void scan();
          }}
        >
          <div className="flex-1">
            <Input
              label="Universe (comma separated)"
              value={symbols}
              onChange={(e) => setSymbols(e.target.value)}
              placeholder="AAPL,MSFT,BTC/USDT,EURUSD"
              icon={<Activity size={15} aria-hidden="true" />}
            />
          </div>
          <Button type="submit" loading={loading} className="md:w-40">
            <Radar size={15} aria-hidden="true" /> Scan
          </Button>
        </form>
        {rows.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="holo-chip">
              <TrendingUp size={12} className="text-accent" aria-hidden="true" /> {summary.buys} buy
            </span>
            <span className="holo-chip">
              <TrendingDown size={12} className="text-danger" aria-hidden="true" /> {summary.sells} sell
            </span>
            <span className="holo-chip">
              <Minus size={12} className="text-gray-400" aria-hidden="true" /> {summary.holds} hold
            </span>
            {summary.avg !== null && (
              <span className="holo-chip">
                avg confidence {(summary.avg * 100).toFixed(0)}%
              </span>
            )}
          </div>
        )}
      </div>

      <Card title="Ensemble Signals" right={<Badge variant="info">{rows.length} instruments</Badge>}>
        <div className="overflow-x-auto">
          <table className="table-holo w-full text-sm">
            <thead>
              <tr>
                <th className="p-2 text-left font-semibold">Symbol</th>
                <th className="p-2 text-left font-semibold">Action</th>
                <th className="p-2 text-right font-semibold">Confidence</th>
                <th className="p-2 text-right font-semibold">Score</th>
                <th className="p-2 text-right font-semibold">Price</th>
                <th className="p-2 text-left font-semibold">Macro</th>
                <th className="p-2 text-left font-semibold">Components</th>
              </tr>
            </thead>
            <tbody className="font-mono">
              {rows.length === 0 && (
                <tr>
                  <td colSpan={7} className="p-8 text-center text-gray-500">
                    <div className="holo-grid-bg mx-auto flex max-w-md flex-col items-center gap-2 rounded-xl border border-dashed border-border/70 px-4 py-6 font-sans">
                      <Radar size={22} className="text-gray-500" aria-hidden="true" />
                      <span className="text-sm">Run a scan to see live ensemble signals.</span>
                    </div>
                  </td>
                </tr>
              )}
              {rows.map((r) => {
                const conf = typeof r.confidence === 'number' && Number.isFinite(r.confidence) ? r.confidence : null;
                return (
                  <tr key={r.symbol} className="data-row">
                    <td className="p-2.5 font-sans font-semibold text-gray-100">{r.symbol}</td>
                    <td className="p-2.5">
                      {r.error ? (
                        <Badge variant="warning">n/a</Badge>
                      ) : (
                        <Badge variant={actionVariant(r.action)}>{r.action}</Badge>
                      )}
                    </td>
                    <td className="p-2.5 text-right">
                      <div className="flex items-center justify-end gap-2">
                        <span className="tabular-nums">{conf !== null ? `${(conf * 100).toFixed(0)}%` : '—'}</span>
                        <span className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-border/60 sm:block">
                          <span
                            className="block h-full rounded-full bg-accent"
                            style={{ width: `${conf !== null ? Math.min(100, Math.max(0, conf * 100)) : 0}%` }}
                          />
                        </span>
                      </div>
                    </td>
                    <td className={`p-2.5 text-right tabular-nums ${(r.score ?? 0) >= 0 ? 'text-accent' : 'text-danger'}`}>
                      {typeof r.score === 'number' ? r.score.toFixed(3) : '—'}
                    </td>
                    <td className="p-2.5 text-right tabular-nums text-gray-200">
                      {typeof r.price === 'number' ? r.price.toLocaleString() : '—'}
                    </td>
                    <td className="p-2.5 font-sans">
                      <MacroCell macro={r.macro_research} />
                    </td>
                    <td className="p-2.5">
                      {r.components ? (
                        <div className="flex max-w-md flex-wrap gap-1">
                          {Object.entries(r.components)
                            .filter(([, v]) => typeof v === 'number')
                            .map(([k, v]) => (
                              <span
                                key={k}
                                className="rounded-md border border-border/60 bg-base/40 px-1.5 py-0.5 text-[10px] text-gray-400"
                              >
                                {k.slice(0, 4)}{' '}
                                <span className={(v as number) >= 0 ? 'text-accent' : 'text-danger'}>
                                  {(v as number).toFixed(2)}
                                </span>
                              </span>
                            ))}
                        </div>
                      ) : (
                        <span className="text-gray-500">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>
      <p className="text-xs text-gray-500">
        Signals are risk-controlled and volatility-scaled. Confidence is a calibration of
        component agreement — trade only high-confidence BUY/SELL actions. Informational only, not advice.
      </p>
    </div>
  );
}
