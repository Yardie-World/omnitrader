export type AgentType =
  | 'tradingagents'
  | 'ai_hedge_fund'
  | 'vibe_trading'
  | 'finrobot'
  | 'freqai'
  | 'qlib'
  | 'nautilus'
  | 'hummingbot'
  | 'octobot'
  | 'jesse'
  | 'nofx'
  | 'atlas'
  | 'finrl'
  | 'custom';

export type AgentStatus = 'idle' | 'paper' | 'live' | 'error' | 'starting' | 'stopping';

export interface Agent {
  id: string;
  name: string;
  type: AgentType;
  status: AgentStatus;
  config: Record<string, any>;
  performance: Record<string, any>;
  last_signal?: any;
  last_run?: string;
  total_trades: number;
  win_rate?: number;
  sharpe?: number;
  max_drawdown?: number;
  created_at: string;
  updated_at: string;
}

export interface AgentCreate {
  name: string;
  agent_type: AgentType;
  config?: Record<string, any>;
  auto_start?: boolean;
}

export interface AgentTypeInfo {
  type: string;
  label: string;
  description: string;
}

export interface AgentUpdate {
  name?: string;
  config?: Record<string, any>;
}

export interface AgentSignal {
  agent_id: string;
  symbol: string;
  signal: {
    action: 'BUY' | 'SELL' | 'HOLD';
    confidence: number;
    reasoning: string;
  };
  timestamp: string;
}

export interface AgentPerformance {
  agent_id: string;
  period: string;
  total_trades: number;
  win_rate: number;
  sharpe: number;
  max_drawdown: number;
  performance: Record<string, any>;
}

export interface ScanCategoryInfo {
  id: string;
  label: string;
  description: string;
  count: number | null;
  sample: string[];
  live_count: boolean;
}

export interface ScanUniverse {
  categories: ScanCategoryInfo[];
  total_symbols: number;
  default_limit: number;
  max_limit: number;
  concurrency: number;
  symbol_timeout_seconds: number;
}

export interface ScanRequest {
  categories?: string[];
  symbols?: string[];
  limit?: number;
  include_prediction_markets?: boolean;
  ai_review?: boolean;
}

export interface MarketScanRow {
  symbol: string;
  name: string;
  question?: string;
  market_id?: string | null;
  venue?: string | null;
  yes_price?: number | null;
  no_price?: number | null;
  category: string;
  asset_class: string;
  action: string;
  confidence: number;
  score: number;
  price: number | null;
  source: string;
  reasoning: string;
  signal?: any;
  error?: string | null;
  llm_review?: any;
}

export interface MarketScanResult {
  rows: MarketScanRow[];
  top_signals: MarketScanRow[];
  count: number;
  failed: number;
  categories: string[];
  include_prediction_markets: boolean;
  limit: number;
  concurrency: number;
  timeout_seconds: number;
  notes: string[];
  scanned_at: string;
  ai_reviewed?: number;
  agent_id?: string;
  agent_name?: string;
}