import { useEffect, useState } from 'react';
import { Badge } from '../ui/Badge';
import { Card } from '../ui/Card';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import AIProviders from './AIProviders';

interface Capabilities {
  database: string;
  brokers: Record<string, unknown>;
  data_providers: Record<string, unknown>;
  llm_providers: {
    saved: number;
    default: string | null;
    any: boolean;
  };
}

function label(key: string): string {
  return key.replace(/_/g, ' ');
}

export default function APISettings() {
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiHelpers
      .getCapabilities()
      .then((response) => setCaps(response.data as Capabilities))
      .catch((err) => setError(errorDetail(err)));
  }, []);

  const boolEntries = (record?: Record<string, unknown>) =>
    Object.entries(record ?? {}).filter(([, value]) => typeof value === 'boolean');

  return (
    <div className="space-y-4">
      <AIProviders />

      <Card title="Brokers & data feeds">
        <p className="mb-3 text-xs text-gray-400">
          Add or rotate market-data, LLM and broker credentials on the <strong>Data &amp; Brokers</strong> tab.
          Values are stored in <code>backend/.env</code>, masked on read and hot-reloaded; the paper broker
          needs no keys. See <code>docs/INTEGRATIONS.md</code>.
        </p>
        {error && <p className="text-xs text-danger">{error}</p>}
        {!caps && !error && <p className="text-xs text-gray-500">Loading...</p>}
        {caps && (
          <div className="space-y-3">
            <div>
              <div className="mb-1 text-xs uppercase tracking-wide text-gray-500">Brokers</div>
              <div className="flex flex-wrap gap-2">
                {boolEntries(caps.brokers).map(([key, value]) => (
                  <Badge key={key} variant={value ? 'success' : 'neutral'}>
                    {label(key)}: {value ? 'configured' : 'not set'}
                  </Badge>
                ))}
              </div>
            </div>
            <div>
              <div className="mb-1 text-xs uppercase tracking-wide text-gray-500">Data providers</div>
              <div className="flex flex-wrap gap-2">
                {boolEntries(caps.data_providers).map(([key, value]) => (
                  <Badge key={key} variant={value ? 'success' : 'neutral'}>
                    {label(key)}: {value ? 'configured' : 'not set'}
                  </Badge>
                ))}
              </div>
            </div>
            <p className="text-xs text-gray-500">
              Database: {caps.database} · Saved AI providers: {caps.llm_providers.saved}
              {caps.llm_providers.default ? ` (default: ${caps.llm_providers.default})` : ''}
            </p>
          </div>
        )}
      </Card>
    </div>
  );
}
