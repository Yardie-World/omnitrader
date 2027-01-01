// Shared types for the TradingView-style chart workspace.

export type ChartInterval = '1m' | '5m' | '15m' | '30m' | '45m' | '1h' | '4h' | '1d' | '1w' | '1M';
export type ChartType = 'candles' | 'bars' | 'line' | 'area';
export type BarTime = number | string;

export interface ChartBar {
  time: BarTime;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface ChartQuoteSummary {
  price: number;
  change: number;
  change_pct: number;
  open: number;
  high: number;
  low: number;
  prev_close: number;
  volume: number;
  updated_at: number;
  /** Effective quote source (e.g. finnhub/binance after live refinement/tick). */
  source?: string;
  live_tick?: boolean;
  tick_source?: string;
  tick_at?: number;
  tick_age_seconds?: number;
}

export interface ChartOhlcv {
  symbol: string;
  name: string;
  category: string;
  asset_class: string;
  exchange: string;
  currency: string;
  precision: number;
  interval: ChartInterval;
  source: string;
  live: boolean;
  bars: ChartBar[];
  quote: ChartQuoteSummary;
  fetched_at: number;
  /** Seconds since the newest bar (freshness of the series). */
  age_seconds?: number;
  /** True when the newest bar is older than the interval warrants (delayed feed). */
  delayed?: boolean;
  /** True when the market is outside its regular session (latest bars are the last close). */
  market_closed?: boolean;
  /** Session-aware timestamp the newest bar is compared against. */
  freshness_reference_at?: number;
  /** A fresh real-time streaming tick was overlaid on the forming bar/quote. */
  live_tick?: boolean;
  tick_source?: string;
  tick_at?: number;
  tick_age_seconds?: number;
  /** Backend appended/updated today's session bar from a real-time feed. */
  live_session_bar?: boolean;
}

export interface CatalogSymbol {
  symbol: string;
  name: string;
  category: string;
  asset_class: string;
  currency: string;
  precision: number;
  /** Venue label from live search (e.g. NASDAQ, XETR), when available. */
  exchange?: string;
}

export interface SymbolSearchResponse {
  query: string;
  category: string;
  results: CatalogSymbol[];
  total: number;
  sources: string[];
  catalog_total: number;
}

export interface CatalogCategory {
  id: string;
  label: string;
  count: number;
}

export interface ChartCatalog {
  categories: CatalogCategory[];
  symbols: CatalogSymbol[];
  intervals: { value: ChartInterval; label: string }[];
}

/** One upstream market-data feed reported by GET /api/chart/sources. */
export interface ChartSource {
  id: string;
  label: string;
  kind: 'keyed' | 'keyless' | 'fallback';
  asset_classes: string[];
  coverage: string;
  configured: boolean;
  enabled: boolean;
  docs: string;
  /** Documented/licensed API or direct exchange API (allowed under DATA_FEED_POLICY=official). */
  official?: boolean;
  /** Present but excluded by the active feed policy (e.g. Yahoo under DATA_FEED_POLICY=official). */
  policy_blocked?: boolean;
  note?: string;
}

export interface WatchQuote {
  symbol: string;
  name: string;
  category: string;
  asset_class: string;
  price: number;
  change: number;
  change_pct: number;
  prev_close: number;
  volume: number;
  source: string;
  live: boolean;
  spark: number[];
  precision: number;
  currency: string;
  /** Quote row carries a live streaming tick overlay. */
  live_tick?: boolean;
  tick_source?: string;
  tick_at?: number;
  tick_age_seconds?: number;
  /** True when the row's underlying daily series is stale for its session. */
  delayed?: boolean;
  market_closed?: boolean;
  updated_at?: number;
  /** Spot-gold session key (18:00 ET session open date) for XAUUSD rows. */
  session_date?: string;
}

export interface ScreenerRow {
  symbol: string;
  name: string;
  category: string;
  price: number;
  change: number;
  change_pct: number;
  perf_1w: number | null;
  perf_1m: number | null;
  perf_3m: number | null;
  volume: number;
  vol_ratio: number | null;
  rsi: number | null;
  sma20: number | null;
  sma50: number | null;
  sma200: number | null;
  trend: 'up' | 'down' | 'sideways';
  source: string;
  live: boolean;
  precision: number;
}

export interface ScreenerResponse {
  category: string;
  label: string;
  rows: ScreenerRow[];
  total: number;
  generated_at: number;
}

// ---- Drawings -------------------------------------------------------------
export type DrawingTool =
  | 'cursor'
  | 'trend'
  | 'ray'
  | 'extended'
  | 'hray'
  | 'arrow'
  | 'hline'
  | 'vline'
  | 'rect'
  | 'ellipse'
  | 'channel'
  | 'pitchfork'
  | 'fib'
  | 'fibext'
  | 'fibchannel'
  | 'fibtime'
  | 'gann'
  | 'regchannel'
  | 'orderblock'
  | 'fvg'
  | 'brush'
  | 'longpos'
  | 'shortpos'
  | 'measure'
  | 'text';

export type DrawingShape = Exclude<DrawingTool, 'cursor'>;

/**
 * A drawing anchor stored in chart data space: `offset` is the logical bar
 * index relative to the latest bar (fractional, may be negative or positive
 * for future space) and `price` is the price at the anchor.
 */
export interface DrawPoint {
  offset: number;
  price: number;
}

export interface Drawing {
  id: string;
  type: DrawingShape;
  points: DrawPoint[];
  color: string;
  lineWidth: number;
  text?: string;
  /** Hidden drawings stay persisted but are not rendered or hit-tested. */
  visible?: boolean;
  /** Locked drawings cannot be selected, dragged or deleted from the chart. */
  locked?: boolean;
}

// ---- Alerts ---------------------------------------------------------------
export interface PriceAlert {
  id: string;
  symbol: string;
  name?: string;
  condition: 'above' | 'below';
  price: number;
  note: string;
  createdAt: number;
  triggeredAt?: number;
  triggeredPrice?: number;
  active: boolean;
  precision: number;
}

// ---- Indicators -----------------------------------------------------------
export interface IndicatorInstance {
  id: string;
  defId: string;
  params: Record<string, number>;
  color: string;
}

export interface ChartSettings {
  symbol: string;
  interval: ChartInterval;
  chartType: ChartType;
}

export interface ChartPanelState {
  watchlistOpen: boolean;
  bottomOpen: boolean;
  bottomTab: 'screener' | 'technicals' | 'edge' | 'council' | 'plan' | 'alerts' | 'forecast';
}

// ---- AI Council: multi-LLM debate + reputation -----------------------------
export interface CouncilReputation {
  weight: number;
  correct: number;
  wrong: number;
  total: number;
  accuracy: number | null;
}

export interface CouncilParticipant {
  provider: string;
  model: string;
  label: string;
  source: string;
  reputation: CouncilReputation;
}

export interface CouncilVoteData {
  action: 'BUY' | 'SELL' | 'HOLD';
  confidence: number;
  rationale: string;
  key_risks?: string[];
  invalidation?: string;
  changed?: boolean;
  rebuttal?: string;
}

export interface CouncilVoteEntry {
  provider: string;
  model: string;
  label: string;
  source?: string;
  weight: number;
  reputation?: CouncilReputation;
  round1?: CouncilVoteData | null;
  round2?: CouncilVoteData | null;
  final?: CouncilVoteData | null;
  changed?: boolean;
  error?: string | null;
  round2_error?: string | null;
  outcome?: string;
}

export interface CouncilSessionResult {
  id: string;
  symbol: string;
  interval: ChartInterval;
  horizon_bars: number;
  final_action: 'BUY' | 'SELL' | 'HOLD';
  confidence: number;
  net_score: number;
  price: number;
  status: string;
  outcome_price?: number | null;
  outcome_pct?: number | null;
  summary: string;
  created_at?: string;
  participant_count?: number;
  votes?: CouncilVoteEntry[];
}

export interface CouncilTrackRecord {
  overall: {
    sessions: number;
    evaluated: number;
    hits: number;
    misses: number;
    no_call: number;
    open: number;
    void: number;
    hit_rate: number | null;
  };
  avg_outcome_pct?: number | null;
  by_action?: Record<string, { sessions: number; evaluated: number; hits: number; misses: number; hit_rate: number | null }>;
  reputations?: (CouncilReputation & { provider: string; model: string; label: string })[];
  recent?: CouncilSessionResult[];
  note?: string;
}

// ---- High-conviction confluence filter + historical hit rate ---------------
export interface EdgeCheck {
  key: string;
  label: string;
  passed: boolean;
  detail: string;
}

export interface EdgeStats {
  signals: number;
  hits: number;
  hit_rate: number | null;
  low_sample: boolean;
}

export interface EdgeBucket extends EdgeStats {
  min_confidence: number;
}

export interface EdgeHigherTimeframe {
  interval: string;
  direction: 'UP' | 'DOWN' | 'NEUTRAL';
  spread_atr?: number | null;
}

export interface EdgeNewsHeadline {
  headline: string;
  source?: string;
  datetime?: string | null;
  url?: string;
  label?: string;
  compound?: number | null;
}

export interface EdgeNewsContext {
  available: boolean;
  status?: string;
  source?: string;
  category?: string;
  count?: number;
  score?: number;
  sentiment?: string;
  headlines?: EdgeNewsHeadline[];
  backend?: string;
  note?: string;
}

export interface EdgeMacroItem {
  key: string;
  label: string;
  value: number;
  change_5d_pct: number | null;
}

export interface EdgeMacroContext {
  available: boolean;
  status?: string;
  score?: number;
  stance?: string;
  drivers?: string[];
  items?: EdgeMacroItem[];
  note?: string;
}

export interface EdgeCalendarEvent {
  title: string;
  currency: string;
  date: string;
  impact: 'high' | 'medium' | 'low' | string;
  forecast?: string;
  previous?: string;
  minutes_until?: number | null;
}

export interface EdgeForexFactoryContext {
  available: boolean;
  status?: string;
  source?: string;
  currencies?: string[];
  events?: EdgeCalendarEvent[];
  next_high_impact?: EdgeCalendarEvent | null;
  high_impact_within_minutes?: number | null;
  risk_note?: string | null;
  note?: string;
}

export interface EdgeTrackRecordStats {
  signals: number;
  evaluated: number;
  hits: number;
  misses: number;
  open: number;
  void: number;
  hit_rate: number | null;
}

export interface EdgeTrackRecord {
  symbol?: string | null;
  interval?: string | null;
  overall: EdgeTrackRecordStats;
  avg_outcome_pct?: number | null;
  by_action?: Record<string, EdgeTrackRecordStats>;
  recent?: {
    symbol: string;
    interval: string;
    action: string;
    status: string;
    price: number;
    outcome_pct?: number | null;
    bar_time?: string | null;
  }[];
  note?: string;
}

export interface EdgeResult {
  symbol: string;
  interval: ChartInterval;
  horizon_bars: number;
  price?: number;
  as_of?: string;
  asset_class?: string;
  source?: string;
  live?: boolean;
  delayed?: boolean;
  insufficient_history?: boolean;
  raw: { action: 'BUY' | 'SELL' | 'HOLD'; score: number; confidence: number };
  high_conviction: {
    action: 'BUY' | 'SELL' | 'HOLD';
    passed: boolean;
    checks: EdgeCheck[];
    checks_passed: number;
    checks_total: number;
    historical_evidence?: EdgeStats | null;
  };
  indicators?: {
    rsi?: number | null;
    adx?: number | null;
    atr?: number | null;
    atr_pct?: number | null;
    higher_timeframes?: EdgeHigherTimeframe[];
  };
  historical?: {
    bars_tested?: number;
    evaluated_bars?: number;
    horizon_bars?: number;
    baseline_up_rate?: number | null;
    raw?: EdgeStats;
    high_conviction?: EdgeStats;
    buckets?: EdgeBucket[];
  };
  context?: {
    news?: EdgeNewsContext;
    macro?: EdgeMacroContext;
    forex_factory?: EdgeForexFactoryContext;
  };
  track_record?: EdgeTrackRecord | null;
  notes?: string[];
  disclaimer?: string;
}

// ---- Structure-based trade plan (levels, stops/targets, best hours) -------
export interface TradePlanLevel {
  price: number;
  touches: number;
  kind: string;
  distance_pct: number;
}

export interface TradePlanLevels {
  price: number;
  supports: TradePlanLevel[];
  resistances: TradePlanLevel[];
  pivots: Record<string, number>;
  prev_day: Record<string, number | string>;
  prev_week: Record<string, number | string>;
  round_numbers: number[];
  atr: number;
}

export interface TradePlanNumbers {
  bias: 'long' | 'short';
  confidence: string;
  entry: number;
  stop: number;
  tp1: number;
  tp2: number;
  risk_reward: number;
  risk_per_unit: number;
  atr: number;
  pip_size: number | null;
  stop_pips: number | null;
  tp1_pips: number | null;
  tp2_pips: number | null;
  stop_pct: number;
  tp1_pct: number;
  account_size: number;
  risk_pct: number;
  risk_amount: number;
  position_size: number;
  notional: number;
  basis: string;
}

export interface TradePlanSessions {
  basis: 'hour' | 'weekday';
  buckets: { label: string; avg_range: number; activity: number; count: number }[];
  best: string[];
  note: string;
}

export interface TradePlan {
  symbol: string;
  name: string;
  asset_class: string;
  interval: ChartInterval;
  price: number;
  precision: number;
  source: string;
  live: boolean;
  levels: TradePlanLevels;
  plan: TradePlanNumbers;
  sessions: TradePlanSessions;
  as_of: number | null;
}

/** Horizontal price line drawn on the candles (entry / stop / TP levels). */
export interface PlanLine {
  price: number;
  color: string;
  title: string;
  dashed?: boolean;
}

// ---- Multi-timeframe confluence -------------------------------------------
export interface MultiTimeframeFrame {
  action: 'BUY' | 'SELL' | 'HOLD' | null;
  confidence: string | null;
  price: number | null;
  entry: number | null;
  stop: number | null;
  tp1: number | null;
  tp2: number | null;
  risk_reward: number | null;
}

export interface MultiTimeframePlan {
  symbol: string;
  timeframes: Record<string, MultiTimeframeFrame>;
  signal: {
    action: 'BUY' | 'SELL' | 'HOLD';
    score: number;
    buy: number;
    sell: number;
    hold: number;
    timeframes: number;
  };
  note: string;
}
