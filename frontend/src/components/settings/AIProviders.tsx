import { useMemo, useState } from 'react';
import {
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Lock,
  Pencil,
  Plus,
  Search,
  ShieldCheck,
  Star,
  Trash2,
  XCircle,
  Zap,
} from 'lucide-react';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { Input } from '../ui/Input';
import { Modal } from '../ui/Modal';
import { Select } from '../ui/Select';
import { errorDetail, useLLMProviders } from '../../hooks/useLLMProviders';
import { useToast } from '../../hooks/useToast';
import type {
  LLMAuthStyle,
  LLMCatalogEntry,
  LLMKind,
  LLMProvider,
  LLMProviderInput,
  LLMTestResult,
} from '../../types/llm';

interface FormState {
  preset: string;
  label: string;
  name: string;
  kind: LLMKind;
  base_url: string;
  model: string;
  auth_style: LLMAuthStyle;
  auth_header: string;
  auth_prefix: string;
  api_key: string;
  headers_text: string;
  enabled: boolean;
  is_default: boolean;
}

type Filter = 'all' | 'connected' | 'popular' | 'local' | 'services';

const FILTERS: { id: Filter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'connected', label: 'Connected' },
  { id: 'popular', label: 'Popular' },
  { id: 'local', label: 'Local' },
  { id: 'services', label: 'Services' },
];

const AVATAR_COLORS = [
  '#f97316', '#22c55e', '#3b82f6', '#a855f7', '#ec4899',
  '#eab308', '#14b8a6', '#ef4444', '#6366f1', '#84cc16',
];

const slugify = (value: string) =>
  value
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 32);

function validName(value: string): boolean {
  return /^[a-z0-9][a-z0-9_-]{1,31}$/.test(value);
}

function findPreset(catalog: LLMCatalogEntry[], id: string): LLMCatalogEntry | undefined {
  return catalog.find((entry) => entry.id === id) ?? catalog.find((entry) => entry.id === 'custom');
}

function presetForProvider(provider: LLMProvider, catalog: LLMCatalogEntry[]): LLMCatalogEntry | undefined {
  const byName = catalog.find((entry) => entry.id !== 'custom' && entry.id === provider.name);
  if (byName) return byName;
  const url = provider.base_url.replace(/\/+$/, '');
  return catalog.find(
    (entry) => entry.id !== 'custom' && entry.base_url && entry.base_url.replace(/\/+$/, '') === url,
  );
}

function connectedProviderFor(entry: LLMCatalogEntry, providers: LLMProvider[]): LLMProvider | undefined {
  return (
    providers.find((provider) => provider.name === entry.id) ??
    providers.find((provider) => provider.label.toLowerCase() === entry.label.toLowerCase())
  );
}

function blankForm(catalog: LLMCatalogEntry[] = [], presetId = 'custom'): FormState {
  const preset = findPreset(catalog, presetId);
  const isCustom = !preset || preset.id === 'custom';
  return {
    preset: preset?.id ?? 'custom',
    label: isCustom ? '' : preset.label,
    name: isCustom ? '' : preset.id,
    kind: preset?.kind ?? 'openai_compatible',
    base_url: preset?.base_url ?? '',
    model: preset?.default_model ?? '',
    auth_style: preset?.auth_style ?? 'bearer',
    auth_header: preset?.auth_header ?? '',
    auth_prefix: preset?.auth_prefix ?? '',
    api_key: '',
    headers_text: '',
    enabled: true,
    is_default: false,
  };
}

function hostOf(url: string): string {
  try {
    return new URL(url).host || url;
  } catch {
    return url || 'no base URL';
  }
}

function initials(label: string): string {
  const words = label.replace(/[^A-Za-z0-9 ]+/g, ' ').trim().split(/\s+/).filter(Boolean);
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase();
  const one = words[0] ?? 'AI';
  return one.slice(0, 2).toUpperCase();
}

function avatarStyle(id: string): { background: string; color: string; borderColor: string } {
  let hash = 0;
  for (let i = 0; i < id.length; i += 1) hash = (hash * 31 + id.charCodeAt(i)) >>> 0;
  const color = AVATAR_COLORS[hash % AVATAR_COLORS.length];
  return { background: `${color}1f`, color, borderColor: `${color}44` };
}

function parseHeaders(text: string): Record<string, string> {
  if (!text.trim()) return {};
  const parsed = JSON.parse(text) as unknown;
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('Extra headers must be a JSON object, e.g. {"X-Title": "OmniTrader"}');
  }
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
    if (typeof value !== 'string') throw new Error(`Header "${key}" must be a string`);
    out[key] = value;
  }
  return out;
}

function glyph(entry: LLMCatalogEntry) {
  return (
    <span
      className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg border text-[11px] font-bold"
      style={avatarStyle(entry.id)}
    >
      {initials(entry.label)}
    </span>
  );
}

function ProviderTile({
  entry,
  connected,
  onSelect,
}: {
  entry: LLMCatalogEntry;
  connected: boolean;
  onSelect: (entry: LLMCatalogEntry) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onSelect(entry)}
      data-testid={`llm-preset-${entry.id}`}
      title={`${entry.label} · ${entry.default_model || 'model'} · ${entry.base_url || 'custom endpoint'}`}
      className="group flex w-full items-center gap-2.5 rounded-lg border border-border bg-base/60 px-2.5 py-2 text-left transition hover:border-accent/60 hover:bg-elevated/70"
    >
      {glyph(entry)}
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span className="truncate text-xs font-semibold text-gray-100">{entry.label}</span>
          {connected && <CheckCircle2 size={12} className="flex-shrink-0 text-accent" />}
        </span>
        <span className="block truncate text-[10px] text-gray-500">
          {entry.manual_setup ? 'Needs endpoint in Advanced' : hostOf(entry.base_url)}
        </span>
      </span>
      <span className="flex flex-shrink-0 flex-col items-end gap-0.5">
        {connected && (
          <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[9px] font-bold text-accent">Connected</span>
        )}
        {entry.free_tier && (
          <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[9px] font-bold text-accent">Free</span>
        )}
        {entry.manual_setup && (
          <span className="rounded bg-warning/10 px-1.5 py-0.5 text-[9px] font-bold text-warning">Setup</span>
        )}
      </span>
    </button>
  );
}

function TileGrid({
  entries,
  providers,
  onSelect,
  scroll = false,
}: {
  entries: LLMCatalogEntry[];
  providers: LLMProvider[];
  onSelect: (entry: LLMCatalogEntry) => void;
  scroll?: boolean;
}) {
  return (
    <div
      className={`grid gap-2 sm:grid-cols-2 xl:grid-cols-3 ${
        scroll ? 'max-h-[28rem] overflow-y-auto pr-1' : ''
      }`}
    >
      {entries.map((entry) => (
        <ProviderTile
          key={entry.id}
          entry={entry}
          connected={Boolean(connectedProviderFor(entry, providers))}
          onSelect={onSelect}
        />
      ))}
    </div>
  );
}

export default function AIProviders() {
  const {
    providers,
    env,
    catalog,
    loading,
    error,
    reload,
    create,
    update,
    remove,
    setDefault,
    test,
    testDraft,
    probeModels,
  } = useLLMProviders();
  const toast = useToast();

  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<LLMProvider | null>(null);
  const [form, setForm] = useState<FormState>(() => blankForm());
  const [nameTouched, setNameTouched] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [modelOptions, setModelOptions] = useState<string[]>([]);
  const [result, setResult] = useState<LLMTestResult | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [showKey, setShowKey] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<Filter>('all');

  const preset = findPreset(catalog, form.preset);
  const presets = useMemo(() => catalog.filter((entry) => entry.id !== 'custom'), [catalog]);

  const grouping = useMemo(() => {
    const popular = presets.filter((entry) => entry.group === 'popular');
    const local = presets.filter((entry) => entry.group === 'local');
    const services = presets.filter((entry) => entry.group === 'services');
    return { popular, local, services };
  }, [presets]);

  const connectedIds = useMemo(() => {
    const ids = new Set<string>();
    for (const entry of presets) {
      if (connectedProviderFor(entry, providers)) ids.add(entry.id);
    }
    return ids;
  }, [presets, providers]);

  const counts = useMemo(
    () => ({
      all: presets.length,
      connected: providers.length,
      popular: grouping.popular.length,
      local: grouping.local.length,
      services: grouping.services.length,
    }),
    [presets.length, providers.length, grouping],
  );

  const query = search.trim().toLowerCase();
  const matchesQuery = (entry: LLMCatalogEntry): boolean => {
    if (!query) return true;
    const haystack = [
      entry.id,
      entry.label,
      entry.group ?? '',
      entry.env ?? '',
      entry.default_model,
      entry.base_url,
      entry.note,
      entry.free_note ?? '',
    ]
      .join(' ')
      .toLowerCase();
    return haystack.includes(query);
  };

  const filtered = useMemo(() => {
    let pool: LLMCatalogEntry[];
    if (filter === 'connected') pool = presets.filter((entry) => connectedIds.has(entry.id));
    else if (filter === 'popular') pool = grouping.popular;
    else if (filter === 'local') pool = grouping.local;
    else if (filter === 'services') pool = grouping.services;
    else pool = presets;
    return pool.filter(matchesQuery);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter, presets, connectedIds, grouping, query]);

  const closeModal = () => {
    setModalOpen(false);
    setEditing(null);
    setForm(blankForm(catalog, 'custom'));
    setResult(null);
    setModelOptions([]);
    setShowKey(false);
    setShowAdvanced(false);
    setNameTouched(false);
  };

  const openCreate = (presetId = 'custom') => {
    const entry = findPreset(catalog, presetId);
    setEditing(null);
    setForm(blankForm(catalog, presetId));
    setNameTouched(false);
    setResult(null);
    setModelOptions([]);
    setShowKey(false);
    setShowAdvanced(entry?.id === 'custom' || Boolean(entry?.manual_setup));
    setModalOpen(true);
  };

  const openEdit = (provider: LLMProvider) => {
    const matched = presetForProvider(provider, catalog);
    setEditing(provider);
    setForm({
      preset: matched?.id ?? 'custom',
      label: provider.label,
      name: provider.name,
      kind: provider.kind,
      base_url: provider.base_url,
      model: provider.model,
      auth_style: provider.auth_style,
      auth_header: provider.auth_header,
      auth_prefix: provider.auth_prefix,
      api_key: '',
      headers_text: '',
      enabled: provider.enabled,
      is_default: provider.is_default,
    });
    setNameTouched(true);
    setResult(null);
    setModelOptions([]);
    setShowKey(false);
    setShowAdvanced(Boolean(matched?.manual_setup));
    setModalOpen(true);
  };

  const selectPreset = (entry: LLMCatalogEntry) => {
    const existing = connectedProviderFor(entry, providers);
    if (existing) openEdit(existing);
    else openCreate(entry.id);
  };

  const updateField = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((current) => ({ ...current, [key]: value }));
  };

  const changeKind = (kind: LLMKind) => {
    setForm((current) => {
      if (kind === 'anthropic') {
        return {
          ...current,
          kind,
          auth_style: current.auth_style === 'bearer' ? 'header' : current.auth_style,
          auth_header: current.auth_header || 'x-api-key',
          auth_prefix: current.auth_style === 'bearer' ? '' : current.auth_prefix,
        };
      }
      return {
        ...current,
        kind,
        auth_style:
          current.auth_style === 'header' && current.auth_header === 'x-api-key' ? 'bearer' : current.auth_style,
        auth_header: current.auth_header === 'x-api-key' ? '' : current.auth_header,
      };
    });
  };

  const buildInput = (includeStoredKeyRef = false): LLMProviderInput => {
    const input: LLMProviderInput = {
      label: form.label.trim(),
      name: form.name.trim() || undefined,
      kind: form.kind,
      base_url: form.base_url.trim(),
      model: form.model.trim(),
      auth_style: form.auth_style,
      auth_header: form.auth_header.trim(),
      auth_prefix: form.auth_prefix,
      enabled: form.enabled,
      is_default: form.is_default,
    };
    if (form.api_key.trim()) input.api_key = form.api_key.trim();
    // While editing, a blank key keeps the stored one (the backend never
    // returns it), and blank headers keep the stored headers.
    if (form.headers_text.trim() || !editing) {
      input.extra_headers = parseHeaders(form.headers_text);
    }
    if (includeStoredKeyRef && editing) input.provider_id = editing.id;
    return input;
  };

  const handleSave = async () => {
    try {
      const keyNeeded =
        form.auth_style !== 'none' &&
        ((!editing && (preset?.requires_key ?? true)) || (Boolean(editing) && !editing?.has_key));
      if (keyNeeded && !form.api_key.trim()) {
        toast.error(`Paste the ${preset?.id === 'custom' ? 'provider' : preset?.label ?? 'provider'} API key first`);
        return;
      }
      const input = buildInput();
      if (!input.label || !input.base_url || !input.model) {
        toast.error('Display name, base URL and model are required');
        return;
      }
      if (!editing && (!input.name || !validName(input.name))) {
        toast.error('Name must be 2-32 chars: a-z, 0-9, - or _');
        return;
      }
      setSaving(true);
      if (editing) {
        const patch: Partial<LLMProviderInput> = { ...input };
        delete patch.name;
        await update(editing.id, patch);
        toast.success('Provider updated');
      } else {
        await create(input);
        toast.success(`${input.label} connected — key stored encrypted`);
      }
      closeModal();
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setSaving(false);
    }
  };

  const handleTestDraft = async () => {
    setTesting(true);
    setResult(null);
    try {
      setResult(await testDraft(buildInput(true)));
    } catch (err) {
      setResult({ ok: false, error: errorDetail(err) });
    } finally {
      setTesting(false);
    }
  };

  const handleFetchModels = async () => {
    setFetchingModels(true);
    try {
      const res = await probeModels(buildInput(true));
      if (res.error) {
        toast.error(res.error);
      } else {
        setModelOptions(res.models);
        if (res.models.length && !form.model) updateField('model', res.models[0]);
        toast.success(`${res.count} models found`);
      }
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setFetchingModels(false);
    }
  };

  const handleTestSaved = async (provider: LLMProvider) => {
    setBusyId(provider.id);
    try {
      const res = await test(provider.id);
      if (res.ok) toast.success(`${provider.label}: connected in ${res.latency_ms ?? 0} ms`);
      else toast.error(`${provider.label}: ${res.error ?? 'connection failed'}`);
      await reload();
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setBusyId(null);
    }
  };

  const handleDefault = async (provider: LLMProvider) => {
    setBusyId(provider.id);
    try {
      await setDefault(provider.id);
      toast.success(`${provider.label} is now the default provider`);
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setBusyId(null);
    }
  };

  const handleDelete = async (provider: LLMProvider) => {
    if (!window.confirm(`Delete provider "${provider.label}"? Agents using it will fall back to the default.`)) return;
    setBusyId(provider.id);
    try {
      await remove(provider.id);
      toast.success('Provider deleted');
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setBusyId(null);
    }
  };

  const activePreset = !editing && preset && preset.id !== 'custom' ? preset : null;
  const keyRequired = form.auth_style !== 'none' && (editing ? !editing.has_key : activePreset?.requires_key ?? true);
  const modelChoices = Array.from(
    new Set([...(activePreset?.models ?? []), ...modelOptions, ...(form.model ? [form.model] : [])]),
  );
  const isFlatView = Boolean(query) || filter !== 'all';

  const resultBox = result && (
    <div
      className={`rounded-lg border px-3 py-2 text-xs ${
        result.ok ? 'border-accent/40 bg-accent/5 text-accent' : 'border-danger/40 bg-danger/5 text-danger'
      }`}
    >
      {result.ok
        ? `Connected to ${result.provider ?? activePreset?.id ?? form.name} · ${result.model ?? form.model} · ${result.latency_ms ?? 0} ms`
        : result.error ?? 'Connection failed'}
    </div>
  );

  return (
    <Card title="AI Agent Integrations">
      <div className="space-y-4" data-testid="ai-providers-root">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl space-y-1">
            <p className="text-xs leading-relaxed text-gray-400">
              Pick any AI provider below and paste only its API key — protocol, base URL, auth style and a
              default model are pre-filled. Over <strong>{presets.length}</strong> providers &amp; routers
              are listed (Popular, Services, Local). API keys are encrypted at rest with your
              <code> SECRET_KEY</code>, masked to the last 4 characters in the API, and never returned again.
            </p>
            <p className="flex items-center gap-1.5 text-[11px] text-gray-500">
              <ShieldCheck size={13} className="flex-shrink-0 text-accent" />
              Need something not listed — Claude Code-compatible relay, company gateway, local server? Use{' '}
              <span className="font-semibold text-gray-300">Add custom provider</span> (OpenAI-compatible or
              Anthropic Messages API).
            </p>
          </div>
          <Button size="sm" onClick={() => openCreate('custom')} data-testid="ai-provider-custom">
            <span className="inline-flex items-center gap-1">
              <Plus size={14} /> Add custom provider
            </span>
          </Button>
        </div>

        {env && (
          <div className="rounded-lg border border-border bg-base px-3 py-2 text-xs text-gray-400">
            Environment fallback: <span className="text-gray-200">{env.provider}</span> / {env.model || 'no model'}
            {' · '}
            {env.available ? (
              <span className="text-accent">key present</span>
            ) : (
              <span className="text-gray-500">no key (saved providers take priority)</span>
            )}
          </div>
        )}

        {error && <p className="text-xs text-danger">{error}</p>}

        {/* ---- Search + filters ---- */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="min-w-[16rem] flex-1">
            <Input
              icon={<Search size={14} />}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Search 330+ providers (e.g. openrouter, claude, groq, local, free)..."
              aria-label="Search AI providers"
              data-testid="ai-provider-search"
            />
          </div>
          <div className="flex flex-wrap items-center gap-1">
            {FILTERS.map((item) => {
              const active = filter === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setFilter(item.id)}
                  data-testid={`ai-filter-${item.id}`}
                  className={`rounded-md border px-2 py-1 text-[11px] font-medium transition ${
                    active
                      ? 'border-accent/60 bg-accent/10 text-accent'
                      : 'border-border text-gray-400 hover:border-accent/30 hover:text-gray-200'
                  }`}
                >
                  {item.label} <span className="opacity-60">{counts[item.id]}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* ---- Connected providers (saved rows; keys masked) ---- */}
        <section className="space-y-2" data-testid="ai-provider-connected">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-[11px] font-bold uppercase tracking-wider text-gray-400">
              Connected <span className="font-normal text-gray-500">({providers.length})</span>
            </h3>
            <Button size="sm" variant="ghost" onClick={() => void reload()} loading={loading}>
              Refresh
            </Button>
          </div>
          {loading && providers.length === 0 && <p className="text-xs text-gray-500">Loading providers...</p>}
          {!loading && providers.length === 0 && (
            <div className="rounded-lg border border-dashed border-border px-3 py-2 text-xs text-gray-500">
              No providers connected yet. Choose one from the directory below — usually only an API key is
              needed.
            </div>
          )}
          <div className="space-y-2">
            {providers.map((provider) => {
              const matched = presetForProvider(provider, catalog);
              return (
                <div
                  key={provider.id}
                  className="rounded-lg border border-border bg-base p-3"
                  data-testid={`ai-provider-row-${provider.name}`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="flex min-w-0 items-start gap-2.5">
                      {matched ? glyph(matched) : (
                        <span className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-lg border border-border bg-elevated text-gray-400">
                          <KeyRound size={14} />
                        </span>
                      )}
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-gray-100">{provider.label}</span>
                          {provider.is_default && <Badge variant="success">Default</Badge>}
                          {!provider.enabled && <Badge variant="warning">Disabled</Badge>}
                          <Badge>{provider.kind === 'anthropic' ? 'Anthropic' : 'OpenAI-compatible'}</Badge>
                          {provider.last_test_ok === true && (
                            <span className="inline-flex items-center gap-1 text-xs text-accent">
                              <CheckCircle2 size={12} /> verified
                            </span>
                          )}
                          {provider.last_test_ok === false && (
                            <span className="inline-flex items-center gap-1 text-xs text-danger">
                              <XCircle size={12} /> test failed
                            </span>
                          )}
                        </div>
                        <div className="mt-1 truncate text-xs text-gray-500">
                          <span className="font-mono text-gray-400">{provider.name}</span> · {hostOf(provider.base_url)} ·{' '}
                          {provider.model} ·{' '}
                          {provider.has_key ? (
                            <span className="inline-flex items-center gap-1">
                              <Lock size={10} /> key •••• {provider.key_hint || 'set'}
                            </span>
                          ) : (
                            'no key'
                          )}
                        </div>
                        {provider.credentials_error && (
                          <div className="mt-1 text-xs text-danger">
                            Stored key cannot be decrypted (SECRET_KEY changed). Re-enter it.
                          </div>
                        )}
                        {provider.last_test_ok === false && provider.last_test_error && (
                          <div className="mt-1 line-clamp-2 text-xs text-danger/80">{provider.last_test_error}</div>
                        )}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1">
                      <Button
                        size="sm"
                        variant="secondary"
                        loading={busyId === provider.id}
                        onClick={() => void handleTestSaved(provider)}
                      >
                        Test
                      </Button>
                      {!provider.is_default && (
                        <Button size="sm" variant="ghost" onClick={() => void handleDefault(provider)}>
                          <span className="inline-flex items-center gap-1">
                            <Star size={12} /> Default
                          </span>
                        </Button>
                      )}
                      <Button size="sm" variant="ghost" onClick={() => openEdit(provider)}>
                        <span className="inline-flex items-center gap-1">
                          <Pencil size={12} /> Edit
                        </span>
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => void handleDelete(provider)}>
                        <span className="inline-flex items-center gap-1 text-danger">
                          <Trash2 size={12} /> Delete
                        </span>
                      </Button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>

        {/* ---- Directory ---- */}
        <div data-testid="ai-provider-directory">
          {isFlatView ? (
            <section className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-[11px] font-bold uppercase tracking-wider text-gray-400">
                  {query ? `Search results for "${search.trim()}"` : FILTERS.find((f) => f.id === filter)?.label}
                  <span className="ml-1 font-normal text-gray-500">({filtered.length})</span>
                </h3>
                {(query || filter !== 'all') && (
                  <button
                    type="button"
                    onClick={() => {
                      setSearch('');
                      setFilter('all');
                    }}
                    className="text-[11px] text-gray-500 hover:text-accent"
                  >
                    Clear filters
                  </button>
                )}
              </div>
              {filtered.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-gray-500">
                  No provider matches this search. Try the provider id or use{' '}
                  <button
                    type="button"
                    className="font-semibold text-accent hover:underline"
                    onClick={() => openCreate('custom')}
                  >
                    Add custom provider
                  </button>
                  .
                </div>
              ) : (
                <div className={filter === 'services' && filtered.length > 24 ? 'max-h-[28rem] overflow-y-auto pr-1' : ''}>
                  <TileGrid entries={filtered} providers={providers} onSelect={selectPreset} />
                </div>
              )}
            </section>
          ) : (
            <div className="space-y-4">
              <section className="space-y-2">
                <h3 className="text-[11px] font-bold uppercase tracking-wider text-gray-400">
                  Popular <span className="font-normal text-gray-500">({grouping.popular.length})</span>
                </h3>
                <TileGrid entries={grouping.popular} providers={providers} onSelect={selectPreset} />
              </section>

              {grouping.local.length > 0 && (
                <section className="space-y-2">
                  <h3 className="text-[11px] font-bold uppercase tracking-wider text-gray-400">
                    Local &amp; self-hosted{' '}
                    <span className="font-normal text-gray-500">({grouping.local.length})</span>
                  </h3>
                  <p className="text-[11px] text-gray-500">
                    Local routers and servers run on your machine; no provider API fee (hardware/upstream costs
                    may apply).
                  </p>
                  <TileGrid entries={grouping.local} providers={providers} onSelect={selectPreset} />
                </section>
              )}

              <section className="space-y-2">
                <h3 className="text-[11px] font-bold uppercase tracking-wider text-gray-400">
                  Services <span className="font-normal text-gray-500">({grouping.services.length})</span>
                </h3>
                <p className="text-[11px] text-gray-500">
                  Every other provider in the directory, alphabetically. Use search above to jump straight to
                  one.
                </p>
                <TileGrid entries={grouping.services} providers={providers} onSelect={selectPreset} scroll />
              </section>
            </div>
          )}
        </div>
      </div>

      <Modal
        isOpen={modalOpen}
        onClose={closeModal}
        title={editing ? `Edit ${editing.label}` : activePreset ? `Connect ${activePreset.label}` : 'Add custom AI provider'}
        size="lg"
      >
        <div className="space-y-3" data-testid="ai-provider-modal">
          {activePreset && (
            <div className="flex items-start gap-3 rounded-lg border border-border bg-base p-3">
              {glyph(activePreset)}
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-sm font-semibold text-gray-100">{activePreset.label}</span>
                  {activePreset.free_tier && <Badge variant="success">Free tier</Badge>}
                  {activePreset.manual_setup && <Badge variant="warning">Setup needed</Badge>}
                  <Badge>{activePreset.kind === 'anthropic' ? 'Anthropic API' : 'OpenAI-compatible'}</Badge>
                </div>
                <div className="mt-0.5 truncate text-[11px] text-gray-500">
                  {activePreset.manual_setup ? 'Base URL needs your account details' : hostOf(activePreset.base_url)} ·{' '}
                  {activePreset.default_model}
                  {activePreset.env ? ` · env ${activePreset.env}` : ''}
                </div>
                {(activePreset.free_note || activePreset.note) && (
                  <p className="mt-1 text-[11px] leading-relaxed text-gray-500">
                    {activePreset.free_note || activePreset.note}
                    {activePreset.free_note && activePreset.note ? ` ${activePreset.note}` : ''}
                  </p>
                )}
                {activePreset.docs && (
                  <a
                    className="mt-0.5 inline-block text-[11px] text-accent hover:underline"
                    href={activePreset.docs}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Provider docs / get a key
                  </a>
                )}
              </div>
            </div>
          )}

          {activePreset?.manual_setup && (
            <div className="rounded-lg border border-warning/40 bg-warning/5 px-3 py-2 text-[11px] leading-relaxed text-warning">
              <span className="font-semibold">Extra setup required:</span> {activePreset.note}
            </div>
          )}

          {!activePreset && !editing && (
            <p className="text-xs leading-relaxed text-gray-400">
              Add any other AI that speaks the OpenAI chat-completions protocol or the Anthropic Messages API
              (Anthropic, Claude Code-compatible relays, company gateways, LM Studio/vLLM/Ollama, etc.).
              Everything stays editable; use a full <code>/chat/completions</code> or <code>/v1/messages</code>{' '}
              base URL if your gateway needs it.
            </p>
          )}

          {activePreset?.manual_setup && (
            <Input
              label="Base URL (replace the placeholder with your endpoint)"
              value={form.base_url}
              onChange={(event) => updateField('base_url', event.target.value)}
              placeholder="https://your-endpoint.example/v1"
              spellCheck={false}
            />
          )}

          <div>
            <div className="mb-1 flex items-center justify-between gap-2">
              <label className="text-xs text-gray-400" htmlFor="llm-api-key">
                API key {keyRequired ? <span className="text-danger">*</span> : <span className="text-gray-600">(optional)</span>}
              </label>
              <span className="inline-flex items-center gap-1 text-[10px] text-gray-500">
                <Lock size={10} /> encrypted at rest · masked as •••• last 4
              </span>
            </div>
            <div className="relative">
              <Input
                id="llm-api-key"
                data-testid="ai-provider-key"
                type={showKey ? 'text' : 'password'}
                className="pr-10 font-mono"
                value={form.api_key}
                onChange={(event) => updateField('api_key', event.target.value)}
                placeholder={
                  editing
                    ? editing.has_key
                      ? `•••• ${editing.key_hint || 'stored'} — leave blank to keep the stored key`
                      : 'Paste the API key'
                    : `Paste your ${activePreset?.label ?? 'provider'} API key`
                }
                autoComplete="new-password"
                spellCheck={false}
              />
              <button
                type="button"
                title={showKey ? 'Hide API key' : 'Show API key'}
                aria-label={showKey ? 'Hide API key' : 'Show API key'}
                onClick={() => setShowKey((value) => !value)}
                className="absolute right-2 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-gray-400 hover:text-gray-100"
              >
                {showKey ? <EyeOff size={14} /> : <Eye size={14} />}
              </button>
            </div>
            <p className="mt-1 text-[10px] leading-relaxed text-gray-500">
              {editing?.credentials_error
                ? 'Stored key cannot be decrypted (SECRET_KEY changed) — enter a new key.'
                : 'Pasted keys are sent only to the provider when you test or save; the API never returns them, only the last 4 characters.'}
            </p>
          </div>

          <div>
            <label className="mb-1 block text-xs text-gray-400" htmlFor="llm-model-input">
              Model
            </label>
            <div className="flex gap-2">
              <Input
                id="llm-model-input"
                data-testid="ai-provider-model"
                list="llm-model-options"
                value={form.model}
                onChange={(event) => updateField('model', event.target.value)}
                placeholder="model id"
                spellCheck={false}
              />
              <Button
                size="sm"
                variant="secondary"
                loading={fetchingModels}
                onClick={() => void handleFetchModels()}
                title="Ask the provider for its model list using the key above"
              >
                <span className="inline-flex items-center gap-1">
                  <Zap size={12} /> Fetch
                </span>
              </Button>
            </div>
            <datalist id="llm-model-options">
              {modelChoices.map((model) => (
                <option key={model} value={model} />
              ))}
            </datalist>
            {activePreset && activePreset.models.length > 1 && (
              <p className="mt-1 text-[10px] text-gray-500">
                Suggested: {activePreset.default_model} · {activePreset.models.length} known models — type,
                pick or Fetch.
              </p>
            )}
          </div>

          <details
            open={showAdvanced}
            onToggle={(event) => setShowAdvanced(event.currentTarget.open)}
            className="rounded-lg border border-border bg-base/40 p-3"
          >
            <summary className="cursor-pointer select-none text-xs font-medium text-gray-300">
              Advanced settings — display name, protocol, base URL, auth, headers
            </summary>
            <div className="mt-3 space-y-3">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <Input
                  label="Display name"
                  value={form.label}
                  onChange={(event) => {
                    const label = event.target.value;
                    setForm((current) => ({
                      ...current,
                      label,
                      name: nameTouched && editing ? current.name : slugify(label),
                    }));
                  }}
                  placeholder="My gateway"
                />
                <Input
                  label="Name (used by agents)"
                  value={form.name}
                  onChange={(event) => {
                    setNameTouched(true);
                    updateField('name', event.target.value.toLowerCase());
                  }}
                  placeholder="my-gateway"
                  disabled={Boolean(editing)}
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs text-gray-400">Protocol</label>
                  <Select value={form.kind} onChange={(event) => changeKind(event.target.value as LLMKind)}>
                    <option value="openai_compatible">OpenAI-compatible (/chat/completions)</option>
                    <option value="anthropic">Anthropic Messages API (/v1/messages) — Claude / Claude Code relays</option>
                  </Select>
                </div>
                <div>
                  <label className="mb-1 block text-xs text-gray-400">Authentication</label>
                  <Select
                    value={form.auth_style}
                    onChange={(event) => updateField('auth_style', event.target.value as LLMAuthStyle)}
                  >
                    <option value="bearer">Bearer token (Authorization)</option>
                    <option value="header">Custom header (x-api-key, api-key, ...)</option>
                    <option value="query">Query parameter</option>
                    <option value="none">None (local / keyless server)</option>
                  </Select>
                </div>
              </div>

              <Input
                label="Base URL"
                value={form.base_url}
                onChange={(event) => updateField('base_url', event.target.value)}
                placeholder={form.kind === 'anthropic' ? 'https://api.anthropic.com' : 'https://api.example.com/v1'}
                spellCheck={false}
              />
              <p className="text-[10px] leading-relaxed text-gray-500">
                Use the API root (usually ending in <code>/v1</code>). A full <code>/chat/completions</code>{' '}
                URL also works. {form.kind === 'anthropic' ? 'Anthropic requests go to {base}/v1/messages with x-api-key and anthropic-version headers — the same shape Claude Code-compatible relays expect.' : 'Requests go to {base}/chat/completions with the selected auth style.'}
              </p>

              {(form.auth_style === 'header' || form.auth_style === 'query') && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Input
                    label={form.auth_style === 'header' ? 'Header name' : 'Query parameter name'}
                    value={form.auth_header}
                    onChange={(event) => updateField('auth_header', event.target.value)}
                    placeholder={form.auth_style === 'header' ? 'x-api-key' : 'key'}
                  />
                  {form.auth_style === 'header' && (
                    <Input
                      label="Value prefix (optional)"
                      value={form.auth_prefix}
                      onChange={(event) => updateField('auth_prefix', event.target.value)}
                      placeholder="Bearer "
                    />
                  )}
                </div>
              )}

              <div>
                <label className="mb-1 block text-xs text-gray-400">
                  Extra headers (JSON, optional)
                  {editing && form.headers_text.trim() === '' ? ' — blank keeps stored headers' : ''}
                </label>
                <textarea
                  className="w-full rounded-lg border border-border bg-base px-3 py-2 font-mono text-xs outline-none focus:border-accent"
                  rows={2}
                  value={form.headers_text}
                  onChange={(event) => updateField('headers_text', event.target.value)}
                  placeholder='{"HTTP-Referer": "https://example.com", "X-Title": "OmniTrader"}'
                  spellCheck={false}
                />
              </div>

              <div className="flex flex-wrap items-center gap-4">
                <label className="inline-flex items-center gap-2 text-xs text-gray-300">
                  <input
                    type="checkbox"
                    className="h-4 w-4"
                    checked={form.enabled}
                    onChange={(event) => updateField('enabled', event.target.checked)}
                  />
                  Enabled
                </label>
                <label className="inline-flex items-center gap-2 text-xs text-gray-300">
                  <input
                    type="checkbox"
                    className="h-4 w-4"
                    checked={form.is_default}
                    onChange={(event) => updateField('is_default', event.target.checked)}
                  />
                  Use as default
                </label>
              </div>
            </div>
          </details>

          {editing && (
            <div className="rounded-lg border border-border bg-base/50 px-3 py-2 text-[11px] text-gray-400">
              Stored credentials are never displayed. {editing.has_key ? `Key on file: •••• ${editing.key_hint || 'set'}. ` : ''}
              Leave the key blank to keep the existing one, or paste a new key to replace it.
            </div>
          )}

          {resultBox}

          <div className="flex items-center justify-end gap-2 border-t border-border pt-3">
            <Button variant="secondary" loading={testing} onClick={() => void handleTestDraft()} data-testid="ai-provider-test">
              Test connection
            </Button>
            <Button loading={saving} onClick={() => void handleSave()} data-testid="ai-provider-save">
              {editing ? 'Save changes' : activePreset ? 'Save & connect' : 'Add provider'}
            </Button>
          </div>

          <p className="text-center text-[10px] text-gray-500">
            <KeyRound size={10} className="mr-1 inline" />
            Keys are encrypted in the local database with a key derived from SECRET_KEY. Changing SECRET_KEY
            requires re-entering saved keys.
          </p>
        </div>
      </Modal>
    </Card>
  );
}
