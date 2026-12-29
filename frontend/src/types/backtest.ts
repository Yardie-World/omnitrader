/**
 * Shared types for the premium backtesting suite (Simulator, Strategy Lab,
 * Optimizer, Results). Mirrors the FastAPI response shapes in
 * backend/app/services/{advanced_backtest,backtest_optimizer,robustness}.py.
 */

export type ConfigValue = number | string | boolean;
export type BacktestConfigValues = Record<string, ConfigValue>;

export interface ConfigField {
  key: string;
  type: 'number' | 'select' | 'bool';
  default: ConfigValue;
  min?: number;
  max?: number;
  options?: string[];
}

export interface StrategyOption {
  id: string;
  label: string;
  custom?: boolean;
  description?: string;
}

export interface IndicatorInfo {
  key: string;
  label: string;
  category: string;
  description: string;
}

export interface OperatorInfo {
  key: string;
  label: string;
}

export interface OptimizerParamSpec {
  name: string;
  label: string;
  values: number[];
  default: number;
}

export interface OptimizerStrategy {
  id: string;
  label: string;
  params: OptimizerParamSpec[];
}

export interface OptimizerCatalog {
  strategies: OptimizerStrategy[];
  objectives: Array<{ id: string; label: string }>;
  max_candidates: number;
  min_bars: number;
  default_is_fraction: number;
  notes: string[];
}

export interface BacktestCatalog {
  strategies: StrategyOption[];
  config_schema: ConfigField[];
  config_defaults: BacktestConfigValues;
  optimizer: OptimizerCatalog;
  optimizer_strategies: string[];
  objectives: Array<{ id: string; label: string }>;
  rules: {
    indicators: IndicatorInfo[];
    operators: OperatorInfo[];
    max_conditions: number;
    max_depth: number;
    max_bytes: number;
  };
  limits: {
    min_bars_advanced: number;
    min_bars_optimizer: number;
    max_initial_capital: number;
    max_params_bytes: number;
  };
  monte_carlo: {
    default_paths: number;
    min_paths: number;
    max_paths: number;
    default_seed: number;
  };
  disclaimer: string;
}

/** Rule DSL JSON (plain data — never executable code). */
export interface RuleConditionJson {
  left: string;
  op: string;
  right: string | number;
}

export interface RuleGroupJson {
  all?: Array<RuleGroupJson | RuleConditionJson>;
  any?: Array<RuleGroupJson | RuleConditionJson>;
  not?: RuleGroupJson | RuleConditionJson;
}

export interface RulesetJson {
  name?: string;
  long_entry: RuleGroupJson;
  long_exit: RuleGroupJson;
  allow_short?: boolean;
  short_entry?: RuleGroupJson;
  short_exit?: RuleGroupJson;
}

export interface AdvancedBacktestRequest {
  symbol: string;
  strategy: string;
  start_date: string;
  end_date?: string;
  initial_capital: number;
  params?: Record<string, unknown>;
  rules?: RulesetJson;
  config?: BacktestConfigValues;
  monte_carlo?: boolean;
}

export interface WalkForwardRequest {
  symbol: string;
  strategy: string;
  start_date: string;
  end_date?: string;
  n_splits: number;
  initial_capital: number;
  params?: Record<string, unknown>;
}

export type SimulatorRunPayload =
  | { mode: 'advanced'; request: AdvancedBacktestRequest }
  | { mode: 'walk_forward'; request: WalkForwardRequest };

export interface OptimizeRequest {
  symbol: string;
  strategy: string;
  start_date: string;
  end_date?: string;
  initial_capital: number;
  params?: Record<string, unknown>;
  config?: BacktestConfigValues;
  objective: string;
  is_fraction: number;
  top_k: number;
  grid?: Record<string, number[]>;
  monte_carlo_paths: number;
  seed: number;
}

export interface EquityPoint {
  date: string;
  equity: number;
  benchmark: number;
  drawdown_pct: number;
  rolling_sharpe_63: number | null;
}

export interface TradeRecord {
  side: 'long' | 'short' | string;
  entry_date: string;
  exit_date: string;
  entry_price: number;
  exit_price: number;
  quantity: number;
  notional: number;
  pnl: number;
  return_pct: number;
  bars_held: number;
  exit_reason: string;
  fees: number;
  mfe_pct: number;
  mae_pct: number;
}

export interface RiskEvent {
  date: string;
  event: string;
  drawdown_pct: number;
  equity: number;
  pause_bars: number;
}

export interface MonthlyReturnRow {
  year: number;
  months: Array<number | null>;
  total_pct: number;
}

export interface MonteCarloResult {
  available: boolean;
  reason?: string;
  method?: string;
  paths?: number;
  horizon_bars?: number;
  seed?: number;
  initial_capital?: number;
  final_equity?: Record<string, number>;
  total_return_pct?: Record<string, number>;
  max_drawdown_pct?: { p5: number; p50: number; p95: number; worst: number };
  prob_profit_pct?: number;
  prob_dd_breach_pct?: number;
  dd_limit_pct?: number;
  histogram?: { centers: number[]; counts: number[] };
  note?: string;
}

export interface DeflatedSharpe {
  available: boolean;
  reason?: string;
  probability?: number;
  deflated_sharpe?: number;
  sharpe_annual?: number;
  sharpe_per_period?: number;
  expected_max_sharpe_annual?: number;
  n_trials?: number;
  observations?: number;
  skew?: number;
  kurtosis?: number;
  z_stat?: number;
  method?: string;
}

export interface OptimizerMetricSet {
  objective_value?: number;
  sharpe?: number;
  sortino?: number;
  calmar?: number;
  total_return_pct?: number;
  cagr_pct?: number;
  max_drawdown_pct?: number;
  profit_factor?: number;
  trades?: number;
  win_rate?: number;
  final_equity?: number;
  [key: string]: number | undefined;
}

export interface OptimizerTopOos {
  rank: number;
  params: Record<string, number>;
  is_objective: number;
  is_sharpe: number;
  is_total_return_pct: number;
  oos: {
    objective_value: number;
    sharpe: number;
    sortino: number;
    calmar: number;
    total_return_pct: number;
    cagr_pct: number;
    max_drawdown_pct: number;
    profit_factor: number;
    trades: number;
    win_rate: number;
    final_equity: number;
  } | null;
  is_winner: boolean;
}

export interface OptimizerLeaderboardEntry {
  rank: number;
  params: Record<string, number>;
  objective_value: number;
  metrics: OptimizerMetricSet;
}

export interface OptimizerResult {
  mode: 'optimizer';
  strategy: string;
  strategy_label: string;
  symbol?: string;
  objective: string;
  objective_label: string;
  initial_capital: number;
  split: {
    is_fraction: number;
    is_start: string;
    is_end: string;
    is_bars: number;
    oos_start: string;
    oos_end: string;
    oos_bars: number;
    bars: number;
  };
  n_candidates: number;
  n_valid: number;
  n_skipped: number;
  leaderboard: OptimizerLeaderboardEntry[];
  winner: {
    params: Record<string, number>;
    objective_value: number;
    is_metrics: OptimizerMetricSet;
    oos_metrics: OptimizerMetricSet;
  };
  holdout: OptimizerMetricSet;
  oos_result: Record<string, any>;
  top_oos: OptimizerTopOos[];
  deflated_sharpe: DeflatedSharpe | null;
  monte_carlo: MonteCarloResult;
  warnings: string[];
  method: string;
}

/** Loose shape for simulator / holdout / walk-forward results (mirrors backend dicts). */
export type BacktestResult = Record<string, any>;
