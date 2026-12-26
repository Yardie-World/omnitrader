export type CommunityAction = 'BUY' | 'SELL' | 'HOLD';
export type CommunityPhase =
  | 'queued'
  | 'brief'
  | 'quant'
  | 'llm'
  | 'synthesis'
  | 'consensus'
  | 'done'
  | 'failed'
  | string;

export interface CommunityGuildSummary {
  id: string;
  name: string;
  short: string;
  description: string;
  count: number;
}

export interface CommunityRosterAgent {
  id: string;
  name: string;
  guild: string;
  guild_name: string;
  role: string;
  lens: string;
}

export interface CommunityProviderPublic {
  key: string;
  provider: string;
  model: string;
  label: string;
  source: 'env' | 'saved' | string;
  is_free: boolean;
  status: string;
}

export interface CommunityLimits {
  agents: number;
  agents_min: number;
  agents_max: number;
  cooldown_seconds: number;
  max_sessions_per_hour: number;
  max_llm_delegates: number;
  llm_concurrency: number;
  llm_timeout_seconds: number;
  chair_timeout_seconds: number;
  horizon_min: number;
  horizon_max: number;
}

export interface CommunitySessionSummary {
  id: string;
  symbol: string;
  interval: string;
  horizon_bars: number;
  status: 'queued' | 'running' | 'completed' | 'failed' | string;
  phase: CommunityPhase;
  progress: number;
  agent_count: number;
  delegate_count: number;
  llm_used: boolean;
  free_llm_used: boolean;
  degraded: boolean;
  price: number | null;
  as_of: string | null;
  final_action: CommunityAction | null;
  confidence: number | null;
  summary: string;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface CommunityAgentVote {
  id: string;
  name: string;
  guild: string;
  guild_name: string;
  role: string;
  action: CommunityAction;
  confidence: number;
  score: number;
  rationale: string;
}

export interface CommunityDelegateResult {
  key: string;
  provider: string;
  model: string;
  label: string;
  source: 'env' | 'saved' | string;
  is_free: boolean;
  status: 'queued' | 'ok' | 'error' | 'configured' | string;
  latency_ms: number | null;
  action: CommunityAction | null;
  confidence: number | null;
  rationale: string;
  key_risks: string[];
  invalidation: string;
  error: string | null;
}

export interface CommunityCounts {
  BUY: number;
  SELL: number;
  HOLD: number;
}

export interface CommunityBlock {
  count: number;
  counts: CommunityCounts;
  net_score: number;
  avg_confidence: number;
  action: CommunityAction | string;
  agreement: number;
  weight?: number;
  weight_per_delegate?: number;
}

export interface CommunityGuildTally {
  id: string;
  name: string;
  short: string;
  count: number;
  counts: CommunityCounts;
  net_score: number;
  avg_confidence: number;
  lean: CommunityAction;
  agreement: number;
}

export interface CommunityDissentGuild {
  id: string;
  name: string;
  lean: CommunityAction;
  net_score: number;
  count: number;
}

export interface CommunityDissentDelegate {
  label: string;
  provider: string;
  model: string;
  action: CommunityAction;
  confidence: number;
  rationale: string;
}

export interface CommunityConsensus {
  action?: CommunityAction;
  confidence?: number;
  net_score?: number;
  agreement?: number;
  counts?: CommunityCounts;
  avg_confidence?: number;
  total_voters?: number;
  quant?: CommunityBlock;
  llm?: CommunityBlock;
  guilds?: CommunityGuildTally[];
  dissent_guilds?: CommunityDissentGuild[];
  dissent_delegates?: CommunityDissentDelegate[];
  key_risks?: string[];
  summary?: string;
  note?: string;
}

export interface CommunitySynthesis {
  used?: boolean;
  provider?: string | null;
  model?: string | null;
  label?: string | null;
  is_free?: boolean | null;
  summary?: string;
  consensus_note?: string;
  key_risks?: string[];
  what_would_change?: string;
  error?: string | null;
  latency_ms?: number | null;
}

export interface CommunityEvent {
  t: string;
  phase: string;
  kind: 'info' | 'quant' | 'llm' | 'warn' | 'error' | 'done' | string;
  text: string;
}

export interface CommunityContextSummary {
  symbol?: string;
  interval?: string;
  price?: number | null;
  source?: string;
  live?: boolean;
  delayed?: boolean;
  as_of?: string;
  raw_ensemble?: { action?: string; score?: number | null; confidence?: number | null };
  high_conviction?: {
    action?: string;
    passed?: boolean;
    checks_passed?: number;
    checks_total?: number;
    checks?: { label: string; passed: boolean; detail: string }[];
  };
  indicators?: { rsi?: number | null; adx?: number | null; atr_pct?: number | null };
  historical?: {
    bars_tested?: number | null;
    evaluated_bars?: number | null;
    horizon_bars?: number | null;
    baseline_up_rate?: number | null;
    raw?: { signals?: number; hits?: number; hit_rate?: number | null; low_sample?: boolean };
    high_conviction?: { signals?: number; hits?: number; hit_rate?: number | null; low_sample?: boolean };
  };
  derived?: {
    ret_1_pct?: number | null;
    ret_3_pct?: number | null;
    ret_5_pct?: number | null;
    momentum_score?: number | null;
    range_pos?: number | null;
    up_ratio?: number | null;
    volume_ratio?: number | null;
    volume_available?: boolean;
    htf_bias?: number | null;
    htf_label?: string;
    trend_strength?: number | null;
    vol_damp?: number | null;
  };
  macro?: { available?: boolean; stance?: string; score?: number | null; drivers?: string[]; note?: string };
  news?: {
    available?: boolean;
    sentiment?: string;
    score?: number | null;
    count?: number;
    headlines?: string[];
    note?: string;
  };
  forex_factory?: {
    available?: boolean;
    high_impact_within_minutes?: number | null;
    next_high_impact?: string;
    risk_note?: string;
  };
  notes?: string[];
}

export interface CommunitySessionDetail extends CommunitySessionSummary {
  agents: CommunityAgentVote[];
  delegates: CommunityDelegateResult[];
  consensus: CommunityConsensus;
  synthesis: CommunitySynthesis;
  context_summary: CommunityContextSummary;
  events: CommunityEvent[];
}

export interface CommunityOverview {
  enabled: boolean;
  agent_count: number;
  guilds: CommunityGuildSummary[];
  roster: CommunityRosterAgent[];
  providers: CommunityProviderPublic[];
  provider_count: number;
  free_llm_available: boolean;
  llm_available: boolean;
  limits: CommunityLimits;
  cooldown_remaining_seconds: number;
  hourly_remaining: number;
  active_session: CommunitySessionSummary | null;
  recent: CommunitySessionSummary[];
  note: string;
}
