import axios from 'axios';

// Determine the base URL based on environment. The SPA is served by the API
// itself (local Windows install) or by nginx on the same origin (Docker), and
// `npm run dev` proxies /api to the backend, so a same-origin relative path is
// the correct default. An absolute fallback would be blocked by CSP and breaks
// HTTPS deployments (mixed content).
const getBaseURL = () => {
  if (import.meta.env.VITE_API_URL) {
    return import.meta.env.VITE_API_URL;
  }
  return '/api';
};

export const api = axios.create({
  baseURL: getBaseURL(),
  timeout: 30000,
  headers: {
    'Content-Type': 'application/json',
  },
});

// Request interceptor to add auth token
api.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('omnitrader_token');
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

// Response interceptor to handle auth errors
api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      // Token expired or invalid
      localStorage.removeItem('omnitrader_token');
      // Only redirect if not already on login page
      if (!window.location.pathname.includes('/login')) {
        window.location.href = '/login';
      }
    }
    return Promise.reject(error);
  }
);

// Helper methods for common API calls
export const apiHelpers = {
  // Auth
  login: (username: string, password: string) =>
    api.post('/auth/login', { username, password }),
  register: (username: string, email: string, password: string) =>
    api.post('/auth/register', { username, email, password }),
  getMe: () => api.get('/auth/me'),

  // Dashboard
  getDashboardMetrics: () => api.get('/dashboard/metrics'),

  // Market Data
  getQuote: (symbol: string) => api.get(`/market/quote?symbol=${symbol}`),
  getOHLCV: (symbol: string, start: string, end: string, interval: string = '1d') =>
    api.get(`/market/ohlcv?symbol=${symbol}&start=${start}&end=${end}&interval=${interval}`),

  // Stocks
  getStockQuote: (symbol: string) => api.get(`/stocks/quote/${symbol}`),
  getStockHistory: (symbol: string, start: string, end: string, interval: string = '1d') =>
    api.get(`/stocks/history/${symbol}?start=${start}&end=${end}&interval=${interval}`),

  // Crypto
  getCryptoPrice: (symbol: string) => api.get(`/crypto/price/${symbol}`),
  getCryptoHistory: (symbol: string, start: string, end: string, interval: string = '1d') =>
    api.get(`/crypto/history/${symbol}?start=${start}&end=${end}&interval=${interval}`),

  // Forex
  getForexQuote: (pair: string) => api.get(`/forex/quote/${pair}`),

  // Prediction Markets
  getPredictionMarkets: (venue: string = 'auto', limit: number = 25) =>
    api.get(`/prediction/markets?venue=${venue}&limit=${limit}`),
  getPredictionMarketVenues: () => api.get('/prediction/venues'),
  getPredictionMarket: (marketId: string) => api.get(`/prediction/market/${marketId}`),

  // Agents
  listAgents: () => api.get('/agents'),
  getAgentTypes: () => api.get('/agents/types'),
  createAgent: (data: { name: string; agent_type: string; config?: any; auto_start?: boolean }) =>
    api.post('/agents/create', data),
  updateAgent: (agentId: string, data: { name?: string; config?: Record<string, any> }) =>
    api.patch(`/agents/${agentId}`, data),
  startAgent: (agentId: string) => api.post(`/agents/${agentId}/start`),
  stopAgent: (agentId: string) => api.post(`/agents/${agentId}/stop`),
  getAgentSignal: (agentId: string, symbol: string) =>
    api.post(`/agents/${agentId}/signal`, { symbol }),
  getScanUniverse: () => api.get('/agents/scan-universe'),
  scanAgentMarkets: (agentId: string, data: import('../types/agent').ScanRequest = {}) =>
    api.post(`/agents/${agentId}/scan`, data, { timeout: 180000 }),
  getAgentLogs: (agentId: string, lines: number = 100) =>
    api.get(`/agents/${agentId}/logs?lines=${lines}`),
  getAgentPerformance: (agentId: string, period: string = '30d') =>
    api.get(`/agents/${agentId}/performance?period=${period}`),
  deleteAgent: (agentId: string) => api.delete(`/agents/${agentId}`),

  // Backtest
  runBacktest: (data: {
    name: string;
    engine: string;
    strategy: string;
    start_date: string;
    end_date: string;
    initial_capital: number;
    assets: string[];
    params?: any;
  }) => api.post('/backtest/run', data),
  getBacktestResult: (backtestId: string) => api.get(`/backtest/result/${backtestId}`),
  getBacktestCatalog: () => api.get('/backtest/catalog'),
  runAdvancedBacktest: (data: import('../types/backtest').AdvancedBacktestRequest) =>
    api.post('/backtest/advanced', data, { timeout: 180000 }),
  runWalkForward: (data: import('../types/backtest').WalkForwardRequest) =>
    api.post('/backtest/walk-forward', data, { timeout: 180000 }),
  optimizeBacktest: (data: import('../types/backtest').OptimizeRequest) =>
    api.post('/backtest/optimize', data, { timeout: 300000 }),

  // Sentiment
  analyzeSentiment: (asset: string, text: string, source: string = 'user_input') =>
    api.post('/sentiment/analyze', { asset, text, source }),
  getSentimentHistory: (asset: string) => api.get(`/sentiment/history/${asset}`),

  // World News (OSIRIS public intelligence feeds, proxied + cached by the backend)
  getWorldNewsOverview: () => api.get('/world-news/overview'),
  getWorldNewsFeed: () => api.get('/world-news/news'),
  getWorldNewsEvents: () => api.get('/world-news/events'),
  getWorldNewsConflicts: () => api.get('/world-news/conflicts'),
  getWorldNewsBroadcasts: () => api.get('/world-news/broadcasts'),
  getWorldNewsCountryRisk: () => api.get('/world-news/country-risk'),

  // Portfolio
  getPositions: () => api.get('/portfolio/positions'),
  getPortfolioAnalytics: () => api.get('/portfolio/analytics'),
  optimizePortfolio: (data: {
    method: string;
    assets: string[];
    start_date: string;
    end_date: string;
    risk_free_rate?: number;
    target_return?: number;
    views?: Record<string, number>;
    view_confidences?: number[];
  }) => api.post('/portfolio/optimize', data),

  // Settings
  getPreferences: () => api.get('/settings/preferences'),
  updatePreferences: (preferences: any) => api.post('/settings/preferences', { preferences }),
  getCapabilities: () => api.get('/settings/capabilities'),
  getConnections: () => api.get('/settings/connections'),
  saveConnections: (values: Record<string, string>, clear: string[] = []) =>
    api.put('/settings/connections', { values, clear }),
  testConnection: (id: string) => api.post(`/settings/connections/${encodeURIComponent(id)}/test`),
  getSystemStatus: () => api.get('/settings/system'),
  restartSystem: () => api.post('/settings/system/restart', { confirm: true }, { timeout: 20000 }),

  // AI providers (any OpenAI-compatible or Anthropic endpoint)
  getLLMCatalog: () => api.get('/llm/catalog'),
  listLLMProviders: () => api.get('/llm/providers'),
  createLLMProvider: (data: import('../types/llm').LLMProviderInput) => api.post('/llm/providers', data),
  updateLLMProvider: (id: string, data: Partial<import('../types/llm').LLMProviderInput>) =>
    api.patch(`/llm/providers/${id}`, data),
  deleteLLMProvider: (id: string) => api.delete(`/llm/providers/${id}`),
  setDefaultLLMProvider: (id: string) => api.post(`/llm/providers/${id}/default`),
  testLLMProvider: (id: string) => api.post(`/llm/providers/${id}/test`),
  listLLMProviderModels: (id: string) => api.get(`/llm/providers/${id}/models`),
  testLLMDraft: (data: import('../types/llm').LLMProviderInput) => api.post('/llm/test', data),
  probeLLMModels: (data: import('../types/llm').LLMProviderInput) => api.post('/llm/probe', data),
  llmStatus: () => api.get('/llm/status'),
  llmAnalyze: (data: { symbol: string; horizon?: string; provider?: string; model?: string }) =>
    api.post('/llm/analyze', data),

  // Health
  health: () => api.get('/health'),

  // Signals
  getSignal: (symbol: string) => api.get(`/signals/${symbol}`),
  scanSignals: (symbols: string) => api.get(`/signals/scan?symbols=${encodeURIComponent(symbols)}`),

  // ML precision
  getPrecision: (symbol: string, horizon = 5) =>
    api.get(`/backtest/precision?symbol=${encodeURIComponent(symbol)}&horizon=${horizon}`),

  // Execution — Demo/Real accounts
  executionAccounts: () => api.get('/execution/accounts'),
  setExecutionAccountMode: (mode: 'demo' | 'real') => api.put('/execution/account-mode', { mode }),
  executionStatus: () => api.get('/execution/status'),
  executionAccount: () => api.get('/execution/account'),
  executionPositions: () => api.get('/execution/positions'),
  executionBrokers: () => api.get('/execution/brokers'),
  executionSafety: () => api.get('/execution/safety'),
  previewOrder: (data: {
    symbol: string;
    side: 'buy' | 'sell';
    quantity: number;
    asset_class?: string;
    order_type?: 'market' | 'limit' | 'stop' | 'stop_limit' | 'trailing_stop';
    limit_price?: number;
    stop_price?: number;
    trail_percent?: number;
    is_agent?: boolean;
    confidence?: number;
  }) => api.post('/execution/preview', data),
  setKillSwitch: (active: boolean, reason = 'manual') =>
    api.post('/execution/kill-switch', { active, reason }),
  placeOrder: (data: {
    symbol: string;
    side: 'buy' | 'sell';
    quantity: number;
    asset_class?: string;
    order_type?: 'market' | 'limit' | 'stop' | 'stop_limit' | 'trailing_stop';
    limit_price?: number;
    stop_price?: number;
    trail_percent?: number;
    enforce_risk?: boolean;
    confirm?: boolean;
    client_order_id?: string;
  }) => api.post('/execution/order', data),
  listOrders: () => api.get('/execution/orders'),
  cancelOrder: (orderId: string) => api.delete(`/execution/order/${orderId}`),

  // Paper execution algorithms (TWAP / VWAP — Demo account only) and TCA
  listAlgos: () => api.get('/execution/algos'),
  createAlgo: (data: import('../types/execution').CreateAlgoRequest) => api.post('/execution/algos', data),
  cancelAlgo: (algoId: string) => api.delete(`/execution/algos/${encodeURIComponent(algoId)}`),
  executionTca: (limit = 200) => api.get('/execution/tca', { params: { limit } }),

  // Autonomous Desk — multi-market PAPER trading with a configurable AI council
  getDeskState: () => api.get('/desk/state'),
  startDesk: (capital = 1, target = 300) => api.post('/desk/start', { capital, target }),
  pauseDesk: () => api.post('/desk/pause'),
  resumeDesk: () => api.post('/desk/resume'),
  flattenDesk: () => api.post('/desk/flatten'),
  resetDesk: () => api.post('/desk/reset'),
  getDeskAI: () => api.get('/desk/ai'),
  updateDeskAI: (data: { mode: 'auto' | 'manual'; primary_id?: string | null; allow_fallback?: boolean }) =>
    api.put('/desk/ai', data),
  testDeskAI: (candidateId?: string) =>
    api.post('/desk/ai/test', candidateId ? { candidate_id: candidateId } : {}, { timeout: 90000 }),

  // Models
  listModels: () => api.get('/models'),
  trainModel: (symbol: string, horizon = 5) => api.post('/models/train', { symbol, horizon }),

  // Risk
  getRiskAnalytics: () => api.get('/portfolio/risk-analytics'),

  // Chart workspace (read-only market data; responses carry source/live flags)
  getChartCatalog: () => api.get('/chart/catalog'),
  getChartSearch: (q: string, category = 'all', limit = 200) =>
    api.get('/chart/search', { params: { q, category, limit } }),
  getChartOhlcv: (symbol: string, interval: string, limit = 600, source = 'auto') =>
    api.get('/chart/ohlcv', {
      params: { symbol, interval, limit, ...(source && source !== 'auto' ? { source } : {}) },
      timeout: 45000,
    }),
  getChartQuotes: (symbols: string[], source = 'auto') =>
    api.get('/chart/quotes', {
      params: { symbols: symbols.join(','), ...(source && source !== 'auto' ? { source } : {}) },
    }),
  getChartScreener: (category: string, limit = 60) =>
    api.get('/chart/screener', { params: { category, limit } }),
  getChartSources: () => api.get('/chart/sources'),
  getChartLiveStatus: () => api.get('/chart/live/status'),
  getChartTapeStatus: () => api.get('/chart/tape/status'),
  getChartEdge: (symbol: string, interval: string, horizon = 5) =>
    api.get('/chart/edge', { params: { symbol, interval, horizon } }),
  runFactorResearch: (data: { symbol: string; start_date: string; end_date?: string; model?: string }) =>
    api.post('/backtest/factor', data, { timeout: 120000 }),
  getForecastStatus: () => api.get('/forecast/status'),
  runKronosForecast: (symbol: string, interval: string, horizon = 12) =>
    api.post('/forecast/kronos', { symbol, interval, horizon }, { timeout: 180000 }),
  getCouncilParticipants: () => api.get('/council/participants'),
  runCouncilDebate: (data: { symbol: string; interval: string; horizon?: number; rounds?: number }) =>
    api.post('/council/debate', data, { timeout: 180000 }),
  getCouncilTrackRecord: (symbol?: string, interval?: string) =>
    api.get('/council/track-record', { params: { ...(symbol ? { symbol } : {}), ...(interval ? { interval } : {}) } }),
  getCouncilSessions: (limit = 10) => api.get('/council/sessions', { params: { limit } }),
  getChartPlan: (symbol: string, interval: string, riskPct = 1, accountSize = 100000) =>
    api.get('/chart/plan', { params: { symbol, interval, risk_pct: riskPct, account_size: accountSize } }),
  getChartPlanMulti: (
    symbol: string,
    intervals = '1m,5m,15m,30m,45m,1h,4h,1d,1w,1M',
    riskPct = 1,
    accountSize = 100000,
  ) =>
    api.get('/chart/plan/multi', {
      params: { symbol, intervals, risk_pct: riskPct, account_size: accountSize },
      timeout: 60000,
    }),
  getAlertSymbols: () => api.get('/settings/alerts/symbols'),
  setAlertSymbols: (symbols: string[]) => api.put('/settings/alerts/symbols', { symbols }),
  getAlertConfig: () => api.get('/settings/alerts/config'),
  updateAlertConfig: (
    symbols: string[],
    timeframes: string[],
    window?: { enabled: boolean; start: string; end: string },
  ) => api.put('/settings/alerts/config', window ? { symbols, timeframes, window } : { symbols, timeframes }),
  sendTelegramTest: () => api.post('/settings/telegram/test', null, { timeout: 30000 }),
  sendTelegramSummary: () => api.post('/settings/telegram/summary', null, { timeout: 300000 }),

  // AI Community (every server-configured LLM + 400 quant-lens agents)
  getCommunityOverview: () => api.get('/community/overview'),
  createCommunitySession: (data: { symbol: string; interval: string; horizon: number }) =>
    api.post('/community/sessions', data),
  getCommunitySessions: (limit = 10) => api.get('/community/sessions', { params: { limit } }),
  getCommunitySession: (id: string) => api.get(`/community/sessions/${encodeURIComponent(id)}`),
};

export default api;