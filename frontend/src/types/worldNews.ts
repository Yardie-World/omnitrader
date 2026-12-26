// Shapes returned by /api/world-news/* (backend normalises the OSIRIS API).
// Risk scores are keyword counts and country risk is an editorial baseline —
// these types intentionally mirror the backend's honest labels.

export interface WorldNewsAttribution {
  name: string;
  url: string;
  license: string;
  note: string;
}

export interface WorldNewsMedia {
  kind: string;
  thumb: string;
  duration: string;
}

export interface WorldNewsAlsoReported {
  source_name: string;
  source: string;
  lean: string;
  bloc: string;
  link: string;
  published: string;
}

export interface WorldNewsItem {
  id: string;
  title: string;
  description: string;
  link: string;
  published: string;
  published_ts: number;
  source: string;
  source_name: string;
  lean: string;
  bloc: string;
  flag: string;
  alert_kind: string;
  risk_score: number;
  risk_method: string;
  risk_keywords: string[];
  keyword_assessment: string;
  media: WorldNewsMedia | null;
  coords: [number, number] | null;
  coords_default: boolean;
  location_precision: string;
  coords_anchor: string;
  place: string;
  views: number;
  forwarded_from: string;
  also_reported_by: WorldNewsAlsoReported[];
}

export interface WorldNewsSource {
  handle: string;
  name: string;
  lean: string;
  bloc: string;
  kind: string;
  count: number;
  latest: string;
}

export interface WorldNewsSummary {
  total: number;
  sources: number;
  high_risk: number;
  with_media: number;
  with_coords: number;
  by_bloc: Record<string, number>;
  by_alert_kind: Record<string, number>;
}

export interface WorldNewsFeedSection {
  available: boolean;
  status: string;
  stale: boolean;
  error: string;
  items: WorldNewsItem[];
  sources: WorldNewsSource[];
  summary: WorldNewsSummary;
  upstream_updated_at: string;
  fetched_at: string;
  source: string;
  attribution: WorldNewsAttribution;
}

export interface WorldEvent {
  id: string;
  name: string;
  type: string;
  alert: string;
  severity: string;
  description: string;
  country: string;
  event_name: string;
  coords: [number, number] | null;
  url: string;
  population: string;
  population_value: number;
  from: string;
  to: string;
}

export interface WorldEventsSummary {
  total: number;
  by_type: Record<string, number>;
  by_alert: Record<string, number>;
  orange_or_higher: number;
}

export interface WorldEventsSection {
  available: boolean;
  status: string;
  stale: boolean;
  error: string;
  items: WorldEvent[];
  summary: WorldEventsSummary;
  upstream_source: string;
  upstream_updated_at: string;
  fetched_at: string;
  attribution: WorldNewsAttribution;
}

export interface ConflictHeadline {
  title: string;
  url: string;
  source: string;
}

export interface ConflictZone {
  id: string;
  label: string;
  severity: string;
  coords: [number, number] | null;
  description: string;
  source_url: string;
  region: string;
  headlines: ConflictHeadline[];
  headline_count: number;
}

export interface ConflictsSummary {
  total: number;
  active_warzones: number;
  total_headlines: number;
  by_severity: Record<string, number>;
}

export interface ConflictsSection {
  available: boolean;
  status: string;
  stale: boolean;
  error: string;
  items: ConflictZone[];
  summary: ConflictsSummary;
  sources: string[];
  upstream_updated_at: string;
  fetched_at: string;
  attribution: WorldNewsAttribution;
}

export interface LiveBroadcast {
  id: string;
  name: string;
  city: string;
  country: string;
  coords: [number, number] | null;
  url: string;
  embed_allowed: boolean;
  category: string;
  language: string;
}

export interface BroadcastsSummary {
  total: number;
  by_category: Record<string, number>;
  embeddable: number;
}

export interface BroadcastsSection {
  available: boolean;
  status: string;
  stale: boolean;
  error: string;
  items: LiveBroadcast[];
  categories: string[];
  summary: BroadcastsSummary;
  fetched_at: string;
  attribution: WorldNewsAttribution;
}

export interface CountryRisk {
  code: string;
  base_risk: number;
  quake_magnitude: number;
  risk_score: number;
  risk_level: string;
  tags: string[];
  basis: string;
}

export interface CountryRiskMethodology {
  basis: string;
  summary: string;
  baseline_reviewed: string;
  countries_covered: number;
  observed_component: string;
  quakes_available: boolean;
}

export interface MarketExchange {
  name: string;
  country: string;
  open: boolean;
}

export interface CountryRiskSection {
  available: boolean;
  status: string;
  stale: boolean;
  error: string;
  items: CountryRisk[];
  // Empty object when the section degrades, full object when available.
  methodology: Partial<CountryRiskMethodology>;
  exchanges: MarketExchange[];
  open_exchanges: number;
  total_exchanges: number;
  fetched_at: string;
  attribution: WorldNewsAttribution;
}

export interface WorldNewsOverview {
  available: boolean;
  stale: boolean;
  fetched_at: string;
  attribution: WorldNewsAttribution;
  news: WorldNewsFeedSection;
  events: WorldEventsSection;
  conflicts: ConflictsSection;
  broadcasts: BroadcastsSection;
  country_risk: CountryRiskSection;
}

export type WorldNewsTabId = 'news' | 'events' | 'conflicts' | 'broadcasts' | 'risk';
