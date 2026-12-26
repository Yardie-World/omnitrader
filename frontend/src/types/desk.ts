/** Autonomous Desk — multi-market paper trading with a configurable AI council. */

export type DeskStatus = 'running' | 'paused' | 'goal_hit' | 'ended' | 'stopped';
export type DeskSide = 'long' | 'short';
export type DeskAssetClass = 'crypto' | 'memecoin' | 'forex' | 'metal' | 'energy' | 'index' | 'stock';

export interface DeskCouncilReview {
  at?: string;
  used_at?: string;
  symbol?: string;
  side?: DeskSide | string;
  score?: number;
  verdict: 'APPROVE' | 'REJECT' | 'WAIT' | string;
  confidence: number | null;
  thesis: string;
  risk: string;
  provider?: string | null;
  provider_label?: string | null;
  model?: string | null;
  label?: string | null;
  candidate_id?: string | null;
  fallback?: boolean;
  fallback_reason?: string | null;
  cached?: boolean;
  latency_ms?: number;
  attempts?: DeskCouncilAttempt[];
}

export interface DeskCouncilAttempt {
  candidate_id: string;
  label: string;
  provider: string;
  model: string;
  ok: boolean;
  error: string | null;
  latency_ms: number;
}

export interface DeskPosition {
  symbol: string;
  name: string;
  asset_class: DeskAssetClass | string;
  side: DeskSide;
  quantity: number;
  entry_price: number;
  mark_price: number;
  notional: number;
  leverage: number;
  leverage_cap: number;
  margin: number;
  unrealized_pnl: number;
  unrealized_pct: number;
  take_profit: number;
  stop_loss: number;
  initial_stop_loss: number;
  trailing: boolean;
  liquidation_price: number;
  opened_at: string | null;
  reason: string;
  source?: string | null;
  atr_pct?: number | null;
  score?: number | null;
  council?: DeskCouncilReview | null;
}

export interface DeskScanCandidate {
  symbol: string;
  asset_class: DeskAssetClass | string;
  side: DeskSide | null;
  score: number;
  r_15m_pct: number | null;
  atr_pct: number;
  status: string;
  eligible: boolean;
  reason: string;
}

export interface DeskScanSnapshot {
  at: string;
  universe: number;
  live: number;
  eligible: number;
  counts: Record<string, number>;
  live_counts: Record<string, number>;
  eligible_counts?: Record<string, number>;
  /** Best setup per asset class (one row per market). */
  top: DeskScanCandidate[];
}

export interface DeskSession {
  id: string;
  status: DeskStatus;
  starting_capital: number;
  target_equity: number;
  cash: number;
  equity: number;
  peak_equity: number;
  realized_pnl: number;
  unrealized_pnl: number;
  fees_paid: number;
  pnl: number;
  pnl_pct: number;
  progress_pct: number;
  trades_count: number;
  wins: number;
  losses: number;
  win_rate: number;
  position: DeskPosition | null;
  equity_curve: [number, number][];
  started_at: string;
  day_end_at: string;
  ended_at: string | null;
  updated_at: string | null;
  last_tick_at: string | null;
  end_reason: string | null;
  quote_source: string | null;
  scan: DeskScanSnapshot | null;
  last_council: DeskCouncilReview | null;
  /** Seconds left in the desk-wide stand-aside pause (trade cooldown or after an AI verdict). */
  cooldown_seconds?: number;
}

export interface DeskTrade {
  id: string;
  ts: string;
  symbol: string;
  side: 'buy' | 'sell';
  action: 'open' | 'close';
  quantity: number;
  price: number;
  notional: number;
  leverage: number;
  fee: number;
  pnl: number;
  reason: string;
  agent: string;
  source: string;
  asset_class?: DeskAssetClass | string;
}

export interface DeskEvent {
  id: string;
  ts: string;
  agent: string;
  tag: string;
  message: string;
  level: 'info' | 'success' | 'warning' | 'danger' | string;
}

export interface DeskQuote {
  symbol: string;
  name: string;
  asset_class: DeskAssetClass | string;
  feed: 'binance' | 'yahoo' | string;
  price: number | null;
  change_pct: number | null;
  source: string | null;
  live: boolean;
  delayed: boolean;
  synthetic: boolean;
  quote_volume: number;
  mom_1m: number | null;
  mom_3m: number | null;
  mom_15m: number | null;
  mom_60m: number | null;
  age_seconds: number | null;
  stale: boolean;
  market_open: boolean;
  tradable: boolean;
  status: string;
  note: string;
  atr_pct: number;
  round_trip_cost_pct: number;
  leverage_cap: number;
  stale_after: number;
}

export interface DeskAssetClassMeta {
  id: DeskAssetClass | string;
  label: string;
  count: number;
  symbols: string[];
  leverage_cap: number;
}

export interface DeskInstrumentMeta {
  symbol: string;
  name: string;
  asset_class: DeskAssetClass | string;
  feed: string;
  leverage_cap: number;
  fee_bps: number;
  slippage_bps: number;
  stale_after: number;
  round_trip_cost_pct: number;
}

export interface DeskMeta {
  default_capital: number;
  default_target: number;
  max_capital: number;
  max_target: number;
  risk_per_trade_pct: number;
  take_profit_rr: number;
  min_quant_score: number;
  cooldown_seconds: number;
  max_hold_seconds: number;
  tick_seconds: number;
  max_leverage: number;
  leverage_caps: Record<string, number>;
  universe: string[];
  universe_size: number;
  asset_classes: DeskAssetClassMeta[];
  instruments: DeskInstrumentMeta[];
  paper_only: boolean;
  broker: string;
  council_enabled: boolean;
  engine_running: boolean;
  last_quote_at: string | null;
  quote_source: string;
  last_error: string | null;
  disclaimer: string;
}

export interface DeskAICandidate {
  id: string;
  provider: string;
  provider_label: string;
  model: string;
  label: string;
  source: 'env' | 'user' | string;
  available: boolean;
  detail: string;
  is_primary: boolean;
  status: 'ok' | 'unknown' | 'cooldown' | 'failed' | 'unavailable' | string;
  failures: number;
  latency_ms: number | null;
  last_error: string | null;
  error_kind: string | null;
  last_ok_at: string | null;
  last_attempt_at: string | null;
  cooldown_seconds: number;
}

export interface DeskAIState {
  mode: 'auto' | 'manual';
  primary_id: string | null;
  allow_fallback: boolean;
  candidates: DeskAICandidate[];
  active_chain: string[];
  last_review: DeskCouncilReview | null;
  review_deadline_seconds: number;
  per_call_timeout_seconds: number;
  test_results?: DeskCouncilAttempt[];
  error?: string;
}

export interface DeskState {
  server_time: string;
  session: DeskSession | null;
  trades: DeskTrade[];
  events: DeskEvent[];
  quotes: DeskQuote[];
  meta: DeskMeta;
  ai: DeskAIState;
}
