import { Receipt } from 'lucide-react';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { TradeResponse } from '../../types';

export default function RecentTrades({ trades = [] }: { trades: TradeResponse[] }) {
  return (
    <Card title="Recent Trades" className="h-full">
      <div className="space-y-1">
        {trades.length === 0 && (
          <div className="holo-grid-bg flex h-48 flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border/70 text-sm text-gray-400">
            <Receipt size={22} className="text-gray-500" aria-hidden="true" />
            <span>No recent trades</span>
          </div>
        )}
        {trades.slice(0, 5).map((t) => {
          const pnl = Number(t.pnl ?? 0);
          return (
            <div
              key={t.id}
              className="data-row flex items-center justify-between gap-2 py-2.5 pl-1 pr-2 text-sm last:border-b-0"
            >
              <div className="flex items-center gap-2">
                <span className="font-mono font-semibold text-gray-100">{t.asset}</span>
                <Badge variant={t.side === 'buy' ? 'success' : 'danger'}>{t.side}</Badge>
              </div>
              <div className="font-mono text-xs text-gray-300">
                {t.quantity} @ ${Number(t.price ?? 0).toFixed(2)}
                <span className={`ml-3 rounded-md px-1.5 py-0.5 ${pnl >= 0 ? 'bg-accent/10 text-accent' : 'bg-danger/10 text-danger'}`}>
                  {pnl >= 0 ? '+' : ''}
                  {pnl.toFixed(2)}
                </span>
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}
