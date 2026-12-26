import { Layers3 } from 'lucide-react';
import { Position } from '../../types';
import { formatCurrency } from '../../lib/utils';
import { Badge } from '../ui/Badge';
import { Card } from '../ui/Card';

interface PositionListProps {
  positions: Position[];
}

export default function PositionList({ positions = [] }: PositionListProps) {
  return (
    <Card title="Open Positions" right={<Layers3 size={15} className="text-accent" aria-hidden="true" />}>
      <div className="overflow-x-auto">
        <table className="table-holo w-full text-sm">
          <thead>
            <tr>
              <th className="pb-2 pl-2 text-left font-semibold">Asset</th>
              <th className="pb-2 text-left font-semibold">Side</th>
              <th className="pb-2 text-right font-semibold">Qty</th>
              <th className="pb-2 text-right font-semibold">Entry</th>
              <th className="pb-2 text-right font-semibold">Current</th>
              <th className="pb-2 pr-2 text-right font-semibold">P&amp;L</th>
            </tr>
          </thead>
          <tbody>
            {positions.length === 0 && (
              <tr>
                <td colSpan={6} className="p-8 text-center text-sm text-gray-500">
                  <div className="holo-grid-bg mx-auto flex max-w-md flex-col items-center gap-2 rounded-xl border border-dashed border-border/70 px-4 py-6 font-sans">
                    <Layers3 size={20} className="text-gray-500" aria-hidden="true" />
                    No open positions.
                  </div>
                </td>
              </tr>
            )}
            {positions.map((p) => {
              const pnl = Number(p.unrealized_pnl ?? 0);
              return (
                <tr key={p.id} className="data-row">
                  <td className="py-2.5 pl-2 font-mono font-semibold text-gray-100">{p.asset}</td>
                  <td className="py-2.5">
                    <Badge variant={p.side === 'long' ? 'success' : 'danger'}>{p.side}</Badge>
                  </td>
                  <td className="py-2.5 text-right font-mono">{p.quantity}</td>
                  <td className="py-2.5 text-right font-mono">${p.entry_price?.toFixed(2)}</td>
                  <td className="py-2.5 text-right font-mono">${p.current_price?.toFixed(2)}</td>
                  <td className="py-2.5 pr-2 text-right">
                    <span
                      className={`inline-block rounded-lg px-2 py-0.5 font-mono text-xs font-semibold ${
                        pnl >= 0 ? 'bg-accent/10 text-accent' : 'bg-danger/10 text-danger'
                      }`}
                    >
                      {pnl >= 0 ? '+' : ''}
                      {formatCurrency(pnl)}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
