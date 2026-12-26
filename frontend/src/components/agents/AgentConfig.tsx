import { useState, type FormEvent } from 'react';
import { Input } from '../ui/Input';
import { Button } from '../ui/Button';
import { Select } from '../ui/Select';
import { errorDetail, useLLMProviders } from '../../hooks/useLLMProviders';
import type { Agent } from '../../types';
import type { AgentTypeInfo } from '../../types/agent';

export interface AgentFormPayload {
  name: string;
  agent_type: string;
  config: Record<string, any>;
}

interface AgentConfigProps {
  agent?: Agent | null;
  agentTypes: AgentTypeInfo[];
  onSave: (payload: AgentFormPayload) => Promise<void> | void;
  onCancel: () => void;
  saving?: boolean;
}

const FALLBACK_TYPES: AgentTypeInfo[] = [
  {
    type: 'ensemble',
    label: 'OmniTrader Ensemble',
    description: 'Built-in multi-factor ensemble (recommended, always available)',
  },
];

export default function AgentConfig({
  agent,
  agentTypes,
  onSave,
  onCancel,
  saving = false,
}: AgentConfigProps) {
  const { providers, env } = useLLMProviders();
  const baseConfig: Record<string, any> =
    agent?.config && typeof agent.config === 'object' && !Array.isArray(agent.config)
      ? agent.config
      : {};
  const typeOptions = agentTypes.length > 0 ? agentTypes : FALLBACK_TYPES;

  const [name, setName] = useState(agent?.name || '');
  const [agentType, setAgentType] = useState(agent?.type || 'ensemble');
  const [localConfig, setLocalConfig] = useState<Record<string, any>>({ ...baseConfig });
  const [tickersText, setTickersText] = useState(
    Array.isArray(baseConfig.tickers)
      ? baseConfig.tickers.join(', ')
      : typeof baseConfig.tickers === 'string'
        ? baseConfig.tickers
        : 'AAPL',
  );
  const [error, setError] = useState<string | null>(null);

  const currentProvider = String(localConfig.llm_provider || '');
  const providerMissing = currentProvider !== '' && !providers.some((p) => p.name === currentProvider);
  const selectedType = typeOptions.find((t) => t.type === agentType);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);

    const trimmedName = name.trim();
    if (!trimmedName) {
      setError('Agent name is required');
      return;
    }
    const tickers = tickersText
      .split(',')
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    if (tickers.length === 0) {
      setError('Add at least one ticker (for example AAPL)');
      return;
    }

    const nextConfig: Record<string, any> = {
      ...localConfig,
      tickers,
      risk_tolerance: localConfig.risk_tolerance || 'medium',
      use_llm: Boolean(localConfig.use_llm),
      llm_provider: currentProvider,
      model: String(localConfig.model || '').trim(),
    };

    try {
      await onSave({ name: trimmedName, agent_type: agentType, config: nextConfig });
    } catch (err) {
      setError(errorDetail(err));
    }
  };

  return (
    <form className="space-y-3" onSubmit={(e) => void handleSubmit(e)}>
      <Input
        label="Agent name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        placeholder="e.g. NVDA Research Agent"
        maxLength={64}
      />

      <div>
        <label className="text-xs text-gray-400 block mb-1">Agent type</label>
        <Select
          value={agentType}
          disabled={Boolean(agent)}
          onChange={(e) => setAgentType(e.target.value)}
        >
          {typeOptions.map((t) => (
            <option key={t.type} value={t.type}>
              {t.label}
            </option>
          ))}
          {!typeOptions.some((t) => t.type === agentType) && (
            <option value={agentType}>{agentType}</option>
          )}
        </Select>
        <p className="mt-1 text-xs text-gray-500">
          {selectedType?.description || 'Runs a trading strategy and produces BUY / SELL / HOLD signals.'}
        </p>
      </div>

      <Input
        label="Tickers (comma separated)"
        value={tickersText}
        onChange={(e) => setTickersText(e.target.value)}
        placeholder="AAPL, MSFT, NVDA"
      />

      <div>
        <label className="text-xs text-gray-400 block mb-1">Risk tolerance</label>
        <Select
          value={localConfig.risk_tolerance || 'medium'}
          onChange={(e) => setLocalConfig({ ...localConfig, risk_tolerance: e.target.value })}
        >
          <option value="low">Low</option>
          <option value="medium">Medium</option>
          <option value="high">High</option>
        </Select>
      </div>

      <div className="rounded-lg border border-border bg-base p-3 space-y-3">
        <div className="text-xs font-semibold text-gray-300">AI Review</div>
        <div>
          <label className="text-xs text-gray-400 block mb-1">LLM Provider</label>
          <Select
            value={currentProvider}
            onChange={(e) => setLocalConfig({ ...localConfig, llm_provider: e.target.value })}
          >
            <option value="">
              Default provider
              {env ? ` (env: ${env.provider} / ${env.model || 'no model'})` : ' (Settings -> AI Providers)'}
            </option>
            {providers.map((provider) => (
              <option key={provider.id} value={provider.name}>
                {provider.label} - {provider.model}
                {provider.is_default ? ' (default)' : ''}
              </option>
            ))}
            {providerMissing && <option value={currentProvider}>{currentProvider} (not found)</option>}
          </Select>
          <p className="mt-1 text-xs text-gray-500">
            {providers.length === 0
              ? `No saved providers yet. The environment fallback is used${
                  env ? ` (${env.provider} / ${env.model || 'no model'})` : ''
                }.`
              : 'Saved providers take priority over the environment fallback.'}
          </p>
        </div>

        <Input
          label="Model override (optional)"
          value={localConfig.model || ''}
          onChange={(e) => setLocalConfig({ ...localConfig, model: e.target.value })}
          placeholder="leave blank to use the provider's model"
        />

        <label className="flex items-start gap-2 text-xs text-gray-300">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4"
            checked={Boolean(localConfig.use_llm)}
            onChange={(e) => setLocalConfig({ ...localConfig, use_llm: e.target.checked })}
          />
          <span>
            Ask this AI provider to review each signal
            <span className="block text-gray-500">
              Adds an AI second opinion (llm_review) to the signal: action, confidence, rationale and key risks.
              Adds latency and API usage.
            </span>
          </span>
        </label>
      </div>

      {error && <p className="text-xs text-danger">{error}</p>}

      <div className="flex justify-end gap-2 pt-1">
        <Button type="button" variant="secondary" onClick={onCancel} disabled={saving}>
          Cancel
        </Button>
        <Button type="submit" loading={saving}>
          {agent ? 'Save Changes' : 'Create Agent'}
        </Button>
      </div>
    </form>
  );
}
