import { useMemo, useState } from 'react';
import { clsx } from 'clsx';
import { Info, Landmark, Search } from 'lucide-react';
import type { CountryRiskSection } from '../../types/worldNews';
import {
  RISK_LEVEL_ORDER,
  clamp,
  countryName,
  formatDateTime,
  humanize,
  riskLevelBar,
  riskLevelDot,
  riskLevelTone,
  timeAgo,
} from './worldNewsUtils';
import { EmptyFiltered, FilterPill, SectionUnavailable, StaleNote } from './WorldNewsBits';
import { Input } from '../ui/Input';

export default function CountryRiskView({
  section,
  onRetry,
}: {
  section: CountryRiskSection;
  onRetry: () => void;
}) {
  const [query, setQuery] = useState('');
  const [levelFilter, setLevelFilter] = useState('all');

  const items = section.items;
  const levels = useMemo(() => {
    const counts = new Map<string, number>();
    for (const country of items) {
      const level = (country.risk_level || 'UNKNOWN').toUpperCase();
      counts.set(level, (counts.get(level) ?? 0) + 1);
    }
    const ordered: [string, number][] = [];
    for (const level of RISK_LEVEL_ORDER) {
      const count = counts.get(level);
      if (count) {
        ordered.push([level, count]);
        counts.delete(level);
      }
    }
    for (const [level, count] of counts) ordered.push([level, count]);
    return ordered;
  }, [items]);

  const selectedLevel =
    levelFilter === 'all' || levels.some(([level]) => level === levelFilter)
      ? levelFilter
      : 'all';

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((country) => {
      if (selectedLevel !== 'all' && (country.risk_level || 'UNKNOWN').toUpperCase() !== selectedLevel) {
        return false;
      }
      if (q) {
        const haystack = [
          country.code,
          countryName(country.code),
          country.risk_level,
          country.basis,
          country.tags.join(' '),
        ]
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }, [items, query, selectedLevel]);

  const resetFilters = () => {
    setQuery('');
    setLevelFilter('all');
  };
  const hasActiveFilters = query.trim() !== '' || selectedLevel !== 'all';

  if (!section.available) {
    return (
      <SectionUnavailable
        title="Country-risk feed is unavailable"
        message={section.error}
        onRetry={onRetry}
      />
    );
  }

  const methodology = section.methodology ?? {};
  const exchanges = section.exchanges;

  return (
    <div className="space-y-4" data-testid="world-news-panel-risk">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-gray-100">Country risk &amp; market sessions</h2>
          <p className="mt-0.5 text-xs leading-relaxed text-gray-500">
            Editorial baseline scores for {items.length} countries plus current exchange open/closed state
            as reported by OSIRIS.
          </p>
        </div>
        <span className="text-[11px] text-gray-500" title={formatDateTime(section.fetched_at)}>
          Feed updated {timeAgo(section.fetched_at) || '—'}
        </span>
      </div>

      {section.stale && <StaleNote error={section.error} />}

      <div
        className="rounded-xl border border-warning/30 bg-warning/5 p-4"
        data-testid="risk-methodology"
      >
        <div className="flex items-start gap-2.5">
          <Info size={16} className="mt-0.5 flex-shrink-0 text-warning" />
          <div className="min-w-0 space-y-1.5">
            <h3 className="text-xs font-bold uppercase tracking-wide text-warning">
              Editorial baseline — not a calibrated probability
            </h3>
            {methodology.summary && (
              <p className="text-xs leading-relaxed text-gray-300">{methodology.summary}</p>
            )}
            <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-gray-500">
              {methodology.basis && (
                <span>
                  Basis: <span className="font-semibold text-gray-300">{humanize(methodology.basis)}</span>
                </span>
              )}
              {methodology.baseline_reviewed && (
                <span>
                  Baseline reviewed:{' '}
                  <span className="font-semibold text-gray-300">{methodology.baseline_reviewed}</span>
                </span>
              )}
              {typeof methodology.countries_covered === 'number' && (
                <span>
                  Countries covered:{' '}
                  <span className="font-semibold text-gray-300">{methodology.countries_covered}</span>
                </span>
              )}
            </div>
            {methodology.observed_component && (
              <p className="text-[11px] leading-relaxed text-gray-500">
                Observed component: <span className="text-gray-400">{methodology.observed_component}</span>
              </p>
            )}
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-border bg-surface p-4" data-testid="risk-exchanges">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-gray-200">
            <Landmark size={14} className="text-accent" /> Market sessions
          </div>
          <span className="text-[11px] text-gray-500">
            <span className="font-bold text-accent">{section.open_exchanges}</span> of{' '}
            {section.total_exchanges} exchanges open now
          </span>
        </div>
        {exchanges.length === 0 ? (
          <p className="mt-2 text-[11px] text-gray-500">Exchange session data is not available.</p>
        ) : (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {exchanges.map((exchange) => (
              <span
                key={`${exchange.name}-${exchange.country}`}
                className={clsx(
                  'inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] font-medium',
                  exchange.open
                    ? 'border-accent/40 bg-accent/10 text-accent'
                    : 'border-border bg-base text-gray-500',
                )}
                title={`${exchange.name} · ${countryName(exchange.country) || exchange.country} · ${
                  exchange.open ? 'Open' : 'Closed'
                }`}
              >
                <span
                  className={clsx(
                    'h-1.5 w-1.5 rounded-full',
                    exchange.open ? 'bg-accent' : 'bg-gray-600',
                  )}
                />
                {exchange.name}
                <span className="text-[10px] opacity-70">{exchange.country}</span>
              </span>
            ))}
          </div>
        )}
      </div>

      <div className="flex flex-col gap-3 rounded-xl border border-border bg-surface p-3.5 lg:flex-row lg:items-center">
        <div className="min-w-0 lg:w-72 lg:flex-shrink-0">
          <Input
            data-testid="risk-search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search country, code or tag…"
            icon={<Search size={14} />}
            aria-label="Search countries"
          />
        </div>
        <div className="flex flex-1 flex-wrap items-center gap-1.5">
          <FilterPill active={selectedLevel === 'all'} onClick={() => setLevelFilter('all')} testId="risk-level-all">
            All levels <span className="tabular-nums opacity-70">{items.length}</span>
          </FilterPill>
          {levels.map(([level, count]) => (
            <FilterPill
              key={level}
              active={selectedLevel === level}
              onClick={() => setLevelFilter(level)}
              testId={`risk-level-${level.toLowerCase()}`}
            >
              <span className={clsx('h-1.5 w-1.5 rounded-full', riskLevelDot(level))} />
              {humanize(level)} <span className="tabular-nums opacity-70">{count}</span>
            </FilterPill>
          ))}
        </div>
        <div className="flex items-center gap-2 text-[11px] text-gray-500 lg:ml-auto">
          <span data-testid="risk-count" className="whitespace-nowrap">
            Showing <span className="font-semibold text-gray-300">{filtered.length}</span> of {items.length}
          </span>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={resetFilters}
              data-testid="risk-clear-filters"
              className="font-semibold text-gray-400 transition hover:text-accent"
            >
              Clear
            </button>
          )}
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyFiltered
          message="No countries match the current search and risk-level filter."
          onReset={resetFilters}
        />
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="risk-list">
          {filtered.map((country) => {
            const quakeDelta = Math.max(0, country.risk_score - country.base_risk);
            const level = (country.risk_level || 'UNKNOWN').toUpperCase();
            return (
              <article
                key={country.code}
                data-testid={`risk-country-${country.code}`}
                className="rounded-xl border border-border bg-surface p-4 transition hover:border-accent/40"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h3 className="truncate text-sm font-semibold text-gray-100" title={countryName(country.code)}>
                      {countryName(country.code)}
                    </h3>
                    <span className="text-[11px] text-gray-500">
                      <span className="font-mono">{country.code}</span>
                      {country.basis ? ` · ${humanize(country.basis)} basis` : ''}
                    </span>
                  </div>
                  <span
                    className={clsx(
                      'flex-shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-bold',
                      riskLevelTone(level),
                    )}
                  >
                    {level}
                  </span>
                </div>

                <div className="mt-3 flex items-end justify-between gap-2">
                  <div className="flex items-baseline gap-1">
                    <span className="text-2xl font-bold leading-none tabular-nums text-gray-100">
                      {country.risk_score}
                    </span>
                    <span className="text-[11px] text-gray-500">/ 100</span>
                  </div>
                  <div className="text-right text-[10px] leading-tight text-gray-500">
                    <div>Baseline {country.base_risk}</div>
                    {quakeDelta > 0.05 && (
                      <div className="text-warning">+{quakeDelta.toFixed(1)} quake component</div>
                    )}
                  </div>
                </div>

                <div
                  className="mt-2 h-2 w-full overflow-hidden rounded-full bg-elevated"
                  title={`Editorial risk score ${country.risk_score}/100 (${level})`}
                >
                  <div
                    className={clsx('h-full rounded-full transition-all', riskLevelBar(level))}
                    style={{ width: `${clamp(country.risk_score, 0, 100)}%` }}
                  />
                </div>

                {country.quake_magnitude > 0 && (
                  <p className="mt-2 text-[11px] text-gray-500">
                    Observed M4.5+ quake sum:{' '}
                    <span className="font-semibold text-warning">
                      {country.quake_magnitude.toFixed(1)}M
                    </span>
                  </p>
                )}

                {country.tags.length > 0 && (
                  <div className="mt-2.5 flex flex-wrap gap-1">
                    {country.tags.map((tag) => (
                      <span
                        key={tag}
                        className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-gray-400"
                      >
                        {humanize(tag)}
                      </span>
                    ))}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
