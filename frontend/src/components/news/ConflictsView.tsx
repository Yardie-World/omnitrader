import { useMemo, useState } from 'react';
import { clsx } from 'clsx';
import { ExternalLink, MapPin } from 'lucide-react';
import type { ConflictsSection } from '../../types/worldNews';
import {
  conflictSeverityDot,
  conflictSeverityLabel,
  conflictSeverityTone,
  formatCoords,
  formatDateTime,
  hostOf,
  humanize,
  safeHttpUrl,
  timeAgo,
} from './worldNewsUtils';
import { EmptyFiltered, FilterPill, SectionUnavailable, StaleNote } from './WorldNewsBits';

export default function ConflictsView({
  section,
  onRetry,
}: {
  section: ConflictsSection;
  onRetry: () => void;
}) {
  const [severityFilter, setSeverityFilter] = useState('all');

  const severities = useMemo(
    () => Object.entries(section.summary.by_severity ?? {}).sort((a, b) => b[1] - a[1]),
    [section.summary.by_severity],
  );
  const items = section.items;
  const filtered =
    severityFilter === 'all' ? items : items.filter((zone) => zone.severity === severityFilter);
  const hasActiveFilters = severityFilter !== 'all';
  const resetFilters = () => setSeverityFilter('all');

  if (!section.available) {
    return (
      <SectionUnavailable
        title="Conflict-zone feed is unavailable"
        message={section.error}
        onRetry={onRetry}
      />
    );
  }

  const headlineSources =
    section.sources.length > 0
      ? `Headlines matched from ${section.sources.slice(0, 6).join(', ')}${
          section.sources.length > 6 ? ` +${section.sources.length - 6} more` : ''
        }.`
      : 'Headlines are matched to zones by OSIRIS.';

  return (
    <div className="space-y-4" data-testid="world-news-panel-conflicts">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-gray-100">Conflict zones</h2>
          <p className="mt-0.5 text-xs leading-relaxed text-gray-500">
            {section.summary.total} curated theatres · {section.summary.active_warzones} classified as war ·{' '}
            {section.summary.total_headlines} linked headlines. {headlineSources}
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

      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-xl border border-border bg-surface p-3.5">
        <span className="text-[10px] font-bold uppercase tracking-wide text-gray-500">Severity</span>
        <FilterPill active={severityFilter === 'all'} onClick={resetFilters} testId="conflicts-severity-all">
          All <span className="tabular-nums opacity-70">{items.length}</span>
        </FilterPill>
        {severities.map(([severity, count]) => (
          <FilterPill
            key={severity}
            active={severityFilter === severity}
            onClick={() => setSeverityFilter(severity)}
            testId={`conflicts-severity-${severity}`}
          >
            <span className={clsx('h-1.5 w-1.5 rounded-full', conflictSeverityDot(severity))} />
            {conflictSeverityLabel(severity)} <span className="tabular-nums opacity-70">{count}</span>
          </FilterPill>
        ))}
        <span className="ml-auto text-[11px] text-gray-500" data-testid="conflicts-count">
          Showing <span className="font-semibold text-gray-300">{filtered.length}</span> of {items.length}{' '}
          zones
        </span>
        {hasActiveFilters && (
          <button
            type="button"
            onClick={resetFilters}
            data-testid="conflicts-clear-filters"
            className="text-[11px] font-semibold text-gray-400 transition hover:text-accent"
          >
            Clear filter
          </button>
        )}
      </div>

      {filtered.length === 0 ? (
        <EmptyFiltered message="No conflict zones match the selected severity." onReset={resetFilters} />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="conflicts-list">
          {filtered.map((zone) => {
            const sourceUrl = safeHttpUrl(zone.source_url);
            return (
              <article
                key={zone.id}
                data-testid={`conflict-zone-${zone.id}`}
                className="flex h-full flex-col rounded-xl border border-border bg-surface p-4 transition hover:border-accent/40"
              >
                <div className="flex items-start justify-between gap-2">
                  <span
                    className={clsx(
                      'inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide',
                      conflictSeverityTone(zone.severity),
                    )}
                  >
                    <span className={clsx('h-1.5 w-1.5 rounded-full', conflictSeverityDot(zone.severity))} />
                    {conflictSeverityLabel(zone.severity)}
                  </span>
                  <div className="flex flex-shrink-0 flex-col items-end gap-0.5 text-[10px] text-gray-500">
                    {zone.region && (
                      <span className="rounded-full border border-border bg-elevated px-1.5 py-0.5 font-semibold text-gray-400">
                        {humanize(zone.region)}
                      </span>
                    )}
                    {zone.coords && (
                      <span className="font-mono" title="Zone reference coordinates from OSIRIS">
                        {formatCoords(zone.coords)}
                      </span>
                    )}
                  </div>
                </div>

                <h3 className="mt-3 text-sm font-bold leading-snug tracking-wide text-gray-100">
                  {zone.label}
                </h3>
                {zone.description && (
                  <p className="mt-1.5 text-xs leading-relaxed text-gray-400">{zone.description}</p>
                )}

                <div className="mb-3 mt-3 border-t border-border/60 pt-3">
                  <div className="mb-1.5 flex items-center justify-between text-[10px] font-semibold uppercase tracking-wide text-gray-500">
                    <span>Recent headlines</span>
                    <span className="tabular-nums">
                      {zone.headlines.length}
                      {zone.headline_count > zone.headlines.length
                        ? ` of ${zone.headline_count}`
                        : ''}
                    </span>
                  </div>
                  {zone.headlines.length === 0 ? (
                    <p className="text-[11px] italic leading-relaxed text-gray-600">
                      No matching headlines in the current OSIRIS batch.
                    </p>
                  ) : (
                    <ul className="space-y-1.5">
                      {zone.headlines.map((headline, index) => {
                        const href = safeHttpUrl(headline.url);
                        return (
                          <li
                            key={`${zone.id}-${index}`}
                            className="flex items-start gap-1.5 text-xs leading-snug"
                          >
                            <span className="mt-1.5 h-1 w-1 flex-shrink-0 rounded-full bg-gray-600" />
                            <span className="min-w-0 break-words">
                              {href ? (
                                <a
                                  href={href}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-gray-300 transition hover:text-accent"
                                >
                                  {headline.title}
                                </a>
                              ) : (
                                <span className="text-gray-300">{headline.title}</span>
                              )}
                              {headline.source && (
                                <span className="ml-1 text-[10px] text-gray-500">— {headline.source}</span>
                              )}
                            </span>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>

                <div className="mt-auto flex items-center justify-between gap-2 border-t border-border/60 pt-3">
                  {sourceUrl ? (
                    <>
                      <span className="inline-flex min-w-0 items-center gap-1 truncate text-[10px] text-gray-500">
                        <MapPin size={10} className="flex-shrink-0" />
                        <span className="truncate">{hostOf(sourceUrl)}</span>
                      </span>
                      <a
                        href={sourceUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex flex-shrink-0 items-center gap-1 text-[11px] font-semibold text-accent hover:underline"
                      >
                        Open live map <ExternalLink size={11} />
                      </a>
                    </>
                  ) : (
                    <span className="text-[11px] text-gray-600">Curated by OSIRIS</span>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
