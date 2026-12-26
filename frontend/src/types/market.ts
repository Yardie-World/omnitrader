export interface MarketQuote {
  symbol: string;
  price: number;
  change: number;
  change_pct: number;
  open: number;
  high: number;
  low: number;
  volume: number;
  source?: string;
  as_of?: string;
}

export interface OHLCVBar {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface MarketOHLCV {
  symbol: string;
  interval: string;
  data: OHLCVBar[];
}

export interface SignalComponents {
  trend?: number;
  momentum?: number;
  mean_reversion?: number;
  volume?: number;
  sentiment?: number;
  risk_regime?: number;
}

export interface Signal {
  symbol?: string;
  action: 'BUY' | 'SELL' | 'HOLD';
  confidence: number;
  score: number;
  price?: number;
  components?: SignalComponents;
  reasoning?: string;
  as_of?: string;
  source?: string;
}

export interface EquityPoint {
  date: string;
  equity: number;
  benchmark: number;
}

export interface BacktestResult {
  strategy?: string;
  strategy_label?: string;
  mode?: string;
  total_return_pct: number;
  cagr_pct?: number;
  sharpe: number;
  sortino?: number;
  calmar?: number;
  max_drawdown_pct: number;
  volatility_pct?: number;
  exposure_pct?: number;
  win_rate: number;
  profit_factor?: number;
  trades: number;
  benchmark_return_pct?: number;
  equity_curve?: EquityPoint[];
  folds?: Array<Record<string, unknown>>;
  oos_sharpe?: number;
  oos_return_pct?: number;
  error?: string;
}
