import { Wallet, TrendingUp, ArrowLeftRight, Bot } from 'lucide-react';
import { Badge } from '../ui/Badge';
import Sparkline from './Sparkline';

interface MetricCardProps {
  title: string;
  value: string;
  sub: string;
  change?: string;
  changeType?: 'up' | 'down';
  spark?: number[] | null;
  spark_label?: string | null;
}

const ICONS: Record<string, typeof Wallet> = {
  'Total Value': Wallet,
  'Total P&L': TrendingUp,
  'Total Trades': ArrowLeftRight,
  'Active Agents': Bot,
};

export default function MetricCard({ title, value, sub, change, changeType, spark, spark_label }: MetricCardProps) {
  const Icon = ICONS[title] ?? Wallet;
  const hasSpark = Array.isArray(spark) && spark.length > 1;

  return (
    <div className="holo-panel h-full p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-500">{title}</div>
          <div className="mt-2 truncate font-mono text-[25px] font-semibold leading-none tabular-nums text-gray-50">
            {value}
          </div>
          <div className="mt-2 text-xs text-gray-400">{sub}</div>
        </div>
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
          <Icon size={16} aria-hidden="true" />
        </div>
      </div>

      {change && (
        <div className="mt-3 flex items-center gap-2">
          <Badge variant={changeType === 'up' ? 'success' : 'danger'}>{change}</Badge>
          {hasSpark && spark_label && (
            <span className="font-mono text-[9px] uppercase tracking-wider text-gray-500">{spark_label}</span>
          )}
        </div>
      )}

      {hasSpark && <Sparkline data={spark as number[]} tone={changeType ?? 'up'} className="mt-3 h-10" />}
    </div>
  );
}
