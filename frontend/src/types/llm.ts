export type LLMKind = 'openai_compatible' | 'anthropic';
export type LLMAuthStyle = 'bearer' | 'header' | 'query' | 'none';

export interface LLMProvider {
  id: string;
  name: string;
  label: string;
  kind: LLMKind;
  base_url: string;
  model: string;
  auth_style: LLMAuthStyle;
  auth_header: string;
  auth_prefix: string;
  has_key: boolean;
  has_headers: boolean;
  key_hint: string;
  credentials_error: boolean;
  enabled: boolean;
  is_default: boolean;
  last_test_ok: boolean | null;
  last_test_error: string | null;
  last_tested_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface LLMProviderInput {
  label: string;
  name?: string;
  kind: LLMKind;
  base_url: string;
  model: string;
  auth_style: LLMAuthStyle;
  auth_header?: string;
  auth_prefix?: string;
  api_key?: string;
  extra_headers?: Record<string, string>;
  enabled?: boolean;
  is_default?: boolean;
  /** Reuse the stored key for test/probe while editing. */
  provider_id?: string;
}

export interface LLMCatalogEntry {
  id: string;
  label: string;
  kind: LLMKind;
  base_url: string;
  default_model: string;
  models: string[];
  auth_style: LLMAuthStyle;
  auth_header: string;
  auth_prefix: string;
  requires_key: boolean;
  docs: string;
  note: string;
  free_tier?: boolean;
  free_note?: string;
  group?: 'popular' | 'services' | 'local' | 'custom' | string;
  env?: string;
  manual_setup?: boolean;
}

export interface LLMEnvInfo {
  provider: string;
  model: string;
  available: boolean;
}

export interface LLMProvidersResponse {
  providers: LLMProvider[];
  env: LLMEnvInfo;
}

export interface LLMTestResult {
  ok: boolean;
  error?: string;
  provider?: string;
  model?: string;
  text?: string;
  latency_ms?: number;
}

export interface LLMModelsResult {
  models: string[];
  count: number;
  error?: string;
}
