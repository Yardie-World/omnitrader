import { useMemo } from 'react';
import { clsx } from 'clsx';
import { Activity, BrainCircuit, Clock, Crosshair, FileText, Layers } from 'lucide-react';
import { Badge } from '../../components/ui/Badge';
import type {
  DeskCouncilReview,
  DeskEvent,
  DeskMeta,
  DeskScanSnapshot,
  DeskSession,
  DeskTrade,
} from '../../types/desk';
import {
  AGENTS,
  AGENT_COLOR,
  CLASS_BADGE,
  CLASS_LABEL,
  PanelTitle,
  PosStat,
  ScoreBar,
  VerdictBadge,
  fmtCooldown,
  fmtPrice,
  fmtQty,
  hhmmss,
  money,
  pct,
  pnlTone,
  signedMoney,
} from './deskShared';

/* ------------------------------------------------------------------ */
/* Equity curve (SVG)                                                 */
/* ------------------------------------------------------------------ */
function EquityCurve({ points, start }: { points: [number, number][]; start: number }) {
  const W = 720;
  const H = 190;
  const padL = 8;
  const padR = 8;
  const padT = 16;
  const padB = 22;

  const geo = useMemo(() => {
    if (!points || points.length < 2) return null;
    const values = points.map((p) => p[1]);
    const dataMin = Math.min(...values, start);
    const dataMax = Math.max(...values, start);
    let min = dataMin;
    let max = dataMax;
    if (max - min < 1e-9) {
      const bump = Math.max(0.01, Math.abs(max) * 0.02);
      max += bump;
      min = Math.max(0, min - bump);
    }
    const pad = (max - min) * 0.14;
    min = Math.max(0, min - pad);
    max += pad;
    const x = (i: number) => padL + (i / (points.length - 1)) * (W - padL - padR);
    const y = (v: number) => padT + (1 - (v - min) / (max - min)) * (H - padT - padB);
    const line = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${y(p[1]).toFixed(1)}`).join(' ');
    const area = `${line} L${x(points.length - 1).toFixed(1)},${(H - padB).toFixed(1)} L${x(0).toFixed(1)},${(H - padB).toFixed(1)} Z`;
    return {
      min,
      max,
      dataMin,
      dataMax,
      line,
      area,
      startY: y(start),
      lastX: x(points.length - 1),
      lastY: y(points[points.length - 1][1]),
      last: points[points.length - 1][1],
      firstTs: points[0][0],
      lastTs: points[points.length - 1][0],
    };
  }, [points, start]);

  if (!geo) {
    return (
      <div className="flex h-[190px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border/60 bg-base/20 px-4 text-center">
        <Activity size={18} className="text-gray-500" aria-hidden="true" />
        <p className="max-w-sm text-xs leading-relaxed text-gray-500">
          Equity marks plot here as soon as the desk starts ticking — every tick is marked against the freshest public quote.
        </p>
      </div>
    );
  }

  const up = geo.last >= start;
  const stroke = up ? '#00e5aa' : '#ff4d6d';

  return (
    <div>
      <div className="relative">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="h-[190px] w-full"
          preserveAspectRatio="none"
          role="img"
          aria-label="Paper equity curve"
        >
          <defs>
            <linearGradient id="desk-eq-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={stroke} stopOpacity="0.32" />
              <stop offset="100%" stopColor={stroke} stopOpacity="0.02" />
            </linearGradient>
          </defs>
          <line
            x1={padL}
            x2={W - padR}
            y1={geo.startY}
            y2={geo.startY}
            stroke="rgba(148,163,184,0.45)"
            strokeDasharray="4 5"
            strokeWidth="1"
            vectorEffect="non-scaling-stroke"
          />
          <path d={geo.area} fill="url(#desk-eq-fill)" />
          <path
            d={geo.line}
            fill="none"
            stroke={stroke}
            strokeWidth="2.2"
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
          <circle cx={geo.lastX} cy={geo.lastY} r="3.5" fill={stroke} />
        </svg>
        <div className="pointer-events-none absolute inset-x-0 top-0 flex justify-between px-1 font-mono text-[9px] text-gray-500">
          <span>high {money(geo.dataMax, geo.dataMax < 10 ? 4 : 2)}</span>
          <span>start {money(start, 2)}</span>
        </div>
      </div>
      <div className="mt-1 flex justify-between font-mono text-[9px] text-gray-500">
        <span>{hhmmss(new Date(geo.firstTs).toISOString())}</span>
        <span>low {money(geo.dataMin, geo.dataMin < 10 ? 4 : 2)}</span>
        <span>{hhmmss(new Date(geo.lastTs).toISOString())}</span>
      </div>
    </div>
  );
}

export function EquityPanel({
  session,
  meta,
  start,
  equityDigits,
}: {
  session: DeskSession | null;
  meta: DeskMeta;
  start: number;
  equityDigits: number;
}) {
  return (
    <section className="holo-panel desk-card-3d p-4 sm:p-5" aria-labelledby="desk-equity-title">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <PanelTitle id="desk-equity-title" icon={<Activity size={14} />} title="Equity curve" />
        <span className="holo-chip !py-0.5">
          {session ? `${session.equity_curve.length} marks · live` : 'waiting for start'}
        </span>
      </div>
      <EquityCurve points={session?.equity_curve ?? []} start={start} />
      {session && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border/40 pt-2.5 font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">
          <span>
            Equity {money(session.equity, equityDigits)} · target {money(session.target_equity, 2)}
          </span>
          <span>
            Last mark {session.last_tick_at ? hhmmss(session.last_tick_at) : '—'} ·{' '}
            {session.quote_source || meta.quote_source}
          </span>
        </div>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Open position                                                      */
/* ------------------------------------------------------------------ */
export function OpenPositionCard({ session, meta }: { session: DeskSession | null; meta: DeskMeta }) {
  const pos = session?.position ?? null;
  const universeSize = meta.universe_size ?? meta.universe.length;
  const classCount = meta.asset_classes.length;

  let flatCopy: string;
  if (!session) {
    flatCopy = `Nothing open yet — fund the paper desk (default ${money(meta.default_capital, 2)}) and SCOUT starts scanning ${universeSize} instruments across ${classCount} markets.`;
  } else if (session.status === 'running') {
    flatCopy = `Flat — SCOUT is scanning ${universeSize} instruments across ${classCount} markets: crypto majors, memecoins, forex incl. EUR/USD, metals, energy, indices and stocks. The next long or short setup that clears GUARDIAN and the AI council is sized risk-first (≤${meta.risk_per_trade_pct}% equity at the stop, up to ${meta.max_leverage}× paper) and routed automatically.`;
  } else if (session.status === 'paused') {
    flatCopy = 'Desk paused — no new entries until you resume; the engine keeps holding at standby.';
  } else {
    flatCopy = 'No open position — this paper session is finished.';
  }

  const council = pos?.council ?? null;
  const fallbackLabel = council?.fallback
    ? (council.label ?? '').toLowerCase().includes('quant')
      ? 'quant fallback'
      : 'auto-failover'
    : null;
  const setupBits: string[] = [];
  if (pos?.atr_pct != null) setupBits.push(`ATR ${pos.atr_pct.toFixed(2)}%`);
  if (pos?.score != null) setupBits.push(`score ${pos.score.toFixed(0)}`);

  return (
    <section className="holo-panel desk-card-3d p-4 sm:p-5" aria-labelledby="desk-position-title">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <PanelTitle id="desk-position-title" icon={<Crosshair size={14} />} title="Open paper position" />
        {pos ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <span
              className={clsx(
                'rounded-md border px-1.5 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-wider',
                CLASS_BADGE[pos.asset_class] ?? 'border-border/60 bg-elevated/50 text-gray-400',
              )}
            >
              {CLASS_LABEL[pos.asset_class] ?? pos.asset_class}
            </span>
            <Badge variant={pos.side === 'long' ? 'success' : 'danger'}>
              {pos.side === 'long' ? 'LONG' : 'SHORT'} · {pos.leverage.toFixed(2)}×
            </Badge>
            {pos.trailing && <Badge variant="warning">stop trailing</Badge>}
            <span className="holo-chip !py-0.5">paper</span>
          </div>
        ) : (
          <span className="holo-chip !py-0.5">flat</span>
        )}
      </div>

      {!pos ? (
        <div className="flex items-start gap-3 rounded-xl border border-dashed border-border/60 bg-base/20 px-3 py-3">
          <Activity size={16} className="mt-0.5 shrink-0 text-gray-500" aria-hidden="true" />
          <p className="text-xs leading-relaxed text-gray-400">{flatCopy}</p>
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-display text-xl font-bold tracking-tight text-gray-50">{pos.symbol}</span>
                <span className="text-[11px] text-gray-400">{pos.name}</span>
                <span className="font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">
                  opened {hhmmss(pos.opened_at)}
                </span>
              </div>
              <p className="mt-1 text-[11px] leading-snug text-gray-500">{pos.reason}</p>
            </div>
            <div className="text-right">
              <div className={clsx('font-display text-2xl font-bold leading-none tabular-nums', pnlTone(pos.unrealized_pnl))}>
                {signedMoney(pos.unrealized_pnl)}
              </div>
              <div className={clsx('mt-1 font-mono text-[10px] tabular-nums', pnlTone(pos.unrealized_pnl))}>
                {pct(pos.unrealized_pct)} on margin · live mark
              </div>
            </div>
          </div>

          <dl className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <PosStat label="Entry" value={`$${fmtPrice(pos.entry_price)}`} />
            <PosStat label="Mark" value={`$${fmtPrice(pos.mark_price)}`} />
            <PosStat label="Size" value={`${fmtQty(pos.quantity)} ${pos.symbol.split('/')[0]}`} />
            <PosStat label="Notional" value={money(pos.notional, 2)} />
            <PosStat label="Margin" value={money(pos.margin, 4)} />
            <PosStat
              label="Leverage / cap"
              value={`${pos.leverage.toFixed(2)}× · max ${pos.leverage_cap.toFixed(0)}×`}
            />
            <PosStat label="Take profit" value={`$${fmtPrice(pos.take_profit)}`} tone="text-accent" />
            <PosStat
              label={pos.trailing ? 'Stop · trailing' : 'Stop loss'}
              value={`$${fmtPrice(pos.stop_loss)}`}
              tone="text-warning"
            />
            <PosStat
              label="Initial stop"
              value={`$${fmtPrice(pos.initial_stop_loss)}`}
              title="Starting stop before breakeven / trailing adjustments."
            />
            <PosStat
              label="Liquidation est."
              value={`$${fmtPrice(pos.liquidation_price)}`}
              title="Estimated margin-exhaustion price. Risk sizing and the stop are designed to act first."
            />
            <PosStat label="Setup" value={setupBits.length ? setupBits.join(' · ') : 'multi-timeframe'} />
            <PosStat
              label="Exit rules"
              value={`BE +1R · trail +1.5R · ${Math.round(meta.max_hold_seconds / 60)}m`}
              title="Stop moves to breakeven at +1R, trails 1R behind price after +1.5R, and closes on take-profit, stop, max hold or 23:59 local."
            />
          </dl>

          <p className="mt-2 font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">
            Exit plan: take-profit {meta.take_profit_rr}R · breakeven at +1R · trail 1R after +1.5R · time stop{' '}
            {Math.round(meta.max_hold_seconds / 60)}m · day-end 23:59 local
          </p>

          {council && (
            <div className="mt-3 rounded-xl border border-border/50 bg-base/25 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <BrainCircuit size={13} className="text-gray-400" aria-hidden="true" />
                <span className="font-mono text-[9px] font-semibold uppercase tracking-[0.16em] text-gray-500">
                  AI council review
                </span>
                <VerdictBadge verdict={council.verdict} />
                <span className="font-mono text-[10px] text-gray-400">
                  {council.label ?? council.model ?? 'council'}
                  {council.confidence != null ? ` · ${council.confidence.toFixed(0)}% confidence` : ''}
                </span>
                {fallbackLabel && <span className="holo-chip !py-0.5">{fallbackLabel}</span>}
              </div>
              {council.thesis && (
                <p className="mt-2 text-[11px] leading-relaxed text-gray-300">
                  <span className="text-gray-500">Thesis: </span>
                  {council.thesis}
                </p>
              )}
              {council.risk && (
                <p className="mt-1 text-[11px] leading-relaxed text-gray-400">
                  <span className="text-gray-500">Risk: </span>
                  {council.risk}
                </p>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Deliberation radar (scan snapshot)                                 */
/* ------------------------------------------------------------------ */
export function ScanPanel({
  scan,
  meta,
  cooldownSeconds = 0,
  lastCouncil = null,
}: {
  scan: DeskScanSnapshot | null;
  meta: DeskMeta;
  cooldownSeconds?: number;
  lastCouncil?: DeskCouncilReview | null;
}) {
  const universeSize = meta.universe_size ?? meta.universe.length;
  const cooling = cooldownSeconds > 0.5;
  return (
    <section className="holo-panel desk-card-3d p-4 sm:p-5" aria-labelledby="desk-scan-title">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <PanelTitle id="desk-scan-title" icon={<Layers size={14} />} title="Deliberation radar" />
        {scan ? (
          <span className="holo-chip !py-0.5">
            {scan.live}/{scan.universe} live · {scan.eligible} quant-cleared · {hhmmss(scan.at)}
          </span>
        ) : (
          <span className="holo-chip !py-0.5">awaiting first tick</span>
        )}
      </div>

      {cooling && (
        <div
          role="status"
          className="mb-3 flex items-start gap-2 rounded-xl border border-warning/35 bg-warning/[0.06] px-3 py-2 text-[11px] leading-snug text-warning"
        >
          <Clock size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>
            <span className="font-semibold">Stand-aside pause · {fmtCooldown(cooldownSeconds)} left.</span>{' '}
            {lastCouncil
              ? `Last council verdict: ${lastCouncil.verdict} on ${lastCouncil.symbol ?? 'setup'}${
                  lastCouncil.side ? ` ${String(lastCouncil.side).toUpperCase()}` : ''
                } via ${lastCouncil.label ?? lastCouncil.model ?? 'council'}. `
              : ''}
            {scan && scan.eligible > 0
              ? `${scan.eligible} setup${scan.eligible === 1 ? '' : 's'} cleared the quant gates and stay listed below, but no order is sent until the pause ends and the AI council approves.`
              : 'No order is sent until the pause ends and the next gate-cleared setup is approved by the AI council.'}
          </span>
        </div>
      )}

      {!scan ? (
        <div className="rounded-xl border border-dashed border-border/60 bg-base/20 px-3 py-4 text-xs leading-relaxed text-gray-500">
          SCOUT&apos;s full-market scan lands on the first engine tick. {universeSize} instruments across{' '}
          {meta.asset_classes.length} asset classes are loaded and waiting for fresh quotes.
        </div>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
            {meta.asset_classes.map((c) => {
              const live = scan.live_counts[c.id] ?? 0;
              const total = scan.counts[c.id] ?? c.count;
              const cleared = scan.eligible_counts?.[c.id] ?? 0;
              return (
                <div key={c.id} className="rounded-lg border border-border/50 bg-base/25 px-2.5 py-2">
                  <div className="font-mono text-[8.5px] font-semibold uppercase tracking-[0.13em] text-gray-500">
                    {CLASS_LABEL[c.id] ?? c.label}
                  </div>
                  <div
                    className={clsx(
                      'mt-1 font-mono text-[12px] font-semibold tabular-nums',
                      live > 0 ? 'text-accent' : 'text-gray-500',
                    )}
                  >
                    {live}
                    <span className="text-gray-600"> / {total}</span>
                  </div>
                  <div className="mt-0.5 flex items-center justify-between gap-1 text-[8.5px] uppercase tracking-wider text-gray-600">
                    <span>live feeds</span>
                    {cleared > 0 && <span className="text-accent">{cleared} cleared</span>}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="mt-3 overflow-hidden rounded-xl border border-border/50 bg-base/20">
            <div className="grid grid-cols-[minmax(0,1.15fr)_minmax(0,2fr)_58px] items-center gap-2 border-b border-border/50 px-3 py-2 font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">
              <span>Best in each market</span>
              <span>Reason / gate</span>
              <span className="text-right">Score</span>
            </div>
            {scan.top.length === 0 ? (
              <div className="px-3 py-3 text-xs text-gray-500">No candidates scanned yet.</div>
            ) : (
              <ul className="divide-y divide-border/40">
                {scan.top.map((c) => (
                  <li
                    key={`${c.symbol}-${c.side ?? 'none'}`}
                    className="grid grid-cols-[minmax(0,1.15fr)_minmax(0,2fr)_58px] items-start gap-2 px-3 py-2"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-mono text-[11px] font-semibold text-gray-100">{c.symbol}</span>
                        {c.side && (
                          <span
                            className={clsx(
                              'rounded border px-1 py-px font-mono text-[8px] font-bold uppercase tracking-wider',
                              c.side === 'long'
                                ? 'border-accent/35 bg-accent/10 text-accent'
                                : 'border-danger/35 bg-danger/10 text-danger',
                            )}
                          >
                            {c.side}
                          </span>
                        )}
                        {c.eligible && (
                          <span
                            title="Cleared the deterministic quant gates; the AI council still reviews before any order."
                            className="rounded border border-accent/40 bg-accent/10 px-1 py-px font-mono text-[8px] font-bold uppercase tracking-wider text-accent"
                          >
                            quant cleared
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 font-mono text-[9px] text-gray-500">
                        {CLASS_LABEL[c.asset_class] ?? c.asset_class} · 15m {pct(c.r_15m_pct)} · ATR{' '}
                        {Number.isFinite(c.atr_pct) ? c.atr_pct.toFixed(2) : '—'}%
                      </div>
                    </div>
                    <p className="text-[10.5px] leading-snug text-gray-400">{c.reason}</p>
                    <div className="text-right">
                      <div className="font-mono text-[11px] font-semibold tabular-nums text-gray-100">
                        {Number.isFinite(c.score) ? c.score.toFixed(0) : '—'}
                      </div>
                      <div className="mt-1">
                        <ScoreBar score={c.score} />
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <p className="mt-2 font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">
            Gate: 3m / 15m (/60m) trend alignment · class move minimums · cost edge · ATR band · liquidity · composite ≥{' '}
            {meta.min_quant_score} before the AI council is asked. One best setup per market is shown; entries rotate
            across asset classes (least recently traded first) so the desk does not pile into one market.
          </p>
        </>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Trade journal                                                      */
/* ------------------------------------------------------------------ */
export function TradeJournal({ trades }: { trades: DeskTrade[] }) {
  return (
    <section className="holo-panel desk-card-3d p-4 sm:p-5" aria-labelledby="desk-journal-title">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <PanelTitle id="desk-journal-title" icon={<FileText size={14} />} title="Trade journal" />
        <span className="holo-chip !py-0.5">
          {trades.length} {trades.length === 1 ? 'fill' : 'fills'}
        </span>
      </div>
      {trades.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border/60 bg-base/20 px-3 py-4 text-xs leading-relaxed text-gray-500">
          Every paper fill lands here with its class fee and reason — entries and exits from ROUTER, journalled by SCRIBE.
        </div>
      ) : (
        <div className="desk-scroll max-h-[360px] overflow-auto">
          <table className="w-full min-w-[820px] text-left text-[11px]">
            <thead className="sticky top-0 z-10 bg-surface/95 backdrop-blur">
              <tr className="border-b border-border/60 font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">
                <th className="py-2 pr-3 font-medium">Time</th>
                <th className="py-2 pr-3 font-medium">Instrument</th>
                <th className="py-2 pr-3 font-medium">Action</th>
                <th className="py-2 pr-3 text-right font-medium">Qty</th>
                <th className="py-2 pr-3 text-right font-medium">Fill</th>
                <th className="py-2 pr-3 text-right font-medium">Notional</th>
                <th className="py-2 pr-3 text-right font-medium">Fee</th>
                <th className="py-2 pr-3 text-right font-medium">Net P&amp;L</th>
                <th className="py-2 font-medium">Why</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((t) => (
                <tr key={t.id} className="data-row">
                  <td className="py-1.5 pr-3 font-mono text-[10px] tabular-nums text-gray-500">{hhmmss(t.ts)}</td>
                  <td className="py-1.5 pr-3">
                    <div className="whitespace-nowrap font-mono text-[10.5px] font-semibold text-gray-200">{t.symbol}</div>
                    <div className="text-[9px] uppercase tracking-wider text-gray-500">
                      {CLASS_LABEL[t.asset_class ?? ''] ?? t.asset_class ?? ''} · {t.leverage.toFixed(1)}×
                    </div>
                  </td>
                  <td className="py-1.5 pr-3">
                    <span
                      className={clsx(
                        'inline-flex items-center whitespace-nowrap rounded-md border px-1.5 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-wider',
                        t.action === 'open'
                          ? 'border-info/40 bg-info/10 text-info'
                          : 'border-border/70 bg-elevated/60 text-gray-300',
                      )}
                    >
                      {t.action === 'open' ? 'OPEN' : 'CLOSE'} {t.side}
                    </span>
                  </td>
                  <td className="py-1.5 pr-3 text-right font-mono tabular-nums text-gray-300">{fmtQty(t.quantity)}</td>
                  <td className="py-1.5 pr-3 text-right font-mono tabular-nums text-gray-200">${fmtPrice(t.price)}</td>
                  <td className="py-1.5 pr-3 text-right font-mono tabular-nums text-gray-400">{money(t.notional, 2)}</td>
                  <td className="py-1.5 pr-3 text-right font-mono tabular-nums text-gray-500">{money(t.fee, 4)}</td>
                  <td
                    className={clsx(
                      'py-1.5 pr-3 text-right font-mono font-semibold tabular-nums',
                      t.action === 'close' ? pnlTone(t.pnl) : 'text-gray-600',
                    )}
                  >
                    {t.action === 'close' ? signedMoney(t.pnl) : '—'}
                  </td>
                  <td className="max-w-[230px] truncate py-1.5 text-gray-500" title={t.reason}>
                    {t.reason}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Agent rail                                                         */
/* ------------------------------------------------------------------ */
export type DeskPhase = 'idle' | 'running' | 'paused' | 'finished';

export function AgentRail({ events, running, phase }: { events: DeskEvent[]; running: boolean; phase: DeskPhase }) {
  const fallback: Record<DeskPhase, string> = {
    idle: 'waiting for the desk to start.',
    running: 'online — waiting for its first event this session.',
    paused: 'desk paused — holding at standby.',
    finished: 'session finished — no further activity.',
  };
  return (
    <ul className="space-y-2">
      {AGENTS.map((agent) => {
        const last = events.find((e) => e.agent === agent.name);
        return (
          <li key={agent.name} className="rounded-xl border border-border/50 bg-base/25 px-3 py-2">
            <div className="flex items-center gap-2">
              <span
                className={clsx('h-1.5 w-1.5 shrink-0 rounded-full', running && last ? 'bg-accent' : 'bg-gray-600')}
                aria-hidden="true"
              />
              <span className="font-display text-[12.5px] font-semibold tracking-wide text-gray-100">{agent.name}</span>
              <span className="rounded border border-border/60 px-1.5 py-0.5 font-mono text-[8px] font-semibold uppercase tracking-[0.14em] text-gray-400">
                {agent.tag}
              </span>
              <span className="ml-auto font-mono text-[9px] tabular-nums text-gray-500">
                {last ? hhmmss(last.ts) : 'standby'}
              </span>
            </div>
            <p className="mt-1 pl-4 text-[11px] leading-snug text-gray-500">
              {last ? last.message : `${agent.role} — ${fallback[phase]}`}
            </p>
          </li>
        );
      })}
    </ul>
  );
}

/* ------------------------------------------------------------------ */
/* Decision tape                                                      */
/* ------------------------------------------------------------------ */
export function DecisionTape({ events }: { events: DeskEvent[] }) {
  return (
    <>
      {events.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border/60 bg-base/20 px-3 py-4 text-xs leading-relaxed text-gray-500">
          SCOUT, GUARDIAN, COUNCIL, ALLOCATOR, ROUTER, SCRIBE and LEDGER log every scan, veto, verdict, fill and mark here
          while the desk runs.
        </div>
      ) : (
        <ol className="desk-scroll max-h-[440px] space-y-1.5 overflow-auto pr-1">
          {events.map((e) => {
            const color = AGENT_COLOR[e.agent] ?? '#94a3b8';
            return (
              <li
                key={e.id}
                className={clsx(
                  'rounded-lg border px-2.5 py-2',
                  e.level === 'success'
                    ? 'border-accent/25 bg-accent/[0.05]'
                    : e.level === 'warning'
                      ? 'border-warning/25 bg-warning/[0.05]'
                      : e.level === 'danger'
                        ? 'border-danger/30 bg-danger/[0.06]'
                        : 'border-border/40 bg-base/20',
                )}
              >
                <div className="flex items-center gap-1.5">
                  <span
                    className="rounded px-1.5 py-0.5 font-mono text-[8px] font-bold uppercase tracking-[0.12em]"
                    style={{ color, backgroundColor: `${color}1a`, border: `1px solid ${color}40` }}
                  >
                    {e.agent}
                  </span>
                  <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">{e.tag}</span>
                  <span className="ml-auto font-mono text-[9px] tabular-nums text-gray-500">{hhmmss(e.ts)}</span>
                </div>
                <p className="mt-1 text-[11px] leading-snug text-gray-300">{e.message}</p>
              </li>
            );
          })}
        </ol>
      )}
    </>
  );
}
