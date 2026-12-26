export * from './auth';
export * from './agent';
export * from './market';
export * from './portfolio';
export type { Trade as TradeResponse } from './portfolio';

export interface User {
  id: string;
  username: string;
  email: string;
  full_name?: string;
  is_active: boolean;
  is_superuser: boolean;
  preferences: Record<string, any>;
}

export interface Position {
  id: string;
  asset: string;
  asset_class: 'stock' | 'crypto' | 'forex' | 'commodity' | 'prediction';
  side: 'long' | 'short';
  quantity: number;
  entry_price: number;
  current_price: number;
  unrealized_pnl: number;
  realized_pnl: number;
  stop_loss?: number;
  take_profit?: number;
  leverage: number;
  is_open: boolean;
  opened_at: string;
}

export interface Trade {
  id: string;
  position_id: string;
  asset: string;
  side: 'buy' | 'sell';
  quantity: number;
  price: number;
  fee: number;
  pnl: number;
  executed_at: string;
}

export interface Backtest {
  id: string;
  name: string;
  engine: string;
  strategy: string;
  start_date: string;
  end_date: string;
  initial_capital: number;
  status: 'pending' | 'running' | 'completed' | 'failed';
  result?: any;
  created_at: string;
  completed_at?: string;
}

export interface Agent {
  id: string;
  name: string;
  type: string;
  status: 'idle' | 'paper' | 'live' | 'error' | 'starting' | 'stopping';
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

export interface Sentiment {
  id: string;
  asset: string;
  text: string;
  label: string;
  score: number;
  compound: number;
  created_at: string;
}
