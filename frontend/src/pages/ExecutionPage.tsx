import { Crosshair } from 'lucide-react';
import ExecutionPanel from '../components/execution/ExecutionPanel';

export default function ExecutionPage() {
  return (
    <div className="space-y-5">
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-400">
          <Crosshair size={18} aria-hidden="true" />
        </div>
        <div>
          <span className="eyebrow">Order routing</span>
          <h2 className="mt-1 font-display text-2xl font-semibold tracking-tight text-gray-50">Execution</h2>
          <p className="mt-1 max-w-3xl text-sm leading-relaxed text-gray-400">
            Place demo or live orders through the safety guard. Demo orders are simulated; real orders require a funded
            brokerage account and confirmation.
          </p>
        </div>
      </div>
      <ExecutionPanel />
    </div>
  );
}
