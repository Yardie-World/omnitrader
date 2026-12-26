import { useEffect, useMemo, useState } from 'react';
import { clsx } from 'clsx';
import {
  Activity,
  AlertTriangle,
  CalendarClock,
  ChevronDown,
  CloudRain,
  ExternalLink,
  Flame,
  MapPin,
  Sun,
  Waves,
} from 'lucide-react';
import type { WorldEvent, WorldEventsSection } from '../../types/worldNews';
import {
  EVENT_TYPE_ORDER,
  eventAlertDot,
  eventAlertLabel,
  eventAlertTone,
  eventTypeTone,
  formatCoords,
  formatDateTime,
  formatEventWindow,
  humanize,
  safeHttpUrl,
  timeAgo,
} from './worldNewsUtils';
import { EmptyFiltered, FilterPill, SectionUnavailable, StaleNote } from './WorldNewsBits';
import { Button } from '../ui/Button';

const PAGE_SIZE = 15;

function EventTypeIcon({ type, size = 16 }: { type: string; size?: number }) {
  switch (type) {
    case 'earthquake':
      return <Activity size={size} />;
    case 'wildfire':
      return <Flame size={size} />;
    case 'flood':
      return <Waves size={size} />;
    case 'drought':
      return <Sun size={size} />;
    case 'weather':
      return <CloudRain size={size} />;
    default:
      return <AlertTriangle size={size} />;
  }
}

function EventCard({ event }: { event: WorldEvent }) {
  const href = safeHttpUrl(event.url);
  const windowText = formatEventWindow(event.from, event.to);
  return (
    <article
      data-testid="event-card"
      className="flex h-full flex-col rounded-xl border border-border bg-surface p-4 transition hover:border-accent/40"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span
            className={clsx(
              'flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-lg border',
              eventTypeTone(event.type),
            )}
          >
            <EventTypeIcon type={event.type} size={17} />
          </span>
          <div className="min-w-0">
            <div className="text-xs font-semibold text-gray-200">{humanize(event.type) || 'Event'}</div>
            {event.event_name && (
              <div className="truncate text-[11px] text-gray-500" title={event.event_name}>
                {event.event_name}
              </div>
            )}
          </div>
        </div>
        <span
          className={clsx(
            'inline-flex flex-shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-bold',
            eventAlertTone(event.alert),
          )}
          title="GDACS alert level (Green = routine, Orange/Red = notable)"
        >
          <span className={clsx('h-1.5 w-1.5 rounded-full', eventAlertDot(event.alert))} />
          {eventAlertLabel(event.alert)}
        </span>
      </div>

      <h3 className="mt-3 line-clamp-3 text-sm font-semibold leading-snug text-gray-100" title={event.name}>
        {event.name}
      </h3>
      {event.severity && (
        <p className="mt-1.5 line-clamp-2 text-xs font-medium leading-snug text-gray-300" title={event.severity}>
          {event.severity}
        </p>
      )}
      {event.description && event.description !== event.name && (
        <p
          className="mt-1.5 line-clamp-3 break-words text-xs leading-relaxed text-gray-400"
          title={event.description}
        >
          {event.description}
        </p>
      )}

      <div className="mb-3 mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-gray-500">
        {event.country && (
          <span className="inline-flex items-center gap-1">
            <MapPin size={11} />
            {event.country}
          </span>
        )}
        {event.coords && (
          <span className="font-mono text-[10px]" title="Event coordinates reported by GDACS/GDELT">
            {formatCoords(event.coords)}
          </span>
        )}
        {event.population && (
          <span className="line-clamp-2 w-full leading-snug" title={event.population}>
            {event.population}
          </span>
        )}
      </div>

      <div className="mt-auto flex items-center justify-between gap-2 border-t border-border/60 pt-3">
        <span className="inline-flex min-w-0 items-center gap-1 text-[10px] text-gray-500" title="Event window (UTC)">
          <CalendarClock size={11} className="flex-shrink-0" />
          <span className="truncate">{windowText || 'Window unknown'}</span>
        </span>
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex flex-shrink-0 items-center gap-1 text-[11px] font-semibold text-accent hover:underline"
          >
            GDACS report <ExternalLink size={11} />
          </a>
        ) : (
          <span className="flex-shrink-0 text-[11px] text-gray-600">No report link</span>
        )}
      </div>
    </article>
  );
}

export default function EventsView({
  section,
  onRetry,
}: {
  section: WorldEventsSection;
  onRetry: () => void;
}) {
  const [alertFilter, setAlertFilter] = useState('all');
  const [typeFilter, setTypeFilter] = useState('all');
  const [visible, setVisible] = useState(PAGE_SIZE);

  useEffect(() => {
    setVisible(PAGE_SIZE);
  }, [alertFilter, typeFilter]);

  const items = section.items;
  const byAlert = section.summary.by_alert ?? {};
  const orderedTypes = useMemo(() => {
    const byType = section.summary.by_type ?? {};
    const out: [string, number][] = [];
    const seen = new Set<string>();
    for (const type of EVENT_TYPE_ORDER) {
      if (byType[type] !== undefined) {
        out.push([type, byType[type]]);
        seen.add(type);
      }
    }
    for (const [type, count] of Object.entries(byType)) {
      if (!seen.has(type)) out.push([type, count]);
    }
    return out;
  }, [section.summary.by_type]);

  const filtered = items.filter((event) => {
    if (alertFilter === 'notable') {
      if (!(event.alert === 'orange' || event.alert === 'red')) return false;
    } else if (alertFilter !== 'all' && event.alert !== alertFilter) {
      return false;
    }
    if (typeFilter !== 'all' && event.type !== typeFilter) return false;
    return true;
  });
  const visibleItems = filtered.slice(0, visible);
  const hasActiveFilters = alertFilter !== 'all' || typeFilter !== 'all';
  const resetFilters = () => {
    setAlertFilter('all');
    setTypeFilter('all');
  };

  if (!section.available) {
    return (
      <SectionUnavailable
        title="World events feed is unavailable"
        message={section.error}
        onRetry={onRetry}
      />
    );
  }

  const alertCounts = [
    { id: 'red', count: byAlert.red ?? 0 },
    { id: 'orange', count: byAlert.orange ?? 0 },
    { id: 'green', count: byAlert.green ?? 0 },
  ];

  return (
    <div className="space-y-4" data-testid="world-news-panel-events">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-gray-100">World events &amp; hazards</h2>
          <p className="mt-0.5 text-xs leading-relaxed text-gray-500">
            Geocoded GDACS/GDELT disasters, wildfires, floods, droughts, earthquakes and severe weather.
            {section.upstream_source ? ` Upstream: ${section.upstream_source}.` : ''} Green alerts are
            mostly automated detections — pick Orange+ for notable events.
          </p>
        </div>
        <span
          className="text-[11px] text-gray-500"
          title={formatDateTime(section.upstream_updated_at || section.fetched_at)}
        >
          Feed updated {timeAgo(section.upstream_updated_at || section.fetched_at) || '—'}
        </span>
      </div>

      {section.stale && <StaleNote error={section.error} />}

      <div className="space-y-2.5 rounded-xl border border-border bg-surface p-3.5">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <span className="text-[10px] font-bold uppercase tracking-wide text-gray-500">Alert</span>
          <FilterPill
            active={alertFilter === 'all'}
            onClick={() => setAlertFilter('all')}
            testId="events-alert-all"
          >
            All <span className="tabular-nums opacity-70">{items.length}</span>
          </FilterPill>
          <FilterPill
            active={alertFilter === 'notable'}
            onClick={() => setAlertFilter('notable')}
            testId="events-alert-notable"
            title="Orange and red alerts only"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-warning" />
            Orange+ <span className="tabular-nums opacity-70">{section.summary.orange_or_higher}</span>
          </FilterPill>
          {alertCounts
            .filter((entry) => entry.count > 0)
            .map((entry) => (
              <FilterPill
                key={entry.id}
                active={alertFilter === entry.id}
                onClick={() => setAlertFilter(entry.id)}
                testId={`events-alert-${entry.id}`}
              >
                <span className={clsx('h-1.5 w-1.5 rounded-full', eventAlertDot(entry.id))} />
                {humanize(entry.id)} <span className="tabular-nums opacity-70">{entry.count}</span>
              </FilterPill>
            ))}
        </div>

        <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
          <span className="text-[10px] font-bold uppercase tracking-wide text-gray-500">Type</span>
          <FilterPill
            active={typeFilter === 'all'}
            onClick={() => setTypeFilter('all')}
            testId="events-type-all"
          >
            All types <span className="tabular-nums opacity-70">{items.length}</span>
          </FilterPill>
          {orderedTypes.map(([type, count]) => (
            <FilterPill
              key={type}
              active={typeFilter === type}
              onClick={() => setTypeFilter(type)}
              testId={`events-type-${type}`}
            >
              <EventTypeIcon type={type} size={12} />
              {humanize(type)} <span className="tabular-nums opacity-70">{count}</span>
            </FilterPill>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-border/60 pt-2.5 text-[11px] text-gray-500">
          <span data-testid="events-count">
            Showing <span className="font-semibold text-gray-300">{visibleItems.length}</span> of{' '}
            <span className="font-semibold text-gray-300">{filtered.length}</span> events · {items.length}{' '}
            total
          </span>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={resetFilters}
              data-testid="events-clear-filters"
              className="ml-auto font-semibold text-gray-400 transition hover:text-accent"
            >
              Clear filters
            </button>
          )}
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyFiltered message="No events match the selected alert and type filters." onReset={resetFilters} />
      ) : (
        <>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="events-list">
            {visibleItems.map((event) => (
              <EventCard key={event.id} event={event} />
            ))}
          </div>
          {filtered.length > visible && (
            <div className="flex justify-center pt-1">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setVisible((v) => v + PAGE_SIZE)}
                data-testid="events-load-more"
                className="inline-flex items-center gap-1.5"
              >
                <ChevronDown size={13} /> Load more ({filtered.length - visible} remaining)
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
