import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import {
  Play,
  Pause,
  Trash2,
  Pencil,
  Sparkles,
  BrainCircuit,
  Layers,
  Zap,
  LineChart,
  FlaskConical,
  Cpu,
  Bot,
} from 'lucide-react';
import type { Agent } from '../../types';

interface AgentCardProps {
  agent: Agent;
  onStart: (id: string) => void;
  onStop: (id: string) => void;
  onDelete: (id: string) => void;
  onEdit?: (agent: Agent) => void;
  onSignal?: (agent: Agent) => void;
  onScan?: (agent: Agent) => void;
  signalLoading?: boolean;
}

const AGENT_ICONS: Record<string, typeof Bot> = {
  tradingagents: BrainCircuit,
  ai_hedge_fund: Layers,
  vibe_trading: Zap,
  finrobot: FlaskConical,
  freqai: Cpu,
  qlib: LineChart,
  ensemble: Sparkles,
};

const AGENT_DESCS: Record<string, string> = {
  tradingagents: 'Multi-agent LLM debate',
  ai_hedge_fund: 'Value + momentum ensemble',
  vibe_trading: 'Sentiment / flow driven agent',
  finrobot: 'Financial CoT reasoning',
  freqai: 'Adaptive ML models',
  qlib: 'Alpha discovery + factor backtesting',
  ensemble: 'Built-in multi-factor ensemble',
};

const AGENT_ACCENTS: Record<string, string> = {
  tradingagents: 'text-gray-300',
  ai_hedge_fund: 'text-gray-300',
  vibe_trading: 'text-gray-300',
  finrobot: 'text-gray-300',
  freqai: 'text-gray-300',
  qlib: 'text-gray-300',
  ensemble: 'text-gray-300',
};

export default function AgentCard({
  agent,
  onStart,
  onStop,
  onDelete,
  onEdit,
  onSignal,
  onScan,
  signalLoading = false,
}: AgentCardProps) {
  const Icon = AGENT_ICONS[agent.type] || Bot;
  const desc = AGENT_DESCS[agent.type] || 'Custom agent';
  const accent = AGENT_ACCENTS[agent.type] || 'text-gray-300';
  const config = agent.config || {};
  const tickers = Array.isArray(config.tickers)
    ? config.tickers
    : typeof config.symbol === 'string'
      ? [config.symbol]
      : [];
  const useLlm = Boolean(config.use_llm);
  const running = agent.status === 'live' || agent.status === 'paper';

  return (
    <div className="h-full">
      <div className="holo-panel group relative h-full overflow-hidden p-4">
        <div className="relative flex items-center gap-3">
          <div
            className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/60 ${accent}`}
          >
            <Icon size={20} aria-hidden="true" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="truncate font-display text-base font-semibold text-gray-50">{agent.name}</div>
            <div className="truncate text-xs text-gray-400">{desc}</div>
          </div>
          <Badge
            variant={
              agent.status === 'live'
                ? 'success'
                : agent.status === 'paper'
                  ? 'info'
                  : agent.status === 'error'
                    ? 'danger'
                    : 'neutral'
            }
          >
            <span
              aria-hidden="true"
              className={`h-1.5 w-1.5 rounded-full ${
                running ? 'bg-current shadow-[0_0_8px_currentColor]' : 'bg-gray-500'
              }`}
            />
            {agent.status}
          </Badge>
        </div>

        {agent.sharpe !== undefined && agent.sharpe !== null && (
          <div className="relative mt-4 grid grid-cols-3 gap-2">
            {[
              { label: 'Sharpe', value: agent.sharpe?.toFixed(2) || 'N/A' },
              { label: 'Win rate', value: agent.win_rate !== undefined && agent.win_rate !== null ? `${agent.win_rate?.toFixed(1)}%` : 'N/A' },
              { label: 'Max DD', value: agent.max_drawdown !== undefined && agent.max_drawdown !== null ? `${agent.max_drawdown?.toFixed(1)}%` : 'N/A' },
            ].map((m) => (
              <div key={m.label} className="rounded-lg border border-border/60 bg-base/40 px-2 py-1.5">
                <div className="font-mono text-[9px] uppercase tracking-[0.14em] text-gray-500">{m.label}</div>
                <div className="mt-0.5 font-mono text-xs font-semibold text-gray-100">{m.value}</div>
              </div>
            ))}
          </div>
        )}

        {(tickers.length > 0 || useLlm) && (
          <div className="relative mt-3 flex flex-wrap items-center gap-1.5 text-xs text-gray-400">
            {tickers.slice(0, 4).map((ticker: string) => (
              <span
                key={ticker}
                className="rounded-md border border-border/70 bg-elevated/50 px-1.5 py-0.5 font-mono text-[10px] text-gray-200"
              >
                {ticker}
              </span>
            ))}
            {tickers.length > 4 && <span className="font-mono text-[10px]">+{tickers.length - 4}</span>}
            {useLlm && <Badge variant="info">AI review</Badge>}
          </div>
        )}

        <div className="relative mt-4 flex flex-wrap items-center gap-2 border-t border-border/50 pt-3">
          {agent.status === 'idle' || agent.status === 'stopping' || agent.status === 'error' ? (
            <Button size="sm" onClick={() => onStart(agent.id)}>
              <Play size={13} aria-hidden="true" /> Start
            </Button>
          ) : (
            <Button size="sm" variant="secondary" onClick={() => onStop(agent.id)}>
              <Pause size={13} aria-hidden="true" /> Stop
            </Button>
          )}
          {onSignal && (
            <Button size="sm" variant="secondary" loading={signalLoading} onClick={() => onSignal(agent)}>
              <Sparkles size={13} aria-hidden="true" /> Run Signal
            </Button>
          )}
          {onScan && (
            <Button size="sm" variant="secondary" onClick={() => onScan(agent)}>
              <Sparkles size={13} aria-hidden="true" /> Scan Markets
            </Button>
          )}
          {onEdit && (
            <Button size="sm" variant="ghost" onClick={() => onEdit(agent)}>
              <Pencil size={13} aria-hidden="true" /> Edit
            </Button>
          )}
          <Button
            size="sm"
            variant="ghost"
            className="ml-auto text-gray-500 hover:text-danger"
            onClick={() => onDelete(agent.id)}
            aria-label={`Delete ${agent.name}`}
            title={`Delete ${agent.name}`}
          >
            <Trash2 size={14} aria-hidden="true" />
          </Button>
        </div>
      </div>
    </div>
  );
}
