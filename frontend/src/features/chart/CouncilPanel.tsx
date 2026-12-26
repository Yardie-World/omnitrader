import { useCallback, useEffect, useState } from 'react';
import { Users } from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import type {
  ChartInterval,
  CouncilParticipant,
  CouncilSessionResult,
  CouncilTrackRecord,
  CouncilVoteEntry,
} from './types';
import { TV } from './lib/format';

interface Props {
  symbol: string;
  interval: ChartInterval;
}

function actionColor(action: string | undefined): string {
  if (action === 'BUY') return TV.up;
  if (action === 'SELL') return TV.down;
  return TV.textDim;
}

function pct(v: number | null | undefined): string {
  return v == null || !Number.isFinite(v) ? '—' : `${Math.round(v * 100)}%`;
}

function errText(e: unknown, fallback: string): string {
  const anyErr = e as { response?: { data?: { detail?: string } }; message?: string };
  return anyErr?.response?.data?.detail || anyErr?.message || fallback;
}

function VoteRow({ vote }: { vote: CouncilVoteEntry }) {
  const r1 = vote.round1;
  const fin = vote.final || r1;
  const r2 = vote.round2;
  return (
    <tr className="border-b last:border-b-0" style={{ borderColor: TV.borderSoft }}>
      <td className="px-2 py-1 align-top" style={{ color: TV.text }}>
        <div className="font-semibold">{vote.label}</div>
        <div className="text-[9px]" style={{ color: TV.textMuted }}>
          {vote.provider}/{vote.model} · {vote.weight.toFixed(2)}x
          {vote.reputation?.accuracy != null ? ` · ${pct(vote.reputation.accuracy)} (${vote.reputation.correct}/${vote.reputation.total})` : ' · new'}
        </div>
      </td>
      <td className="whitespace-nowrap px-2 py-1 align-top text-right tabular-nums">
        {vote.error && !fin ? (
          <span style={{ color: TV.down }}>failed</span>
        ) : (
          <>
            <span style={{ color: actionColor(r1?.action) }}>{r1?.action ?? '—'} {r1 ? pct(r1.confidence) : ''}</span>
            {r2 && (
              <>
                <span style={{ color: TV.textMuted }}> → </span>
                <span style={{ color: actionColor(r2.action) }}>{r2.action} {pct(r2.confidence)}</span>
                {vote.changed && <span style={{ color: TV.warning }}> *</span>}
              </>
            )}
          </>
        )}
      </td>
      <td className="px-2 py-1 align-top text-[9px] leading-tight" style={{ color: TV.textDim }}>
        {(r2?.rationale || fin?.rationale || vote.error || '').slice(0, 220)}
        {r2?.rebuttal && (
          <div style={{ color: TV.textMuted }}>Rebuttal: {String(r2.rebuttal).slice(0, 180)}</div>
        )}
        {vote.error && !fin && <div style={{ color: TV.down }}>{String(vote.error).slice(0, 140)}</div>}
      </td>
    </tr>
  );
}

export default function CouncilPanel({ symbol, interval }: Props) {
  const [participants, setParticipants] = useState<CouncilParticipant[]>([]);
  const [track, setTrack] = useState<CouncilTrackRecord | null>(null);
  const [result, setResult] = useState<CouncilSessionResult | null>(null);
  const [initLoading, setInitLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadMeta = useCallback(async () => {
    setInitLoading(true);
    try {
      const [pRes, tRes] = await Promise.all([
        apiHelpers.getCouncilParticipants(),
        apiHelpers.getCouncilTrackRecord(symbol, interval),
      ]);
      setParticipants((pRes.data?.participants ?? []) as CouncilParticipant[]);
      setTrack(tRes.data as CouncilTrackRecord);
    } catch (e) {
      setError(errText(e, 'Council unavailable'));
    } finally {
      setInitLoading(false);
    }
  }, [symbol, interval]);

  useEffect(() => {
    setResult(null);
    setError(null);
    loadMeta();
  }, [loadMeta]);

  const convene = async () => {
    if (running) return;
    setRunning(true);
    setError(null);
    try {
      const res = await apiHelpers.runCouncilDebate({ symbol, interval, horizon: 5, rounds: 2 });
      setResult(res.data as CouncilSessionResult);
      const tRes = await apiHelpers.getCouncilTrackRecord(symbol, interval);
      setTrack(tRes.data as CouncilTrackRecord);
    } catch (e) {
      setError(errText(e, 'Council debate failed'));
    } finally {
      setRunning(false);
    }
  };

  const overall = track?.overall;
  const resultColor = actionColor(result?.final_action);

  return (
    <div className="flex h-full min-h-0 gap-3 overflow-x-auto p-3" data-testid="council-panel">
      {/* ---- Members + run button ---- */}
      <div className="flex w-[270px] flex-shrink-0 flex-col overflow-y-auto pr-1">
        <div className="mb-1 flex items-center justify-between gap-2">
          <span className="flex items-center gap-1 text-[10px] font-semibold" style={{ color: TV.textDim }}>
            <Users size={12} /> AI COUNCIL · {symbol} · {interval}
          </span>
        </div>
        <button
          type="button"
          onClick={convene}
          disabled={running || initLoading}
          data-testid="council-run"
          className="rounded border px-2 py-1 text-[11px] font-bold disabled:opacity-50"
          style={{ borderColor: TV.accent, color: TV.accentText, background: 'rgba(41, 98, 255, 0.16)' }}
        >
          {running ? 'Round 1 → debate → consensus…' : 'Convene AI Council & debate'}
        </button>
        <div className="mt-1 text-[9px] leading-tight" style={{ color: TV.textMuted }}>
          All enabled LLM providers + local quant engine vote independently, debate each other, then the
          reputation-weighted consensus is stored and graded after {result?.horizon_bars ?? 5} bars.
        </div>
        {overall && (
          <div className="mt-1 rounded border px-1.5 py-1 text-[9px] tabular-nums" style={{ borderColor: TV.border, background: TV.panelAlt }} data-testid="council-track-record">
            <span style={{ color: TV.textDim }}>COUNCIL RECORD · </span>
            {overall.evaluated > 0 ? (
              <span style={{ color: TV.text }}>
                {pct(overall.hit_rate)} hit ({overall.hits}/{overall.evaluated}) · open {overall.open}
                {track?.avg_outcome_pct != null ? ` · avg ${track.avg_outcome_pct >= 0 ? '+' : ''}${track.avg_outcome_pct.toFixed(2)}%` : ''}
              </span>
            ) : (
              <span style={{ color: TV.textDim }}>
                {overall.open > 0 ? `${overall.open} session(s) waiting for horizon` : 'no graded sessions yet'}
              </span>
            )}
          </div>
        )}
        <div className="mt-1.5 text-[9px] font-semibold uppercase tracking-wide" style={{ color: TV.textDim }}>
          Members ({participants.length})
        </div>
        <div className="mt-0.5 space-y-0.5 text-[9px]" data-testid="council-members">
          {participants.map((p) => (
            <div key={`${p.provider}-${p.model}`} className="flex items-baseline justify-between gap-2">
              <span className="truncate" style={{ color: TV.text }} title={`${p.provider}/${p.model}`}>{p.label}</span>
              <span className="shrink-0 tabular-nums" style={{ color: TV.textMuted }}>
                {p.reputation.weight.toFixed(2)}x
                {p.reputation.accuracy != null ? ` · ${pct(p.reputation.accuracy)}` : ''}
              </span>
            </div>
          ))}
          {!participants.length && !initLoading && (
            <div style={{ color: TV.textMuted }}>No LLM keys configured — local quant engine will still vote.</div>
          )}
        </div>
      </div>

      {/* ---- Debate result ---- */}
      <div className="flex min-w-[420px] flex-1 flex-col overflow-y-auto pr-1">
        {error && (
          <div className="mb-1 rounded border px-2 py-1 text-[10px]" style={{ borderColor: 'rgba(239,83,80,0.4)', color: TV.down, background: 'rgba(239,83,80,0.10)' }}>
            {error}
          </div>
        )}
        {!result && (
          <div className="flex flex-1 flex-col items-center justify-center text-center text-[10px]" style={{ color: TV.textMuted }}>
            <div className="text-[11px] font-semibold" style={{ color: TV.textDim }}>No council session for this chart yet</div>
            <div className="mt-1 max-w-[420px]">
              Press “Convene AI Council &amp; debate”. Every configured LLM (saved + env keys) and the local
              quant engine give independent calls, critique each other in a second round, and produce one
              weighted consensus with dissent, risks and invalidation.
            </div>
            <div className="mt-1 max-w-[420px]" style={{ color: TV.textMuted }}>
              Wrong calls lower that agent&apos;s reputation weight for future councils. No accuracy level is guaranteed.
            </div>
          </div>
        )}
        {result && (
          <>
            <div className="mb-1 flex flex-wrap items-center gap-2">
              <span
                className="rounded px-2 py-0.5 text-[13px] font-bold tracking-wide"
                data-testid="council-verdict"
                style={{
                  background: result.final_action === 'HOLD' ? 'rgba(139,149,167,0.16)' : `${resultColor}22`,
                  color: resultColor,
                }}
              >
                {result.final_action}
              </span>
              <span className="text-[10px] tabular-nums" style={{ color: TV.textDim }}>
                model confidence {pct(result.confidence)} · net {result.net_score >= 0 ? '+' : ''}{result.net_score.toFixed(2)}
                {' · '}{result.participant_count ?? result.votes?.length ?? 0} agents · next {result.horizon_bars} bars
              </span>
              <span className="ml-auto text-[9px]" style={{ color: TV.textMuted }}>
                {result.status}{result.outcome_pct != null ? ` · ${result.outcome_pct >= 0 ? '+' : ''}${result.outcome_pct.toFixed(2)}%` : ''}
              </span>
            </div>
            <div className="rounded border px-2 py-1 text-[10px] leading-tight" style={{ borderColor: TV.border, background: TV.panelAlt, color: TV.text }} data-testid="council-summary">
              {result.summary}
            </div>
            <div className="mt-1.5 overflow-x-auto rounded border" style={{ borderColor: TV.border }} data-testid="council-votes">
              <table className="w-full border-collapse text-[10px]">
                <thead>
                  <tr style={{ color: TV.textMuted }}>
                    <th className="px-2 py-1 text-left font-semibold">Agent</th>
                    <th className="px-2 py-1 text-right font-semibold">Round 1 → final</th>
                    <th className="px-2 py-1 text-left font-semibold">Rationale / rebuttal</th>
                  </tr>
                </thead>
                <tbody>
                  {(result.votes || []).map((v, i) => <VoteRow key={`${v.provider}-${v.model}-${i}`} vote={v} />)}
                </tbody>
              </table>
            </div>
            <div className="mt-1 text-[9px] leading-tight" style={{ color: TV.textMuted }}>
              Model confidence is an opinion aggregate, not a win probability. Wrong calls down-weight the agent&apos;s
              future vote (reputation) — no threats/harm. Not financial advice.
            </div>
          </>
        )}
      </div>
    </div>
  );
}
