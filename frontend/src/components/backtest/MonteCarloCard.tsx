import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import type { DeflatedSharpe, MonteCarloResult } from '../../types/backtest';

const PERCENTILES = ['p1', 'p5', 'p25', 'p50', 'p75', 'p95', 'p99'] as const;

function fmtSignedPct(value: number | undefined | null, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}%`;
}

function fmtMoney(value: number | undefined | null): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `$${value.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
}

function fmtNum(value: number | undefined | null, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return value.toFixed(digits);
}

function Tile({ label, value, tone = 'text-gray-100' }: { label: string; value: string; tone?: string }) {
  return (
    <div className="rounded-lg border border-border/60 bg-base/30 px-3 py-2">
      <div className="font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">{label}</div>
      <div className={`mt-1 font-mono text-sm font-semibold tabular-nums ${tone}`}>{value}</div>
    </div>
  );
}

/**
 * Bootstrap dispersion of the strategy's periodic net returns. Shows the
 * distribution of simulated outcomes — explicitly not a forecast.
 */
export default function MonteCarloCard({ mc }: { mc?: MonteCarloResult | null }) {
  if (!mc) return null;
  if (!mc.available) {
    return (
      <Card title="Monte Carlo robustness">
        <p className="text-xs text-gray-500">{mc.reason || 'Not enough return observations for a bootstrap.'}</p>
      </Card>
    );
  }

  const ret = mc.total_return_pct ?? {};
  const eq = mc.final_equity ?? {};
  const dd = mc.max_drawdown_pct;
  const ddLimit = mc.dd_limit_pct ?? 20;
  const breach = mc.prob_dd_breach_pct ?? 0;
  const hist = (mc.histogram?.centers ?? []).map((center, i) => ({
    center,
    count: mc.histogram?.counts?.[i] ?? 0,
  }));
  const probProfit = mc.prob_profit_pct ?? 0;

  return (
    <Card
      title="Monte Carlo robustness"
      right={
        <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
          {mc.paths ?? '—'} paths · seed {mc.seed ?? '—'} · {mc.horizon_bars ?? '—'} bars
        </span>
      }
    >
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
        <Tile
          label="Prob. profit"
          value={fmtSignedPct(probProfit, 1).replace('+', '')}
          tone={probProfit >= 55 ? 'text-accent' : probProfit < 45 ? 'text-danger' : 'text-gray-100'}
        />
        <Tile
          label={`Prob. DD > ${ddLimit}%`}
          value={`${breach.toFixed(1)}%`}
          tone={breach >= 25 ? 'text-danger' : breach >= 10 ? 'text-warning' : 'text-gray-100'}
        />
        <Tile label="Median return" value={fmtSignedPct(ret.p50)} tone={(ret.p50 ?? 0) >= 0 ? 'text-accent' : 'text-danger'} />
        <Tile label="5th percentile" value={fmtSignedPct(ret.p5)} tone={(ret.p5 ?? 0) >= 0 ? 'text-gray-100' : 'text-danger'} />
        <Tile label="95th percentile" value={fmtSignedPct(ret.p95)} tone={(ret.p95 ?? 0) >= 0 ? 'text-accent' : 'text-gray-100'} />
        <Tile label="Median max drawdown" value={fmtSignedPct(dd?.p50)} tone="text-danger" />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-5">
        <div className="h-52 lg:col-span-3">
          {hist.length > 0 ? (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={hist} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
                <XAxis
                  dataKey="center"
                  stroke="var(--chart-axis)"
                  fontSize={10}
                  tickLine={false}
                  axisLine={{ stroke: 'var(--chart-grid)' }}
                  tickFormatter={(v) => `${Number(v).toFixed(0)}%`}
                />
                <YAxis stroke="var(--chart-axis)" fontSize={10} tickLine={false} axisLine={false} width={36} />
                <Tooltip
                  cursor={{ fill: 'rgb(var(--color-elevated) / 0.4)' }}
                  contentStyle={{
                    background: 'rgb(var(--color-elevated) / 0.95)',
                    border: '1px solid rgb(var(--color-border))',
                    color: 'rgb(var(--gray-100))',
                    borderRadius: '12px',
                    fontFamily: 'JetBrains Mono, monospace',
                    fontSize: 12,
                  }}
                  labelFormatter={(label) => `Total return ${Number(label).toFixed(2)}%`}
                  formatter={(value) => [Number(value).toLocaleString(), 'Simulated paths']}
                />
                <Bar dataKey="count" name="Paths" fill="rgb(var(--color-accent) / 0.65)" radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          ) : (
            <div className="flex h-full items-center justify-center text-xs text-gray-500">No histogram data.</div>
          )}
        </div>

        <div className="overflow-x-auto lg:col-span-2">
          <table className="table-holo w-full text-xs font-mono">
            <caption className="sr-only">Bootstrapped percentiles of total return and final equity</caption>
            <thead>
              <tr>
                <th scope="col" className="p-2 text-left font-semibold">
                  Percentile
                </th>
                <th scope="col" className="p-2 text-right font-semibold">
                  Total return
                </th>
                <th scope="col" className="p-2 text-right font-semibold">
                  Final equity
                </th>
              </tr>
            </thead>
            <tbody>
              {PERCENTILES.map((key) => (
                <tr key={key} className="data-row">
                  <td className="p-2 text-gray-400">{key.toUpperCase()}</td>
                  <td
                    className={`p-2 text-right tabular-nums ${
                      (ret[key] ?? 0) >= 0 ? 'text-gray-100' : 'text-danger'
                    }`}
                  >
                    {fmtSignedPct(ret[key])}
                  </td>
                  <td className="p-2 text-right tabular-nums text-gray-300">{fmtMoney(eq[key])}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="mt-3 space-y-1 text-[11px] leading-relaxed text-gray-500">
        {dd && (
          <p>
            Simulated max drawdown across paths: median{' '}
            <span className="font-mono text-gray-300">{fmtSignedPct(dd.p50)}</span>, 5th-percentile tail{' '}
            <span className="font-mono text-gray-300">{fmtSignedPct(dd.p5)}</span>, worst{' '}
            <span className="font-mono text-danger">{fmtSignedPct(dd.worst)}</span>.
          </p>
        )}
        <p>
          {mc.note || 'Bootstrap dispersion of historical net returns; not a forecast.'}
          {mc.method ? ` Method: ${mc.method}.` : ''}
        </p>
      </div>
    </Card>
  );
}

/** Bailey & López de Prado (2014) Deflated Sharpe Ratio for the holdout. */
export function DeflatedSharpeCard({ ds }: { ds?: DeflatedSharpe | null }) {
  if (!ds) return null;
  if (!ds.available) {
    return (
      <Card title="Deflated Sharpe ratio">
        <p className="text-xs text-gray-500">{ds.reason || 'Not available for this sample.'}</p>
      </Card>
    );
  }
  const prob = typeof ds.probability === 'number' ? ds.probability : 0;
  const pct = Math.max(0, Math.min(100, prob * 100));
  const strong = prob >= 0.9;
  return (
    <Card
      title="Deflated Sharpe ratio"
      right={
        <Badge variant={strong ? 'success' : 'warning'}>
          {strong ? 'Above 90% threshold' : 'Below 90% threshold'}
        </Badge>
      }
    >
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">
            Probability the true Sharpe exceeds the selection-adjusted null
          </div>
          <div className={`mt-1 font-mono text-3xl font-bold leading-none ${strong ? 'text-accent' : 'text-warning'}`}>
            {pct.toFixed(1)}%
          </div>
        </div>
        <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
          {ds.method || 'Bailey & López de Prado (2014)'}
        </span>
      </div>
      <div className="progress-track mt-3" role="presentation">
        <div className="progress-fill" style={{ width: `${pct}%` }} />
      </div>
      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Tile label="Holdout Sharpe (ann.)" value={fmtNum(ds.sharpe_annual)} />
        <Tile label="Expected max by chance" value={fmtNum(ds.expected_max_sharpe_annual)} />
        <Tile label="Trials deflated for" value={String(ds.n_trials ?? '—')} />
        <Tile label="Observations" value={String(ds.observations ?? '—')} />
      </div>
      <p className="mt-3 text-[11px] leading-relaxed text-gray-500">
        Adjusts the holdout Sharpe for {ds.n_trials ?? '—'} parameter combinations tried, skew ({fmtNum(ds.skew)}) and
        kurtosis ({fmtNum(ds.kurtosis)}). A low probability means the result is indistinguishable from luck after
        accounting for the search. 90% is a convention, not a guarantee.
      </p>
    </Card>
  );
}
