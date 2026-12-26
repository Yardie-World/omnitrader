export const API_BASE = import.meta.env.VITE_API_URL || '/api';
export const WS_BASE = import.meta.env.VITE_WS_URL || '/ws';

export const ASSET_CLASSES = ['stock', 'crypto', 'forex', 'prediction'] as const;
export type AssetClass = typeof ASSET_CLASSES[number];

export const DEFAULT_SYMBOLS = ['AAPL', 'MSFT', 'GOOGL', 'AMZN', 'META', 'TSLA', 'BTC', 'ETH', 'EURUSD', 'USDJPY'];

export const BACKTEST_ENGINES = [
  { value: 'builtin', label: 'Built-in factor engine' },
  { value: 'qlib', label: 'Qlib (Microsoft)' },
  { value: 'finrl', label: 'FinRL' },
  { value: 'backtesting_py', label: 'Backtesting.py' },
  { value: 'vectorbt', label: 'VectorBT' },
  { value: 'jesse', label: 'Jesse' },
  { value: 'nautilus', label: 'NautilusTrader' },
] as const;

export const BACKTEST_STRATEGIES = [
  { value: 'hybrid', label: 'Hybrid (technical + ML)' },
  { value: 'ensemble', label: 'Technical ensemble' },
  { value: 'ml', label: 'ML meta-model' },
  { value: 'momentum', label: 'Momentum' },
  { value: 'ma_cross', label: 'MA Crossover 20/50' },
  { value: 'mean_reversion', label: 'Mean Reversion' },
  { value: 'breakout', label: 'Range Breakout' },
  { value: 'buy_hold', label: 'Buy & Hold' },
] as const;

export const AGENT_TYPES = [
  { value: 'ensemble', label: 'OmniTrader Ensemble' },
  { value: 'tradingagents', label: 'TradingAgents' },
  { value: 'ai_hedge_fund', label: 'AI Hedge Fund' },
  { value: 'vibe_trading', label: 'Vibe-Trading' },
  { value: 'finrobot', label: 'FinRobot' },
  { value: 'freqai', label: 'FreqAI' },
  { value: 'qlib', label: 'Qlib' },
  { value: 'finrl', label: 'FinRL' },
] as const;

export const CHART_COLORS = [
  '#10b981', // green
  '#3b82f6', // blue
  '#8b5cf6', // purple
  '#f59e0b', // yellow
  '#ef4444', // red
  '#06b6d4', // cyan
  '#ec4899', // pink
  '#14b8a6', // teal
  '#f97316', // orange
  '#6366f1', // indigo
];

export const CHART_PALETTE = {
  green: '#10b981',
  greenLight: '#34d399',
  greenDark: '#059669',
  blue: '#3b82f6',
  purple: '#8b5cf6',
  yellow: '#f59e0b',
  red: '#ef4444',
  gray: '#6b7280',
  grayLight: '#9ca3af',
  grayDark: '#374151',
};

export const STATUS_COLORS = {
  idle: 'gray',
  paper: 'info',
  live: 'success',
  error: 'danger',
  starting: 'warning',
  stopping: 'warning',
} as const;

export const SENTIMENT_LABELS = {
  POSITIVE: 'Positive',
  NEGATIVE: 'Negative',
  NEUTRAL: 'Neutral',
} as const;

export const API_ENDPOINTS = {
  auth: {
    token: '/auth/token',
    register: '/auth/register',
    me: '/auth/me',
  },
  dashboard: {
    metrics: '/dashboard/metrics',
  },
  market: {
    quote: '/market/quote',
    ohlcv: '/market/ohlcv',
  },
  stocks: {
    quote: '/stocks/quote',
    history: '/stocks/history',
  },
  crypto: {
    price: '/crypto/price',
    history: '/crypto/history',
  },
  forex: {
    quote: '/forex/quote',
  },
  prediction: {
    markets: '/prediction/markets',
    market: '/prediction/market',
  },
  agents: {
    list: '/agents',
    create: '/agents/create',
    start: (id: string) => `/agents/${id}/start`,
    stop: (id: string) => `/agents/${id}/stop`,
    signal: (id: string) => `/agents/${id}/signal`,
    logs: (id: string) => `/agents/${id}/logs`,
    performance: (id: string) => `/agents/${id}/performance`,
    delete: (id: string) => `/agents/${id}`,
  },
  backtest: {
    run: '/backtest/run',
    result: (id: string) => `/backtest/result/${id}`,
  },
  sentiment: {
    analyze: '/sentiment/analyze',
    history: (asset: string) => `/sentiment/history/${asset}`,
  },
  portfolio: {
    positions: '/portfolio/positions',
    analytics: '/portfolio/analytics',
    optimize: '/portfolio/optimize',
  },
  settings: {
    preferences: '/settings/preferences',
  },
} as const;

export const WEBSOCKET_EVENTS = {
  CONNECT: 'connect',
  DISCONNECT: 'disconnect',
  MESSAGE: 'message',
  ERROR: 'error',
  SUBSCRIBED: 'subscribed',
} as const;