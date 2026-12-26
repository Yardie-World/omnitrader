import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQueryClient } from 'react-query';
import toast from 'react-hot-toast';
import { clsx } from 'clsx';
import {
  BrainCircuit,
  CheckCircle2,
  ShieldCheck,
  SlidersHorizontal,
  Star,
  XCircle,
  Zap,
} from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import { Button } from '../../components/ui/Button';
import type {
  DeskAIState,
  DeskCouncilAttempt,
  DeskCouncilReview,
  DeskState,
} from '../../types/desk';
import { AIStatusBadge, PanelTitle, VerdictBadge, errText, fmtCooldown, hhmmss } from './deskShared';

function CouncilReviewBox({ review }: { review: DeskCouncilReview }) {
  const isQuant =
    review.provider === 'quant-fallback' || (review.label ?? '').toLowerCase().includes('quant rules');
  const when = hhmmss(review.at ?? review.used_at ?? null);
  const attempts = review.attempts ?? [];
  const showAttempts = attempts.length > 1 || (attempts.length === 1 && !attempts[0].ok);
  return (
    <div className="mt-3 rounded-xl border border-border/50 bg-base/25 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <BrainCircuit size={13} className="text-gray-400" aria-hidden="true" />
        <span className="font-mono text-[9px] font-semibold uppercase tracking-[0.16em] text-gray-500">
          Last council review
        </span>
        <VerdictBadge verdict={review.verdict} />
        {review.confidence != null && (
          <span className="font-mono text-[10px] tabular-nums text-gray-300">
            {review.confidence.toFixed(0)}% confidence
          </span>
        )}
        <span className="ml-auto font-mono text-[9px] tabular-nums text-gray-500">{when}</span>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-1.5 font-mono text-[9.5px] text-gray-400">
        {review.symbol && (
          <span className="text-gray-200">
            {review.symbol}
            {review.side ? ` · ${String(review.side).toUpperCase()}` : ''}
          </span>
        )}
        <span>{review.label ?? review.provider_label ?? review.model ?? 'council'}</span>
        {review.cached && <span className="holo-chip !py-0.5">cached</span>}
        {review.fallback && (
          <span className="holo-chip !py-0.5">{isQuant ? 'quant fallback' : 'auto-failover'}</span>
        )}
      </div>
      {review.thesis && (
        <p className="mt-2 text-[11px] leading-relaxed text-gray-300">
          <span className="text-gray-500">Thesis: </span>
          {review.thesis}
        </p>
      )}
      {review.risk && (
        <p className="mt-1 text-[11px] leading-relaxed text-gray-400">
          <span className="text-gray-500">Risk: </span>
          {review.risk}
        </p>
      )}
      {review.fallback_reason && (
        <p className="mt-1.5 font-mono text-[9.5px] leading-snug text-warning/90">{review.fallback_reason}</p>
      )}
      {showAttempts && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {attempts.map((a, idx) => (
            <span
              key={`${a.candidate_id}-${idx}`}
              title={a.error ?? `OK · ${Math.round(a.latency_ms)} ms`}
              className={clsx(
                'rounded border px-1.5 py-0.5 font-mono text-[8.5px] tracking-wide',
                a.ok
                  ? 'border-accent/30 bg-accent/10 text-accent'
                  : 'border-danger/30 bg-danger/10 text-danger',
              )}
            >
              {a.ok ? 'ok' : 'failed'} · {a.model}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

export function AICouncilPanel({
  ai,
  sessionCouncil,
}: {
  ai: DeskAIState;
  sessionCouncil: DeskCouncilReview | null;
}) {
  const qc = useQueryClient();
  const applyAI = (next: DeskAIState) => {
    const old = qc.getQueryData<DeskState>('desk-state');
    if (old) qc.setQueryData<DeskState>('desk-state', { ...old, ai: next });
  };

  const [mode, setMode] = useState<'auto' | 'manual'>(ai.mode === 'manual' ? 'manual' : 'auto');
  const [primaryId, setPrimaryId] = useState<string>(ai.primary_id ?? '');
  const [allowFallback, setAllowFallback] = useState<boolean>(ai.allow_fallback);
  const [dirty, setDirty] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [testSummary, setTestSummary] = useState<DeskCouncilAttempt[] | null>(null);

  useEffect(() => {
    if (dirty) return;
    setMode(ai.mode === 'manual' ? 'manual' : 'auto');
    setPrimaryId(ai.primary_id ?? '');
    setAllowFallback(ai.allow_fallback);
  }, [ai.mode, ai.primary_id, ai.allow_fallback, dirty]);

  const availableCands = useMemo(() => ai.candidates.filter((c) => c.available), [ai.candidates]);
  const candById = useMemo(() => new Map(ai.candidates.map((c) => [c.id, c])), [ai.candidates]);

  const saveMut = useMutation(
    async () =>
      (
        await apiHelpers.updateDeskAI({
          mode,
          primary_id: mode === 'manual' ? primaryId : null,
          allow_fallback: allowFallback,
        })
      ).data as DeskAIState,
    {
      onSuccess: (next) => {
        applyAI(next);
        setDirty(false);
        toast.success(
          next.mode === 'manual'
            ? 'AI council pinned — manual primary saved.'
            : 'AI council set to automatic routing.',
        );
      },
      onError: (e) => {
        toast.error(errText(e));
      },
    },
  );

  const testMut = useMutation(
    async (candidateId?: string) => (await apiHelpers.testDeskAI(candidateId)).data as DeskAIState,
    {
      onSuccess: (next) => {
        applyAI(next);
        const results = next.test_results ?? [];
        setTestSummary(results);
        const ok = results.filter((r) => r.ok).length;
        if (results.length === 0) {
          toast('No available models to probe.');
        } else if (ok === results.length) {
          toast.success(`${ok}/${results.length} model${results.length === 1 ? '' : 's'} responded.`);
        } else {
          toast(`${ok}/${results.length} responded — failing models cool down and are skipped automatically.`);
        }
      },
      onError: (e) => {
        toast.error(errText(e));
      },
    },
  );

  const runTest = async (candidateId?: string) => {
    setTestingId(candidateId ?? 'all');
    try {
      await testMut.mutateAsync(candidateId);
    } catch {
      // onError already surfaced the message.
    } finally {
      setTestingId(null);
    }
  };

  const chooseMode = (nextMode: 'auto' | 'manual') => {
    setMode(nextMode);
    setDirty(true);
    if (nextMode === 'manual' && !availableCands.some((c) => c.id === primaryId)) {
      setPrimaryId(availableCands[0]?.id ?? '');
    }
  };

  const canSave = mode === 'auto' || availableCands.some((c) => c.id === primaryId);
  const lastReview = sessionCouncil ?? ai.last_review;

  return (
    <section className="holo-panel desk-card-3d p-4 sm:p-5" aria-labelledby="desk-ai-title">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <PanelTitle id="desk-ai-title" icon={<BrainCircuit size={14} />} title="AI council" />
        <span className="holo-chip !py-0.5">
          {ai.candidates.length} models · {ai.active_chain.length} ready
        </span>
      </div>

      <div className="rounded-xl border border-border/50 bg-base/25 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 font-mono text-[9px] font-semibold uppercase tracking-[0.16em] text-gray-500">
            <SlidersHorizontal size={11} aria-hidden="true" /> Council config
          </span>
          <div
            className="inline-flex rounded-lg border border-border/60 bg-base/30 p-0.5"
            role="group"
            aria-label="AI routing mode"
          >
            {(['auto', 'manual'] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => chooseMode(m)}
                aria-pressed={mode === m}
                className={clsx(
                  'rounded-md px-2.5 py-1 font-mono text-[10px] font-semibold uppercase tracking-wider transition',
                  mode === m
                    ? 'bg-accent/15 text-accent shadow-[inset_0_0_0_1px_rgb(var(--color-accent)/0.35)]'
                    : 'text-gray-400 hover:text-gray-100',
                )}
              >
                {m === 'auto' ? 'Auto' : 'Manual'}
              </button>
            ))}
          </div>
        </div>
        <p className="mt-2 text-[10.5px] leading-snug text-gray-500">
          {mode === 'auto'
            ? 'Auto ranks healthy models first and replaces any model that errors, times out, hits a rate limit or runs out of credit — the next healthy model is tried automatically, in one review.'
            : 'Manual pins your primary model first. With auto-failover on, another healthy model replaces it if it fails; with it off, only the primary is tried and if it is down the council falls back to deterministic quant rules.'}
        </p>

        <div className="mt-2.5 grid gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,230px)] sm:items-end">
          <label className="block min-w-0" htmlFor="desk-ai-primary">
            <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">
              Primary model {mode === 'auto' ? '(manual mode only)' : ''}
            </span>
            <select
              id="desk-ai-primary"
              value={primaryId}
              onChange={(e) => {
                setPrimaryId(e.target.value);
                setDirty(true);
              }}
              disabled={mode !== 'manual'}
              className="desk-select mt-1 w-full rounded-lg border border-border/70 bg-base/40 px-2.5 py-1.5 text-[11px] text-gray-100 outline-none transition disabled:cursor-not-allowed disabled:opacity-50"
            >
              <option value="">Choose a model…</option>
              {availableCands.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.label}
                  {c.status === 'ok' ? '' : ` · ${c.status}`}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-start gap-2 rounded-lg border border-border/50 bg-base/20 px-2.5 py-2 text-[10.5px] leading-snug text-gray-300">
            <input
              type="checkbox"
              checked={allowFallback}
              onChange={(e) => {
                setAllowFallback(e.target.checked);
                setDirty(true);
              }}
              className="mt-0.5 h-3.5 w-3.5"
              style={{ accentColor: 'rgb(var(--color-accent))' }}
            />
            <span>
              <span className="font-semibold text-gray-200">Auto-failover</span>
              <br />
              <span className="text-gray-500">
                Replace a failing, rate-limited or out-of-credit model with the next healthy one.
              </span>
            </span>
          </label>
        </div>

        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            onClick={() => saveMut.mutate()}
            loading={saveMut.isLoading}
            disabled={!canSave || !dirty || testMut.isLoading}
          >
            {!saveMut.isLoading && <ShieldCheck size={13} aria-hidden="true" />} Save council
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => void runTest()}
            loading={testingId === 'all'}
            disabled={availableCands.length === 0 || testingId !== null}
          >
            {testingId !== 'all' && <Zap size={12} aria-hidden="true" />} Test all models
          </Button>
          {dirty && (
            <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-warning">unsaved changes</span>
          )}
        </div>
      </div>

      <div className="mt-3 rounded-xl border border-border/50 bg-base/25 px-2.5 py-2">
        <div className="flex flex-wrap items-center gap-1.5 font-mono text-[9px] uppercase tracking-[0.12em] text-gray-500">
          <span>Active route</span>
          {ai.active_chain.length === 0 ? (
            <span className="normal-case tracking-normal text-warning">
              no model ready — deterministic quant fallback until one recovers
            </span>
          ) : (
            ai.active_chain.map((id, i) => {
              const c = candById.get(id);
              return (
                <span
                  key={id}
                  className="inline-flex items-center gap-1 rounded border border-border/50 bg-base/30 px-1.5 py-0.5 normal-case tracking-normal text-gray-300"
                >
                  <span className="text-gray-600">{i + 1}</span> {c?.label ?? id}
                </span>
              );
            })
          )}
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <span className="font-mono text-[9px] font-semibold uppercase tracking-[0.16em] text-gray-500">
          Roster · {ai.candidates.length} models
        </span>
        <span className="text-[10px] text-gray-500">
          Environment models + every enabled saved LLM provider are eligible.
        </span>
      </div>

      {ai.candidates.length === 0 ? (
        <div className="mt-2 rounded-xl border border-dashed border-border/60 bg-base/20 px-3 py-3 text-xs leading-relaxed text-gray-500">
          No AI candidates configured yet. Add a provider key in the environment or save an LLM provider in Settings and it
          joins this roster automatically.
        </div>
      ) : (
        <ul className="desk-scroll mt-2 max-h-[340px] space-y-1.5 overflow-auto pr-0.5">
          {ai.candidates.map((c) => {
            const chainIdx = ai.active_chain.indexOf(c.id);
            const testing = testingId === c.id;
            return (
              <li key={c.id} className="rounded-xl border border-border/50 bg-base/25 px-2.5 py-2">
                <div className="flex items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="min-w-0 break-words font-mono text-[10.5px] font-semibold text-gray-100">
                        {c.label}
                      </span>
                      {c.is_primary && (
                        <span className="inline-flex items-center gap-1 rounded border border-accent/35 bg-accent/10 px-1.5 py-px font-mono text-[8px] font-bold uppercase tracking-wider text-accent">
                          <Star size={8} aria-hidden="true" /> primary
                        </span>
                      )}
                      {chainIdx >= 0 && (
                        <span className="rounded border border-border/70 bg-elevated/60 px-1.5 py-px font-mono text-[8px] uppercase tracking-wider text-gray-400">
                          chain #{chainIdx + 1}
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[9px] text-gray-500">
                      <span>{c.provider_label}</span>
                      <span>{c.source === 'user' ? 'saved provider' : 'environment'}</span>
                      <span className="tabular-nums">
                        {c.latency_ms != null ? `${Math.round(c.latency_ms)} ms` : 'no latency yet'}
                      </span>
                      {c.failures > 0 && (
                        <span className="text-warning">
                          {c.failures} failure{c.failures === 1 ? '' : 's'}
                        </span>
                      )}
                      {c.status === 'cooldown' && c.cooldown_seconds > 0 && (
                        <span className="text-warning">retry in {fmtCooldown(c.cooldown_seconds)}</span>
                      )}
                    </div>
                    {!c.available && c.detail && (
                      <p className="mt-1 text-[10px] leading-snug text-gray-500">{c.detail}</p>
                    )}
                    {c.last_error && (
                      <p className="mt-1 truncate font-mono text-[9px] text-danger/80" title={c.last_error}>
                        {c.error_kind ? `${c.error_kind}: ` : ''}
                        {c.last_error}
                      </p>
                    )}
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1.5">
                    <AIStatusBadge candidate={c} />
                    <button
                      type="button"
                      onClick={() => void runTest(c.id)}
                      disabled={!c.available || testMut.isLoading}
                      className="desk-mini-btn"
                      title={c.available ? `Probe ${c.label} with a tiny completion` : 'Model is not configured'}
                    >
                      {testing ? 'Testing…' : 'Test'}
                    </button>
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {testSummary !== null && (
        <div className="mt-3 rounded-xl border border-border/50 bg-base/20 p-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-[9px] font-semibold uppercase tracking-[0.14em] text-gray-500">
              Last probe
            </span>
            <button
              type="button"
              onClick={() => setTestSummary(null)}
              className="text-[10px] text-gray-500 transition hover:text-gray-200"
            >
              dismiss
            </button>
          </div>
          {testSummary.length === 0 ? (
            <p className="mt-1.5 text-[10.5px] text-gray-500">No available models were probed.</p>
          ) : (
            <ul className="mt-1.5 space-y-1">
              {testSummary.map((r) => (
                <li key={r.candidate_id} className="flex items-start gap-1.5 text-[10px]">
                  <span className={r.ok ? 'mt-px text-accent' : 'mt-px text-danger'} aria-hidden="true">
                    {r.ok ? <CheckCircle2 size={11} /> : <XCircle size={11} />}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="font-mono text-gray-300">{r.label}</span>
                    {r.ok ? (
                      <span className="text-gray-500"> · {Math.round(r.latency_ms)} ms</span>
                    ) : (
                      <span className="block truncate text-danger/80" title={r.error ?? undefined}>
                        {r.error ?? 'failed'}
                      </span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {lastReview ? (
        <CouncilReviewBox review={lastReview} />
      ) : (
        <div className="mt-3 rounded-xl border border-dashed border-border/60 bg-base/20 px-3 py-3 text-xs leading-relaxed text-gray-500">
          No council review yet. COUNCIL is asked only when a setup clears the quant gate — and it never opens a trade by
          itself: deterministic risk sizing and all exit rules still apply.
        </div>
      )}
    </section>
  );
}
