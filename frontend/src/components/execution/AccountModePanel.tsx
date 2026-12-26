import { clsx } from 'clsx';
import {
  Beaker,
  Building2,
  CheckCircle2,
  Circle,
  ExternalLink,
  Landmark,
  Lock,
  ShieldCheck,
  TriangleAlert,
} from 'lucide-react';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import type { AccountMode, AccountModeInfo } from '../../stores/accountStore';

interface AccountModePanelProps {
  info: AccountModeInfo | null;
  mode: AccountMode;
  switching: boolean;
  onModeChange: (mode: AccountMode) => void;
}

function fmtCash(value: number | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  return `$${value.toLocaleString('en-US', { maximumFractionDigits: 0 })}`;
}

export default function AccountModePanel({ info, mode, switching, onModeChange }: AccountModePanelProps) {
  if (!info) {
    return (
      <Card title="Trading account">
        <div className="grid gap-3 md:grid-cols-2" aria-busy="true">
          <div className="skeleton h-28 rounded-2xl" />
          <div className="skeleton h-28 rounded-2xl" />
        </div>
      </Card>
    );
  }

  const real = info.real;
  const realReady = real.ready;
  const pending = real.checklist.filter((step) => !step.done);
  const doneCount = real.checklist.length - pending.length;
  const activeReal = mode === 'real';

  return (
    <div className="space-y-4">
      <Card
        title="Trading account"
        right={
          <Badge variant={activeReal ? (realReady ? 'danger' : 'warning') : 'info'}>
            {activeReal ? (realReady ? 'Real · live' : 'Real · locked') : 'Demo · simulated'}
          </Badge>
        }
      >
        <div className="grid gap-3 md:grid-cols-2" role="group" aria-label="Choose trading account">
          <button
            type="button"
            onClick={() => onModeChange('demo')}
            aria-pressed={!activeReal}
            disabled={switching}
            className={clsx(
              'group relative flex w-full items-start gap-3 rounded-2xl border p-4 text-left transition-all duration-200 disabled:cursor-wait disabled:opacity-70',
              !activeReal
                ? 'border-accent/55 bg-accent/[0.08] shadow-[0_0_30px_-16px_rgb(var(--color-accent)/0.9),inset_0_1px_0_rgb(255_255_255/0.08)]'
                : 'border-border/60 bg-base/25 hover:border-accent/40 hover:bg-accent/[0.04]',
            )}
          >
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-accent/30 bg-accent/10 text-accent">
              <Beaker size={18} aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="flex flex-wrap items-center gap-2">
                <span className="font-display text-base font-bold tracking-tight text-gray-50">Demo account</span>
                <Badge variant="success">Simulated</Badge>
              </span>
              <span className="mt-1 block text-[11.5px] leading-relaxed text-gray-400">
                Built-in paper broker with {fmtCash(info.demo.starting_cash)} virtual cash. No real money, no deposits;
                fills use public quotes with modeled slippage and fees.
              </span>
              <span className="mt-1.5 block font-mono text-[9.5px] uppercase tracking-[0.12em] text-accent/80">
                Always available · resets when the API restarts
              </span>
            </span>
            {!activeReal && <CheckCircle2 size={17} className="mt-0.5 shrink-0 text-accent" aria-hidden="true" />}
          </button>

          <button
            type="button"
            onClick={() => onModeChange('real')}
            aria-pressed={activeReal}
            disabled={switching}
            className={clsx(
              'group relative flex w-full items-start gap-3 rounded-2xl border p-4 text-left transition-all duration-200 disabled:cursor-wait disabled:opacity-70',
              activeReal
                ? realReady
                  ? 'border-danger/55 bg-danger/[0.07] shadow-[0_0_30px_-16px_rgb(var(--color-danger)/0.9),inset_0_1px_0_rgb(255_255_255/0.08)]'
                  : 'border-warning/55 bg-warning/[0.07] shadow-[0_0_30px_-16px_rgb(var(--color-warning)/0.9),inset_0_1px_0_rgb(255_255_255/0.08)]'
                : 'border-border/60 bg-base/25 hover:border-warning/40 hover:bg-warning/[0.04]',
            )}
          >
            <span
              className={clsx(
                'flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border',
                realReady ? 'border-danger/30 bg-danger/10 text-danger' : 'border-warning/30 bg-warning/10 text-warning',
              )}
            >
              <Landmark size={18} aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="flex flex-wrap items-center gap-2">
                <span className="font-display text-base font-bold tracking-tight text-gray-50">Real account</span>
                <Badge variant={realReady ? 'danger' : 'warning'}>{realReady ? 'Live · armed' : 'Locked'}</Badge>
              </span>
              <span className="mt-1 block text-[11.5px] leading-relaxed text-gray-400">
                Live brokerage account with real money. Orders route to your funded broker only after every server-side
                activation step is complete. Requires broker KYC and a real funded account.
              </span>
              <span
                className={clsx(
                  'mt-1.5 block font-mono text-[9.5px] uppercase tracking-[0.12em]',
                  realReady ? 'text-danger/90' : 'text-warning/85',
                )}
              >
                {realReady
                  ? `Connected · ${real.broker_label} · deposits handled at the broker`
                  : `Not active · ${pending.length} step${pending.length === 1 ? '' : 's'} remaining`}
              </span>
            </span>
            {realReady ? (
              <ShieldCheck size={17} className={clsx('mt-0.5 shrink-0', activeReal ? 'text-danger' : 'text-gray-500')} aria-hidden="true" />
            ) : (
              <Lock size={16} className={clsx('mt-0.5 shrink-0', activeReal ? 'text-warning' : 'text-gray-500')} aria-hidden="true" />
            )}
          </button>
        </div>

        {!activeReal && (
          <div className="mt-3 flex items-start gap-2 rounded-xl border border-accent/25 bg-accent/[0.05] px-3 py-2 text-[11px] leading-relaxed text-gray-300">
            <ShieldCheck size={14} className="mt-0.5 shrink-0 text-accent" aria-hidden="true" />
            <span>
              <span className="font-semibold text-gray-100">Demo account active.</span> Every order on this page is a
              simulated paper fill — no real money moves. Pick <span className="text-gray-100">Real</span> to see live
              account setup, the activation checklist and funding options.
            </span>
          </div>
        )}

        {activeReal && (
          <>
            {realReady ? (
              <div className="mt-3 flex items-start gap-2.5 rounded-xl border border-danger/40 bg-danger/[0.07] px-3.5 py-3">
                <ShieldCheck size={15} className="mt-0.5 shrink-0 text-danger" aria-hidden="true" />
                <div className="min-w-0 text-[11.5px] leading-relaxed text-gray-200">
                  <div className="font-semibold text-danger">
                    Real account is live via {real.broker_label}. Orders use real money.
                  </div>
                  <p className="mt-1 text-gray-300">
                    Every live order still needs the confirmation checkbox on the ticket and passes the full safety
                    guard (allowlist, caps, exposure, circuit breakers, fresh non-synthetic quotes). Funds stay at{' '}
                    {real.broker_label}; OmniTrader never holds your money and cannot deposit or withdraw it.
                  </p>
                </div>
              </div>
            ) : (
              <div className="mt-3 rounded-2xl border border-warning/40 bg-warning/[0.06] p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex items-start gap-2.5">
                    <Lock size={16} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
                    <div>
                      <div className="font-display text-sm font-semibold text-gray-50">Real account locked</div>
                      <p className="mt-1 max-w-2xl text-[11.5px] leading-relaxed text-gray-300">
                        Real-money orders are blocked until every server-side step below is complete. Saving{' '}
                        <code className="rounded bg-base/60 px-1 py-px font-mono text-[10.5px] text-gray-200">backend/.env</code>{' '}
                        requires an API restart. Only the server operator (superuser) can change these values.
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant="warning">
                      {doneCount}/{real.checklist.length} complete
                    </Badge>
                    <Badge variant="danger">{pending.length} left</Badge>
                  </div>
                </div>

                <ol className="mt-3 grid gap-2 md:grid-cols-2">
                  {real.checklist.map((step) => (
                    <li
                      key={step.id}
                      className={clsx(
                        'flex items-start gap-2 rounded-xl border px-3 py-2',
                        step.done ? 'border-accent/25 bg-accent/[0.04]' : 'border-warning/25 bg-base/30',
                      )}
                    >
                      {step.done ? (
                        <CheckCircle2 size={13} className="mt-0.5 shrink-0 text-accent" aria-hidden="true" />
                      ) : (
                        <Circle size={13} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
                      )}
                      <div className="min-w-0">
                        <div
                          className={clsx(
                            'font-mono text-[10.5px] font-semibold leading-snug',
                            step.done ? 'text-gray-300' : 'text-gray-100',
                          )}
                        >
                          {step.label}
                        </div>
                        <p className="mt-0.5 text-[10.5px] leading-snug text-gray-500">{step.detail}</p>
                      </div>
                    </li>
                  ))}
                </ol>
              </div>
            )}

            <div className="mt-3 rounded-2xl border border-border/60 bg-base/20 p-4">
              <div className="flex items-start gap-2.5">
                <Building2 size={15} className="mt-0.5 shrink-0 text-info" aria-hidden="true" />
                <div>
                  <h4 className="font-display text-sm font-semibold text-gray-50">
                    Where to open &amp; fund a real account
                  </h4>
                  <p className="mt-1 text-[11px] leading-relaxed text-gray-400">
                    OmniTrader never holds customer funds and cannot accept deposits or withdrawals. You open, verify
                    (KYC) and fund an account directly with a regulated broker or exchange; OmniTrader only sends
                    orders with API keys you configure on the server. Trading involves risk of loss — never deposit
                    money you cannot afford to lose.
                  </p>
                </div>
              </div>

              <ul className="mt-3 grid gap-2.5 lg:grid-cols-2">
                {info.platforms.map((p) => (
                  <li
                    key={p.id}
                    className={clsx(
                      'rounded-xl border p-3',
                      p.recommended
                        ? 'border-accent/40 bg-accent/[0.05]'
                        : 'border-border/50 bg-base/25',
                    )}
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-display text-[13px] font-bold tracking-tight text-gray-50">{p.label}</span>
                      {p.recommended && <Badge variant="success">Recommended</Badge>}
                      {p.live_connected && <Badge variant="danger">Connected live</Badge>}
                      {p.selected && !p.live_connected && <Badge variant="warning">Selected in .env</Badge>}
                      <a
                        href={p.docs}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="ml-auto inline-flex items-center gap-1 font-mono text-[10px] text-info transition hover:text-accent"
                      >
                        {p.link_label ?? 'Open site'}
                        <ExternalLink size={10} aria-hidden="true" />
                      </a>
                    </div>
                    <p className="mt-1.5 text-[11px] leading-snug text-gray-300">
                      <span className="text-gray-500">Assets: </span>
                      {p.assets}
                    </p>
                    <p className="mt-1 text-[11px] leading-snug text-gray-400">
                      <span className="text-gray-500">Funding: </span>
                      {p.deposit}
                    </p>
                    <p className="mt-1 text-[10.5px] leading-snug text-gray-500">{p.availability}</p>
                  </li>
                ))}
              </ul>
            </div>
          </>
        )}
      </Card>

      {activeReal && !realReady && (
        <div className="flex items-start gap-2 rounded-xl border border-border/60 bg-base/25 px-3.5 py-2.5 text-[11px] leading-relaxed text-gray-400">
          <TriangleAlert size={13} className="mt-0.5 shrink-0 text-warning" aria-hidden="true" />
          <span>
            {info.notice} {info.restart_required_note}
          </span>
        </div>
      )}
    </div>
  );
}
