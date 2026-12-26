import { useEffect, useMemo, useState } from 'react';
import { clsx } from 'clsx';
import {
  Camera,
  ChevronDown,
  Clock,
  ExternalLink,
  Eye,
  MapPin,
  Play,
  RotateCcw,
  Search,
  X,
} from 'lucide-react';
import type { WorldNewsFeedSection, WorldNewsItem } from '../../types/worldNews';
import {
  alertKindLabel,
  alertKindTone,
  blocFill,
  blocLabel,
  blocTone,
  formatCoords,
  formatCount,
  formatDateTime,
  humanize,
  riskScoreLabel,
  riskScoreTone,
  safeHttpUrl,
  safeMediaUrl,
  splitNewsText,
  timeAgo,
} from './worldNewsUtils';
import {
  EmptyFiltered,
  FilterPill,
  SectionUnavailable,
  SourceAvatar,
  StaleNote,
} from './WorldNewsBits';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { Input } from '../ui/Input';

const PAGE_SIZE = 12;

const selectClass =
  'rounded-lg border border-border bg-base px-2.5 py-2 text-xs text-gray-200 outline-none transition focus:border-accent';

const RISK_FILTER_OPTIONS = [
  { id: 'all', label: 'All risk levels' },
  { id: 'high', label: 'High keyword risk (≥7)' },
  { id: 'elevated', label: 'Elevated (4–6)' },
  { id: 'low', label: 'Low (1–3)' },
  { id: 'none', label: 'None (0)' },
];

const SORT_OPTIONS = [
  { id: 'newest', label: 'Newest first' },
  { id: 'risk', label: 'Highest keyword risk' },
];

function NewsThumb({ src, kind, duration }: { src: string; kind: string; duration: string }) {
  const [failed, setFailed] = useState(false);
  const clean = safeMediaUrl(src);
  if (!clean || failed) return null;
  return (
    <div className="relative h-28 w-full flex-shrink-0 overflow-hidden rounded-lg border border-border bg-elevated sm:h-24 sm:w-36">
      <img
        src={clean}
        alt=""
        loading="lazy"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
        className="h-full w-full object-cover"
        data-testid="news-thumb"
      />
      <span className="absolute bottom-1 right-1 inline-flex items-center gap-1 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-bold text-white">
        {kind === 'video' ? <Play size={9} fill="currentColor" /> : <Camera size={9} />}
        {kind === 'video' ? duration || 'Video' : 'Photo'}
      </span>
    </div>
  );
}

function NewsCard({ item, nowMs }: { item: WorldNewsItem; nowMs: number }) {
  const { headline, body } = splitNewsText(item.title, item.description);
  const link = safeHttpUrl(item.link);
  const positionLabel =
    item.place ||
    (item.coords
      ? item.coords_anchor
        ? `${humanize(item.coords_anchor)} (approx.)`
        : 'Approx. location'
      : '');
  const coordsTitle = item.coords
    ? `${formatCoords(item.coords)}${item.coords_default ? ' — approximate country anchor' : ''}${
        item.location_precision ? ` · ${item.location_precision}` : ''
      }`
    : '';

  return (
    <article
      data-testid="news-card"
      className="rounded-xl border border-border bg-surface p-4 transition hover:border-accent/40"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <SourceAvatar label={item.source_name} seed={item.source || item.source_name} size="sm" />
        <span className="text-sm font-semibold text-gray-100">{item.source_name}</span>
        {item.lean && (
          <span
            className="min-w-0 truncate text-[11px] text-gray-500"
            title={`Declared channel lean: ${item.lean}`}
          >
            · {item.lean}
          </span>
        )}
        <span
          className="ml-auto inline-flex flex-shrink-0 items-center gap-1 text-[11px] text-gray-500"
          title={formatDateTime(item.published)}
        >
          <Clock size={11} />
          {timeAgo(item.published, nowMs) || '—'}
        </span>
      </div>

      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <span
          className={clsx(
            'inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-bold',
            blocTone(item.bloc),
          )}
          title="Source bloc as declared by OSIRIS for this channel"
        >
          {blocLabel(item.bloc)}
        </span>
        <span
          className={clsx(
            'inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-bold',
            alertKindTone(item.alert_kind),
          )}
        >
          {alertKindLabel(item.alert_kind)}
        </span>
        {item.flag && (
          <span className="inline-flex items-center gap-1 rounded-full border border-danger/50 bg-danger/15 px-2 py-0.5 text-[10px] font-bold text-danger">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-danger" />
            {item.flag}
          </span>
        )}
        <span
          className={clsx(
            'inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-bold tabular-nums',
            riskScoreTone(item.risk_score),
          )}
          title={`Keyword-count risk score ${item.risk_score}/10 (${riskScoreLabel(item.risk_score)}) — not a model prediction`}
        >
          Risk {item.risk_score}/10
        </span>
        {item.risk_method && item.risk_method !== 'keyword-count' && (
          <span className="text-[10px] text-gray-500" title="Scoring method reported by OSIRIS">
            {humanize(item.risk_method)}
          </span>
        )}
      </div>

      <div className="mt-3 flex flex-col gap-3 sm:flex-row">
        <div className="min-w-0 flex-1">
          {link ? (
            <a
              href={link}
              target="_blank"
              rel="noopener noreferrer"
              className="line-clamp-4 break-words text-[15px] font-semibold leading-snug text-gray-100 transition hover:text-accent"
            >
              {headline}
            </a>
          ) : (
            <h3 className="line-clamp-4 break-words text-[15px] font-semibold leading-snug text-gray-100">
              {headline}
            </h3>
          )}
          {body && (
            <p className="mt-1.5 line-clamp-3 break-words text-xs leading-relaxed text-gray-400">{body}</p>
          )}
        </div>
        {item.media?.thumb && (
          <NewsThumb src={item.media.thumb} kind={item.media.kind} duration={item.media.duration} />
        )}
      </div>

      {item.risk_keywords.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1">
          <span className="text-[10px] font-semibold uppercase tracking-wide text-gray-500">
            Risk keywords
          </span>
          {item.risk_keywords.map((keyword) => (
            <span
              key={keyword}
              className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-gray-400"
            >
              {keyword}
            </span>
          ))}
        </div>
      )}
      {item.risk_score >= 4 && item.keyword_assessment && (
        <p
          className="mt-1.5 line-clamp-2 text-[10px] leading-snug text-gray-500"
          title={item.keyword_assessment}
        >
          {item.keyword_assessment}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[11px] text-gray-500">
        {positionLabel && (
          <span className="inline-flex items-center gap-1" title={coordsTitle || 'Location reported by OSIRIS'}>
            <MapPin size={11} />
            {positionLabel}
          </span>
        )}
        {item.views > 0 && (
          <span className="inline-flex items-center gap-1" title="Views on the source post">
            <Eye size={11} />
            {formatCount(item.views)}
          </span>
        )}
        {item.forwarded_from && <span title="Forwarded post">via {item.forwarded_from}</span>}
        {link && (
          <a
            href={link}
            target="_blank"
            rel="noopener noreferrer"
            className="ml-auto inline-flex items-center gap-1 font-semibold text-accent hover:underline"
          >
            Open post <ExternalLink size={11} />
          </a>
        )}
      </div>

      {item.also_reported_by.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-gray-500">
          <span>Also reported by:</span>
          {item.also_reported_by.map((other, index) => {
            const href = safeHttpUrl(other.link);
            const key = `${other.source_name}-${index}`;
            return href ? (
              <a
                key={key}
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className="rounded border border-border px-1.5 py-0.5 text-gray-400 transition hover:border-accent/40 hover:text-accent"
              >
                {other.source_name || other.source || 'Source'}
              </a>
            ) : (
              <span key={key} className="rounded border border-border px-1.5 py-0.5 text-gray-400">
                {other.source_name || other.source || 'Source'}
              </span>
            );
          })}
        </div>
      )}
    </article>
  );
}

export default function NewsFeedView({
  section,
  onRetry,
  nowMs,
}: {
  section: WorldNewsFeedSection;
  onRetry: () => void;
  nowMs: number;
}) {
  const [query, setQuery] = useState('');
  const [sourceFilter, setSourceFilter] = useState('all');
  const [blocFilter, setBlocFilter] = useState('all');
  const [alertFilter, setAlertFilter] = useState('all');
  const [riskFilter, setRiskFilter] = useState('all');
  const [sort, setSort] = useState<'newest' | 'risk'>('newest');
  const [visible, setVisible] = useState(PAGE_SIZE);

  useEffect(() => {
    setVisible(PAGE_SIZE);
  }, [query, sourceFilter, blocFilter, alertFilter, riskFilter, sort]);

  const items = section.items;
  const blocs = useMemo(
    () => Object.entries(section.summary.by_bloc ?? {}).sort((a, b) => b[1] - a[1]),
    [section.summary.by_bloc],
  );
  const alertKinds = useMemo(
    () => Object.entries(section.summary.by_alert_kind ?? {}).sort((a, b) => b[1] - a[1]),
    [section.summary.by_alert_kind],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = items.filter((item) => {
      if (sourceFilter !== 'all' && item.source_name !== sourceFilter) return false;
      if (blocFilter !== 'all' && item.bloc !== blocFilter) return false;
      if (alertFilter !== 'all' && item.alert_kind !== alertFilter) return false;
      if (riskFilter !== 'all') {
        const score = item.risk_score;
        if (riskFilter === 'high' && score < 7) return false;
        if (riskFilter === 'elevated' && !(score >= 4 && score < 7)) return false;
        if (riskFilter === 'low' && !(score >= 1 && score < 4)) return false;
        if (riskFilter === 'none' && score !== 0) return false;
      }
      if (q) {
        const haystack = [
          item.title,
          item.description,
          item.source_name,
          item.lean,
          item.place,
          item.alert_kind,
          item.risk_keywords.join(' '),
        ]
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
    if (sort === 'risk') {
      return [...list].sort((a, b) => b.risk_score - a.risk_score || b.published_ts - a.published_ts);
    }
    return list;
  }, [items, query, sourceFilter, blocFilter, alertFilter, riskFilter, sort]);

  const visibleItems = filtered.slice(0, visible);
  const hasActiveFilters =
    query.trim() !== '' ||
    sourceFilter !== 'all' ||
    blocFilter !== 'all' ||
    alertFilter !== 'all' ||
    riskFilter !== 'all' ||
    sort !== 'newest';

  const resetFilters = () => {
    setQuery('');
    setSourceFilter('all');
    setBlocFilter('all');
    setAlertFilter('all');
    setRiskFilter('all');
    setSort('newest');
  };

  const toggleSource = (name: string) => setSourceFilter((prev) => (prev === name ? 'all' : name));
  const toggleBloc = (bloc: string) => setBlocFilter((prev) => (prev === bloc ? 'all' : bloc));

  if (!section.available) {
    return (
      <SectionUnavailable
        title="Global news feed is unavailable"
        message={section.error}
        onRetry={onRetry}
      />
    );
  }

  return (
    <div className="space-y-4" data-testid="world-news-panel-news">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-gray-100">Global headlines</h2>
          <p className="mt-0.5 text-xs leading-relaxed text-gray-500">
            {section.summary.sources} Telegram OSINT channels · {section.summary.with_media} with media ·{' '}
            {section.summary.with_coords} with coordinates · Risk scores are keyword counts (0–10), not
            model predictions.
          </p>
        </div>
        <span
          className="text-[11px] text-gray-500"
          title={formatDateTime(section.upstream_updated_at || section.fetched_at)}
        >
          Feed refreshed {timeAgo(section.upstream_updated_at || section.fetched_at, nowMs) || '—'}
        </span>
      </div>

      {section.stale && <StaleNote error={section.error} />}

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div className="min-w-0 space-y-3">
          <div className="space-y-3 rounded-xl border border-border bg-surface p-3.5">
            <div className="flex flex-col gap-2 sm:flex-row">
              <div className="min-w-0 flex-1">
                <Input
                  data-testid="news-search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search headlines, places, sources, keywords…"
                  icon={<Search size={14} />}
                  aria-label="Search headlines"
                />
              </div>
              <div className="flex flex-wrap gap-2">
                <select
                  aria-label="Keyword risk filter"
                  data-testid="news-risk-filter"
                  value={riskFilter}
                  onChange={(e) => setRiskFilter(e.target.value)}
                  className={selectClass}
                >
                  {RISK_FILTER_OPTIONS.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Sort headlines"
                  data-testid="news-sort"
                  value={sort}
                  onChange={(e) => setSort(e.target.value as 'newest' | 'risk')}
                  className={selectClass}
                >
                  {SORT_OPTIONS.map((option) => (
                    <option key={option.id} value={option.id}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
              <span className="text-[10px] font-bold uppercase tracking-wide text-gray-500">Bloc</span>
              <FilterPill
                active={blocFilter === 'all'}
                onClick={() => setBlocFilter('all')}
                testId="news-filter-bloc-all"
              >
                All <span className="tabular-nums opacity-70">{items.length}</span>
              </FilterPill>
              {blocs.map(([bloc, count]) => (
                <FilterPill
                  key={bloc}
                  active={blocFilter === bloc}
                  onClick={() => toggleBloc(bloc)}
                  testId={`news-filter-bloc-${bloc}`}
                  title="Declared source bloc"
                >
                  <span className={clsx('h-1.5 w-1.5 rounded-full', blocFill(bloc))} />
                  {blocLabel(bloc)} <span className="tabular-nums opacity-70">{count}</span>
                </FilterPill>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
              <span className="text-[10px] font-bold uppercase tracking-wide text-gray-500">Alert</span>
              <FilterPill
                active={alertFilter === 'all'}
                onClick={() => setAlertFilter('all')}
                testId="news-filter-alert-all"
              >
                All <span className="tabular-nums opacity-70">{items.length}</span>
              </FilterPill>
              {alertKinds.map(([kind, count]) => (
                <FilterPill
                  key={kind}
                  active={alertFilter === kind}
                  onClick={() => setAlertFilter(kind)}
                  testId={`news-filter-alert-${kind}`}
                >
                  <span
                    className={clsx(
                      'h-1.5 w-1.5 rounded-full',
                      kind === 'rocket' ? 'bg-danger' : kind === 'event' ? 'bg-warning' : 'bg-gray-500',
                    )}
                  />
                  {alertKindLabel(kind)} <span className="tabular-nums opacity-70">{count}</span>
                </FilterPill>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-border/60 pt-2.5 text-[11px] text-gray-500">
              <span data-testid="news-count">
                Showing <span className="font-semibold text-gray-300">{visibleItems.length}</span> of{' '}
                <span className="font-semibold text-gray-300">{filtered.length}</span> matching ·{' '}
                {items.length} total
              </span>
              {sourceFilter !== 'all' && (
                <button
                  type="button"
                  onClick={() => setSourceFilter('all')}
                  className="inline-flex items-center gap-1 rounded-full border border-accent/40 bg-accent/10 px-2 py-0.5 text-[10px] font-semibold text-accent"
                  title="Clear source filter"
                >
                  Source: {sourceFilter} <X size={10} />
                </button>
              )}
              {hasActiveFilters && (
                <button
                  type="button"
                  onClick={resetFilters}
                  data-testid="news-clear-filters"
                  className="ml-auto inline-flex items-center gap-1 font-semibold text-gray-400 transition hover:text-accent"
                >
                  <RotateCcw size={11} /> Clear filters
                </button>
              )}
            </div>
          </div>

          {filtered.length === 0 ? (
            <EmptyFiltered
              message="No headlines match the current search and filters."
              onReset={resetFilters}
            />
          ) : (
            <>
              <div className="space-y-3" data-testid="news-list">
                {visibleItems.map((item) => (
                  <NewsCard key={item.id} item={item} nowMs={nowMs} />
                ))}
              </div>
              {filtered.length > visible && (
                <div className="flex justify-center pt-1">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => setVisible((v) => v + PAGE_SIZE)}
                    data-testid="news-load-more"
                    className="inline-flex items-center gap-1.5"
                  >
                    <ChevronDown size={13} /> Load more ({filtered.length - visible} remaining)
                  </Button>
                </div>
              )}
            </>
          )}
        </div>

        <aside className="space-y-4 xl:sticky xl:top-4 xl:self-start">
          <Card className="space-y-3">
            <div>
              <h3 className="text-xs font-bold uppercase tracking-wide text-gray-300">
                Declared bloc mix
              </h3>
              <p className="mt-0.5 text-[11px] leading-relaxed text-gray-500">
                Share of current headlines by the channel bloc declared in OSIRIS. Click to filter.
              </p>
            </div>
            <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-elevated">
              {blocs.map(([bloc, count]) =>
                count > 0 ? (
                  <div
                    key={bloc}
                    className={blocFill(bloc)}
                    style={{ width: `${(count / Math.max(1, items.length)) * 100}%` }}
                    title={`${blocLabel(bloc)}: ${count}`}
                  />
                ) : null,
              )}
            </div>
            <div className="flex flex-wrap gap-1.5">
              {blocs.map(([bloc, count]) => (
                <button
                  key={bloc}
                  type="button"
                  onClick={() => toggleBloc(bloc)}
                  data-testid={`news-bloc-${bloc}`}
                  aria-pressed={blocFilter === bloc}
                  className={clsx(
                    'inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-semibold transition',
                    blocFilter === bloc
                      ? 'border-accent/60 bg-accent/10 text-accent'
                      : 'border-border bg-base text-gray-400 hover:text-gray-200',
                  )}
                >
                  <span className={clsx('h-1.5 w-1.5 rounded-full', blocFill(bloc))} />
                  {blocLabel(bloc)}
                  <span className="tabular-nums text-gray-500">{count}</span>
                </button>
              ))}
            </div>
          </Card>

          <Card className="space-y-3">
            <div>
              <h3 className="text-xs font-bold uppercase tracking-wide text-gray-300">
                Sources &amp; declared lean
              </h3>
              <p className="mt-0.5 text-[11px] leading-relaxed text-gray-500">
                Telegram channels aggregated by OSIRIS. Click a source to filter. Lean is as declared by
                OSIRIS.
              </p>
            </div>
            <div className="max-h-[520px] space-y-1 overflow-y-auto pr-1">
              <button
                type="button"
                onClick={() => setSourceFilter('all')}
                data-testid="news-source-all"
                className={clsx(
                  'flex w-full items-center justify-between rounded-lg border px-2.5 py-2 text-left text-xs transition',
                  sourceFilter === 'all'
                    ? 'border-accent/50 bg-accent/10 text-accent'
                    : 'border-transparent text-gray-300 hover:bg-elevated',
                )}
              >
                <span className="font-semibold">All sources</span>
                <span className="rounded-full bg-elevated px-1.5 py-0.5 text-[10px] font-bold tabular-nums text-gray-400">
                  {items.length}
                </span>
              </button>
              {section.sources.map((source) => {
                const active = sourceFilter === source.name;
                return (
                  <button
                    key={source.handle || source.name}
                    type="button"
                    onClick={() => toggleSource(source.name)}
                    data-testid={`news-source-${source.handle || source.name}`}
                    title={`${source.name} — ${source.lean || 'lean not declared'}`}
                    className={clsx(
                      'flex w-full items-center gap-2 rounded-lg border px-2 py-1.5 text-left transition',
                      active
                        ? 'border-accent/50 bg-accent/10'
                        : 'border-transparent hover:bg-elevated',
                    )}
                  >
                    <SourceAvatar label={source.name} seed={source.handle || source.name} size="sm" />
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5">
                        <span
                          className={clsx(
                            'truncate text-xs font-semibold',
                            active ? 'text-accent' : 'text-gray-200',
                          )}
                        >
                          {source.name}
                        </span>
                        <span
                          className={clsx('h-1.5 w-1.5 flex-shrink-0 rounded-full', blocFill(source.bloc))}
                          title={blocLabel(source.bloc)}
                        />
                      </span>
                      <span className="block truncate text-[10px] text-gray-500">
                        {source.lean || blocLabel(source.bloc)}
                      </span>
                    </span>
                    <span className="rounded-full bg-elevated px-1.5 py-0.5 text-[10px] font-bold tabular-nums text-gray-400">
                      {source.count}
                    </span>
                  </button>
                );
              })}
            </div>
          </Card>
        </aside>
      </div>
    </div>
  );
}
