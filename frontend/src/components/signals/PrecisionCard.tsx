import { useState } from 'react';
import { Gauge } from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import { Card } from '../ui/Card';
import { Button } from '../ui/Button';
import { Input } from '../ui/Input';
import { errorDetail } from '../../hooks/useLLMProviders';
import toast from 'react-hot-toast';

export default function PrecisionCard() {
  const [symbol, setSymbol] = useState('BTC/USDT');
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const res = await apiHelpers.getPrecision(symbol, 5);
      setData(res.data);
    } catch (err) {
      toast.error(errorDetail(err) || 'Precision query failed');
    } finally {
      setLoading(false);
    }
  };

  const s = data?.summary;

  return (
    <Card
      title="ML Precision (out-of-sample)"
      right={<Gauge size={15} className="text-purple" aria-hidden="true" />}
    >
      <form
        className="mb-4 flex flex-col items-stretch gap-2 sm:flex-row sm:items-end"
        onSubmit={(e) => {
          e.preventDefault();
          void load();
        }}
      >
        <div className="flex-1 sm:max-w-xs">
          <Input label="Symbol" value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} />
        </div>
        <Button type="submit" loading={loading} className="sm:w-32">
          Evaluate
        </Button>
      </form>

      {!data && (
        <div className="holo-grid-bg flex flex-col items-center gap-2 rounded-xl border border-dashed border-border/70 px-4 py-8 text-center text-sm text-gray-500">
          <Gauge size={22} className="text-gray-500" aria-hidden="true" />
          Run an evaluation to see out-of-sample accuracy, AUC and precision lift by confidence.
        </div>
      )}

      {s && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            {[
              { label: 'OOS accuracy', value: `${(s.oos_accuracy * 100).toFixed(1)}%`, tone: 'text-gray-50' },
              { label: 'Baseline', value: `${(s.baseline_accuracy * 100).toFixed(1)}%`, tone: 'text-gray-300' },
              { label: 'AUC', value: String(s.auc), tone: 'text-info' },
              {
                label: 'Edge',
                value: `${(s.edge * 100).toFixed(1)}%`,
                tone: s.edge >= 0 ? 'text-accent' : 'text-danger',
              },
            ].map((tile) => (
              <div key={tile.label} className="rounded-xl border border-border/60 bg-base/40 px-3.5 py-3">
                <div className="font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">{tile.label}</div>
                <div className={`mt-1 font-mono text-xl font-bold ${tile.tone}`}>{tile.value}</div>
              </div>
            ))}
          </div>
          <div className="overflow-x-auto">
            <table className="table-holo w-full text-xs font-mono">
              <thead>
                <tr>
                  <th className="p-2 text-left font-semibold">Confidence ≥</th>
                  <th className="p-2 text-right font-semibold">Signals</th>
                  <th className="p-2 text-right font-semibold">Precision</th>
                  <th className="p-2 text-right font-semibold">Coverage</th>
                </tr>
              </thead>
              <tbody>
                {(data.buckets || []).map((b: any) => (
                  <tr key={b.threshold} className="data-row">
                    <td className="p-2">{b.threshold}</td>
                    <td className="p-2 text-right">{b.signals}</td>
                    <td className="p-2 text-right">
                      <span className={`rounded-md px-1.5 py-0.5 ${b.precision >= 0.5 ? 'bg-accent/10 text-accent' : 'text-gray-400'}`}>
                        {b.precision != null ? `${(b.precision * 100).toFixed(1)}%` : '—'}
                      </span>
                    </td>
                    <td className="p-2 text-right">{b.coverage != null ? `${(b.coverage * 100).toFixed(0)}%` : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-xs text-gray-500">
            Precision should rise as confidence increases — that is the actionable edge. Signals near 50% carry no information.
          </p>
        </div>
      )}
    </Card>
  );
}
