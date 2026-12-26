import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { Agent } from '../../types';

interface AgentStatusProps {
  agents: Agent[];
}

export default function AgentStatus({ agents = [] }: AgentStatusProps) {
  const active = agents.filter((a) => a.status === 'live' || a.status === 'paper').length;
  const total = agents.length;
  const pct = total > 0 ? active / total : 0;
  const R = 30;
  const C = 2 * Math.PI * R;

  return (
    <Card title="Agent Status" className="h-full">
      <div className="flex items-center gap-4">
        <div className="relative h-[84px] w-[84px] shrink-0">
          <svg viewBox="0 0 80 80" className="h-full w-full -rotate-90" role="img" aria-label={`${active} of ${total} agents active`}>
            <defs>
              <linearGradient id="agent-ring" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stopColor="#00e5aa" />
                <stop offset="100%" stopColor="#38bdf8" />
              </linearGradient>
            </defs>
            <circle cx="40" cy="40" r={R} fill="none" stroke="rgb(var(--color-border) / 0.6)" strokeWidth="6" />
            <circle
              cx="40"
              cy="40"
              r={R}
              fill="none"
              stroke="url(#agent-ring)"
              strokeWidth="6"
              strokeLinecap="round"
              strokeDasharray={C}
              strokeDashoffset={C * (1 - pct)}
              style={{ filter: 'drop-shadow(0 0 6px rgb(var(--color-accent) / 0.7))', transition: 'stroke-dashoffset 0.6s ease' }}
            />
          </svg>
          <div className="absolute inset-0 flex items-center justify-center">
            <span className="font-mono text-lg font-bold text-gray-50">{active}</span>
            <span className="font-mono text-xs text-gray-500">/{total}</span>
          </div>
        </div>
        <div className="min-w-0">
          <div className="font-mono text-[10px] uppercase tracking-[0.18em] text-gray-400">Active agents</div>
          <div className="mt-1 font-display text-xl font-semibold text-gray-50">
            {total === 0 ? 'No agents yet' : active > 0 ? 'Fleet is running' : 'Fleet standing by'}
          </div>
          <div className="mt-0.5 text-xs text-gray-500">
            {total === 0 ? 'Create an agent to start scanning.' : `${total - active} idle of ${total} deployed`}
          </div>
        </div>
      </div>

      <div className="mt-4 space-y-1.5">
        {agents.slice(0, 5).map((a) => (
          <div
            key={a.id}
            className="flex items-center justify-between gap-2 rounded-lg border border-transparent px-2 py-1.5 text-sm transition hover:border-border/60 hover:bg-elevated/40"
          >
            <span className="flex min-w-0 items-center gap-2">
              <span
                aria-hidden="true"
                className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                  a.status === 'live' || a.status === 'paper'
                    ? 'bg-accent shadow-[0_0_8px_rgb(var(--color-accent))]'
                    : 'bg-gray-600'
                }`}
              />
              <span className="truncate text-gray-200">{a.name}</span>
            </span>
            <Badge variant={a.status === 'live' ? 'success' : a.status === 'paper' ? 'info' : 'neutral'}>
              {a.status}
            </Badge>
          </div>
        ))}
        {agents.length === 0 && (
          <div className="rounded-lg border border-dashed border-border/70 px-2 py-3 text-center text-xs text-gray-500">
            No agents configured.
          </div>
        )}
      </div>
    </Card>
  );
}
