import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  Activity,
  BrainCircuit,
  Check,
  CircleAlert,
  Gauge,
  History,
  Info,
  Radio,
  Scale,
  Search,
  ShieldCheck,
  Sparkles,
  Timer,
  TriangleAlert,
} from 'lucide-react';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';
import { Select } from '../../components/ui/Select';
import type {
  CommunityAgentVote,
  CommunityContextSummary,
  CommunityDelegateResult,
  CommunityEvent,
  CommunityGuildSummary,
  CommunityGuildTally,
  CommunityLimits,
  CommunityRosterAgent,
  CommunitySessionDetail,
  CommunitySessionSummary,
} from '../../types/community';
import {
  PHASES,
  actionBadgeClass,
  actionOrDefault,
  actionTone,
  dateTimeOf,
  fmtPrice,
  guildTone,
  pct,
  phaseIndex,
  phaseLabel,
  signed,
  timeOf,
} from './ui';

// --------------------------------------------------------------------------- //
// Small shared building blocks
// --------------------------------------------------------------------------- //
function PanelHeader({
  id,
  icon,
  title,
  subtitle,
  right,
}: {
  id?: string;
  icon: ReactNode;
  title: string;
  subtitle?: string;
  right?: ReactNode;
}) {
  return (
    <div className="mb-3 flex flex-wrap items-start justify-between gap-x-3 gap-y-2">
      <div className="min-w-0 flex-1 basis-[190px]">
        <h2 id={id} className="flex items-center gap-2 font-display text-sm font-semibold tracking-tight text-gray-100">
          <span
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-accent/25 bg-accent/10 text-accent"
            aria-hidden="true"
          >
            {icon}
          </span>
          <span className="truncate">{title}</span>
        </h2>
        {subtitle && <p className="mt-1 text-[11px] leading-snug text-gray-500">{subtitle}</p>}
      </div>
      {right && <div className="flex max-w-full flex-wrap items-center justify-end gap-1.5">{right}</div>}
    </div>
  );
}

function MiniStat({
  label,
  value,
  valueClass,
}: {
  label: string;
  value: string;
  valueClass?: string;
}) {
  return (
    <div className="min-w-0">
      <div className="truncate font-mono text-[8.5px] uppercase tracking-wider text-gray-500">{label}</div>
      <div className={`mt-0.5 truncate font-mono text-[11px] font-semibold tabular-nums text-gray-200 ${valueClass || ''}`}>
        {value}
      </div>
    </div>
  );
}

function BriefStat({
  label,
  value,
  sub,
  valueClass,
}: {
  label: string;
  value: string;
  sub?: string;
  valueClass?: string;
}) {
  return (
    <div className="min-w-0 rounded-lg border border-border/55 bg-base/35 px-2.5 py-2">
      <div className="truncate font-mono text-[8.5px] uppercase tracking-wider text-gray-500">{label}</div>
      <div className={`mt-0.5 truncate font-display text-xs font-semibold text-gray-100 ${valueClass || ''}`}>{value}</div>
      {sub && <div className="mt-0.5 truncate font-mono text-[9px] text-gray-500">{sub}</div>}
    </div>
  );
}

function fixedOrDash(value: number | null | undefined, digits = 1): string {
  return value != null && Number.isFinite(value) ? value.toFixed(digits) : '—';
}

// --------------------------------------------------------------------------- //
// Hive core overlay (rendered inside HiveCanvas children)
// --------------------------------------------------------------------------- //
export function HiveCore({
  detail,
  agentCount,
  delegateCount,
}: {
  detail: CommunitySessionDetail | null;
  agentCount: number;
  delegateCount: number;
}) {
  const status = detail?.status ?? 'idle';
  const phase = detail?.phase ?? 'idle';
  const progress = detail?.progress ?? 0;

  if (status === 'failed') {
    return (
      <div className="px-1.5 text-center leading-none">
        <span className="block font-mono text-[8px] uppercase tracking-[0.16em] text-danger">Run failed</span>
        <span className="mt-1 block font-display text-sm font-bold text-danger">No verdict</span>
        <span className="mt-1 block font-mono text-[7px] text-gray-500">see status panel</span>
      </div>
    );
  }

  if (status === 'completed') {
    const action = actionOrDefault(detail?.final_action);
    const tone = actionTone(action);
    return (
      <div className="px-1.5 text-center leading-none">
        <span className="block font-mono text-[8px] uppercase tracking-[0.18em] text-gray-500">Consensus</span>
        <span className={`mt-0.5 block font-display text-xl font-bold tracking-tight sm:text-2xl ${tone.text}`}>
          {action}
        </span>
        <span className="mt-1 block font-mono text-[8px] font-semibold text-gray-300">
          {pct(detail?.confidence)} confidence
        </span>
        <span className="mt-0.5 block font-mono text-[7px] uppercase tracking-wider text-gray-500">model agreement</span>
      </div>
    );
  }

  if (status === 'running' || status === 'queued') {
    return (
      <div className="px-1.5 text-center leading-none">
        <span className="flex items-center justify-center gap-1 font-mono text-[7.5px] uppercase tracking-[0.16em] text-accent">
          <span className="status-dot" aria-hidden="true" /> Live
        </span>
        <span className="mt-1 block font-display text-xl font-bold tabular-nums text-gray-50 sm:text-2xl">
          {progress}%
        </span>
        <span className="mt-1 block max-w-[88px] truncate font-mono text-[8px] uppercase tracking-wider text-gray-400">
          {phaseLabel(phase)}
        </span>
      </div>
    );
  }

  return (
    <div className="px-1.5 text-center leading-none">
      <span className="block font-mono text-[7.5px] uppercase tracking-[0.18em] text-accent">AI Hive</span>
      <span className="mt-1 block font-display text-base font-bold text-gray-100 sm:text-lg">Standby</span>
      <span className="mt-1 block font-mono text-[7px] text-gray-500">
        {agentCount} agents · {delegateCount} LLMs
      </span>
    </div>
  );
}

// --------------------------------------------------------------------------- //
// Consensus panel
// --------------------------------------------------------------------------- //
export function ConsensusPanel({ detail }: { detail: CommunitySessionDetail | null }) {
  const consensus = detail?.consensus || {};
  const hasConsensus = Boolean(consensus.action || consensus.summary || (consensus.total_voters || 0) > 0);

  if (!detail || !hasConsensus) {
    const running = Boolean(detail && (detail.status === 'running' || detail.status === 'queued'));
    return (
      <section className="holo-panel p-4 sm:p-5" aria-labelledby="community-consensus-title">
        <PanelHeader
          id="community-consensus-title"
          icon={<Scale size={14} aria-hidden="true" />}
          title="Community verdict"
          subtitle="Weighted blend of deterministic quant-lens votes and live LLM delegate votes."
        />
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border/70 bg-base/30 px-4 py-8 text-center">
          <BrainCircuit size={22} className="text-gray-500" aria-hidden="true" />
          <p className="mt-2 max-w-md text-xs leading-relaxed text-gray-400">
            {running
              ? `Consensus forms once the roster and live delegates finish voting — currently ${phaseLabel(detail?.phase)} at ${detail?.progress ?? 0}%.`
              : 'No consensus yet. Convene the community and the blended verdict, vote split, dissent and chair synthesis will appear here.'}
          </p>
        </div>
      </section>
    );
  }

  const action = actionOrDefault(consensus.action ?? detail.final_action);
  const tone = actionTone(action);
  const counts = consensus.counts ?? { BUY: 0, SELL: 0, HOLD: 0 };
  const totalCount = Math.max(1, counts.BUY + counts.SELL + counts.HOLD);
  const quant = consensus.quant;
  const llm = consensus.llm;
  const synth = detail.synthesis || {};
  const risks = consensus.key_risks ?? [];
  const dissentGuilds = consensus.dissent_guilds ?? [];
  const dissentDelegates = consensus.dissent_delegates ?? [];
  const netScore = consensus.net_score ?? 0;
  const synthRisks = synth.key_risks ?? [];

  return (
    <section className="holo-panel p-4 sm:p-5" aria-labelledby="community-consensus-title">
      <PanelHeader
        id="community-consensus-title"
        icon={<Scale size={14} aria-hidden="true" />}
        title="Community verdict"
        subtitle="Blended from every quant-lens vote and every healthy live LLM delegate."
        right={
          <>
            {detail.degraded && <Badge variant="warning">Quant-only fallback</Badge>}
            {detail.llm_used && <Badge variant="info">{llm?.count ?? 0} live LLM blended</Badge>}
            {detail.free_llm_used && <Badge variant="success">FREE route used</Badge>}
          </>
        }
      />

      <div className="flex flex-wrap items-end gap-x-5 gap-y-3">
        <div className="flex items-center gap-3">
          <div
            className={`rounded-2xl border px-4 py-2.5 shadow-[inset_0_1px_0_rgba(255,255,255,0.08)] ${tone.bg} ${tone.border}`}
          >
            <span className={`font-display text-2xl font-bold tracking-tight sm:text-3xl ${tone.text}`}>{action}</span>
          </div>
          <div>
            <div className="font-display text-2xl font-bold leading-none tabular-nums text-gray-50 sm:text-3xl">
              {pct(consensus.confidence ?? detail.confidence)}
            </div>
            <div className="mt-1 font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">model confidence</div>
          </div>
        </div>
        <div className="flex w-full flex-wrap items-center justify-between gap-x-5 gap-y-1 sm:w-auto sm:flex-1 sm:justify-end">
          <div>
            <div className="font-mono text-[8.5px] uppercase tracking-wider text-gray-500">Voters</div>
            <div className="mt-0.5 font-mono text-sm font-semibold tabular-nums text-gray-100">
              {consensus.total_voters ?? 0}
            </div>
          </div>
          <div>
            <div className="font-mono text-[8.5px] uppercase tracking-wider text-gray-500">Net score</div>
            <div
              className={`mt-0.5 font-mono text-sm font-semibold tabular-nums ${
                netScore > 0 ? 'text-accent' : netScore < 0 ? 'text-danger' : 'text-gray-200'
              }`}
            >
              {signed(netScore)}
            </div>
          </div>
          <div>
            <div className="font-mono text-[8.5px] uppercase tracking-wider text-gray-500">Weighted agreement</div>
            <div className="mt-0.5 font-mono text-sm font-semibold tabular-nums text-gray-100">
              {pct(consensus.agreement)}
            </div>
          </div>
        </div>
      </div>
      <p className="mt-1.5 text-[10.5px] leading-snug text-gray-500">
        Confidence reflects weighted agreement among voters — not accuracy, win rate or an expected return.
      </p>

      {/* Vote split */}
      <div className="mt-4 space-y-1.5">
        <div
          className="flex h-2.5 w-full overflow-hidden rounded-full bg-border/50"
          role="img"
          aria-label={`Vote split: ${counts.BUY} buy, ${counts.SELL} sell, ${counts.HOLD} hold`}
        >
          {counts.BUY > 0 && (
            <span className="h-full bg-accent" style={{ width: `${(counts.BUY / totalCount) * 100}%` }} />
          )}
          {counts.SELL > 0 && (
            <span className="h-full bg-danger" style={{ width: `${(counts.SELL / totalCount) * 100}%` }} />
          )}
          {counts.HOLD > 0 && (
            <span className="h-full bg-info/70" style={{ width: `${(counts.HOLD / totalCount) * 100}%` }} />
          )}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-[10px]">
          <span className="text-accent">
            <span className="mr-1 inline-block h-2 w-2 rounded-sm bg-accent align-middle" aria-hidden="true" />
            BUY {counts.BUY} · {Math.round((counts.BUY / totalCount) * 100)}%
          </span>
          <span className="text-danger">
            <span className="mr-1 inline-block h-2 w-2 rounded-sm bg-danger align-middle" aria-hidden="true" />
            SELL {counts.SELL} · {Math.round((counts.SELL / totalCount) * 100)}%
          </span>
          <span className="text-gray-300">
            <span className="mr-1 inline-block h-2 w-2 rounded-sm bg-info/70 align-middle" aria-hidden="true" />
            HOLD {counts.HOLD} · {Math.round((counts.HOLD / totalCount) * 100)}%
          </span>
        </div>
      </div>

      {consensus.summary && (
        <p className="mt-3 rounded-xl border border-border/60 bg-base/35 px-3 py-2.5 text-xs leading-relaxed text-gray-300">
          {consensus.summary}
        </p>
      )}

      {/* Quant vs LLM breakdown */}
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <div className="rounded-xl border border-border/60 bg-base/35 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-[9px] uppercase tracking-[0.16em] text-gray-500">
              Deterministic quant lenses
            </span>
            {quant?.count ? (
              <span className={`font-mono text-[10px] font-bold ${actionTone(quant.action).text}`}>
                {actionOrDefault(quant.action)}
              </span>
            ) : (
              <span className="font-mono text-[10px] text-gray-500">—</span>
            )}
          </div>
          <div className="mt-1.5 font-display text-lg font-bold text-gray-100">
            {quant?.count ?? 0}{' '}
            <span className="font-sans text-[11px] font-normal text-gray-500">agents voted</span>
          </div>
          <div className="mt-2 grid grid-cols-3 gap-2">
            <MiniStat label="Net" value={signed(quant?.net_score)} />
            <MiniStat label="Avg conf" value={pct(quant?.avg_confidence)} />
            <MiniStat label="Agree" value={pct(quant?.agreement)} />
          </div>
          <p className="mt-2 text-[10px] leading-snug text-gray-500">
            Formulas evaluated on the live market brief. No LLM calls — deterministic and repeatable.
          </p>
        </div>

        <div className="rounded-xl border border-border/60 bg-base/35 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-[9px] uppercase tracking-[0.16em] text-gray-500">
              Live LLM delegates
            </span>
            {llm?.count ? (
              <span className={`font-mono text-[10px] font-bold ${actionTone(llm.action).text}`}>
                {actionOrDefault(llm.action)}
              </span>
            ) : (
              <span className="font-mono text-[10px] text-gray-500">no votes</span>
            )}
          </div>
          <div className="mt-1.5 font-display text-lg font-bold text-gray-100">
            {llm?.count ?? 0}{' '}
            <span className="font-sans text-[11px] font-normal text-gray-500">
              of {detail.delegate_count || 0} responded
            </span>
          </div>
          <div className="mt-2 grid grid-cols-3 gap-2">
            <MiniStat label="Net" value={signed(llm?.net_score)} />
            <MiniStat label="Avg conf" value={pct(llm?.avg_confidence)} />
            <MiniStat label="Weight" value={llm?.weight != null ? llm.weight.toFixed(1) : '—'} />
          </div>
          <p className="mt-2 text-[10px] leading-snug text-gray-500">
            {llm?.count
              ? `Real provider calls. Blend weight ${llm.weight?.toFixed(1) ?? '0'} (${llm.weight_per_delegate?.toFixed(1) ?? '0'} base per delegate vs ${quant?.weight?.toFixed(1) ?? '0'} quant weight).`
              : 'No live delegate vote counted — this verdict is the deterministic quant-lens consensus.'}
          </p>
        </div>
      </div>

      {/* Chair synthesis */}
      <div className="mt-3 rounded-xl border border-purple/25 bg-purple/[0.05] p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 font-mono text-[9px] uppercase tracking-[0.16em] text-purple">
            <Sparkles size={12} aria-hidden="true" /> Chair synthesis
          </span>
          {synth.used ? (
            <span className="flex min-w-0 flex-wrap items-center gap-1.5 font-mono text-[9px] text-gray-400">
              <span className="max-w-[190px] truncate text-gray-300">{synth.label || synth.provider || 'LLM'}</span>
              {synth.is_free && (
                <span className="rounded border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wider text-accent">
                  FREE
                </span>
              )}
              {synth.latency_ms != null && <span>{synth.latency_ms} ms</span>}
            </span>
          ) : (
            <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">not used</span>
          )}
        </div>
        {synth.used ? (
          <>
            <p className="mt-2 text-xs leading-relaxed text-gray-200">{synth.summary}</p>
            <div className="mt-2 grid gap-2 sm:grid-cols-2">
              {synth.consensus_note && (
                <div className="rounded-lg border border-border/50 bg-base/35 p-2">
                  <div className="font-mono text-[8.5px] uppercase tracking-wider text-gray-500">
                    Chair read on the room
                  </div>
                  <p className="mt-1 text-[11px] leading-snug text-gray-300">{synth.consensus_note}</p>
                </div>
              )}
              {synth.what_would_change && (
                <div className="rounded-lg border border-border/50 bg-base/35 p-2">
                  <div className="font-mono text-[8.5px] uppercase tracking-wider text-gray-500">
                    What would change the view
                  </div>
                  <p className="mt-1 text-[11px] leading-snug text-gray-300">{synth.what_would_change}</p>
                </div>
              )}
            </div>
            {synthRisks.length > 0 && (
              <ul className="mt-2 flex flex-wrap gap-1.5">
                {synthRisks.map((risk, i) => (
                  <li
                    key={i}
                    className="max-w-full truncate rounded-md border border-warning/25 bg-warning/[0.06] px-2 py-0.5 text-[10.5px] text-gray-200"
                    title={risk}
                  >
                    {risk}
                  </li>
                ))}
              </ul>
            )}
          </>
        ) : (
          <p className="mt-2 text-[11px] leading-snug text-gray-400">
            {detail.status === 'completed'
              ? synth.error
                ? `Chair synthesis unavailable: ${synth.error}`
                : 'Chair synthesis was skipped — no healthy LLM delegate was available, so this verdict is the deterministic quant-lens consensus only.'
              : 'The single chair call runs on the first healthy delegate once delegate votes are in.'}
          </p>
        )}
      </div>

      {risks.length > 0 && (
        <div className="mt-3">
          <div className="font-mono text-[9px] uppercase tracking-[0.16em] text-gray-500">Key risks surfaced</div>
          <ul className="mt-1.5 flex flex-wrap gap-1.5">
            {risks.map((risk, i) => (
              <li
                key={`${risk}-${i}`}
                className="max-w-full rounded-lg border border-warning/25 bg-warning/[0.06] px-2 py-1 text-[11px] leading-snug text-gray-200"
              >
                {risk}
              </li>
            ))}
          </ul>
        </div>
      )}

      {(dissentGuilds.length > 0 || dissentDelegates.length > 0) && (
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          {dissentGuilds.length > 0 && (
            <div>
              <div className="font-mono text-[9px] uppercase tracking-[0.16em] text-gray-500">Dissenting guilds</div>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {dissentGuilds.map((g) => (
                  <span
                    key={g.id}
                    className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-border/60 bg-base/35 px-2 py-1 text-[10px] text-gray-300"
                  >
                    <span className="truncate font-display font-semibold text-gray-200">{g.name}</span>
                    <span className={`shrink-0 font-mono text-[9px] font-bold ${actionTone(g.lean).text}`}>
                      {g.lean} {signed(g.net_score)}
                    </span>
                  </span>
                ))}
              </div>
            </div>
          )}
          {dissentDelegates.length > 0 && (
            <div>
              <div className="font-mono text-[9px] uppercase tracking-[0.16em] text-gray-500">Dissenting delegates</div>
              <ul className="mt-1.5 space-y-1.5">
                {dissentDelegates.map((d, i) => (
                  <li
                    key={`${d.label}-${i}`}
                    className="rounded-lg border border-border/60 bg-base/35 px-2 py-1.5 text-[11px]"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-display font-semibold text-gray-200">{d.label}</span>
                      <span className={`shrink-0 font-mono text-[9px] font-bold ${actionTone(d.action).text}`}>
                        {d.action} · {pct(d.confidence)}
                      </span>
                    </div>
                    <p className="mt-0.5 line-clamp-2 text-[10.5px] leading-snug text-gray-400">{d.rationale}</p>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      <p className="mt-3 flex items-start gap-1.5 text-[10px] leading-snug text-gray-500">
        <Info size={12} className="mt-0.5 shrink-0" aria-hidden="true" />
        <span>
          {consensus.note ||
            'Model confidence and weighted agreement, not accuracy. Quant-lens agents are deterministic formulas on the live brief; LLM delegates are real provider calls. Research only.'}
        </span>
      </p>
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Guild board
// --------------------------------------------------------------------------- //
export function GuildBoardPanel({
  guilds,
  tallies,
}: {
  guilds: CommunityGuildSummary[];
  tallies?: CommunityGuildTally[];
}) {
  const tallyById = useMemo(() => {
    const map = new Map<string, CommunityGuildTally>();
    for (const t of tallies || []) map.set(t.id, t);
    return map;
  }, [tallies]);

  return (
    <section className="holo-panel p-4 sm:p-5" aria-labelledby="community-guilds-title">
      <PanelHeader
        id="community-guilds-title"
        icon={<Gauge size={14} aria-hidden="true" />}
        title="Guild board"
        subtitle="Ten lens families. Each tile shows the confidence-weighted lean of its quant-lens agents for the selected run."
        right={<Badge variant="neutral">{guilds.length} guilds</Badge>}
      />
      <div className="grid gap-2.5 sm:grid-cols-2">
        {guilds.map((guild) => {
          const tally = tallyById.get(guild.id);
          const net = tally?.net_score ?? 0;
          const width = `${Math.min(50, Math.abs(net) * 50)}%`;
          return (
            <div key={guild.id} className="rounded-xl border border-border/60 bg-base/40 p-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                  <span
                    className={`shrink-0 rounded-md border px-1.5 py-0.5 font-mono text-[9px] font-bold ${guildTone(guild.id)}`}
                  >
                    {guild.short}
                  </span>
                  <span className="truncate font-display text-xs font-semibold text-gray-100">{guild.name}</span>
                </div>
                <span className="shrink-0 font-mono text-[9px] text-gray-500">{guild.count} agents</span>
              </div>
              {tally ? (
                <>
                  <div className="relative mt-2.5 h-1.5 w-full rounded-full bg-border/50" aria-hidden="true">
                    <span className="absolute left-1/2 top-0 h-full w-px -translate-x-1/2 bg-border" />
                    <span
                      className={`absolute top-0 h-full rounded-full ${
                        net >= 0 ? 'left-1/2 bg-accent' : 'right-1/2 bg-danger'
                      }`}
                      style={{ width }}
                    />
                  </div>
                  <div className="mt-1.5 flex items-center justify-between gap-2">
                    <span className={`font-mono text-[9.5px] font-bold uppercase tracking-wider ${actionTone(tally.lean).text}`}>
                      Lean {tally.lean}
                    </span>
                    <span className="font-mono text-[9px] tabular-nums text-gray-400">
                      net {signed(net)} · agree {pct(tally.agreement)}
                    </span>
                  </div>
                  <div className="mt-1 font-mono text-[9px] text-gray-500">
                    B {tally.counts.BUY} · S {tally.counts.SELL} · H {tally.counts.HOLD}
                  </div>
                </>
              ) : (
                <p className="mt-1.5 line-clamp-2 text-[11px] leading-snug text-gray-500">{guild.description}</p>
              )}
            </div>
          );
        })}
      </div>
      <p className="mt-3 text-[10px] leading-snug text-gray-500">
        Guild lean uses only the deterministic quant-lens votes; live LLM delegates are tallied separately above.
      </p>
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Agent explorer (all 400 roster members)
// --------------------------------------------------------------------------- //
export function AgentExplorerPanel({
  roster,
  agents,
  guilds,
  selectedAgentId,
  onSelect,
  revealRequest,
}: {
  roster: CommunityRosterAgent[];
  agents: CommunityAgentVote[];
  guilds: CommunityGuildSummary[];
  selectedAgentId: string | null;
  onSelect: (agentId: string) => void;
  revealRequest?: { id: string; tick: number } | null;
}) {
  const [query, setQuery] = useState('');
  const [guildFilter, setGuildFilter] = useState('all');
  const [actionFilter, setActionFilter] = useState('all');
  const [visible, setVisible] = useState(80);
  const listRef = useRef<HTMLDivElement | null>(null);
  const revealedTickRef = useRef<number | null>(null);

  // When an agent is picked from the hive, clear any stale explorer filters
  // and focus its guild so the selected row is always rendered.
  useEffect(() => {
    if (!revealRequest) return;
    const picked = roster.find((agent) => agent.id === revealRequest.id);
    if (!picked) return;
    setQuery('');
    setGuildFilter(picked.guild);
    setActionFilter('all');
    setVisible(80);
  }, [revealRequest, roster]);

  // Once the filtered rows are committed, scroll the inner list (not the
  // page) so the highlighted row sits centred in view. Runs after commit
  // rather than on a timer, so it also works when frames are throttled.
  useEffect(() => {
    if (!revealRequest || revealedTickRef.current === revealRequest.tick) return;
    const list = listRef.current;
    const row = list?.querySelector<HTMLElement>(`[data-agent-id="${revealRequest.id}"]`);
    if (!list || !row) return;
    revealedTickRef.current = revealRequest.tick;
    const lr = list.getBoundingClientRect();
    const rr = row.getBoundingClientRect();
    const delta = rr.top - lr.top - (lr.height - rr.height) / 2;
    list.scrollTo({ top: Math.max(0, list.scrollTop + delta), behavior: 'instant' });
  });

  const voteById = useMemo(() => {
    const map = new Map<string, CommunityAgentVote>();
    for (const v of agents) map.set(v.id, v);
    return map;
  }, [agents]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return roster.filter((agent) => {
      if (guildFilter !== 'all' && agent.guild !== guildFilter) return false;
      const vote = voteById.get(agent.id);
      if (actionFilter !== 'all' && (!vote || vote.action !== actionFilter)) return false;
      if (!q) return true;
      const hay = `${agent.name} ${agent.id} ${agent.role} ${agent.lens} ${agent.guild_name} ${vote?.rationale || ''}`.toLowerCase();
      return hay.includes(q);
    });
  }, [roster, voteById, guildFilter, actionFilter, query]);

  const shown = filtered.slice(0, visible);
  const selectedRoster = selectedAgentId ? roster.find((a) => a.id === selectedAgentId) || null : null;
  const selectedVote = selectedAgentId ? voteById.get(selectedAgentId) || null : null;
  const hasVotes = agents.length > 0;

  return (
    <section className="holo-panel p-4 sm:p-5" aria-labelledby="community-agents-title">
      <PanelHeader
        id="community-agents-title"
        icon={<Search size={14} aria-hidden="true" />}
        title="Agent explorer"
        subtitle="Every quant-lens persona in the roster. Click a node in the hive or a row below to inspect its lens and latest rationale."
        right={
          <Badge variant="neutral">
            {agents.length > 0 ? `${agents.length} voted` : `${roster.length} agents`}
          </Badge>
        }
      />

      {selectedRoster && (
        <div className="mb-3 rounded-xl border border-accent/30 bg-accent/[0.05] p-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`rounded-md border px-1.5 py-0.5 font-mono text-[9px] font-bold ${guildTone(selectedRoster.guild)}`}
                >
                  {selectedRoster.id}
                </span>
                <span className="truncate font-display text-sm font-semibold text-gray-100">{selectedRoster.name}</span>
              </div>
              <div className="mt-0.5 font-mono text-[9px] uppercase tracking-wider text-gray-500">
                {selectedRoster.guild_name} · {selectedRoster.role}
              </div>
            </div>
            {selectedVote ? (
              <div className="flex items-center gap-2">
                <span className={actionBadgeClass(selectedVote.action, 'md')}>{selectedVote.action}</span>
                <div className="text-right">
                  <div className="font-mono text-xs font-semibold tabular-nums text-gray-100">
                    {pct(selectedVote.confidence)}
                  </div>
                  <div className="font-mono text-[8px] uppercase tracking-wider text-gray-500">confidence</div>
                </div>
              </div>
            ) : (
              <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">no vote in this run</span>
            )}
          </div>
          <p className="mt-2 text-[11px] leading-relaxed text-gray-300">
            <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">Lens: </span>
            {selectedRoster.lens}
          </p>
          {selectedVote && (
            <p className="mt-1.5 rounded-lg border border-border/50 bg-base/40 px-2.5 py-2 text-[11px] leading-relaxed text-gray-300">
              <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">
                Rationale · score {signed(selectedVote.score)}:{' '}
              </span>
              {selectedVote.rationale}
            </p>
          )}
        </div>
      )}

      <div className="grid gap-2.5 sm:grid-cols-[minmax(0,1fr)_170px_150px]">
        <Input
          label="Search agents"
          icon={<Search size={14} aria-hidden="true" />}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setVisible(80);
          }}
          placeholder="Name, role, lens…"
          aria-label="Search community agents"
          maxLength={80}
        />
        <div>
          <label
            htmlFor="community-guild-filter"
            className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
          >
            Guild
          </label>
          <Select
            id="community-guild-filter"
            value={guildFilter}
            onChange={(e) => {
              setGuildFilter(e.target.value);
              setVisible(80);
            }}
          >
            <option value="all">All guilds ({roster.length})</option>
            {guilds.map((g) => (
              <option key={g.id} value={g.id}>
                {g.name} ({g.count})
              </option>
            ))}
          </Select>
        </div>
        <div>
          <label
            htmlFor="community-action-filter"
            className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400"
          >
            Vote
          </label>
          <Select
            id="community-action-filter"
            value={actionFilter}
            onChange={(e) => {
              setActionFilter(e.target.value);
              setVisible(80);
            }}
          >
            <option value="all">All votes</option>
            <option value="BUY">BUY</option>
            <option value="SELL">SELL</option>
            <option value="HOLD">HOLD</option>
          </Select>
        </div>
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 font-mono text-[9px] text-gray-500">
        <span>
          Showing {shown.length} of {filtered.length} agents
          {filtered.length !== roster.length ? ` · filtered from ${roster.length}` : ''}
        </span>
        {!hasVotes && <span>Votes appear during the quant phase of a run.</span>}
      </div>

      <div ref={listRef} className="community-scroll mt-2 max-h-[360px] space-y-0.5 overflow-y-auto pr-1">
        {shown.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border/70 bg-base/30 px-3 py-6 text-center text-xs text-gray-400">
            No agents match those filters.
          </p>
        ) : (
          shown.map((agent) => {
            const vote = voteById.get(agent.id);
            const selected = selectedAgentId === agent.id;
            return (
              <button
                key={agent.id}
                type="button"
                data-agent-id={agent.id}
                onClick={() => onSelect(agent.id)}
                aria-pressed={selected}
                className={`flex w-full items-center gap-2.5 rounded-lg border px-2.5 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                  selected
                    ? 'border-accent/50 bg-accent/10'
                    : 'border-transparent hover:border-border/70 hover:bg-elevated/50'
                }`}
              >
                <span
                  className={`h-2 w-2 shrink-0 rounded-full ${vote ? actionTone(vote.action).dot : 'bg-gray-600'}`}
                  aria-hidden="true"
                />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="truncate font-display text-xs font-semibold text-gray-100">{agent.name}</span>
                    <span className="hidden shrink-0 font-mono text-[9px] uppercase tracking-wider text-gray-500 sm:inline">
                      {agent.role}
                    </span>
                  </span>
                  <span className="mt-0.5 block truncate text-[10.5px] text-gray-500">
                    {vote ? vote.rationale : agent.lens}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-2">
                  {vote ? (
                    <>
                      <span className="font-mono text-[9px] tabular-nums text-gray-400">{pct(vote.confidence)}</span>
                      <span className={actionBadgeClass(vote.action)}>{vote.action}</span>
                    </>
                  ) : (
                    <span className="rounded-md border border-border/60 bg-elevated/40 px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider text-gray-500">
                      idle
                    </span>
                  )}
                </span>
              </button>
            );
          })
        )}
      </div>

      {visible < filtered.length && (
        <div className="mt-2 flex justify-center">
          <Button type="button" variant="secondary" size="sm" onClick={() => setVisible((v) => v + 80)}>
            Show {Math.min(80, filtered.length - visible)} more
          </Button>
        </div>
      )}
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Delegates panel
// --------------------------------------------------------------------------- //
function DelegateCard({ delegate: d }: { delegate: CommunityDelegateResult }) {
  const ok = d.status === 'ok';
  const failed = d.status === 'error';
  const queued = d.status === 'queued';
  const waiting = queued || d.status === 'configured';
  const risks = d.key_risks || [];

  return (
    <li
      className={`rounded-xl border p-3 ${
        failed ? 'border-danger/30 bg-danger/[0.04]' : 'border-border/60 bg-base/40'
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate font-display text-xs font-semibold text-gray-100" title={d.label || d.provider}>
            {d.label || d.provider}
          </div>
          <div className="mt-0.5 truncate font-mono text-[9px] text-gray-500" title={`${d.provider} / ${d.model}`}>
            {d.provider} / {d.model}
          </div>
        </div>
        <span
          className={`inline-flex shrink-0 items-center rounded-full border px-1.5 py-0.5 font-mono text-[8.5px] font-bold uppercase tracking-wider ${
            d.is_free
              ? 'border-accent/45 bg-accent/10 text-accent shadow-[0_0_16px_-8px_rgb(var(--color-accent)/0.9)]'
              : 'border-border/70 bg-elevated/60 text-gray-300'
          }`}
        >
          {d.is_free ? 'FREE' : 'Configured'}
        </span>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        {ok ? (
          <>
            <span className={actionBadgeClass(d.action)}>{actionOrDefault(d.action)}</span>
            <span className="font-mono text-[10px] text-gray-300">{pct(d.confidence)} conf</span>
          </>
        ) : failed ? (
          <span className="inline-flex items-center gap-1 rounded-md border border-danger/40 bg-danger/10 px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase tracking-wider text-danger">
            <CircleAlert size={10} aria-hidden="true" /> Failed
          </span>
        ) : waiting ? (
          <span
            className={`inline-flex items-center gap-1 font-mono text-[9px] uppercase tracking-wider ${
              queued ? 'text-warning' : 'text-info'
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${queued ? 'animate-pulse bg-warning' : 'bg-info'}`}
              aria-hidden="true"
            />
            {queued ? 'Queued' : 'Standing by'}
          </span>
        ) : (
          <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">{d.status}</span>
        )}
        <span className="ml-auto flex items-center gap-1.5 font-mono text-[8.5px] uppercase tracking-wider text-gray-500">
          {d.latency_ms != null && <span className="tabular-nums">{d.latency_ms} ms</span>}
          <span>{d.source === 'env' ? 'server env' : d.source === 'saved' ? 'saved provider' : d.source}</span>
        </span>
      </div>

      {ok && d.rationale && (
        <p className="mt-2 line-clamp-4 text-[11px] leading-snug text-gray-300">{d.rationale}</p>
      )}
      {failed && d.error && (
        <p className="mt-2 line-clamp-3 text-[11px] leading-snug text-danger/90" title={d.error}>
          {d.error}
        </p>
      )}
      {ok && risks.length > 0 && (
        <ul className="mt-1.5 flex flex-wrap gap-1">
          {risks.slice(0, 3).map((risk, i) => (
            <li
              key={`${risk}-${i}`}
              className="max-w-full truncate rounded border border-warning/25 bg-warning/[0.06] px-1.5 py-0.5 text-[10px] text-gray-300"
              title={risk}
            >
              {risk}
            </li>
          ))}
        </ul>
      )}
      {ok && d.invalidation && (
        <p className="mt-1.5 text-[10px] leading-snug text-gray-500">
          <span className="font-mono uppercase tracking-wider">Invalidation: </span>
          {d.invalidation}
        </p>
      )}
    </li>
  );
}

export function DelegatesPanel({
  delegates,
  live,
  status,
  providerCount,
  maxDelegates,
}: {
  delegates: CommunityDelegateResult[];
  live: boolean;
  status?: string;
  providerCount: number;
  maxDelegates: number;
}) {
  const running = status === 'queued' || status === 'running';
  const okCount = delegates.filter((d) => d.status === 'ok').length;
  const errorCount = delegates.filter((d) => d.status === 'error').length;
  const queuedCount = delegates.filter((d) => d.status === 'queued').length;

  return (
    <section className="holo-panel p-4" aria-labelledby="community-delegates-title">
      <PanelHeader
        id="community-delegates-title"
        icon={<Radio size={14} aria-hidden="true" />}
        title="Live LLM delegates"
        subtitle="Every server-configured provider — env keys and your enabled saved providers — deduplicated, primary and free route first."
        right={
          <Badge variant="neutral">
            {delegates.length}/{maxDelegates}
          </Badge>
        }
      />

      {running && live && (okCount > 0 || errorCount > 0 || queuedCount > 0) && (
        <div className="mb-2 flex flex-wrap gap-x-3 gap-y-1 font-mono text-[9px] uppercase tracking-wider text-gray-500">
          <span className="text-accent">{okCount} responded</span>
          {queuedCount > 0 && <span className="text-warning">{queuedCount} queued</span>}
          {errorCount > 0 && <span className="text-danger">{errorCount} failed</span>}
        </div>
      )}

      {delegates.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border/70 bg-base/30 px-3 py-4 text-xs leading-relaxed text-gray-400">
          {providerCount === 0
            ? 'No LLM provider is configured on this server yet. Add one in Settings or set an env API key — until then community runs use the deterministic quant-lens roster only.'
            : 'No delegate is available for the selected run.'}
        </p>
      ) : (
        <ul className="space-y-2">
          {delegates.map((d) => (
            <DelegateCard key={d.key} delegate={d} />
          ))}
        </ul>
      )}

      <p className="mt-2.5 flex items-start gap-1.5 text-[10px] leading-snug text-gray-500">
        <ShieldCheck size={12} className="mt-0.5 shrink-0" aria-hidden="true" />
        <span>
          Delegates are chosen server-side only — clients never pick a provider, model, endpoint or key. Errors are redacted.
          {live && status === 'completed' && ' Bounded concurrency, timeouts and token caps apply to every call.'}
        </span>
      </p>
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Run status panel
// --------------------------------------------------------------------------- //
export function RunStatusPanel({ detail }: { detail: CommunitySessionDetail | null }) {
  if (!detail) {
    return (
      <section className="holo-panel p-4" aria-labelledby="community-run-title">
        <PanelHeader
          id="community-run-title"
          icon={<Activity size={14} aria-hidden="true" />}
          title="Run status"
          subtitle="Live phase, progress and any interruption for the selected run."
        />
        <p className="rounded-xl border border-dashed border-border/70 bg-base/30 px-3 py-4 text-xs leading-relaxed text-gray-400">
          No community run selected yet. Convene the hive above and every phase — brief, quant roster, LLM delegates,
          synthesis, consensus — is tracked here.
        </p>
      </section>
    );
  }

  const running = detail.status === 'queued' || detail.status === 'running';
  const completed = detail.status === 'completed';
  const failed = detail.status === 'failed';
  const curIdx = phaseIndex(detail.phase);
  const progress = Math.max(0, Math.min(100, detail.progress || 0));

  return (
    <section className="holo-panel p-4" aria-labelledby="community-run-title">
      <PanelHeader
        id="community-run-title"
        icon={<Activity size={14} aria-hidden="true" />}
        title="Run status"
        subtitle="Live phase, progress and any interruption for the selected run."
        right={
          failed ? (
            <Badge variant="danger">Failed</Badge>
          ) : completed ? (
            <Badge variant="success">Complete</Badge>
          ) : (
            <Badge variant="info">{detail.status === 'queued' ? 'Queued' : 'Running'}</Badge>
          )
        }
      />

      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-display text-lg font-bold tracking-tight text-gray-50">{detail.symbol}</span>
          <span className="holo-chip !py-0.5">{detail.interval}</span>
          <span className="holo-chip !py-0.5">
            {detail.horizon_bars} bar{detail.horizon_bars === 1 ? '' : 's'}
          </span>
        </div>
        <span className="font-mono text-[9px] text-gray-500">
          {detail.agent_count} agents · {detail.delegate_count} LLM{detail.delegate_count === 1 ? '' : 's'}
        </span>
      </div>
      <div className="mt-1 font-mono text-[9px] text-gray-500">
        Started {dateTimeOf(detail.started_at || detail.created_at)}
        {detail.completed_at ? ` · Finished ${dateTimeOf(detail.completed_at)}` : ''}
      </div>

      <div className="mt-3">
        <div className="flex items-center justify-between font-mono text-[9px] uppercase tracking-wider text-gray-500">
          <span>{running ? phaseLabel(detail.phase) : completed ? 'All phases complete' : 'Failed'}</span>
          <span className="tabular-nums text-gray-300">{progress}%</span>
        </div>
        <div
          className="progress-track mt-1.5"
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={progress}
          aria-label="Community run progress"
        >
          <div
            className="progress-fill transition-[width] duration-500"
            style={{ width: `${progress}%` }}
          />
        </div>
      </div>

      {!failed && (
        <ol className="mt-3 flex flex-wrap gap-1.5" aria-label="Community reasoning phases">
          {PHASES.map((p, i) => {
            const skipped = completed && p.id === 'synthesis' && !detail.synthesis?.used;
            const isActive = running && i === curIdx;
            const isDone = completed ? !skipped : running && curIdx >= 0 && i < curIdx;
            const cls = isActive
              ? 'border-accent/60 bg-accent/15 text-accent shadow-[0_0_18px_-8px_rgb(var(--color-accent)/0.9)]'
              : isDone
                ? 'border-accent/30 bg-accent/[0.07] text-accent/90'
                : skipped
                  ? 'border-border/50 bg-transparent text-gray-600'
                  : 'border-border/50 bg-base/30 text-gray-500';
            return (
              <li
                key={p.id}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 font-mono text-[9px] uppercase tracking-wider ${cls}`}
                title={skipped ? `${p.label} — skipped (no healthy LLM delegate)` : p.label}
              >
                {isActive ? (
                  <span className="status-dot" aria-hidden="true" />
                ) : isDone ? (
                  <Check size={10} aria-hidden="true" />
                ) : (
                  <span className="h-1.5 w-1.5 rounded-full border border-current" aria-hidden="true" />
                )}
                {p.short}
                {skipped && <span className="sr-only"> (skipped)</span>}
              </li>
            );
          })}
        </ol>
      )}

      {detail.error && (
        <div
          role="alert"
          className="mt-3 flex items-start gap-2 rounded-xl border border-danger/40 bg-danger/10 px-3 py-2 text-[11px] leading-snug text-danger"
        >
          <CircleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>{detail.error}</span>
        </div>
      )}
      {completed && detail.degraded && (
        <div className="mt-3 flex items-start gap-2 rounded-xl border border-warning/35 bg-warning/[0.07] px-3 py-2 text-[11px] leading-snug text-warning">
          <TriangleAlert size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>
            Degraded run: no live LLM delegate produced a usable vote, so the verdict is the deterministic quant-lens
            consensus only.
          </span>
        </div>
      )}
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Quant brief panel
// --------------------------------------------------------------------------- //
export function BriefPanel({ summary }: { summary?: CommunityContextSummary | null }) {
  if (!summary || !summary.symbol) return null;

  const raw = summary.raw_ensemble || {};
  const hc = summary.high_conviction || {};
  const ind = summary.indicators || {};
  const hist = summary.historical || {};
  const histRaw = hist.raw || {};
  const derived = summary.derived || {};
  const macro = summary.macro || {};
  const news = summary.news || {};
  const ff = summary.forex_factory || {};

  const feedBadge = summary.delayed
    ? { label: 'Delayed feed', variant: 'warning' as const }
    : summary.live
      ? { label: 'Live feed', variant: 'success' as const }
      : { label: `Source: ${summary.source || 'unknown'}`, variant: 'neutral' as const };

  const contextChips: { label: string; value: string; tone: string }[] = [
    {
      label: 'Macro',
      value: macro.available ? `${macro.stance} ${signed(macro.score)}` : 'unavailable',
      tone: macro.available ? 'border-info/30 bg-info/[0.06] text-gray-200' : 'border-border/60 bg-base/30 text-gray-500',
    },
    {
      label: 'News',
      value: news.available ? `${news.sentiment} · ${news.count ?? 0} item(s)` : 'unavailable',
      tone: news.available ? 'border-purple/30 bg-purple/[0.06] text-gray-200' : 'border-border/60 bg-base/30 text-gray-500',
    },
    {
      label: 'Event risk',
      value: !ff.available
        ? 'calendar unavailable'
        : ff.high_impact_within_minutes != null
          ? `high-impact in ${ff.high_impact_within_minutes}m`
          : ff.next_high_impact || 'clear within 60m',
      tone:
        ff.available && ff.high_impact_within_minutes != null
          ? 'border-warning/40 bg-warning/[0.08] text-warning'
          : 'border-border/60 bg-base/30 text-gray-300',
    },
  ];

  return (
    <section className="holo-panel p-4" aria-labelledby="community-brief-title">
      <PanelHeader
        id="community-brief-title"
        icon={<Gauge size={14} aria-hidden="true" />}
        title="Quant brief"
        subtitle="The real market snapshot every agent and delegate reasons over."
        right={<Badge variant={feedBadge.variant}>{feedBadge.label}</Badge>}
      />

      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex items-baseline gap-2">
          <span className="font-display text-lg font-bold tracking-tight text-gray-50">{summary.symbol}</span>
          <span className="font-mono text-[10px] text-gray-500">{summary.interval}</span>
        </div>
        <div className="text-right">
          <div className="font-mono text-sm font-semibold tabular-nums text-gray-100">{fmtPrice(summary.price)}</div>
          <div className="font-mono text-[9px] text-gray-500">
            as of {summary.as_of ? dateTimeOf(summary.as_of) : '—'}
          </div>
        </div>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <BriefStat
          label="Raw ensemble"
          value={`${actionOrDefault(raw.action)} · ${pct(raw.confidence)}`}
          sub={`score ${signed(raw.score)}`}
          valueClass={actionTone(raw.action).text}
        />
        <BriefStat
          label="High-conviction checks"
          value={hc.passed ? 'Passed' : 'Not passed'}
          sub={`${hc.checks_passed ?? 0}/${hc.checks_total ?? 0} checks`}
          valueClass={hc.passed ? 'text-accent' : 'text-gray-200'}
        />
        <BriefStat
          label="RSI / ADX"
          value={`${fixedOrDash(ind.rsi, 1)} / ${fixedOrDash(ind.adx, 1)}`}
          sub={`ATR ${ind.atr_pct != null ? `${ind.atr_pct.toFixed(2)}%` : 'n/a'}`}
        />
        <BriefStat
          label="5-bar move"
          value={`${signed(derived.ret_5_pct)}%`}
          sub={`momentum ${signed(derived.momentum_score)}`}
        />
        <BriefStat
          label="Higher timeframes"
          value={derived.htf_label || 'n/a'}
          sub={`bias ${signed(derived.htf_bias)}`}
        />
        <BriefStat
          label="Volume"
          value={derived.volume_available ? `${(derived.volume_ratio ?? 0).toFixed(2)}x` : 'n/a'}
          sub={derived.volume_available ? '5-bar vs prior 10-bar' : 'history unavailable'}
        />
      </div>

      <div className="mt-2 flex flex-wrap gap-1.5">
        {contextChips.map((chip) => (
          <span
            key={chip.label}
            className={`inline-flex max-w-full items-center gap-1.5 rounded-lg border px-2 py-1 text-[10px] ${chip.tone}`}
          >
            <span className="font-mono text-[8.5px] uppercase tracking-wider opacity-70">{chip.label}</span>
            <span className="truncate">{chip.value}</span>
          </span>
        ))}
      </div>

      <p className="mt-2 text-[10px] leading-snug text-gray-500">
        Past-sample hit rate {histRaw.hit_rate != null ? `${Math.round(histRaw.hit_rate * 100)}%` : 'n/a'} over{' '}
        {histRaw.signals ?? 0} historical signal(s)
        {histRaw.low_sample ? ' · low sample, not a reliability claim' : ''}. Historical bars tested:{' '}
        {hist.bars_tested ?? 'n/a'}; baseline up rate{' '}
        {hist.baseline_up_rate != null ? pct(hist.baseline_up_rate) : 'n/a'}.
      </p>
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Reasoning stream
// --------------------------------------------------------------------------- //
function eventDot(kind: string): string {
  switch (kind) {
    case 'quant':
    case 'done':
      return 'bg-accent';
    case 'llm':
      return 'bg-purple';
    case 'warn':
      return 'bg-warning';
    case 'error':
      return 'bg-danger';
    default:
      return 'bg-info';
  }
}

function eventText(kind: string): string {
  switch (kind) {
    case 'warn':
      return 'text-warning';
    case 'error':
      return 'text-danger';
    case 'done':
      return 'text-accent';
    default:
      return 'text-gray-300';
  }
}

export function EventTimelinePanel({ events }: { events: CommunityEvent[] }) {
  const ordered = useMemo(() => [...events].reverse(), [events]);
  return (
    <section className="holo-panel p-4" aria-labelledby="community-events-title">
      <PanelHeader
        id="community-events-title"
        icon={<Timer size={14} aria-hidden="true" />}
        title="Reasoning stream"
        subtitle="Timestamped phases and delegate outcomes for the selected run."
        right={
          <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">
            {events.length} event{events.length === 1 ? '' : 's'}
          </span>
        }
      />
      {ordered.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border/70 bg-base/30 px-3 py-4 text-xs leading-relaxed text-gray-400">
          Events stream here as soon as a run is queued — including delegate failures, redacted server-side.
        </p>
      ) : (
        <ol className="community-scroll max-h-[300px] space-y-1.5 overflow-y-auto pr-1">
          {ordered.map((event, i) => (
            <li key={`${event.t}-${i}`} className="flex items-start gap-2 text-[11px] leading-snug">
              <span className="mt-px shrink-0 font-mono text-[9px] tabular-nums text-gray-500">
                {timeOf(event.t)}
              </span>
              <span
                className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${eventDot(event.kind)}`}
                aria-hidden="true"
              />
              <span className="min-w-0 flex-1">
                <span className="mr-1.5 font-mono text-[8.5px] uppercase tracking-wider text-gray-500">
                  {event.phase}
                </span>
                <span className={eventText(event.kind)}>{event.text}</span>
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Recent runs
// --------------------------------------------------------------------------- //
export function RecentSessionsPanel({
  sessions,
  activeId,
  onSelect,
}: {
  sessions: CommunitySessionSummary[];
  activeId: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <section className="holo-panel p-4" aria-labelledby="community-recent-title">
      <PanelHeader
        id="community-recent-title"
        icon={<History size={14} aria-hidden="true" />}
        title="Recent runs"
        subtitle="Your latest community sessions; up to 25 are kept per account."
        right={
          <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">
            {sessions.length} saved
          </span>
        }
      />
      {sessions.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border/70 bg-base/30 px-3 py-4 text-xs leading-relaxed text-gray-400">
          No runs yet. Your first community run will be saved here with its verdict and confidence.
        </p>
      ) : (
        <ul className="community-scroll max-h-[300px] space-y-1.5 overflow-y-auto pr-1">
          {sessions.map((s) => {
            const active = s.id === activeId;
            const running = s.status === 'queued' || s.status === 'running';
            return (
              <li key={s.id}>
                <button
                  type="button"
                  onClick={() => onSelect(s.id)}
                  aria-current={active ? 'true' : undefined}
                  className={`w-full rounded-xl border px-3 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                    active
                      ? 'border-accent/45 bg-accent/[0.08]'
                      : 'border-border/60 bg-base/35 hover:border-border hover:bg-elevated/50'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span className="font-display text-xs font-semibold text-gray-100">{s.symbol}</span>
                      <span className="font-mono text-[9px] text-gray-500">
                        {s.interval} · {s.horizon_bars}b
                      </span>
                    </div>
                    {s.status === 'failed' ? (
                      <Badge variant="danger">Failed</Badge>
                    ) : running ? (
                      <Badge variant="info">{s.status === 'queued' ? 'Queued' : `${s.progress}%`}</Badge>
                    ) : s.final_action ? (
                      <span className={actionBadgeClass(s.final_action)}>
                        {s.final_action} · {pct(s.confidence)}
                      </span>
                    ) : (
                      <Badge variant="neutral">Done</Badge>
                    )}
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-2 font-mono text-[9px] text-gray-500">
                    <span>{dateTimeOf(s.created_at)}</span>
                    <span>
                      {s.agent_count} agents{s.delegate_count > 0 ? ` · ${s.delegate_count} LLMs` : ''}
                      {s.degraded ? ' · quant only' : ''}
                    </span>
                  </div>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Methodology / honest labeling
// --------------------------------------------------------------------------- //
export function MethodologyPanel({
  limits,
  note,
}: {
  limits?: CommunityLimits | null;
  note?: string;
}) {
  const items = [
    'Quant-lens agents are deterministic formulas evaluated on the live market brief — they make no LLM calls and repeat identically for the same brief.',
    'Live LLM delegates are real calls to every server-configured provider (env keys and your enabled saved providers), primary and free route first.',
    'One chair synthesis call is made by the first healthy delegate; every call is bounded by concurrency, timeout and token caps.',
    'Confidence is weighted model agreement — not accuracy, win rate or expected return. Historical sample stats are descriptive, not predictive.',
    'Research only. The community cannot place, modify or cancel orders and never changes the paper-trading lock.',
  ];
  const cap = limits
    ? `${limits.agents} agents · up to ${limits.max_llm_delegates} LLM delegates · ${limits.llm_concurrency} concurrent calls · ${limits.llm_timeout_seconds}s delegate timeout · ${limits.chair_timeout_seconds}s chair timeout · ${limits.cooldown_seconds}s cooldown · ${limits.max_sessions_per_hour} runs/hour per user`
    : null;

  return (
    <section className="holo-panel p-4" aria-labelledby="community-method-title">
      <PanelHeader
        id="community-method-title"
        icon={<ShieldCheck size={14} aria-hidden="true" />}
        title="How to read the community"
        subtitle="Honest labels for what is deterministic, what is a live model call, and what the numbers mean."
      />
      <ul className="space-y-2">
        {items.map((text) => (
          <li key={text} className="flex items-start gap-2 text-[11px] leading-snug text-gray-300">
            <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-accent/80" aria-hidden="true" />
            <span>{text}</span>
          </li>
        ))}
      </ul>
      {cap && (
        <p className="mt-3 rounded-lg border border-border/60 bg-base/35 px-2.5 py-2 font-mono text-[9px] leading-relaxed text-gray-500">
          Server limits · {cap}
        </p>
      )}
      {note && <p className="mt-2 text-[10px] leading-snug text-gray-500">{note}</p>}
    </section>
  );
}

// --------------------------------------------------------------------------- //
// Evidence & trust readout (quorum-aware; never a prediction of accuracy)
// --------------------------------------------------------------------------- //
function TrustTile({
  label,
  value,
  sub,
  accentClass,
}: {
  label: string;
  value: string;
  sub: string;
  accentClass?: string;
}) {
  return (
    <div className="min-w-0 rounded-xl border border-border/60 bg-base/40 px-3 py-2.5 backdrop-blur-sm">
      <div className="truncate font-mono text-[8.5px] uppercase tracking-[0.14em] text-gray-500">{label}</div>
      <div className={`mt-1 truncate font-display text-xl font-bold leading-none tabular-nums ${accentClass || 'text-gray-50'}`}>
        {value}
      </div>
      <div className="mt-1.5 line-clamp-2 font-mono text-[8.5px] uppercase leading-snug tracking-wide text-gray-500">{sub}</div>
    </div>
  );
}

type TrustTier = 'broad' | 'moderate' | 'thin' | 'failed' | 'pending';

const TRUST_TIER_TEXT: Record<
  TrustTier,
  { label: string; badge: string; box: string; guidance: string }
> = {
  broad: {
    label: 'Broad evidence',
    badge: 'border-accent/45 bg-accent/10 text-accent',
    box: 'border-accent/40 bg-accent/[0.07] text-accent',
    guidance:
      'Relatively broad evidence — a clear weighted majority and multiple healthy live delegates agree. Still a research summary, not a forecast; size and risk limits always come first.',
  },
  moderate: {
    label: 'Moderate evidence',
    badge: 'border-info/45 bg-info/10 text-info',
    box: 'border-info/35 bg-info/[0.06] text-info',
    guidance:
      'Moderate or partial evidence — the quorum is thin, agreement is mixed, or confidence is modest. Treat the verdict as one input and check dissent, invalidation levels and your risk plan.',
  },
  thin: {
    label: 'Thin evidence',
    badge: 'border-warning/50 bg-warning/10 text-warning',
    box: 'border-warning/40 bg-warning/[0.07] text-warning',
    guidance:
      'Thin evidence — low-conviction read: weighted agreement or model confidence is weak, the live-delegate quorum is partial, or the run was degraded (no healthy delegate). The rational default is to wait, or treat it as paper-only observation.',
  },
  failed: {
    label: 'No verdict',
    badge: 'border-danger/45 bg-danger/10 text-danger',
    box: 'border-danger/40 bg-danger/[0.07] text-danger',
    guidance: 'This run failed before producing a verdict — there is nothing to trust here. Check the run status and try again later.',
  },
  pending: {
    label: 'Forming',
    badge: 'border-info/40 bg-info/10 text-info',
    box: 'border-info/35 bg-info/[0.06] text-info',
    guidance:
      'Votes are still arriving. Quorum, blend weights and agreement settle once the run completes — wait for the final readout before drawing any conclusion.',
  },
};

/**
 * Quorum-aware evidence readout. Shows how much of a community verdict came
 * from live LLM delegates versus deterministic quant lenses, how many calls
 * actually succeeded, and how strongly the weighted vote agreed. The grade is
 * structural (quorum + agreement + confidence), explicitly NOT accuracy.
 */
export function EvidenceTrustPanel({
  detail,
  configuredDelegateCount = 0,
}: {
  detail: CommunitySessionDetail | null;
  configuredDelegateCount?: number;
}) {
  const delegates = detail?.delegates ?? [];
  const okDelegates = delegates.filter((d) => d.status === 'ok');
  const failedDelegates = delegates.filter((d) => d.status === 'error');
  const pendingDelegates = delegates.filter((d) => d.status === 'queued' || d.status === 'configured');
  const totalDelegates = delegates.length > 0 ? delegates.length : configuredDelegateCount;

  const consensus = detail?.consensus ?? {};
  const counts = consensus.counts ?? { BUY: 0, SELL: 0, HOLD: 0 };
  const countsTotal = counts.BUY + counts.SELL + counts.HOLD;
  const totalVoters = consensus.total_voters ?? countsTotal;
  const hasResult = Boolean(detail && (consensus.action || detail.final_action) && totalVoters > 0);
  const completed = detail?.status === 'completed';
  const failed = detail?.status === 'failed';
  const running = detail?.status === 'running' || detail?.status === 'queued';

  const action = actionOrDefault(consensus.action ?? detail?.final_action);
  const tone = actionTone(action);
  const confidenceValue = consensus.confidence ?? detail?.confidence ?? 0;
  const agreement = consensus.agreement ?? 0;

  const quantWeight = consensus.quant?.weight ?? 0;
  const llmWeight = consensus.llm?.weight ?? 0;
  const totalWeight = quantWeight + llmWeight;
  const llmShare = totalWeight > 0 ? llmWeight / totalWeight : 0;
  const quantShare = totalWeight > 0 ? quantWeight / totalWeight : 1;
  const perDelegate = consensus.llm?.weight_per_delegate ?? 0;
  const perDelegateShare = totalWeight > 0 ? perDelegate / totalWeight : 0;

  const okCount = okDelegates.length;
  const quorumRatio = totalDelegates > 0 ? okCount / totalDelegates : 0;
  const degraded = Boolean(detail?.degraded) || (completed && okCount === 0);

  let tier: TrustTier = 'pending';
  if (failed) tier = 'failed';
  else if (completed && hasResult) {
    if (!degraded && okCount >= 2 && quorumRatio >= 0.5 && agreement >= 0.68 && confidenceValue >= 0.6) tier = 'broad';
    else if (!degraded && okCount >= 1 && agreement >= 0.55 && confidenceValue >= 0.55) tier = 'moderate';
    else tier = 'thin';
  }
  const tierMeta = TRUST_TIER_TEXT[tier];
  const TierIcon = tier === 'broad' ? ShieldCheck : tier === 'thin' || tier === 'failed' ? TriangleAlert : Info;

  const splitTotal = Math.max(1, countsTotal);
  const buys = (counts.BUY / splitTotal) * 100;
  const sells = (counts.SELL / splitTotal) * 100;
  const holds = (counts.HOLD / splitTotal) * 100;

  const quorumValue = totalDelegates > 0 ? `${okCount}/${totalDelegates}` : '0/0';
  const quorumSub =
    totalDelegates === 0
      ? 'no live delegates configured — quant-only'
      : `${failedDelegates.length} failed · ${pendingDelegates.length} pending`;

  return (
    <section className="holo-panel relative overflow-hidden p-4 sm:p-5" aria-labelledby="community-trust-title">
      <PanelHeader
        id="community-trust-title"
        icon={<Gauge size={14} aria-hidden="true" />}
        title="Evidence & trust readout"
        subtitle="What actually backs the verdict — live-delegate quorum, blend weight and weighted agreement. A structural readout, never a probability of accuracy."
        right={<span className={`rounded-full border px-2.5 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-wider ${tierMeta.badge}`}>{tierMeta.label}</span>}
      />

      {!detail ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border/70 bg-base/30 px-4 py-7 text-center">
          <Gauge size={22} className="text-gray-500" aria-hidden="true" />
          <p className="mt-2 max-w-lg text-xs leading-relaxed text-gray-400">
            Convene the community and this readout will show how many live LLM delegates actually answered
            {configuredDelegateCount > 0 ? ` (${configuredDelegateCount} configured)` : ''}, how much weight they carried next to the
            deterministic quant lenses, and how strongly the weighted vote agreed.
          </p>
        </div>
      ) : (
        <div className="space-y-3.5">
          <div className="grid grid-cols-2 gap-2 sm:gap-2.5 lg:grid-cols-4">
            <TrustTile
              label="Live LLM quorum"
              value={quorumValue}
              sub={quorumSub}
              accentClass={okCount > 0 ? 'text-info' : 'text-warning'}
            />
            <TrustTile
              label="Live LLM weight"
              value={hasResult ? pct(llmShare) : '—'}
              sub={hasResult ? `quant-lens blend ${pct(quantShare)}` : 'awaiting votes'}
              accentClass={hasResult && llmShare >= 0.03 ? 'text-purple' : 'text-gray-200'}
            />
            <TrustTile
              label="Weighted agreement"
              value={hasResult ? pct(agreement) : '—'}
              sub={hasResult ? `${action} weight share` : 'awaiting votes'}
              accentClass={hasResult ? tone.text : 'text-gray-200'}
            />
            <TrustTile
              label="Model confidence"
              value={hasResult ? pct(confidenceValue) : '—'}
              sub="weighted agreement — not accuracy"
              accentClass={hasResult ? tone.text : 'text-gray-200'}
            />
          </div>

          {hasResult && (
            <div className="grid gap-3 rounded-xl border border-border/55 bg-base/35 p-3 sm:grid-cols-2">
              <div>
                <div className="flex items-center justify-between gap-2 font-mono text-[8.5px] uppercase tracking-wider text-gray-500">
                  <span>Blend weight</span>
                  <span className="normal-case tracking-normal text-gray-400">
                    quant {pct(quantShare)} · LLM {pct(llmShare)}
                  </span>
                </div>
                <div className="mt-1.5 flex h-2 w-full overflow-hidden rounded-full bg-border/50" aria-hidden="true">
                  <div className="h-full bg-gradient-to-r from-accent to-info" style={{ width: `${Math.max(0, Math.min(100, quantShare * 100))}%` }} />
                  <div className="h-full bg-gradient-to-r from-info to-purple" style={{ width: `${Math.max(0, Math.min(100, llmShare * 100))}%` }} />
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono text-[9px] text-gray-400">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-accent" aria-hidden="true" /> Quant lenses ({consensus.quant?.count ?? 0})
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2 w-2 rounded-full bg-purple" aria-hidden="true" /> Live LLM ({consensus.llm?.count ?? okCount})
                    {perDelegateShare > 0 ? ` · ≈${pct(perDelegateShare)}/healthy call` : ''}
                  </span>
                </div>
              </div>
              <div>
                <div className="flex items-center justify-between gap-2 font-mono text-[8.5px] uppercase tracking-wider text-gray-500">
                  <span>Voter split</span>
                  <span className="normal-case tracking-normal text-gray-400">{totalVoters} voters</span>
                </div>
                <div className="mt-1.5 flex h-2 w-full overflow-hidden rounded-full bg-border/50" aria-hidden="true">
                  <div className="h-full bg-accent" style={{ width: `${buys}%` }} />
                  <div className="h-full bg-danger" style={{ width: `${sells}%` }} />
                  <div className="h-full bg-info/70" style={{ width: `${holds}%` }} />
                </div>
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono text-[9px] text-gray-400">
                  <span><span className="text-accent">{counts.BUY}</span> BUY</span>
                  <span><span className="text-danger">{counts.SELL}</span> SELL</span>
                  <span><span className="text-info">{counts.HOLD}</span> HOLD</span>
                </div>
              </div>
            </div>
          )}

          {!hasResult && running && (
            <p className="rounded-xl border border-info/30 bg-info/[0.06] px-3 py-2 text-[11px] leading-snug text-info">
              Votes are still arriving ({totalVoters} recorded so far). Quorum, weights and agreement settle when the run completes.
            </p>
          )}

          {delegates.length > 0 && (
            <div>
              <div className="mb-1.5 font-mono text-[8.5px] uppercase tracking-[0.14em] text-gray-500">
                Delegate calls this run
              </div>
              <div className="flex flex-wrap gap-1.5">
                {delegates.map((d) => {
                  const ok = d.status === 'ok';
                  const err = d.status === 'error';
                  const dot = err
                    ? 'bg-danger'
                    : ok
                      ? d.action === 'BUY'
                        ? 'bg-accent'
                        : d.action === 'SELL'
                          ? 'bg-danger'
                          : 'bg-info'
                      : 'bg-warning';
                  const statusText = ok
                    ? `${d.action} ${d.confidence != null ? `${Math.round(d.confidence * 100)}%` : ''}`.trim()
                    : err
                      ? 'failed'
                      : d.status === 'configured'
                        ? 'configured'
                        : 'pending';
                  return (
                    <span
                      key={d.key}
                      title={d.error || d.rationale || d.label || d.provider}
                      className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-border/65 bg-base/45 px-2 py-0.5 font-mono text-[9px] text-gray-300"
                    >
                      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} aria-hidden="true" />
                      <span className="truncate max-w-[140px]">{d.label || d.provider}</span>
                      <span className={err ? 'text-danger' : ok ? 'text-gray-400' : 'text-warning'}>{statusText}</span>
                      {d.is_free && <span className="rounded bg-accent/15 px-1 text-[8px] font-semibold uppercase text-accent">free</span>}
                    </span>
                  );
                })}
              </div>
              {degraded && (
                <p className="mt-2 flex items-start gap-1.5 text-[10px] leading-snug text-warning">
                  <CircleAlert size={12} className="mt-0.5 shrink-0" aria-hidden="true" />
                  <span>
                    Degraded run: no healthy live LLM delegate returned a vote, so this verdict is the deterministic quant-lens community only.
                  </span>
                </p>
              )}
            </div>
          )}

          <div className={`flex items-start gap-2 rounded-xl border px-3 py-2 text-[11px] leading-snug ${tierMeta.box}`}>
            <TierIcon size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>{tierMeta.guidance}</span>
          </div>

          <div className="rounded-xl border border-border/50 bg-base/30 px-3 py-2.5">
            <div className="mb-1.5 font-mono text-[8.5px] uppercase tracking-[0.14em] text-gray-500">
              Grade criteria & caveats
            </div>
            <ul className="space-y-1 text-[10.5px] leading-snug text-gray-400">
              <li>
                <span className="text-gray-300">Broad</span> = ≥2 healthy live delegates, ≥50% quorum, ≥68% weighted agreement and ≥60% model
                confidence; <span className="text-gray-300">Moderate</span> = ≥1 healthy delegate and ≥55% agreement and confidence; otherwise{' '}
                <span className="text-gray-300">Thin</span>. The grade measures evidence structure, not predictive accuracy.
              </li>
              <li>
                <span className="text-gray-300">Model confidence is not accuracy.</span> It blends weighted agreement and average voter confidence;
                “BUY 56%” is not a 56% chance the market rises.
              </li>
              <li>
                <span className="text-gray-300">Quant lenses are correlated deterministic formulas</span> on the same market brief — they are a
                structured checklist, not hundreds of independent AI opinions.
              </li>
              <li>
                <span className="text-gray-300">Each healthy LLM delegate is one independent provider call.</span> Failed or timed-out delegates do
                not vote and add no weight.
              </li>
              <li>
                <span className="text-gray-300">The chair summary is anchored to the server verdict</span> and cannot override it; the
                server-computed blended consensus is authoritative. Research only — paper lock intact, never places orders.
              </li>
            </ul>
          </div>
        </div>
      )}
    </section>
  );
}
