export type AssetClass = 'stock' | 'crypto' | 'forex' | 'commodity' | 'prediction';

export interface Position {
  id: string;
  asset: string;
  asset_class: AssetClass;
  side: 'long' | 'short';
  quantity: number;
  entry_price: number;
  current_price: number;
  value?: number;
  unrealized_pnl: number;
  realized_pnl: number;
  pnl_pct?: number;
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

export interface PortfolioAnalytics {
  total_value: number;
  total_pnl: number;
  pnl_pct: number;
  positions: number;
  trades: number;
  sharpe?: number;
  sortino?: number;
  max_drawdown?: number;
  win_rate?: number;
  cagr?: number;
  volatility?: number;
}

export interface PortfolioOptimizationRequest {
  method: 'mean_variance' | 'hrp' | 'risk_parity';
  assets: string[];
  start_date: string;
  end_date?: string;
  risk_free_rate?: number;
}
