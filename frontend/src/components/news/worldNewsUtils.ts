// Pure display helpers for the World News tab (no React imports).

const MEDIA_HOST_SUFFIXES = ['telesco.pe', 'telegram-cdn.org', 'cdn-telegram.org', 'telegram.org'];

const AVATAR_COLORS = [
  '#f97316', '#22c55e', '#3b82f6', '#a855f7', '#ec4899',
  '#eab308', '#14b8a6', '#ef4444', '#6366f1', '#84cc16',
];

/** Only allow http(s) links in href attributes (defence in depth; backend sanitises too). */
export function safeHttpUrl(url: unknown): string {
  if (typeof url !== 'string') return '';
  const trimmed = url.trim();
  return /^https?:\/\//i.test(trimmed) ? trimmed : '';
}

/** Media thumbnails are only rendered from Telegram CDN hosts over https (matches CSP img-src). */
export function safeMediaUrl(url: unknown): string {
  const clean = safeHttpUrl(url);
  if (!clean) return '';
  try {
    const parsed = new URL(clean);
    if (parsed.protocol !== 'https:') return '';
    const host = parsed.hostname.toLowerCase();
    if (MEDIA_HOST_SUFFIXES.some((suffix) => host === suffix || host.endsWith(`.${suffix}`))) {
      return clean;
    }
  } catch {
    /* invalid URL */
  }
  return '';
}

export function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./i, '') || url;
  } catch {
    return url || '';
  }
}

export function timeAgo(iso: string, nowMs: number = Date.now()): string {
  if (!iso) return '';
  const then = Date.parse(iso);
  if (!Number.isFinite(then)) return '';
  const diffSec = Math.max(0, Math.floor((nowMs - then) / 1000));
  if (diffSec < 45) return 'just now';
  if (diffSec < 60) return '1m ago';
  const min = Math.floor(diffSec / 60);
  if (min < 60) return `${min}m ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `${hr}h ago`;
  const day = Math.floor(hr / 24);
  if (day < 30) return `${day}d ago`;
  const months = Math.floor(day / 30);
  if (months < 12) return `${months}mo ago`;
  return `${Math.floor(day / 365)}y ago`;
}

export function formatDateTime(iso: string): string {
  if (!iso) return '';
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return iso;
  try {
    return new Date(ms).toLocaleString('en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch {
    return iso;
  }
}

/** Formats a GDACS/GDELT event window (strings like "Tue, 22 Dec 2026 06:00:00 GMT") in UTC. */
export function formatEventWindow(from: string, to: string): string {
  const start = Date.parse(from);
  const end = Date.parse(to);
  const hasStart = Number.isFinite(start);
  const hasEnd = Number.isFinite(end);
  if (!hasStart && !hasEnd) return [from, to].filter(Boolean).join(' – ');

  const fmt = (ms: number) =>
    new Date(ms).toLocaleString('en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      timeZone: 'UTC',
    });

  if (hasStart && hasEnd) {
    if (start === end) return `${fmt(start)} UTC`;
    const sameDay = new Date(start).toISOString().slice(0, 10) === new Date(end).toISOString().slice(0, 10);
    if (sameDay) {
      const endTime = new Date(end).toLocaleTimeString('en-US', {
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
        timeZone: 'UTC',
      });
      return `${fmt(start)}–${endTime} UTC`;
    }
    return `${fmt(start)} – ${fmt(end)} UTC`;
  }
  return `${fmt(hasStart ? start : end)} UTC`;
}

export function formatCoords(coords: [number, number] | null): string {
  if (!coords) return '';
  return `${coords[0].toFixed(2)}, ${coords[1].toFixed(2)}`;
}

export function formatCount(value: number): string {
  if (!Number.isFinite(value)) return '0';
  const abs = Math.abs(value);
  if (abs >= 1_000_000) return `${(value / 1_000_000).toFixed(abs >= 10_000_000 ? 0 : 1)}M`;
  if (abs >= 1_000) return `${(value / 1_000).toFixed(abs >= 10_000 ? 0 : 1)}K`;
  return String(value);
}

export function humanize(value: string): string {
  if (!value) return '';
  return value
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

// --------------------------------------------------------------------------- //
// Country names (Intl.DisplayNames is ES2021; typed locally for ES2020 lib)
// --------------------------------------------------------------------------- //
interface RegionDisplayNames {
  of: (code: string) => string | undefined;
}

let regionNames: RegionDisplayNames | null | undefined;

function getRegionNames(): RegionDisplayNames | null {
  if (regionNames !== undefined) return regionNames;
  try {
    const Ctor = (
      Intl as unknown as {
        DisplayNames?: new (locales: string[], options: { type: string }) => RegionDisplayNames;
      }
    ).DisplayNames;
    regionNames = Ctor ? new Ctor(['en'], { type: 'region' }) : null;
  } catch {
    regionNames = null;
  }
  return regionNames;
}

export function countryName(code: string): string {
  const trimmed = (code || '').trim().toUpperCase();
  if (!trimmed) return '';
  try {
    const name = getRegionNames()?.of(trimmed);
    if (name && name.toUpperCase() !== trimmed) return name;
  } catch {
    /* fall through to code */
  }
  return trimmed;
}

// --------------------------------------------------------------------------- //
// Avatars
// --------------------------------------------------------------------------- //
export function initials(label: string): string {
  const words = label
    .replace(/[^A-Za-z0-9 ]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase();
  const one = words[0] ?? 'WN';
  return one.slice(0, 2).toUpperCase();
}

export function avatarStyle(seed: string): { background: string; color: string; borderColor: string } {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  const color = AVATAR_COLORS[hash % AVATAR_COLORS.length];
  return { background: `${color}1f`, color, borderColor: `${color}44` };
}

// --------------------------------------------------------------------------- //
// News text: OSIRIS descriptions often repeat the (truncated) title
// --------------------------------------------------------------------------- //
export function splitNewsText(title: string, description: string): { headline: string; body: string } {
  const cleanTitle = (title || '').trim();
  const cleanDesc = (description || '').trim();
  if (!cleanDesc) return { headline: cleanTitle, body: '' };
  if (!cleanTitle) return { headline: cleanDesc, body: '' };

  const truncated = cleanTitle.endsWith('…');
  const titleCore = cleanTitle.replace(/…$/, '').trim();
  const lowerDesc = cleanDesc.toLowerCase();
  const lowerTitle = titleCore.toLowerCase();

  // Locate the title in the description. Telegram channels often prepend a
  // short source prefix (flags/emoji, "RU ⚠️ UA …"), so also look slightly
  // past the start for a meaningful-length title.
  let start = -1;
  if (lowerTitle && lowerDesc.startsWith(lowerTitle)) {
    start = 0;
  } else if (lowerTitle.length >= 12) {
    const idx = lowerDesc.indexOf(lowerTitle);
    if (idx > 0 && idx <= 24) start = idx;
  }

  if (start >= 0) {
    const rest = cleanDesc.slice(start);
    // Title was truncated mid-sentence: show the complete description as headline.
    if (truncated) return { headline: rest, body: '' };
    const after = rest.slice(titleCore.length).trim().replace(/^[-–—:.\s]+/, '');
    return { headline: cleanTitle, body: after };
  }
  if (cleanDesc.length > 20 && lowerTitle.startsWith(lowerDesc.slice(0, Math.min(cleanDesc.length, 80)).toLowerCase())) {
    return { headline: cleanTitle, body: '' };
  }
  return { headline: cleanTitle, body: cleanDesc };
}

// --------------------------------------------------------------------------- //
// Bloc (as declared by OSIRIS for each Telegram source)
// --------------------------------------------------------------------------- //
export function blocLabel(bloc: string): string {
  switch (bloc) {
    case 'western':
      return 'Western';
    case 'russian':
      return 'Russian';
    case 'regional':
      return 'Regional';
    case 'independent':
      return 'Independent';
    default:
      return humanize(bloc) || 'Other';
  }
}

export function blocTone(bloc: string): string {
  switch (bloc) {
    case 'western':
      return 'border-info/30 bg-info/10 text-info';
    case 'russian':
      return 'border-danger/30 bg-danger/10 text-danger';
    case 'regional':
      return 'border-warning/30 bg-warning/10 text-warning';
    case 'independent':
      return 'border-purple/30 bg-purple/10 text-purple';
    default:
      return 'border-border bg-elevated text-gray-300';
  }
}

export function blocFill(bloc: string): string {
  switch (bloc) {
    case 'western':
      return 'bg-info';
    case 'russian':
      return 'bg-danger';
    case 'regional':
      return 'bg-warning';
    case 'independent':
      return 'bg-purple';
    default:
      return 'bg-gray-600';
  }
}

// --------------------------------------------------------------------------- //
// Alert kind (news / event / rocket)
// --------------------------------------------------------------------------- //
export function alertKindLabel(kind: string): string {
  switch (kind) {
    case 'rocket':
      return 'Rocket alert';
    case 'event':
      return 'Event';
    case 'news':
      return 'News';
    default:
      return humanize(kind) || 'News';
  }
}

export function alertKindTone(kind: string): string {
  switch (kind) {
    case 'rocket':
      return 'border-danger/40 bg-danger/10 text-danger';
    case 'event':
      return 'border-warning/30 bg-warning/10 text-warning';
    default:
      return 'border-border bg-elevated text-gray-300';
  }
}

// --------------------------------------------------------------------------- //
// Keyword risk score (0-10 keyword count, not a model output)
// --------------------------------------------------------------------------- //
export function riskScoreTone(score: number): string {
  if (score >= 7) return 'border-danger/40 bg-danger/10 text-danger';
  if (score >= 4) return 'border-warning/30 bg-warning/10 text-warning';
  if (score > 0) return 'border-info/30 bg-info/10 text-info';
  return 'border-border bg-elevated text-gray-400';
}

export function riskScoreLabel(score: number): string {
  if (score >= 7) return 'High';
  if (score >= 4) return 'Elevated';
  if (score > 0) return 'Low';
  return 'None';
}

// --------------------------------------------------------------------------- //
// Hazard events (GDACS/GDELT)
// --------------------------------------------------------------------------- //
export const EVENT_TYPE_ORDER = ['earthquake', 'flood', 'drought', 'weather', 'wildfire', 'volcano'];

export function eventAlertLabel(alert: string): string {
  return alert ? `${humanize(alert)} alert` : 'Unknown alert';
}

export function eventAlertTone(alert: string): string {
  switch (alert) {
    case 'red':
      return 'border-danger/40 bg-danger/10 text-danger';
    case 'orange':
      return 'border-warning/40 bg-warning/10 text-warning';
    case 'green':
      return 'border-accent/30 bg-accent/10 text-accent';
    default:
      return 'border-border bg-elevated text-gray-300';
  }
}

export function eventAlertDot(alert: string): string {
  switch (alert) {
    case 'red':
      return 'bg-danger';
    case 'orange':
      return 'bg-warning';
    case 'green':
      return 'bg-accent';
    default:
      return 'bg-gray-500';
  }
}

export function eventTypeTone(type: string): string {
  switch (type) {
    case 'earthquake':
      return 'border-purple/30 bg-purple/10 text-purple';
    case 'wildfire':
      return 'border-danger/30 bg-danger/10 text-danger';
    case 'flood':
      return 'border-info/30 bg-info/10 text-info';
    case 'drought':
      return 'border-warning/30 bg-warning/10 text-warning';
    case 'weather':
      return 'border-info/30 bg-info/10 text-info';
    case 'volcano':
      return 'border-danger/30 bg-danger/10 text-danger';
    default:
      return 'border-border bg-elevated text-gray-300';
  }
}

// --------------------------------------------------------------------------- //
// Conflict zones
// --------------------------------------------------------------------------- //
export function conflictSeverityLabel(severity: string): string {
  switch (severity) {
    case 'war':
      return 'War';
    case 'high':
      return 'High';
    case 'elevated':
      return 'Elevated';
    case 'conflict':
      return 'Conflict';
    case 'crisis':
      return 'Crisis';
    case 'tension':
      return 'Tension';
    default:
      return humanize(severity) || 'Zone';
  }
}

export function conflictSeverityTone(severity: string): string {
  switch (severity) {
    case 'war':
      return 'border-danger/40 bg-danger/10 text-danger';
    case 'high':
    case 'conflict':
    case 'crisis':
      return 'border-warning/40 bg-warning/10 text-warning';
    case 'elevated':
    case 'tension':
      return 'border-info/30 bg-info/10 text-info';
    default:
      return 'border-border bg-elevated text-gray-300';
  }
}

export function conflictSeverityDot(severity: string): string {
  switch (severity) {
    case 'war':
      return 'bg-danger';
    case 'high':
    case 'conflict':
    case 'crisis':
      return 'bg-warning';
    case 'elevated':
    case 'tension':
      return 'bg-info';
    default:
      return 'bg-gray-500';
  }
}

// --------------------------------------------------------------------------- //
// Live broadcasts
// --------------------------------------------------------------------------- //
export function broadcastCategoryLabel(category: string): string {
  switch (category) {
    case 'mainstream':
      return 'Mainstream news';
    case 'state':
      return 'State media';
    case 'finance':
      return 'Finance / business';
    case 'government':
      return 'Government / official';
    case 'conflict':
      return 'Conflict / on-the-ground';
    default:
      return humanize(category) || 'Other';
  }
}

export function broadcastCategoryTone(category: string): string {
  switch (category) {
    case 'mainstream':
      return 'border-info/30 bg-info/10 text-info';
    case 'state':
      return 'border-warning/30 bg-warning/10 text-warning';
    case 'finance':
      return 'border-accent/30 bg-accent/10 text-accent';
    case 'government':
      return 'border-purple/30 bg-purple/10 text-purple';
    case 'conflict':
      return 'border-danger/30 bg-danger/10 text-danger';
    default:
      return 'border-border bg-elevated text-gray-300';
  }
}

export function broadcastCategoryDot(category: string): string {
  switch (category) {
    case 'mainstream':
      return 'bg-info';
    case 'state':
      return 'bg-warning';
    case 'finance':
      return 'bg-accent';
    case 'government':
      return 'bg-purple';
    case 'conflict':
      return 'bg-danger';
    default:
      return 'bg-gray-500';
  }
}

// --------------------------------------------------------------------------- //
// Country risk (editorial baseline)
// --------------------------------------------------------------------------- //
export const RISK_LEVEL_ORDER = ['CRITICAL', 'HIGH', 'ELEVATED', 'MODERATE', 'LOW', 'UNKNOWN'];

export function riskLevelTone(level: string): string {
  switch ((level || '').toUpperCase()) {
    case 'CRITICAL':
      return 'border-danger/50 bg-danger/15 text-danger';
    case 'HIGH':
      return 'border-danger/30 bg-danger/10 text-danger';
    case 'ELEVATED':
      return 'border-warning/40 bg-warning/10 text-warning';
    case 'MODERATE':
      return 'border-info/30 bg-info/10 text-info';
    case 'LOW':
      return 'border-accent/30 bg-accent/10 text-accent';
    default:
      return 'border-border bg-elevated text-gray-300';
  }
}

export function riskLevelBar(level: string): string {
  switch ((level || '').toUpperCase()) {
    case 'CRITICAL':
    case 'HIGH':
      return 'bg-danger';
    case 'ELEVATED':
      return 'bg-warning';
    case 'MODERATE':
      return 'bg-info';
    case 'LOW':
      return 'bg-accent';
    default:
      return 'bg-gray-600';
  }
}

export function riskLevelDot(level: string): string {
  switch ((level || '').toUpperCase()) {
    case 'CRITICAL':
    case 'HIGH':
      return 'bg-danger';
    case 'ELEVATED':
      return 'bg-warning';
    case 'MODERATE':
      return 'bg-info';
    case 'LOW':
      return 'bg-accent';
    default:
      return 'bg-gray-500';
  }
}
