import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  CheckCircle2,
  Eye,
  EyeOff,
  ExternalLink,
  KeyRound,
  Loader2,
  Pencil,
  Plug,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { Input } from '../ui/Input';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import { useToast } from '../../hooks/useToast';

interface KeyStatus {
  env: string;
  index: number;
  primary: boolean;
  masked: string;
  cooldown_seconds: number;
  cooldown_reason: string | null;
}

interface FieldStatus {
  env: string;
  label: string;
  secret: boolean;
  required: boolean;
  placeholder: string;
  configured: boolean;
  masked: string;
  multiple?: boolean;
  key_count?: number;
  keys?: KeyStatus[];
}

interface ItemStatus {
  id: string;
  label: string;
  description: string;
  docs: string;
  note: string;
  free_tier?: boolean;
  free_note?: string;
  fields: FieldStatus[];
  configured: boolean;
  testable: boolean;
}

interface GroupStatus {
  id: string;
  label: string;
  description: string;
  items: ItemStatus[];
}

interface ConnectionsResponse {
  groups: GroupStatus[];
  env_file: string;
  restart_required: boolean;
}

interface TestResult {
  ok: boolean;
  detail: string;
  latency_ms: number;
  checked_at: number;
}

function cooldownLabel(key: KeyStatus): string | null {
  if (!key.cooldown_seconds) return null;
  const reason = key.cooldown_reason ? ` (${key.cooldown_reason.replace('_', ' ')})` : '';
  return `cooling ${key.cooldown_seconds}s${reason}`;
}

function slotLabel(key: KeyStatus): string {
  return key.primary ? 'Key 1 · primary' : `Key ${key.index}`;
}

export default function ConnectionsSettings() {
  const toast = useToast();
  const [data, setData] = useState<ConnectionsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [addDrafts, setAddDrafts] = useState<Record<string, string[]>>({});
  const [replaceDrafts, setReplaceDrafts] = useState<Record<string, string>>({});
  const [bulkDrafts, setBulkDrafts] = useState<Record<string, string>>({});
  const [search, setSearch] = useState('');
  const [freeOnly, setFreeOnly] = useState(false);
  const [reveal, setReveal] = useState<Record<string, boolean>>({});
  const [savingId, setSavingId] = useState<string | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [results, setResults] = useState<Record<string, TestResult>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await apiHelpers.getConnections();
      setData(response.data as ConnectionsResponse);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const configuredCount = useMemo(
    () => (data?.groups ?? []).reduce((sum, g) => sum + g.items.filter((i) => i.configured).length, 0),
    [data],
  );

  const freeCount = useMemo(
    () => (data?.groups ?? []).reduce((sum, g) => sum + g.items.filter((i) => i.free_tier).length, 0),
    [data],
  );

  const filteredGroups = useMemo(() => {
    const q = search.trim().toLowerCase();
    return (data?.groups ?? [])
      .map((group) => ({
        ...group,
        items: group.items.filter((item) => {
          if (freeOnly && !item.free_tier) return false;
          if (!q) return true;
          const haystack = [
            group.id,
            group.label,
            item.id,
            item.label,
            item.description,
            item.note,
            item.free_note ?? '',
            ...item.fields.flatMap((field) => [field.env, field.label, field.placeholder]),
          ]
            .join(' ')
            .toLowerCase();
          return haystack.includes(q);
        }),
      }))
      .filter((group) => group.items.length > 0);
  }, [data, search, freeOnly]);

  const addValues = (env: string) => addDrafts[env] ?? [''];

  const setAddValue = (env: string, index: number, value: string) => {
    setAddDrafts((prev) => {
      const rows = [...(prev[env] ?? [''])];
      rows[index] = value;
      return { ...prev, [env]: rows };
    });
  };

  const addRow = (env: string) => {
    setAddDrafts((prev) => ({ ...prev, [env]: [...(prev[env] ?? ['']), ''] }));
  };

  const removeRow = (env: string, index: number) => {
    setAddDrafts((prev) => {
      const rows = [...(prev[env] ?? [''])];
      rows.splice(index, 1);
      return { ...prev, [env]: rows.length ? rows : [''] };
    });
  };

  const queueBulkKeys = (env: string, label: string) => {
    const raw = bulkDrafts[env] ?? '';
    const tokens = Array.from(
      new Set(
        raw
          .split(/[\s,;]+/)
          .map((token) => token.trim())
          .filter(Boolean),
      ),
    );
    if (tokens.length === 0) {
      toast.error('Paste at least one key first.');
      return;
    }
    setAddDrafts((prev) => {
      const existing = (prev[env] ?? ['']).map((value) => value.trim()).filter(Boolean);
      return { ...prev, [env]: [...existing, ...tokens] };
    });
    setBulkDrafts((prev) => ({ ...prev, [env]: '' }));
    toast.success(`${tokens.length} ${label} key${tokens.length === 1 ? '' : 's'} queued — press Save to apply`);
  };

  const clearItemDrafts = (item: ItemStatus) => {
    setDrafts((prev) => {
      const next = { ...prev };
      for (const field of item.fields) delete next[field.env];
      return next;
    });
    setReplaceDrafts((prev) => {
      const next = { ...prev };
      for (const field of item.fields) {
        for (const key of field.keys ?? []) delete next[key.env];
      }
      return next;
    });
    setAddDrafts((prev) => {
      const next = { ...prev };
      for (const field of item.fields) delete next[field.env];
      return next;
    });
    setBulkDrafts((prev) => {
      const next = { ...prev };
      for (const field of item.fields) delete next[field.env];
      return next;
    });
  };

  const save = async (item: ItemStatus) => {
    const values: Record<string, string> = {};
    for (const field of item.fields) {
      if (field.multiple) {
        const keys = field.keys ?? [];
        for (const key of keys) {
          const replacement = (replaceDrafts[key.env] ?? '').trim();
          if (replacement) values[key.env] = replacement;
        }
        const used = new Set(keys.map((key) => key.index));
        let slot = used.size ? 2 : 1;
        for (const draft of addValues(field.env)) {
          const value = draft.trim();
          if (!value) continue;
          while (used.has(slot)) slot += 1;
          const env = slot === 1 ? field.env : `${field.env}_${slot}`;
          values[env] = value;
          used.add(slot);
          slot += 1;
        }
      } else {
        const value = (drafts[field.env] ?? '').trim();
        if (value) values[field.env] = value;
      }
    }
    if (Object.keys(values).length === 0) {
      toast.error('Type at least one value first. Blank fields keep their current value.');
      return;
    }
    setSavingId(item.id);
    try {
      const response = await apiHelpers.saveConnections(values);
      setData(response.data as ConnectionsResponse);
      clearItemDrafts(item);
      toast.success(`${item.label} saved — active now (${(response.data as ConnectionsResponse).env_file})`);
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setSavingId(null);
    }
  };

  const clearField = async (item: ItemStatus, field: FieldStatus) => {
    if (!window.confirm(`Remove ${field.label} for ${item.label} from ${data?.env_file ?? '.env'}?`)) return;
    setSavingId(item.id);
    try {
      const response = await apiHelpers.saveConnections({}, [field.env]);
      setData(response.data as ConnectionsResponse);
      setResults((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
      toast.success(`${item.label}: ${field.label} cleared`);
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setSavingId(null);
    }
  };

  const removeKey = async (item: ItemStatus, field: FieldStatus, key: KeyStatus) => {
    const label = key.primary ? `${field.label} (primary key)` : `${field.label} (key ${key.index})`;
    if (!window.confirm(`Remove ${label} for ${item.label}? Remaining keys keep their order and slot 1 is promoted.`)) {
      return;
    }
    setSavingId(item.id);
    try {
      const response = await apiHelpers.saveConnections({}, [key.env]);
      setData(response.data as ConnectionsResponse);
      setReplaceDrafts((prev) => {
        const next = { ...prev };
        delete next[key.env];
        return next;
      });
      setResults((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
      toast.success(`${item.label}: ${label} removed`);
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setSavingId(null);
    }
  };

  const test = async (item: ItemStatus) => {
    setTestingId(item.id);
    try {
      const response = await apiHelpers.testConnection(item.id);
      const result = response.data as TestResult;
      setResults((prev) => ({ ...prev, [item.id]: result }));
      if (result.ok) toast.success(`${item.label}: ${result.detail}`);
      else toast.error(`${item.label}: ${result.detail}`);
    } catch (err) {
      const detail = errorDetail(err);
      setResults((prev) => ({
        ...prev,
        [item.id]: { ok: false, detail, latency_ms: 0, checked_at: Date.now() / 1000 },
      }));
      toast.error(detail);
    } finally {
      setTestingId(null);
    }
  };

  if (loading && !data) {
    return (
      <Card>
        <div className="flex items-center gap-2 text-sm text-gray-400">
          <Loader2 size={16} className="animate-spin" /> Loading credential status…
        </div>
      </Card>
    );
  }

  if (error && !data) {
    return (
      <Card title="Connections">
        <p className="text-sm text-danger">{error}</p>
        <Button className="mt-3" variant="secondary" onClick={load}>
          <RefreshCw size={14} className="mr-1.5 inline" /> Retry
        </Button>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl space-y-1">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-200">
              <Plug size={16} className="text-accent" /> Data &amp; broker connections
            </h2>
            <p className="text-xs leading-relaxed text-gray-400">
              Keys are written to <code>{data?.env_file}</code>, hot-reloaded into the running API, and
              returned to this page only in masked form. Every key field marked{' '}
              <span className="text-accent">Multi-key pool</span> accepts many keys: add a row, paste a list
              into the bulk box, Save, and requests rotate across them automatically — a throttled or
              rejected key cools down on its own and the provider is skipped only while every key is
              cooling. Configured keyed feeds outrank the keyless chain for charts, quotes and the
              screener; Yahoo Finance and CCXT stay as keyless fallbacks.
            </p>
            <p className="flex items-start gap-1.5 text-xs text-gray-500">
              <ShieldCheck size={14} className="mt-0.5 flex-shrink-0 text-accent" />
              Saving broker keys never enables live trading: paper mode, the triple lock and per-order
              confirmation stay in force.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Badge variant="info">{configuredCount} configured</Badge>
            <Badge variant="success">{freeCount} free tier</Badge>
            <Button size="sm" variant="secondary" onClick={load} loading={loading}>
              <RefreshCw size={13} className="mr-1 inline" /> Refresh
            </Button>
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-border pt-3">
          <div className="relative min-w-[14rem] flex-1">
            <Input
              icon={<Search size={14} />}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              placeholder="Search providers, env keys, or features (e.g. free, groq, AIza)"
              aria-label="Search connections"
              data-testid="connections-search"
            />
          </div>
          <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-gray-300">
            <input
              type="checkbox"
              className="h-4 w-4"
              checked={freeOnly}
              onChange={(event) => setFreeOnly(event.target.checked)}
            />
            Free tier only ({freeCount})
          </label>
          {(search.trim() || freeOnly) && (
            <button
              type="button"
              onClick={() => {
                setSearch('');
                setFreeOnly(false);
              }}
              className="text-xs text-gray-500 hover:text-accent"
            >
              Clear filters
            </button>
          )}
        </div>
      </Card>

      {filteredGroups.length === 0 && (
        <Card>
          <p className="text-sm text-gray-400">No connections match this filter.</p>
        </Card>
      )}

      {filteredGroups.map((group) => (
        <section key={group.id} className="space-y-2">
          <div>
            <h3 className="text-xs font-bold uppercase tracking-wider text-gray-400">{group.label}</h3>
            <p className="text-xs text-gray-500">{group.description}</p>
          </div>

          <div className="grid gap-3 xl:grid-cols-2">
            {group.items.map((item) => {
              const result = results[item.id];
              const busy = savingId === item.id || testingId === item.id;
              const hasMultiField = item.fields.some((field) => field.multiple);
              return (
                <Card key={item.id} className="space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-gray-100">{item.label}</span>
                        <Badge variant={item.configured ? 'success' : 'neutral'}>
                          {item.configured ? 'Configured' : 'Not configured'}
                        </Badge>
                        {item.free_tier && <Badge variant="success">Free tier</Badge>}
                        {hasMultiField && (
                          <Badge variant="info">
                            <span className="inline-flex items-center gap-1">
                              <KeyRound size={10} /> Multi-key pool
                            </span>
                          </Badge>
                        )}
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-gray-400">{item.description}</p>
                    </div>
                    {item.docs && (
                      <a
                        href={item.docs}
                        target="_blank"
                        rel="noreferrer"
                        className="flex flex-shrink-0 items-center gap-1 text-[11px] text-accent hover:underline"
                      >
                        Get key <ExternalLink size={11} />
                      </a>
                    )}
                  </div>

                  <div className="space-y-3">
                    {item.fields.map((field) =>
                      field.multiple ? (
                        <div key={field.env} className="space-y-2 rounded-lg border border-border/70 bg-base/40 p-2.5">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <label
                              className="flex items-center gap-1.5 text-[11px] font-medium text-gray-300"
                              htmlFor={`conn-${field.env}`}
                            >
                              <KeyRound size={12} className="text-accent" />
                              {field.label}
                              {field.required ? <span className="text-danger"> *</span> : null}
                            </label>
                            <span className="rounded bg-accent/10 px-1.5 py-0.5 text-[10px] font-medium text-accent">
                              {field.key_count ?? field.keys?.length ?? 0} saved · rotates across all keys
                            </span>
                          </div>

                          {(field.keys ?? []).length > 0 && (
                            <div className="space-y-1.5">
                              {(field.keys ?? []).map((key) => {
                                const replacing = replaceDrafts[key.env] !== undefined;
                                const cooling = cooldownLabel(key);
                                return (
                                  <div
                                    key={key.env}
                                    className="flex flex-wrap items-center gap-2 rounded-lg border border-border bg-surface/40 px-2 py-1.5"
                                  >
                                    <span className="text-[10px] font-semibold uppercase tracking-wide text-gray-500">
                                      {slotLabel(key)}
                                    </span>
                                    {replacing ? (
                                      <>
                                        <div className="min-w-[10rem] flex-1">
                                          <Input
                                            className="h-7"
                                            type={reveal[`replace:${key.env}`] ? 'text' : 'password'}
                                            value={replaceDrafts[key.env] ?? ''}
                                            onChange={(e) =>
                                              setReplaceDrafts((prev) => ({ ...prev, [key.env]: e.target.value }))
                                            }
                                            placeholder="new key value — Save applies it"
                                            autoComplete="new-password"
                                            spellCheck={false}
                                            data-testid={`conn-replace-${key.env}`}
                                          />
                                        </div>
                                        <button
                                          type="button"
                                          title={reveal[`replace:${key.env}`] ? 'Hide typed value' : 'Show typed value'}
                                          aria-label={reveal[`replace:${key.env}`] ? 'Hide typed value' : 'Show typed value'}
                                          onClick={() =>
                                            setReveal((prev) => ({
                                              ...prev,
                                              [`replace:${key.env}`]: !prev[`replace:${key.env}`],
                                            }))
                                          }
                                          className="flex h-7 w-7 items-center justify-center rounded-md border border-border text-gray-400 hover:text-gray-100"
                                        >
                                          {reveal[`replace:${key.env}`] ? <EyeOff size={12} /> : <Eye size={12} />}
                                        </button>
                                        <button
                                          type="button"
                                          title="Cancel replacement"
                                          aria-label="Cancel replacement"
                                          onClick={() =>
                                            setReplaceDrafts((prev) => {
                                              const next = { ...prev };
                                              delete next[key.env];
                                              return next;
                                            })
                                          }
                                          className="flex h-7 w-7 items-center justify-center rounded-md border border-border text-gray-400 hover:text-gray-100"
                                        >
                                          <X size={12} />
                                        </button>
                                      </>
                                    ) : (
                                      <>
                                        <code className="text-xs text-gray-300">{key.masked}</code>
                                        {cooling && (
                                          <span className="rounded bg-warning/10 px-1.5 py-0.5 text-[10px] text-warning">
                                            {cooling}
                                          </span>
                                        )}
                                        <span className="ml-auto flex items-center gap-1">
                                          <button
                                            type="button"
                                            title={`Replace ${slotLabel(key)}`}
                                            aria-label={`Replace ${slotLabel(key)}`}
                                            disabled={busy}
                                            onClick={() =>
                                              setReplaceDrafts((prev) => ({ ...prev, [key.env]: '' }))
                                            }
                                            className="flex items-center gap-1 text-[10px] text-gray-500 hover:text-accent disabled:opacity-40"
                                          >
                                            <Pencil size={11} /> replace
                                          </button>
                                          <button
                                            type="button"
                                            title={`Remove ${slotLabel(key)}`}
                                            aria-label={`Remove ${slotLabel(key)}`}
                                            disabled={busy}
                                            onClick={() => removeKey(item, field, key)}
                                            className="flex items-center gap-1 text-[10px] text-gray-500 hover:text-danger disabled:opacity-40"
                                          >
                                            <Trash2 size={11} /> remove
                                          </button>
                                        </span>
                                      </>
                                    )}
                                  </div>
                                );
                              })}
                            </div>
                          )}
                          {(field.keys ?? []).length === 0 && (
                            <p className="text-[10px] leading-relaxed text-gray-500">
                              No keys saved yet. Add the first key below.
                            </p>
                          )}

                          <div className="space-y-2">
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-[10px] font-semibold uppercase tracking-wide text-gray-500">
                                Add keys to this pool
                              </span>
                              {addValues(field.env).some((value) => value.trim()) && (
                                <span className="text-[10px] text-accent">
                                  {addValues(field.env).filter((value) => value.trim()).length} queued
                                </span>
                              )}
                            </div>
                            {addValues(field.env).map((value, index) => {
                              const revealKey = `add:${field.env}:${index}`;
                              return (
                                <div key={revealKey} className="flex items-center gap-1.5">
                                  <Input
                                    id={index === 0 ? `conn-${field.env}` : undefined}
                                    type={field.secret && !reveal[revealKey] ? 'password' : 'text'}
                                    value={value}
                                    onChange={(e) => setAddValue(field.env, index, e.target.value)}
                                    placeholder={
                                      (field.key_count ?? 0) > 0
                                        ? `Add another ${field.label.toLowerCase()} (slot ${(field.key_count ?? 0) + index + 1})`
                                        : field.placeholder
                                    }
                                    autoComplete="new-password"
                                    spellCheck={false}
                                    data-testid={`conn-input-${field.env}-${index}`}
                                  />
                                  {field.secret && (
                                    <button
                                      type="button"
                                      title={reveal[revealKey] ? 'Hide typed value' : 'Show typed value'}
                                      aria-label={reveal[revealKey] ? 'Hide typed value' : 'Show typed value'}
                                      onClick={() =>
                                        setReveal((prev) => ({ ...prev, [revealKey]: !prev[revealKey] }))
                                      }
                                      className="flex h-9 w-8 flex-shrink-0 items-center justify-center rounded-lg border border-border text-gray-400 hover:text-gray-100"
                                    >
                                      {reveal[revealKey] ? <EyeOff size={14} /> : <Eye size={14} />}
                                    </button>
                                  )}
                                  {addValues(field.env).length > 1 && (
                                    <button
                                      type="button"
                                      title="Remove this draft row"
                                      aria-label="Remove this draft row"
                                      onClick={() => removeRow(field.env, index)}
                                      className="flex h-9 w-7 flex-shrink-0 items-center justify-center rounded-lg border border-border text-gray-500 hover:text-danger"
                                    >
                                      <X size={13} />
                                    </button>
                                  )}
                                </div>
                              );
                            })}
                            <button
                              type="button"
                              onClick={() => addRow(field.env)}
                              className="flex items-center gap-1 rounded-md border border-border px-2 py-1 text-[11px] font-medium text-gray-300 hover:border-accent/50 hover:text-accent"
                            >
                              <Plus size={12} /> Add another key
                            </button>

                            <div className="rounded-lg border border-dashed border-border p-2">
                              <div className="mb-1 flex items-center justify-between gap-2">
                                <span className="text-[10px] text-gray-500">
                                  Or paste many at once (one per line or comma-separated)
                                </span>
                              </div>
                              <textarea
                                className="w-full rounded-md border border-border bg-base px-2 py-1.5 font-mono text-xs outline-none focus:border-accent"
                                rows={2}
                                value={bulkDrafts[field.env] ?? ''}
                                onChange={(event) =>
                                  setBulkDrafts((prev) => ({ ...prev, [field.env]: event.target.value }))
                                }
                                placeholder={'key_one\nkey_two\nkey_three'}
                                spellCheck={false}
                                autoComplete="off"
                                aria-label={`Paste multiple ${field.label} keys`}
                                data-testid={`conn-bulk-${field.env}`}
                              />
                              <div className="mt-1.5 flex items-center justify-between gap-2">
                                <span className="text-[10px] text-gray-500">
                                  Saved keys stay untouched; queued keys fill the next free slots.
                                </span>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="secondary"
                                  disabled={!(bulkDrafts[field.env] ?? '').trim()}
                                  onClick={() => queueBulkKeys(field.env, field.label)}
                                  data-testid={`conn-bulk-add-${field.env}`}
                                >
                                  <span className="inline-flex items-center gap-1">
                                    <Plus size={11} /> Queue keys
                                  </span>
                                </Button>
                              </div>
                            </div>
                          </div>
                        </div>
                      ) : (
                        <div key={field.env}>
                          <div className="mb-1 flex items-center justify-between gap-2">
                            <label className="text-[11px] text-gray-400" htmlFor={`conn-${field.env}`}>
                              {field.label}
                              {field.required ? <span className="text-danger"> *</span> : null}
                            </label>
                            {field.configured && (
                              <button
                                type="button"
                                title={`Remove ${field.label}`}
                                aria-label={`Remove ${field.label}`}
                                disabled={busy}
                                onClick={() => clearField(item, field)}
                                className="flex items-center gap-1 text-[10px] text-gray-500 hover:text-danger disabled:opacity-40"
                              >
                                <Trash2 size={11} /> clear
                              </button>
                            )}
                          </div>
                          <div className="flex items-center gap-1.5">
                            <Input
                              id={`conn-${field.env}`}
                              type={field.secret && !reveal[field.env] ? 'password' : 'text'}
                              value={drafts[field.env] ?? ''}
                              onChange={(e) =>
                                setDrafts((prev) => ({ ...prev, [field.env]: e.target.value }))
                              }
                              placeholder={
                                field.configured ? `${field.masked} — enter to replace` : field.placeholder
                              }
                              autoComplete="new-password"
                              spellCheck={false}
                              data-testid={`conn-input-${field.env}`}
                            />
                            {field.secret && (
                              <button
                                type="button"
                                title={reveal[field.env] ? 'Hide typed value' : 'Show typed value'}
                                aria-label={reveal[field.env] ? 'Hide typed value' : 'Show typed value'}
                                onClick={() =>
                                  setReveal((prev) => ({ ...prev, [field.env]: !prev[field.env] }))
                                }
                                className="flex h-9 w-8 flex-shrink-0 items-center justify-center rounded-lg border border-border text-gray-400 hover:text-gray-100"
                              >
                                {reveal[field.env] ? <EyeOff size={14} /> : <Eye size={14} />}
                              </button>
                            )}
                          </div>
                        </div>
                      ),
                    )}
                  </div>

                  {item.free_tier && item.free_note && (
                    <div className="flex items-start gap-1.5 rounded-lg border border-accent/25 bg-accent/5 p-2 text-[11px] leading-relaxed text-accent">
                      <ShieldCheck size={13} className="mt-0.5 flex-shrink-0" />
                      <span>
                        <span className="font-semibold">Free tier:</span> {item.free_note}
                      </span>
                    </div>
                  )}
                  {item.note && <p className="text-[11px] leading-relaxed text-gray-500">{item.note}</p>}

                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      size="sm"
                      onClick={() => save(item)}
                      loading={savingId === item.id}
                      disabled={busy && savingId !== item.id}
                      title="Save all new keys and replacements for this integration"
                    >
                      Save
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => test(item)}
                      loading={testingId === item.id}
                      disabled={!item.testable || (busy && testingId !== item.id) || !item.configured}
                      title={
                        !item.testable
                          ? 'No read-only probe is available for this integration'
                          : !item.configured
                            ? 'Save the required fields first'
                            : 'Run a read-only authentication probe'
                      }
                    >
                      {testingId === item.id ? (
                        <Loader2 size={13} className="mr-1 inline animate-spin" />
                      ) : (
                        <Plug size={13} className="mr-1 inline" />
                      )}
                      Test
                    </Button>
                    {!item.testable && <span className="text-[10px] text-gray-500">manual verification only</span>}
                  </div>

                  {result && (
                    <div
                      className={`flex items-start gap-1.5 rounded-lg border p-2 text-[11px] ${
                        result.ok
                          ? 'border-accent/30 bg-accent/5 text-accent'
                          : 'border-danger/30 bg-danger/5 text-danger'
                      }`}
                      data-testid={`conn-result-${item.id}`}
                    >
                      {result.ok ? <CheckCircle2 size={13} className="mt-0.5" /> : <XCircle size={13} className="mt-0.5" />}
                      <span>
                        {result.detail}
                        <span className="ml-1 opacity-60">({result.latency_ms} ms)</span>
                      </span>
                    </div>
                  )}
                </Card>
              );
            })}
          </div>
        </section>
      ))}
    </div>
  );
}
