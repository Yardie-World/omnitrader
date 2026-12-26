import { useCallback, useEffect, useState } from 'react';
import { apiHelpers } from '../lib/api';
import type {
  LLMCatalogEntry,
  LLMEnvInfo,
  LLMModelsResult,
  LLMProvider,
  LLMProviderInput,
  LLMTestResult,
} from '../types/llm';

export function errorDetail(err: unknown): string {
  const e = err as { response?: { data?: { detail?: unknown } }; message?: string };
  const detail = e?.response?.data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => (typeof item === 'object' && item && 'msg' in item ? String((item as { msg: unknown }).msg) : String(item)))
      .join('; ');
  }
  return e?.message || 'Request failed';
}

export function useLLMProviders(autoLoad = true) {
  const [providers, setProviders] = useState<LLMProvider[]>([]);
  const [env, setEnv] = useState<LLMEnvInfo | null>(null);
  const [catalog, setCatalog] = useState<LLMCatalogEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [listRes, catalogRes] = await Promise.all([
        apiHelpers.listLLMProviders(),
        apiHelpers.getLLMCatalog(),
      ]);
      setProviders(listRes.data.providers as LLMProvider[]);
      setEnv(listRes.data.env as LLMEnvInfo);
      setCatalog(catalogRes.data.providers as LLMCatalogEntry[]);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (autoLoad) void reload();
  }, [autoLoad, reload]);

  const create = useCallback(
    async (input: LLMProviderInput) => {
      const res = await apiHelpers.createLLMProvider(input);
      await reload();
      return res.data as LLMProvider;
    },
    [reload],
  );

  const update = useCallback(
    async (id: string, input: Partial<LLMProviderInput>) => {
      const res = await apiHelpers.updateLLMProvider(id, input);
      await reload();
      return res.data as LLMProvider;
    },
    [reload],
  );

  const remove = useCallback(
    async (id: string) => {
      await apiHelpers.deleteLLMProvider(id);
      await reload();
    },
    [reload],
  );

  const setDefault = useCallback(
    async (id: string) => {
      await apiHelpers.setDefaultLLMProvider(id);
      await reload();
    },
    [reload],
  );

  const test = useCallback(async (id: string): Promise<LLMTestResult> => {
    const res = await apiHelpers.testLLMProvider(id);
    return res.data as LLMTestResult;
  }, []);

  const testDraft = useCallback(async (input: LLMProviderInput): Promise<LLMTestResult> => {
    const res = await apiHelpers.testLLMDraft(input);
    return res.data as LLMTestResult;
  }, []);

  const listModels = useCallback(async (id: string): Promise<LLMModelsResult> => {
    const res = await apiHelpers.listLLMProviderModels(id);
    return res.data as LLMModelsResult;
  }, []);

  const probeModels = useCallback(async (input: LLMProviderInput): Promise<LLMModelsResult> => {
    const res = await apiHelpers.probeLLMModels(input);
    return res.data as LLMModelsResult;
  }, []);

  return {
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
    listModels,
    probeModels,
  };
}
