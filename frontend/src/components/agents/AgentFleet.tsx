import { useEffect, useState } from 'react';
import { useAgentStore } from '../../stores/agentStore';
import AgentCard from './AgentCard';
import AgentConfig, { type AgentFormPayload } from './AgentConfig';
import { Button } from '../ui/Button';
import { Badge } from '../ui/Badge';
import { Modal } from '../ui/Modal';
import { Input } from '../ui/Input';
import { Bot, Plus, Sparkles } from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import { useToast } from '../../hooks/useToast';
import { errorDetail } from '../../hooks/useLLMProviders';
import type { Agent } from '../../types';
import type {
  AgentTypeInfo,
  MarketScanResult,
  MarketScanRow,
  ScanCategoryInfo,
  ScanRequest,
  ScanUniverse,
} from '../../types/agent';

interface SignalView {
  agent: Agent;
  symbol: string;
  data: any;
}

function pct(value: unknown): string {
  const n = Number(value);
  return Number.isFinite(n) ? `${Math.round(n * 100)}%` : 'N/A';
}

function num(value: unknown, digits = 2): string {
  const n = Number(value);
  return Number.isFinite(n) ? n.toFixed(digits) : 'N/A';
}

function scanPrice(row: MarketScanRow): string {
  if (row.category === 'prediction' || row.asset_class === 'prediction') {
    const yes = Number(row.yes_price ?? row.price);
    return Number.isFinite(yes) ? `YES ${Math.round(yes * 100)}%` : 'N/A';
  }
  return row.price !== null && row.price !== undefined && Number.isFinite(Number(row.price))
    ? num(row.price, 4)
    : 'N/A';
}

function actionVariantFor(action: string): 'success' | 'danger' | 'neutral' {
  const upper = action.toUpperCase();
  return upper === 'BUY' ? 'success' : upper === 'SELL' ? 'danger' : 'neutral';
}

export default function AgentFleet() {
  const {
    agents,
    fetchAgents,
    createAgent,
    updateAgent,
    startAgent,
    stopAgent,
    deleteAgent,
    getAgentSignal,
  } = useAgentStore();
  const toast = useToast();

  const [agentTypes, setAgentTypes] = useState<AgentTypeInfo[]>([]);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<Agent | null>(null);
  const [saving, setSaving] = useState(false);
  const [signalLoadingId, setSignalLoadingId] = useState<string | null>(null);
  const [signalView, setSignalView] = useState<SignalView | null>(null);

  const [scanAgent, setScanAgent] = useState<Agent | null>(null);
  const [universe, setUniverse] = useState<ScanUniverse | null>(null);
  const [universeLoading, setUniverseLoading] = useState(false);
  const [scanCategories, setScanCategories] = useState<string[]>([]);
  const [scanLimit, setScanLimit] = useState(24);
  const [scanIncludePrediction, setScanIncludePrediction] = useState(true);
  const [scanAiReview, setScanAiReview] = useState(false);
  const [scanSymbols, setScanSymbols] = useState('');
  const [scanLoading, setScanLoading] = useState(false);
  const [scanResult, setScanResult] = useState<MarketScanResult | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);

  useEffect(() => {
    void fetchAgents();
    apiHelpers
      .getAgentTypes()
      .then((res) => setAgentTypes((res.data || []) as AgentTypeInfo[]))
      .catch(() => {});
  }, [fetchAgents]);

  const openCreate = () => {
    setEditing(null);
    setModalOpen(true);
  };

  const openEdit = (agent: Agent) => {
    setEditing(agent);
    setModalOpen(true);
  };

  const closeModal = () => {
    if (saving) return;
    setModalOpen(false);
    setEditing(null);
  };

  const handleSave = async (payload: AgentFormPayload) => {
    setSaving(true);
    try {
      if (editing) {
        await updateAgent(editing.id, { name: payload.name, config: payload.config });
        toast.success('Agent updated');
      } else {
        await createAgent({
          name: payload.name,
          agent_type: payload.agent_type,
          config: payload.config,
        });
        toast.success('Agent created');
      }
      setModalOpen(false);
      setEditing(null);
    } finally {
      setSaving(false);
    }
  };

  const handleSignal = async (agent: Agent) => {
    const cfg = agent.config || {};
    const firstTicker = Array.isArray(cfg.tickers)
      ? cfg.tickers[0]
      : typeof cfg.symbol === 'string'
        ? cfg.symbol
        : 'AAPL';
    const symbol = String(firstTicker || 'AAPL').trim().toUpperCase() || 'AAPL';
    setSignalLoadingId(agent.id);
    try {
      const data = await getAgentSignal(agent.id, symbol);
      setSignalView({ agent, symbol: String(data?.symbol || symbol).toUpperCase(), data });
      void fetchAgents();
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setSignalLoadingId(null);
    }
  };

  const openScan = async (agent: Agent) => {
    setScanAgent(agent);
    setScanResult(null);
    setScanError(null);
    setScanSymbols('');
    setScanIncludePrediction(true);
    setScanAiReview(false);
    setUniverseLoading(true);
    try {
      const res = await apiHelpers.getScanUniverse();
      const data = res.data as ScanUniverse;
      setUniverse(data);
      setScanLimit(data.default_limit || 24);
      setScanCategories((data.categories || []).map((category) => category.id));
    } catch (err) {
      const detail = errorDetail(err);
      setUniverse(null);
      setScanError(detail);
      toast.error(detail);
    } finally {
      setUniverseLoading(false);
    }
  };

  const toggleScanCategory = (id: string) => {
    setScanCategories((prev) =>
      prev.includes(id) ? prev.filter((category) => category !== id) : [...prev, id],
    );
  };

  const runScan = async () => {
    if (!scanAgent) return;
    const symbols = Array.from(
      new Set(
        scanSymbols
          .split(/[\s,;]+/)
          .map((symbol) => symbol.trim().toUpperCase())
          .filter(Boolean),
      ),
    ).slice(0, universe?.max_limit ?? 48);
    if (scanCategories.length === 0 && symbols.length === 0) {
      setScanError('Pick at least one market category or enter custom symbols.');
      return;
    }
    const maxLimit = universe?.max_limit ?? 48;
    const limit = Math.max(1, Math.min(Number(scanLimit) || universe?.default_limit || 24, maxLimit));
    const body: ScanRequest = {
      categories: scanCategories,
      limit,
      include_prediction_markets: scanIncludePrediction,
      ai_review: scanAiReview,
    };
    if (symbols.length > 0) body.symbols = symbols;
    setScanLoading(true);
    setScanError(null);
    try {
      const res = await apiHelpers.scanAgentMarkets(scanAgent.id, body);
      const data = res.data as MarketScanResult;
      setScanResult(data);
      toast.success(
        `Scanned ${data.count} market${data.count === 1 ? '' : 's'}${data.failed ? ` (${data.failed} failed)` : ''}`,
      );
    } catch (err) {
      const detail = errorDetail(err);
      setScanError(detail);
      toast.error(detail);
    } finally {
      setScanLoading(false);
    }
  };

  const handleStart = async (id: string) => {
    try {
      await startAgent(id);
    } catch (err) {
      toast.error(errorDetail(err));
    }
  };

  const handleStop = async (id: string) => {
    try {
      await stopAgent(id);
    } catch (err) {
      toast.error(errorDetail(err));
    }
  };

  const handleDelete = async (id: string) => {
    if (!window.confirm('Delete this agent?')) return;
    try {
      await deleteAgent(id);
      toast.success('Agent deleted');
    } catch (err) {
      toast.error(errorDetail(err));
    }
  };

  const signal = signalView?.data?.signal || signalView?.data || {};
  const review = signal?.llm_review;
  const decision = review?.decision || {};
  const action = String(signal?.action || 'HOLD').toUpperCase();
  const actionVariant = action === 'BUY' ? 'success' : action === 'SELL' ? 'danger' : 'neutral';
  const reviewAction = String(decision?.action || '').toUpperCase();
  const reviewVariant = reviewAction === 'BUY' ? 'success' : reviewAction === 'SELL' ? 'danger' : 'neutral';

  return (
    <div>
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
            <Bot size={18} aria-hidden="true" />
          </div>
          <div>
            <span className="eyebrow">Agents</span>
            <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">Strategy agents</h2>
            <p className="mt-1 text-sm text-gray-400">
              Create strategy agents, run signals, and optionally add an AI second opinion.
            </p>
          </div>
        </div>
        <Button onClick={openCreate}>
          <Plus size={16} aria-hidden="true" />
          Create Agent
        </Button>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        {agents.length === 0 && (
          <div className="holo-panel holo-grid-bg col-span-2 flex flex-col items-center justify-center gap-2 py-14 text-center text-sm text-gray-400">
            <Bot size={24} className="text-gray-500" aria-hidden="true" />
            No agents created yet. Click &quot;Create Agent&quot; to get started.
          </div>
        )}
        {agents.map((agent) => (
          <AgentCard
            key={agent.id}
            agent={agent}
            onStart={(id) => void handleStart(id)}
            onStop={(id) => void handleStop(id)}
            onDelete={(id) => void handleDelete(id)}
            onEdit={openEdit}
            onSignal={(a) => void handleSignal(a)}
            onScan={(a) => void openScan(a)}
            signalLoading={signalLoadingId === agent.id}
          />
        ))}
      </div>

      <Modal
        isOpen={modalOpen}
        onClose={closeModal}
        title={editing ? `Edit ${editing.name}` : 'Create Agent'}
        size="lg"
      >
        <AgentConfig
          key={editing?.id || 'new-agent'}
          agent={editing}
          agentTypes={agentTypes}
          onSave={handleSave}
          onCancel={closeModal}
          saving={saving}
        />
      </Modal>

      <Modal
        isOpen={Boolean(scanAgent)}
        onClose={() => {
          if (scanLoading) return;
          setScanAgent(null);
          setScanResult(null);
          setScanError(null);
        }}
        title={scanAgent ? `Scan all markets — ${scanAgent.name}` : 'Scan markets'}
        size="xl"
      >
        {scanAgent && (
          <div className="space-y-4">
            <p className="text-xs leading-relaxed text-gray-400">
              Read-only scan of stocks, ETFs, crypto, forex, indices, commodities and prediction
              markets using this agent's signal engine. Signals are research output only — paper-only
              safety locks stay in force and no orders are placed.
            </p>

            {universeLoading && (
              <div className="flex items-center gap-2 text-xs text-gray-400">
                <Sparkles size={14} className="animate-pulse" /> Loading market universe…
              </div>
            )}

            {!universeLoading && (
              <>
                {(universe?.categories?.length ?? 0) > 0 && (
                  <div className="space-y-2 rounded-lg border border-border bg-base p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="text-xs font-semibold text-gray-200">Market categories</div>
                      <div className="flex items-center gap-3 text-[11px]">
                        <button
                          type="button"
                          className="text-gray-400 hover:text-accent"
                          onClick={() => setScanCategories((universe?.categories ?? []).map((c) => c.id))}
                        >
                          Select all
                        </button>
                        <button
                          type="button"
                          className="text-gray-400 hover:text-accent"
                          onClick={() => setScanCategories([])}
                        >
                          Clear
                        </button>
                      </div>
                    </div>
                    <div className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
                      {(universe?.categories ?? []).map((category: ScanCategoryInfo) => {
                        const checked = scanCategories.includes(category.id);
                        return (
                          <label
                            key={category.id}
                            className={`flex cursor-pointer items-start gap-2 rounded-md border px-2 py-1.5 text-xs ${
                              checked
                                ? 'border-accent/40 bg-accent/5 text-gray-200'
                                : 'border-border text-gray-400'
                            }`}
                          >
                            <input
                              type="checkbox"
                              className="mt-0.5 h-3.5 w-3.5"
                              checked={checked}
                              onChange={() => toggleScanCategory(category.id)}
                            />
                            <span className="min-w-0">
                              <span className="font-medium">{category.label}</span>{' '}
                              <span className="text-[10px] text-gray-500">
                                {category.live_count ? 'live' : `(${category.count ?? 0})`}
                              </span>
                              <span className="block text-[10px] leading-snug text-gray-500">
                                {category.description}
                              </span>
                            </span>
                          </label>
                        );
                      })}
                    </div>
                  </div>
                )}

                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <Input
                      label={`Max markets to scan (1-${universe?.max_limit ?? 48})`}
                      type="number"
                      min={1}
                      max={universe?.max_limit ?? 48}
                      value={scanLimit}
                      onChange={(event) => setScanLimit(Number(event.target.value) || 1)}
                    />
                  </div>
                  <div>
                    <Input
                      label="Custom symbols (optional)"
                      value={scanSymbols}
                      onChange={(event) => setScanSymbols(event.target.value)}
                      placeholder="AAPL, BTC/USDT, EURUSD, GC=F, ^GSPC"
                    />
                    <p className="mt-1 text-[10px] text-gray-500">
                      Comma or space separated; overrides category sampling (max {universe?.max_limit ?? 48}).
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-4">
                  <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-gray-300">
                    <input
                      type="checkbox"
                      className="h-4 w-4"
                      checked={scanIncludePrediction}
                      onChange={(event) => setScanIncludePrediction(event.target.checked)}
                    />
                    Include prediction markets
                  </label>
                  <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-gray-300">
                    <input
                      type="checkbox"
                      className="h-4 w-4"
                      checked={scanAiReview}
                      onChange={(event) => setScanAiReview(event.target.checked)}
                    />
                    AI review top 3 signals
                  </label>
                  {universe && (
                    <span className="text-[10px] text-gray-500">
                      Up to {universe.max_limit} markets · {universe.concurrency} concurrent scans ·{' '}
                      {universe.symbol_timeout_seconds}s per-symbol timeout
                    </span>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Button onClick={() => void runScan()} loading={scanLoading}>
                    <span className="inline-flex items-center gap-1">
                      <Sparkles size={14} /> {scanLoading ? 'Scanning markets…' : 'Run all-market scan'}
                    </span>
                  </Button>
                  {scanResult && (
                    <span className="text-[11px] text-gray-500">
                      {new Date(scanResult.scanned_at).toLocaleString()}
                    </span>
                  )}
                </div>

                {scanError && <p className="text-xs text-danger">{scanError}</p>}

                {scanResult && (
                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="info">{scanResult.count} signals</Badge>
                      {scanResult.failed > 0 && (
                        <Badge variant="warning">{scanResult.failed} failed</Badge>
                      )}
                      <Badge>{scanResult.categories.join(', ')}</Badge>
                      {scanResult.ai_reviewed ? (
                        <Badge variant="success">{scanResult.ai_reviewed} AI-reviewed</Badge>
                      ) : null}
                      {(scanResult.notes || []).map((note) => (
                        <span key={note} className="text-[11px] text-warning">
                          {note.replace(/_/g, ' ')}
                        </span>
                      ))}
                    </div>

                    {scanResult.rows.length === 0 ? (
                      <p className="text-xs text-gray-400">No markets were scanned.</p>
                    ) : (
                      <div className="max-h-[26rem] overflow-auto rounded-lg border border-border">
                        <table className="min-w-full text-left text-xs">
                          <thead className="sticky top-0 bg-base text-[10px] uppercase tracking-wide text-gray-500">
                            <tr>
                              <th className="px-2 py-2 font-semibold">Market</th>
                              <th className="px-2 py-2 font-semibold">Class</th>
                              <th className="px-2 py-2 font-semibold">Signal</th>
                              <th className="px-2 py-2 font-semibold">Conf.</th>
                              <th className="px-2 py-2 font-semibold">Score</th>
                              <th className="px-2 py-2 font-semibold">Price / YES</th>
                              <th className="px-2 py-2 font-semibold">Source</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border">
                            {scanResult.rows.map((row: MarketScanRow, index: number) => {
                              const review = row.llm_review;
                              const reviewAction = String(review?.decision?.action || '').toUpperCase();
                              const reviewOk = Boolean(review && !review.skipped && !review.error);
                              return (
                                <tr key={`${row.symbol}-${index}`} className={row.error ? 'opacity-60' : ''}>
                                  <td className="px-2 py-2 align-top">
                                    <div className="font-mono text-[11px] text-gray-200">{row.symbol}</div>
                                    <div
                                      className="max-w-[18rem] truncate text-[11px] text-gray-400"
                                      title={row.question || row.name}
                                    >
                                      {row.question || row.name}
                                    </div>
                                    {row.venue && (
                                      <div className="text-[10px] text-gray-500">{row.venue}</div>
                                    )}
                                    {row.error ? (
                                      <div className="text-[10px] text-danger">{row.error}</div>
                                    ) : row.reasoning ? (
                                      <div
                                        className="max-w-[22rem] truncate text-[10px] text-gray-500"
                                        title={row.reasoning}
                                      >
                                        {row.reasoning}
                                      </div>
                                    ) : null}
                                  </td>
                                  <td className="px-2 py-2 align-top">
                                    <Badge>{row.category}</Badge>
                                  </td>
                                  <td className="px-2 py-2 align-top">
                                    <Badge variant={actionVariantFor(row.action)}>{row.action}</Badge>
                                    {reviewOk && reviewAction && (
                                      <div
                                        className="mt-1"
                                        title={
                                          review?.decision?.rationale
                                            ? String(review.decision.rationale)
                                            : undefined
                                        }
                                      >
                                        <Badge variant={actionVariantFor(reviewAction)}>
                                          AI {reviewAction}
                                        </Badge>
                                      </div>
                                    )}
                                    {review?.skipped && (
                                      <div className="mt-0.5 text-[10px] text-gray-500">AI skipped</div>
                                    )}
                                    {review?.error && (
                                      <div className="mt-0.5 text-[10px] text-danger">AI failed</div>
                                    )}
                                  </td>
                                  <td className="px-2 py-2 align-top font-mono text-gray-300">
                                    {pct(row.confidence)}
                                  </td>
                                  <td className="px-2 py-2 align-top font-mono text-gray-300">
                                    {num(row.score, 3)}
                                  </td>
                                  <td className="px-2 py-2 align-top font-mono text-gray-300">
                                    {scanPrice(row)}
                                  </td>
                                  <td className="px-2 py-2 align-top text-[10px] text-gray-500">
                                    {row.source}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )}
              </>
            )}

            <div className="flex justify-end">
              <Button
                variant="secondary"
                disabled={scanLoading}
                onClick={() => {
                  setScanAgent(null);
                  setScanResult(null);
                  setScanError(null);
                }}
              >
                Close
              </Button>
            </div>
          </div>
        )}
      </Modal>

      <Modal
        isOpen={Boolean(signalView)}
        onClose={() => setSignalView(null)}
        title={signalView ? `Signal: ${signalView.agent.name} (${signalView.symbol})` : 'Signal'}
        size="lg"
      >
        {signalView && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-3">
              <Badge variant={actionVariant}>{action}</Badge>
              <div className="text-xs text-gray-400">
                Confidence: <span className="text-gray-100 font-mono">{pct(signal.confidence)}</span>
              </div>
              <div className="text-xs text-gray-400">
                Score: <span className="text-gray-100 font-mono">{num(signal.score, 3)}</span>
              </div>
              {signal.price !== undefined && signal.price !== null && (
                <div className="text-xs text-gray-400">
                  Price: <span className="text-gray-100 font-mono">{num(signal.price, 4)}</span>
                </div>
              )}
              <div className="text-xs text-gray-500">
                Source: {signal.source || signalView.agent.type}
              </div>
            </div>

            {signal.reasoning && (
              <div className="rounded-lg border border-border bg-base p-3 text-xs text-gray-300 break-words">
                {String(signal.reasoning)}
              </div>
            )}

            <div className="rounded-lg border border-border bg-base p-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <div className="text-xs font-semibold text-gray-200">AI Review</div>
                {review && !review.skipped && !review.error && (
                  <div className="text-[11px] text-gray-500">
                    {review.provider || 'AI'} / {review.model || 'default'}
                    {review.source ? ` (${review.source})` : ''}
                  </div>
                )}
              </div>

              {!review && (
                <p className="text-xs text-gray-400">
                  AI review was not enabled for this agent. Edit the agent and enable
                  "Ask this AI provider to review each signal".
                </p>
              )}

              {review?.skipped && (
                <p className="text-xs text-gray-400">Skipped: {String(review.skipped)}</p>
              )}

              {review?.error && (
                <p className="text-xs text-danger">AI review failed: {String(review.error)}</p>
              )}

              {review && !review.skipped && !review.error && (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center gap-2">
                    {reviewAction && <Badge variant={reviewVariant}>{reviewAction}</Badge>}
                    <span className="text-xs text-gray-400">
                      Confidence: <span className="text-gray-100 font-mono">{pct(decision.confidence)}</span>
                    </span>
                    {decision.data_quality && (
                      <span className="text-xs text-gray-500">Data: {String(decision.data_quality)}</span>
                    )}
                    {decision.macro_used !== undefined && (
                      <span className="text-xs text-gray-500">
                        Macro used: {decision.macro_used ? 'yes' : 'no'}
                      </span>
                    )}
                  </div>
                  {(decision.rationale || decision.raw) && (
                    <p className="text-xs text-gray-300 break-words">
                      {String(decision.rationale || decision.raw)}
                    </p>
                  )}
                  {Array.isArray(decision.key_risks) && decision.key_risks.length > 0 && (
                    <div className="text-xs text-gray-400">
                      <div className="mb-1 text-gray-500">Key risks</div>
                      <ul className="list-disc pl-5 space-y-0.5">
                        {decision.key_risks.slice(0, 6).map((risk: unknown, i: number) => (
                          <li key={i}>{String(risk)}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="flex justify-end">
              <Button variant="secondary" onClick={() => setSignalView(null)}>
                Close
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
