import { useState } from 'react';
import { Input } from '../ui/Input';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { Badge } from '../ui/Badge';
import { api } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import toast from 'react-hot-toast';

interface AnalyzerRow {
  text: string;
  label: string;
  score: number;
  compound: number;
}

export default function SentimentAnalyzer() {
  const [asset, setAsset] = useState('GENERAL');
  const [text, setText] = useState('');
  const [results, setResults] = useState<AnalyzerRow[]>([]);
  const [loading, setLoading] = useState(false);

  const analyze = async () => {
    if (!text.trim()) {
      toast.error('Enter a headline or text to analyze.');
      return;
    }
    setLoading(true);
    try {
      // Real backend FinBERT-style pipeline — no client-side simulation.
      const res = await api.post('/sentiment/analyze', { asset: asset.trim().toUpperCase() || 'GENERAL', text: text.trim() });
      const row: AnalyzerRow = {
        text: res.data.text ?? text.trim(),
        label: res.data.label ?? 'Neutral',
        score: Number(res.data.score ?? 0),
        compound: Number(res.data.compound ?? 0),
      };
      setResults((prev) => [row, ...prev].slice(0, 20));
      setText('');
    } catch (err) {
      toast.error(errorDetail(err) || 'Sentiment analysis failed');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Card title="Sentiment Analyzer">
      <form
        className="flex flex-col gap-2 sm:flex-row"
        onSubmit={(e) => {
          e.preventDefault();
          void analyze();
        }}
      >
        <Input
          value={asset}
          onChange={(e) => setAsset(e.target.value.toUpperCase())}
          placeholder="Asset"
          aria-label="Asset symbol"
          className="sm:w-32"
        />
        <Input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Enter news headline or text..."
          aria-label="Text to analyze"
          maxLength={5000}
          className="flex-1"
        />
        <Button type="submit" loading={loading}>Analyze</Button>
      </form>

      <div className="mt-4 space-y-2 max-h-64 overflow-y-auto">
        {results.length === 0 && (
          <p className="text-xs text-gray-500">No analyzed text yet.</p>
        )}
        {results.map((r, i) => (
          <div key={i} className="bg-elevated p-2 rounded">
            <div className="text-sm">{r.text}</div>
            <div className="flex gap-2 mt-1">
              <Badge variant={
                r.label === 'Positive' ? 'success' :
                r.label === 'Negative' ? 'danger' : 'neutral'
              }>
                {r.label}
              </Badge>
              <span className="text-xs text-gray-400">Score: {r.score.toFixed(2)}</span>
              <span className="text-xs text-gray-400">Compound: {r.compound.toFixed(2)}</span>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}
