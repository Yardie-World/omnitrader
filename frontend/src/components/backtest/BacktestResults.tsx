import { Activity, FlaskConical, ShieldAlert, TriangleAlert } from 'lucide-react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Badge } from '../ui/Badge';
import { Card } from '../ui/Card';
import SeriesChart from '../fx/SeriesChart';
import type { SeriesScene3DProps } from '../fx/SeriesScene3D';
import type {
  BacktestResult,
  EquityPoint,
  MonthlyReturnRow,
  RiskEvent,
  TradeRecord,
} from '../../types/backtest';
import MonthlyReturnsHeatmap from './MonthlyReturnsHeatmap';
import MonteCarloCard, { DeflatedSharpeCard } from './MonteCarloCard';
import TradeLedger from './TradeLedger';

const fmtEquity = (v: number) => `$${v.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
const fmtEquityAxis = (v: number) => (Math.abs(v) >= 1000 ? `$${(v / 1000).toFixed(1)}k` : `$${Math.round(v)}`);

const finiteOrNull = (v: unknown): number | null => {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

const fmtPct = (v: any) => (typeof v === 'number' && Number.isFinite(v) ? `${v >= 0 ? '+' : ''}${v.toFixed(2)}%` : '—');
const fmtPlainPct = (v: any) => (typeof v === 'number' && Number.isFinite(v) ? `${v.toFixed(2)}%` : '—');
const fmtNum = (v: any, d = 2) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(d) : '—');
const fmtMoney = (v: any) =>
  typeof v === 'number' && Number.isFinite(v)
    ? `$${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}`
    : '—';

const TOOLTIP_STYLE = {
  background: 'rgb(var(--color-elevated) / 0.95)',
  border: '1px solid rgb(var(--color-border))',
  color: 'rgb(var(--gray-100))',
  borderRadius: '12px',
  fontFamily: 'JetBrains Mono, monospace',
  fontSize: 12,
};

function Stat({
  label,
  value,
  tone = '',
  accent = false,
}: {
  label: string;
  value: string;
  tone?: string;
  accent?: boolean;
}) {
  return (
    <div
      className={`holo-panel relative overflow-hidden p-4 ${
        accent ? 'shadow-[0_0_34px_-16px_rgb(var(--color-accent)/0.9)]' : ''
      }`}
    >
      <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">{label}</div>
      <div className={`mt-1.5 font-mono text-2xl font-bold leading-none ${tone || 'text-gray-50'}`}>{value}</div>
    </div>
  );
}

function MiniStat({ label, value, tone = 'text-gray-100' }: { label: string; value: string; tone?: string }) {
  return (
    <div className="rounded-lg border border-border/60 bg-base/30 px-3 py-2">
      <div className="font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">{label}</div>
      <div className={`mt-1 font-mono text-sm font-semibold tabular-nums ${tone}`}>{value}</div>
    </div>
  );
}

const SIZING_LABELS: Record<string, string> = {
  signal: 'signal weight',
  fixed_fraction: 'fixed fraction',
  vol_target: 'volatility target',
  risk_per_trade: 'risk per trade',
  kelly: 'fractional Kelly',
};

function configChips(cfg: Record<string, any>): string[] {
  const chips: string[] = [];
  chips.push(`fee ${cfg.fee_bps} bps`, `slippage ${cfg.slippage_bps} bps`);
  if (Number(cfg.spread_bps) > 0) chips.push(`half-spread ${cfg.spread_bps} bps`);
  if (Number(cfg.impact_coef) > 0) chips.push(`impact coef ${cfg.impact_coef}`);
  if (Number(cfg.max_participation_pct) > 0) chips.push(`max participation ${cfg.max_participation_pct}% of bar volume`);
  const sizing = String(cfg.sizing ?? 'fixed_fraction');
  let sizingText = SIZING_LABELS[sizing] ?? sizing;
  if (sizing === 'fixed_fraction') sizingText += ` ${cfg.fixed_fraction_pct}%`;
  else if (sizing === 'vol_target') sizingText += ` ${cfg.vol_target_pct}%`;
  else if (sizing === 'risk_per_trade') sizingText += ` ${cfg.risk_per_trade_pct}%`;
  else if (sizing === 'kelly') sizingText += ` ${cfg.kelly_fraction} (${cfg.kelly_lookback} bars)`;
  chips.push(`sizing ${sizingText}`, `max position ${cfg.max_position_pct}%`);
  if (Number(cfg.stop_loss_pct) > 0) chips.push(`stop-loss ${cfg.stop_loss_pct}%`);
  if (Number(cfg.trailing_stop_pct) > 0) chips.push(`trailing stop ${cfg.trailing_stop_pct}%`);
  if (Number(cfg.take_profit_pct) > 0) chips.push(`take-profit ${cfg.take_profit_pct}%`);
  if (Number(cfg.time_stop_bars) > 0) chips.push(`time stop ${cfg.time_stop_bars} bars`);
  if (Number(cfg.max_drawdown_pct) > 0) {
    chips.push(`drawdown halt ${cfg.max_drawdown_pct}% (pause ${cfg.dd_pause_bars} bars)`);
  }
  if (Number(cfg.cooldown_bars) > 0) chips.push(`cooldown ${cfg.cooldown_bars} bars`);
  chips.push(cfg.long_only ? 'long only' : 'long & short');
  return chips;
}

const MODE_LABELS: Record<string, string> = {
  advanced: 'Event-driven backtest',
  holdout: 'Holdout evaluation',
  walk_forward: 'Walk-forward OOS',
};

interface BacktestResultsProps {
  result: BacktestResult | null;
}

export default function BacktestResults({ result }: BacktestResultsProps) {
  if (!result) {
    return (
      <Card>
        <div className="holo-grid-bg flex flex-col items-center gap-2 rounded-xl border border-dashed border-border/70 py-10 text-center text-sm text-gray-400">
          <FlaskConical size={22} className="text-gray-500" aria-hidden="true" />
          No results yet — run a simulation, a Strategy Lab ruleset, or an optimization.
        </div>
      </Card>
    );
  }
  if (result.error) {
    return (
      <Card>
        <div role="alert" className="text-danger">
          {String(result.error)}
        </div>
      </Card>
    );
  }

  const metrics = result.metrics && typeof result.metrics === 'object' ? result.metrics : null;
  // Advanced results carry every statistic both at the top level and under
  // `metrics`; legacy walk-forward results only have them at the top level.
  const m: Record<string, any> = metrics ? { ...result, ...metrics } : result;
  const isWF = result.mode === 'walk_forward';
  const isHoldout = result.mode === 'holdout';
  const isAdvanced = result.mode === 'advanced';
  const isEvent = isAdvanced || isHoldout;

  const totalReturn = m.total_return_pct ?? m.oos_return_pct;
  const sharpe = m.oos_sharpe ?? m.sharpe;
  const equityRows: EquityPoint[] = Array.isArray(result.equity_curve) ? result.equity_curve : [];
  const hasBenchmark = equityRows.some((d) => finiteOrNull(d?.benchmark) !== null);
  const ddRows = equityRows.filter((d) => finiteOrNull(d?.drawdown_pct) !== null);
  const hasRolling = equityRows.some((d) => finiteOrNull(d?.rolling_sharpe_63) !== null);
  const trades: TradeRecord[] = Array.isArray(result.trade_log) ? result.trade_log : [];
  const monthly: MonthlyReturnRow[] = Array.isArray(result.monthly_returns) ? result.monthly_returns : [];
  const riskEvents: RiskEvent[] = Array.isArray(result.risk_events) ? result.risk_events : [];
  const config: Record<string, any> | null = result.config && typeof result.config === 'object' ? result.config : null;
  const costs: Record<string, any> | null = result.costs && typeof result.costs === 'object' ? result.costs : null;
  const warnings: string[] = Array.isArray(result.warnings) ? result.warnings.map(String) : [];
  const openPosition = result.open_position && typeof result.open_position === 'object' ? result.open_position : null;

  const equitySpec: SeriesScene3DProps = {
    labels: equityRows.map((d) => String(d?.date ?? '')),
    series: [
      {
        key: 'equity',
        name: 'Strategy',
        color: 'var(--color-accent)',
        kind: 'area',
        values: equityRows.map((d) => finiteOrNull(d?.equity)),
      },
      ...(hasBenchmark
        ? [
            {
              key: 'benchmark',
              name: 'Buy & Hold',
              color: 'var(--color-info)',
              kind: 'line' as const,
              values: equityRows.map((d) => finiteOrNull(d?.benchmark)),
            },
          ]
        : []),
    ],
    valueFormat: fmtEquity,
    axisFormat: fmtEquityAxis,
    ariaLabel: `${isWF ? 'Out-of-sample equity curve' : isHoldout ? 'Holdout equity curve' : 'Equity curve'} in 3D — ${equityRows.length} points${hasBenchmark ? ', strategy versus buy and hold benchmark' : ''}`,
  };

  const modeLabel = MODE_LABELS[String(result.mode)] ?? (result.mode === 'holdout' ? 'Holdout evaluation' : 'Vectorized backtest');
  const extraStats: Array<{ label: string; value: string; tone?: string }> = [
    { label: 'Profit factor', value: fmtNum(m.profit_factor) },
    { label: 'Volatility (ann.)', value: fmtPlainPct(m.volatility_pct) },
    { label: 'Exposure', value: fmtPlainPct(m.exposure_pct) },
    { label: 'Final equity', value: fmtMoney(m.final_equity) },
    {
      label: 'Benchmark',
      value: fmtPct(m.benchmark_return_pct),
      tone: (m.benchmark_return_pct ?? 0) >= 0 ? 'text-accent' : 'text-danger',
    },
    {
      label: 'Excess vs benchmark',
      value: fmtPct(m.excess_return_pct),
      tone: (m.excess_return_pct ?? 0) >= 0 ? 'text-accent' : 'text-danger',
    },
    {
      label: 'Alpha (ann.)',
      value: fmtPct(m.alpha_annual_pct),
      tone: (m.alpha_annual_pct ?? 0) >= 0 ? 'text-accent' : 'text-danger',
    },
    { label: 'Beta', value: fmtNum(m.beta) },
    { label: 'Information ratio', value: fmtNum(m.information_ratio) },
    { label: 'Turnover (ann.)', value: fmtPlainPct(m.turnover_annual_pct) },
    {
      label: 'Avg trade',
      value: fmtPct(m.avg_trade),
      tone: (m.avg_trade ?? 0) >= 0 ? 'text-accent' : 'text-danger',
    },
    { label: 'Best / worst trade', value: `${fmtPct(m.best_trade)} / ${fmtPct(m.worst_trade)}` },
  ];

  const costTiles = costs
    ? [
        { label: 'Fees paid', value: fmtMoney(costs.fees_paid) },
        { label: 'Slippage estimate', value: fmtMoney(costs.slippage_estimate) },
        { label: 'Market impact estimate', value: fmtMoney(costs.impact_estimate) },
        {
          label: 'Total friction (fees + slippage)',
          value: fmtMoney(costs.total_friction_estimate),
          tone: 'text-warning',
        },
      ]
    : [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-xs text-gray-400">
        <Badge variant={isEvent ? 'success' : isWF ? 'info' : 'neutral'}>{modeLabel}</Badge>
        <span className="font-mono text-gray-200">{m.strategy_label || m.strategy || '—'}</span>
        {m.symbol && (
          <>
            <span className="text-gray-600">·</span>
            <span className="font-mono text-gray-300">{String(m.symbol)}</span>
          </>
        )}
        {result.period && (
          <>
            <span className="text-gray-600">·</span>
            <span className="font-mono">
              {result.period.start} → {result.period.end} · {result.period.bars} bars
            </span>
          </>
        )}
        {result.rules_description && (
          <>
            <span className="text-gray-600">·</span>
            <span className="font-mono text-[11px] text-gray-300">{String(result.rules_description)}</span>
          </>
        )}
        {isHoldout && result.params && typeof result.params === 'object' && (
          <>
            <span className="text-gray-600">·</span>
            <span className="font-mono text-[11px] text-gray-300">
              params{' '}
              {Object.entries(result.params)
                .map(([k, v]) => `${k}=${typeof v === 'number' ? Number(v.toFixed(4)) : String(v)}`)
                .join(' · ')}
            </span>
          </>
        )}
      </div>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat
          label={isWF ? 'OOS Return' : isHoldout ? 'Holdout Return' : 'Total Return'}
          value={fmtPct(totalReturn)}
          tone={(totalReturn ?? 0) >= 0 ? 'text-accent' : 'text-danger'}
          accent
        />
        <Stat label="Sharpe" value={fmtNum(sharpe)} tone={(sharpe ?? 0) >= 1 ? 'text-accent' : ''} />
        <Stat label="Max Drawdown" value={fmtPct(m.max_drawdown_pct)} tone="text-danger" />
        <Stat
          label="Win Rate"
          value={typeof m.win_rate === 'number' ? `${m.win_rate.toFixed(1)}%` : '—'}
        />
      </div>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="CAGR" value={fmtPct(m.cagr_pct)} />
        <Stat label="Sortino" value={fmtNum(m.sortino)} />
        <Stat label="Calmar" value={fmtNum(m.calmar)} />
        <Stat label="Trades" value={String(m.trades ?? '—')} />
      </div>

      {isEvent && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {extraStats.map((s) => (
            <MiniStat key={s.label} label={s.label} value={s.value} tone={s.tone} />
          ))}
        </div>
      )}

      {openPosition && (
        <div className="flex items-center gap-2 rounded-xl border border-border/70 bg-elevated/40 px-3.5 py-2 text-xs text-gray-300">
          <Activity size={13} className="text-accent" aria-hidden="true" />
          <span>
            Open position at end of window:{' '}
            <span className="font-mono text-gray-100">
              {openPosition.side} {Number(openPosition.quantity).toLocaleString(undefined, { maximumFractionDigits: 6 })} @{' '}
              {openPosition.entry_price} (marked {openPosition.marked_price})
            </span>{' '}
            <span className={`font-mono ${(openPosition.unrealized_pnl ?? 0) >= 0 ? 'text-accent' : 'text-danger'}`}>
              unrealized {fmtMoney(openPosition.unrealized_pnl)}
            </span>{' '}
            — excluded from the closed-trade ledger.
          </span>
        </div>
      )}

      {result.benchmark_return_pct !== undefined && !isEvent && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-gray-400">
          <Badge variant="neutral">Strategy</Badge>
          <span className="text-gray-200">{result.strategy_label || result.strategy}</span>
          <span className="text-gray-600">·</span>
          <span>Benchmark buy &amp; hold</span>
          <span className={result.benchmark_return_pct >= 0 ? 'font-mono text-accent' : 'font-mono text-danger'}>
            {fmtPct(result.benchmark_return_pct)}
          </span>
          {result.exposure_pct !== undefined && (
            <>
              <span className="text-gray-600">·</span>
              <span>Exposure {fmtNum(result.exposure_pct, 1)}%</span>
            </>
          )}
        </div>
      )}

      {warnings.length > 0 && (
        <div className="rounded-xl border border-warning/30 bg-warning/[0.06] px-3.5 py-2.5 text-xs text-warning">
          <div className="mb-1 flex items-center gap-1.5 font-semibold">
            <TriangleAlert size={13} aria-hidden="true" /> Model &amp; data caveats
          </div>
          <ul className="list-inside list-disc space-y-0.5 leading-relaxed text-warning/90">
            {warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}

      {equityRows.length > 1 && (
        <Card title={isHoldout ? 'Holdout Equity Curve' : isWF ? 'Out-of-sample Equity Curve' : 'Equity Curve'}>
          <SeriesChart spec={equitySpec} hasData={equityRows.length > 1} heightClass="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={equityRows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <defs>
                  <linearGradient id="bt-equity-gradient" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="rgb(var(--color-accent))" stopOpacity={0.42} />
                    <stop offset="100%" stopColor="rgb(var(--color-accent))" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
                <XAxis
                  dataKey="date"
                  stroke="var(--chart-axis)"
                  fontSize={10}
                  minTickGap={40}
                  tickLine={false}
                  axisLine={{ stroke: 'var(--chart-grid)' }}
                />
                <YAxis
                  stroke="var(--chart-axis)"
                  fontSize={10}
                  domain={['auto', 'auto']}
                  tickLine={false}
                  axisLine={false}
                  width={58}
                  tickFormatter={(v) => `$${Number(v).toLocaleString()}`}
                />
                <Tooltip
                  contentStyle={TOOLTIP_STYLE}
                  formatter={(value) => [fmtMoney(Number(value)), 'Equity']}
                />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Area
                  type="monotone"
                  dataKey="equity"
                  name="Strategy"
                  stroke="rgb(var(--color-accent))"
                  strokeWidth={2.2}
                  fill="url(#bt-equity-gradient)"
                  activeDot={{ r: 4, stroke: 'rgb(var(--color-accent))', strokeWidth: 2, fill: 'rgb(var(--color-base))' }}
                />
                <Line
                  type="monotone"
                  dataKey="benchmark"
                  name="Buy & Hold"
                  stroke="rgb(var(--color-info))"
                  strokeDasharray="4 4"
                  dot={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </SeriesChart>
        </Card>
      )}

      {ddRows.length > 1 && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card
            title="Drawdown"
            right={
              <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                peak {fmtPct(m.max_drawdown_pct)}
                {typeof m.longest_drawdown_bars === 'number' ? ` · ${m.longest_drawdown_bars} bars underwater` : ''}
              </span>
            }
          >
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={ddRows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                  <defs>
                    <linearGradient id="bt-dd-gradient" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="rgb(var(--color-danger))" stopOpacity={0.05} />
                      <stop offset="100%" stopColor="rgb(var(--color-danger))" stopOpacity={0.45} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
                  <XAxis
                    dataKey="date"
                    stroke="var(--chart-axis)"
                    fontSize={10}
                    minTickGap={40}
                    tickLine={false}
                    axisLine={{ stroke: 'var(--chart-grid)' }}
                  />
                  <YAxis
                    stroke="var(--chart-axis)"
                    fontSize={10}
                    tickLine={false}
                    axisLine={false}
                    width={46}
                    domain={['auto', 0]}
                    tickFormatter={(v) => `${Number(v).toFixed(0)}%`}
                  />
                  <Tooltip
                    contentStyle={TOOLTIP_STYLE}
                    formatter={(value) => [`${Number(value).toFixed(2)}%`, 'Drawdown']}
                  />
                  <Area
                    type="monotone"
                    dataKey="drawdown_pct"
                    name="Drawdown"
                    stroke="rgb(var(--color-danger))"
                    strokeWidth={1.8}
                    fill="url(#bt-dd-gradient)"
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </Card>

          <Card
            title="Rolling Sharpe (63 bars)"
            right={
              <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                annualised, rolling window
              </span>
            }
          >
            {hasRolling ? (
              <div className="h-56">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={equityRows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                    <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
                    <XAxis
                      dataKey="date"
                      stroke="var(--chart-axis)"
                      fontSize={10}
                      minTickGap={40}
                      tickLine={false}
                      axisLine={{ stroke: 'var(--chart-grid)' }}
                    />
                    <YAxis stroke="var(--chart-axis)" fontSize={10} tickLine={false} axisLine={false} width={40} />
                    <ReferenceLine y={0} stroke="rgb(var(--color-border))" strokeDasharray="3 3" />
                    <Tooltip
                      contentStyle={TOOLTIP_STYLE}
                      formatter={(value) => [Number(value).toFixed(2), 'Rolling Sharpe']}
                    />
                    <Line
                      type="monotone"
                      dataKey="rolling_sharpe_63"
                      name="Rolling Sharpe"
                      stroke="rgb(var(--color-accent))"
                      strokeWidth={2}
                      dot={false}
                      connectNulls
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="flex h-56 items-center justify-center text-xs text-gray-500">
                Needs at least 40 bars of returns.
              </div>
            )}
          </Card>
        </div>
      )}

      {monthly.length > 0 && (
        <Card
          title="Monthly returns"
          right={
            typeof m.best_month_pct === 'number' && typeof m.worst_month_pct === 'number' ? (
              <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                best {fmtPct(m.best_month_pct)} · worst {fmtPct(m.worst_month_pct)}
              </span>
            ) : undefined
          }
        >
          <MonthlyReturnsHeatmap rows={monthly} />
        </Card>
      )}

      {result.monte_carlo && <MonteCarloCard mc={result.monte_carlo} />}
      {result.deflated_sharpe && <DeflatedSharpeCard ds={result.deflated_sharpe} />}

      {isEvent && <TradeLedger trades={trades} stats={m} />}

      {riskEvents.length > 0 && (
        <Card title="Risk-control events" right={<ShieldAlert size={15} className="text-danger" aria-hidden="true" />}>
          <div className="overflow-x-auto">
            <table className="table-holo w-full text-xs font-mono">
              <caption className="sr-only">Dates on which the drawdown circuit breaker flattened the position</caption>
              <thead>
                <tr>
                  <th scope="col" className="p-2 text-left font-semibold">
                    Date
                  </th>
                  <th scope="col" className="p-2 text-left font-semibold">
                    Event
                  </th>
                  <th scope="col" className="p-2 text-right font-semibold">
                    Drawdown
                  </th>
                  <th scope="col" className="p-2 text-right font-semibold">
                    Equity
                  </th>
                  <th scope="col" className="p-2 text-right font-semibold">
                    Pause (bars)
                  </th>
                </tr>
              </thead>
              <tbody>
                {riskEvents.slice(0, 50).map((ev, i) => (
                  <tr key={`${ev.date}-${i}`} className="data-row">
                    <td className="p-2 text-gray-300">{ev.date}</td>
                    <td className="p-2">
                      <Badge variant="danger">{String(ev.event).replace(/_/g, ' ')}</Badge>
                    </td>
                    <td className="p-2 text-right tabular-nums text-danger">{fmtPct(ev.drawdown_pct)}</td>
                    <td className="p-2 text-right tabular-nums text-gray-300">{fmtMoney(ev.equity)}</td>
                    <td className="p-2 text-right tabular-nums text-gray-400">{ev.pause_bars}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {riskEvents.length > 50 && (
            <p className="mt-2 text-[11px] text-gray-500">Showing the first 50 of {riskEvents.length} events.</p>
          )}
        </Card>
      )}

      {config && (
        <Card title="Execution costs & assumptions">
          {costTiles.length > 0 && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {costTiles.map((t) => (
                <MiniStat key={t.label} label={t.label} value={t.value} tone={t.tone} />
              ))}
            </div>
          )}
          <div className="mt-3 flex flex-wrap gap-1.5">
            {configChips(config).map((chip) => (
              <span
                key={chip}
                className="rounded-md border border-border/70 bg-elevated/50 px-2 py-0.5 font-mono text-[10px] text-gray-400"
              >
                {chip}
              </span>
            ))}
          </div>
          <p className="mt-3 text-[11px] leading-relaxed text-gray-500">
            Signals are observed at bar close and executed at the next bar open. Fees, slippage, half-spread and market
            impact are modelled per fill; if a bar touches both the stop and the target, the stop is assumed to fill
            first. Results are hypothetical and exclude taxes and borrow costs unless configured.
          </p>
        </Card>
      )}

      {Array.isArray(result.folds) && result.folds.length > 0 && (
        <Card title="Walk-forward Folds">
          <div className="overflow-x-auto">
            <table className="table-holo w-full text-xs font-mono">
              <thead>
                <tr>
                  <th className="p-2 text-left font-semibold">Fold</th>
                  <th className="p-2 text-left font-semibold">Train</th>
                  <th className="p-2 text-left font-semibold">Test</th>
                  <th className="p-2 text-right font-semibold">Threshold</th>
                  <th className="p-2 text-right font-semibold">Return</th>
                  <th className="p-2 text-right font-semibold">Sharpe</th>
                  <th className="p-2 text-right font-semibold">MaxDD</th>
                </tr>
              </thead>
              <tbody>
                {result.folds.map((f: any) => (
                  <tr key={f.fold} className="data-row">
                    <td className="p-2">{f.fold}</td>
                    <td className="p-2">
                      {f.train?.[0]} → {f.train?.[1]}
                    </td>
                    <td className="p-2">
                      {f.test?.[0]} → {f.test?.[1]}
                    </td>
                    <td className="p-2 text-right">{f.threshold}</td>
                    <td className={`p-2 text-right ${f.return_pct >= 0 ? 'text-accent' : 'text-danger'}`}>
                      {fmtPct(f.return_pct)}
                    </td>
                    <td className="p-2 text-right">{fmtNum(f.sharpe)}</td>
                    <td className="p-2 text-right text-danger">{fmtPct(f.max_drawdown_pct)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </div>
  );
}
