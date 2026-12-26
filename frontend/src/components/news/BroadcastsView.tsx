import { useMemo, useState } from 'react';
import { clsx } from 'clsx';
import { ExternalLink, Landmark, MapPin, TrendingUp, Tv } from 'lucide-react';
import type { BroadcastsSection, LiveBroadcast } from '../../types/worldNews';
import {
  broadcastCategoryDot,
  broadcastCategoryLabel,
  broadcastCategoryTone,
  countryName,
  formatCoords,
  formatDateTime,
  safeHttpUrl,
  timeAgo,
} from './worldNewsUtils';
import { EmptyFiltered, FilterPill, SectionUnavailable, StaleNote } from './WorldNewsBits';

function BroadcastIcon({ category, size = 19 }: { category: string; size?: number }) {
  switch (category) {
    case 'finance':
      return <TrendingUp size={size} />;
    case 'state':
    case 'government':
      return <Landmark size={size} />;
    default:
      return <Tv size={size} />;
  }
}

function BroadcastCard({ broadcast }: { broadcast: LiveBroadcast }) {
  const href = safeHttpUrl(broadcast.url);
  const location = [broadcast.city, broadcast.country ? countryName(broadcast.country) : '']
    .filter(Boolean)
    .join(', ');
  return (
    <article
      data-testid={`broadcast-card-${broadcast.id}`}
      className="flex h-full flex-col rounded-xl border border-border bg-surface p-4 transition hover:border-accent/40"
    >
      <div className="flex items-start gap-3">
        <div className="relative flex h-11 w-11 flex-shrink-0 items-center justify-center rounded-xl border border-border bg-base text-gray-300">
          <BroadcastIcon category={broadcast.category} size={19} />
          <span className="absolute -right-1 -top-1 flex h-3 w-3">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-danger opacity-50" />
            <span className="relative inline-flex h-3 w-3 rounded-full border-2 border-surface bg-danger" />
          </span>
        </div>
        <div className="min-w-0 flex-1">
          <h3 className="truncate text-sm font-semibold text-gray-100" title={broadcast.name}>
            {broadcast.name}
          </h3>
          <p className="mt-0.5 truncate text-xs text-gray-500" title={location}>
            {location || 'Location not listed'}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <span
              className={clsx(
                'inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-bold',
                broadcastCategoryTone(broadcast.category),
              )}
            >
              <span className={clsx('h-1.5 w-1.5 rounded-full', broadcastCategoryDot(broadcast.category))} />
              {broadcastCategoryLabel(broadcast.category)}
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-elevated px-2 py-0.5 text-[10px] font-bold uppercase text-danger">
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-danger" />
              Live
              {broadcast.language && (
                <span className="font-semibold text-gray-500">· {broadcast.language}</span>
              )}
            </span>
          </div>
        </div>
      </div>

      <div className="mt-3 flex items-center justify-between gap-2 border-t border-border/60 pt-3">
        {broadcast.coords ? (
          <span className="inline-flex items-center gap-1 text-[11px] text-gray-500">
            <MapPin size={11} />
            <span className="font-mono text-[10px]">{formatCoords(broadcast.coords)}</span>
          </span>
        ) : (
          <span className="text-[11px] text-gray-500">24/7 stream</span>
        )}
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            data-testid={`broadcast-link-${broadcast.id}`}
            className="inline-flex flex-shrink-0 items-center gap-1.5 rounded-lg bg-accent/10 px-2.5 py-1.5 text-xs font-bold text-accent transition hover:bg-accent/20"
            title="Opens the broadcaster's live stream in a new tab"
          >
            <ExternalLink size={12} /> Watch live
          </a>
        ) : (
          <span className="text-[11px] text-gray-600">No stream link</span>
        )}
      </div>
    </article>
  );
}

export default function BroadcastsView({
  section,
  onRetry,
}: {
  section: BroadcastsSection;
  onRetry: () => void;
}) {
  const [categoryFilter, setCategoryFilter] = useState('all');

  const items = section.items;
  const categoryList = useMemo(() => {
    const order: string[] = [];
    for (const category of section.categories) {
      if (category && !order.includes(category)) order.push(category);
    }
    for (const item of items) {
      if (item.category && !order.includes(item.category)) order.push(item.category);
    }
    return order
      .map((category) => [
        category,
        section.summary.by_category[category] ??
          items.filter((item) => item.category === category).length,
      ] as [string, number])
      .filter(([, count]) => count > 0);
  }, [items, section.categories, section.summary.by_category]);

  // If a selected category disappears after a refresh, fall back to "all".
  const selected =
    categoryFilter === 'all' || categoryList.some(([category]) => category === categoryFilter)
      ? categoryFilter
      : 'all';
  const visible =
    selected === 'all' ? items : items.filter((broadcast) => broadcast.category === selected);

  if (!section.available) {
    return (
      <SectionUnavailable
        title="Live broadcast feed is unavailable"
        message={section.error}
        onRetry={onRetry}
      />
    );
  }

  return (
    <div className="space-y-4" data-testid="world-news-panel-broadcasts">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-gray-100">Live broadcasts</h2>
          <p className="mt-0.5 text-xs leading-relaxed text-gray-500">
            {section.summary.total} 24/7 news, finance, state and official broadcast streams tracked by
            OSIRIS. Categories and locations are as listed upstream. Watch links open on the broadcaster
            or YouTube in a new tab.
          </p>
        </div>
        <span className="text-[11px] text-gray-500" title={formatDateTime(section.fetched_at)}>
          Feed updated {timeAgo(section.fetched_at) || '—'}
        </span>
      </div>

      {section.stale && <StaleNote error={section.error} />}

      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-xl border border-border bg-surface p-3.5">
        <span className="text-[10px] font-bold uppercase tracking-wide text-gray-500">Category</span>
        <FilterPill
          active={selected === 'all'}
          onClick={() => setCategoryFilter('all')}
          testId="broadcasts-category-all"
        >
          All <span className="tabular-nums opacity-70">{items.length}</span>
        </FilterPill>
        {categoryList.map(([category, count]) => (
          <FilterPill
            key={category}
            active={selected === category}
            onClick={() => setCategoryFilter(category)}
            testId={`broadcasts-category-${category}`}
          >
            <span className={clsx('h-1.5 w-1.5 rounded-full', broadcastCategoryDot(category))} />
            {broadcastCategoryLabel(category)} <span className="tabular-nums opacity-70">{count}</span>
          </FilterPill>
        ))}
        <span className="ml-auto text-[11px] text-gray-500" data-testid="broadcasts-count">
          Showing <span className="font-semibold text-gray-300">{visible.length}</span> of {items.length}{' '}
          streams
        </span>
      </div>

      {visible.length === 0 ? (
        <EmptyFiltered
          message="No live streams match the selected category."
          onReset={() => setCategoryFilter('all')}
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="broadcasts-list">
          {visible.map((broadcast) => (
            <BroadcastCard key={broadcast.id} broadcast={broadcast} />
          ))}
        </div>
      )}
    </div>
  );
}
