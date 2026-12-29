/**
 * Shared types for paper execution algorithms (TWAP/VWAP) and transaction
 * cost analysis. Mirrors backend/app/services/execution/algos.py and the
 * /api/execution/{algos,tca} responses.
 */

export type AlgoType = 'twap' | 'vwap';

export type ExecutionOrderType = 'market' | 'limit' | 'stop' | 'stop_limit' | 'trailing_stop';

/** Human labels for backend order types (mirrors safety.ORDER_TYPES). */
export const ORDER_TYPE_LABELS: Record<string, string> = {
  market: 'Market',
  limit: 'Limit',
  stop: 'Stop',
  stop_limit: 'Stop-limit',
  trailing_stop: 'Trailing stop',
};

export interface ExecutionSafetyLimits {
  max_order_notional?: number;
  max_order_quantity?: number;
  max_open_positions?: number;
  max_portfolio_exposure_pct?: number;
  max_daily_orders?: number;
  max_orders_per_minute?: number;
  max_daily_loss_pct?: number;
  max_drawdown_pct?: number;
  max_consecutive_losses?: number;
  min_signal_confidence?: number;
  allow_shorting?: boolean;
  block_synthetic_live?: boolean;
}

export interface ExecutionSafety {
  broker: string;
  mode?: string;
  saved_mode?: string | null;
  account_locked?: boolean;
  lock_reasons?: string[];
  real_ready?: boolean;
  real_broker_label?: string | null;
  armed?: boolean;
  arm_reason?: string;
  paper_only?: boolean;
  live_enabled?: boolean;
  dry_run?: boolean;
  kill_switch: boolean;
  kill_reason?: string | null;
  allowlist?: string[];
  limits?: ExecutionSafetyLimits;
  order_types?: { paper?: string[]; live?: string[] };
  algo_types?: string[];
  algos_paper_only?: boolean;
}

export interface ExecutionOrderRow {
  id: string;
  broker: string;
  symbol: string;
  side: string;
  quantity: number;
  filled_quantity?: number | null;
  avg_fill_price?: number | null;
  status: string;
  reason?: string | null;
  created_at?: string | null;
  order_type?: string | null;
  limit_price?: number | null;
  stop_price?: number | null;
  trail_percent?: number | null;
  triggered?: boolean | null;
  stop_trigger?: number | string | null;
}

export interface AlgoChild {
  index: number;
  quantity: number;
  due_at: string;
  status: 'pending' | 'retrying' | 'submitted' | 'filled' | 'rejected' | 'canceled' | 'failed' | string;
  attempts: number;
  order_id: string | null;
  broker_order_id?: string | null;
  last_error?: string | null;
  retry_at?: string | null;
  filled_quantity?: number;
  avg_fill_price?: number;
  [key: string]: unknown;
}

export interface AlgoSnapshot {
  id: string;
  symbol: string;
  side: 'buy' | 'sell' | string;
  asset_class?: string;
  algo_type: AlgoType | string;
  quantity: number;
  duration_minutes: number;
  slices: number;
  slice_interval_seconds: number;
  limit_price: number | null;
  price: number | null;
  status: 'running' | 'completed' | 'halted' | 'canceled' | 'failed' | string;
  error: string | null;
  created_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  next_due_at?: string | null;
  filled_quantity: number;
  avg_fill_price: number;
  notional_filled: number;
  slices_done: number;
  progress_pct: number;
  children: AlgoChild[];
  [key: string]: unknown;
}

export interface AlgoListResponse {
  algos: AlgoSnapshot[];
  paper_only: boolean;
  max_slices_per_minute: number;
  note: string;
}

export interface CreateAlgoRequest {
  symbol: string;
  side: 'buy' | 'sell';
  quantity: number;
  asset_class?: string;
  algo_type: AlgoType;
  duration_minutes: number;
  slices: number;
  limit_price?: number;
}

export interface TcaOrder {
  order_id: string;
  symbol: string;
  side: string;
  order_type: string;
  quantity: number;
  reference_price: number;
  fill_price: number;
  shortfall_bps: number;
  cost: number;
  notional: number;
  fee: number | null;
  broker: string;
  created_at: string | null;
}

export interface TcaOrderTypeBucket {
  order_type: string;
  count: number;
  notional: number;
  shortfall_cost: number;
  shortfall_bps: number;
}

export interface TcaSummary {
  n_filled_orders: number;
  n_covered: number;
  n_uncovered: number;
  coverage_pct: number;
  total_notional: number;
  total_shortfall_cost: number;
  total_fees: number;
  avg_shortfall_bps: number;
  median_shortfall_bps: number;
  p90_shortfall_bps: number;
  worst_shortfall_bps: number;
  best_shortfall_bps: number;
  all_in_bps: number;
  total_cost_bps_weighted?: number;
  by_order_type: TcaOrderTypeBucket[];
}

export interface TcaResponse {
  summary: TcaSummary;
  orders: TcaOrder[];
  method: string;
  note: string;
}
