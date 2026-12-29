import type { CSSProperties } from 'react';
import type { MonthlyReturnRow } from '../../types/backtest';

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

function cellStyle(value: number | null): CSSProperties {
  if (value === null || !Number.isFinite(value)) {
    return { backgroundColor: 'rgb(var(--color-border) / 0.22)' };
  }
  const intensity = Math.min(Math.abs(value) / 10, 1);
  const alpha = 0.07 + intensity * 0.45;
  return {
    backgroundColor:
      value >= 0 ? `rgb(var(--color-accent) / ${alpha})` : `rgb(var(--color-danger) / ${alpha})`,
  };
}

function fmtMonth(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '·';
  return `${value > 0 ? '+' : ''}${value.toFixed(1)}`;
}

function fmtTotal(value: number): string {
  if (!Number.isFinite(value)) return '—';
  return `${value > 0 ? '+' : ''}${value.toFixed(1)}%`;
}

/** Year × month return heatmap (percent, net of modelled costs). */
export default function MonthlyReturnsHeatmap({ rows }: { rows: MonthlyReturnRow[] }) {
  return (
    <div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] border-separate border-spacing-1 text-xs font-mono">
          <caption className="sr-only">Monthly strategy returns in percent by calendar year</caption>
          <thead>
            <tr className="text-[10px] uppercase tracking-[0.12em] text-gray-500">
              <th scope="col" className="px-1.5 pb-1 text-left font-medium">
                Year
              </th>
              {MONTHS.map((m) => (
                <th key={m} scope="col" className="px-1 pb-1 text-center font-medium">
                  {m}
                </th>
              ))}
              <th scope="col" className="px-1.5 pb-1 text-right font-medium">
                Year
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const months = Array.from({ length: 12 }, (_, i) => row.months?.[i] ?? null);
              return (
                <tr key={row.year}>
                  <th scope="row" className="px-1.5 py-1 text-left font-medium text-gray-300">
                    {row.year}
                  </th>
                  {months.map((value, i) => (
                    <td
                      key={i}
                      style={cellStyle(value)}
                      title={`${MONTHS[i]} ${row.year}: ${value === null ? 'no data' : `${value.toFixed(2)}%`}`}
                      className="rounded-md px-1 py-1.5 text-center tabular-nums text-gray-100"
                    >
                      {fmtMonth(value)}
                    </td>
                  ))}
                  <td
                    className={`whitespace-nowrap px-1.5 py-1 text-right font-semibold tabular-nums ${
                      row.total_pct >= 0 ? 'text-accent' : 'text-danger'
                    }`}
                  >
                    {fmtTotal(row.total_pct)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[10px] text-gray-500">
        <span>Monthly returns in % (compounded within each month)</span>
        <span className="flex items-center gap-2 font-mono">
          <span>Loss</span>
          <span
            className="inline-block h-2 w-24 rounded-full"
            style={{
              background:
                'linear-gradient(to right, rgb(var(--color-danger) / 0.55), rgb(var(--color-border) / 0.25), rgb(var(--color-accent) / 0.55))',
            }}
            aria-hidden="true"
          />
          <span>Gain</span>
        </span>
      </div>
    </div>
  );
}
