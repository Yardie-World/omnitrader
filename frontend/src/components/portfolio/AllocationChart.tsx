import { useEffect, useState, type ComponentType } from 'react';
import { PieChart as PieIcon } from 'lucide-react';
import { Card } from '../ui/Card';
import { PieChart, Pie, Cell, Tooltip, ResponsiveContainer } from 'recharts';
import { supportsWebGL } from '../fx/three/env';
import type { AllocationDonut3DProps } from './AllocationDonut3D';

interface AllocationChartProps {
  data: Array<{ name: string; value: number }>;
}

const COLORS = ['#00e5aa', '#38bdf8', '#a78bfa', '#ffbe46', '#ff4d6d', '#22d3ee', '#f472b6'];

const fmtMoney = (v: number) =>
  v.toLocaleString(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 2 });

export default function AllocationChart({ data = [] }: AllocationChartProps) {
  const clean = data.filter((d) => Number.isFinite(d.value) && d.value > 0);
  const total = clean.reduce((sum, d) => sum + d.value, 0);
  const slices = clean.map((d, i) => ({ ...d, color: COLORS[i % COLORS.length] }));

  const [webgl] = useState<boolean>(() => supportsWebGL());
  const [Donut3D, setDonut3D] = useState<ComponentType<AllocationDonut3DProps> | null>(null);
  const [failed, setFailed] = useState(false);
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [pinnedIdx, setPinnedIdx] = useState<number | null>(null);
  const activeIdx = hoverIdx ?? pinnedIdx;

  useEffect(() => {
    setHoverIdx(null);
    setPinnedIdx(null);
  }, [slices.length]);

  useEffect(() => {
    if (!webgl) return;
    let alive = true;
    import('./AllocationDonut3D')
      .then((mod) => {
        if (alive) setDonut3D(() => mod.default);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [webgl]);

  const use3D = webgl && !failed && slices.length > 0;

  return (
    <Card title="Asset Allocation" right={<PieIcon size={15} className="text-accent" aria-hidden="true" />}>
      {slices.length === 0 ? (
        <div className="holo-grid-bg flex h-64 flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border/70 text-sm text-gray-400">
          <PieIcon size={22} className="text-gray-500" aria-hidden="true" />
          No allocated capital yet.
        </div>
      ) : (
        <div className="flex flex-col items-center gap-4 sm:flex-row">
          <div className="flex shrink-0 flex-col items-center">
            <div className="relative h-60 w-60">
              {use3D ? (
                <div className="absolute inset-0 overflow-hidden rounded-2xl">
                  {Donut3D ? (
                    <Donut3D
                      data={slices}
                      activeIndex={activeIdx}
                      onHoverIndex={setHoverIdx}
                      onError={() => setFailed(true)}
                    />
                  ) : (
                    <div className="flex h-full w-full items-center justify-center" aria-hidden="true">
                      <div className="h-40 w-40 animate-pulse rounded-full border-2 border-dashed border-accent/30 bg-accent/[0.04]" />
                    </div>
                  )}
                </div>
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={slices}
                      cx="50%"
                      cy="50%"
                      innerRadius={68}
                      outerRadius={92}
                      paddingAngle={3}
                      cornerRadius={6}
                      stroke="none"
                      dataKey="value"
                    >
                      {slices.map((_, index) => (
                        <Cell key={index} fill={COLORS[index % COLORS.length]} />
                      ))}
                    </Pie>
                    <Tooltip
                      formatter={(value: any) => fmtMoney(Number(value))}
                      contentStyle={{
                        background: 'rgb(var(--color-elevated) / 0.95)',
                        border: '1px solid rgb(var(--color-border))',
                        color: 'rgb(var(--gray-100))',
                        borderRadius: '12px',
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 12,
                      }}
                    />
                  </PieChart>
                </ResponsiveContainer>
              )}
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
                <div
                  className={
                    use3D
                      ? 'rounded-2xl border border-border/50 bg-base/60 px-2.5 py-1.5 text-center shadow-lg backdrop-blur-md'
                      : 'text-center'
                  }
                >
                  <span className="block font-mono text-[9px] uppercase tracking-[0.18em] text-gray-500">Allocated</span>
                  <span className="mt-0.5 block font-mono text-lg font-bold text-gray-50">{fmtMoney(total)}</span>
                  <span className="mt-0.5 block font-mono text-[10px] text-gray-500">{slices.length} assets</span>
                </div>
              </div>
            </div>
            {use3D && Donut3D && (
              <div className="mt-1 font-mono text-[8.5px] uppercase tracking-wider text-gray-500">
                3D · drag to rotate · hover a slice
              </div>
            )}
          </div>
          <div className="w-full min-w-0 flex-1 space-y-1 self-stretch">
            {slices.map((d, i) => {
              const pct = total > 0 ? (d.value / total) * 100 : 0;
              const active = activeIdx === i;
              return (
                <button
                  key={d.name}
                  type="button"
                  onMouseEnter={() => setHoverIdx(i)}
                  onMouseLeave={() => setHoverIdx((prev) => (prev === i ? null : prev))}
                  onFocus={() => setHoverIdx(i)}
                  onBlur={() => setHoverIdx((prev) => (prev === i ? null : prev))}
                  onClick={() => setPinnedIdx((prev) => (prev === i ? null : i))}
                  aria-pressed={pinnedIdx === i}
                  title="Hover to highlight the slice — click to pin it"
                  className={`flex w-full items-center gap-2.5 rounded-lg px-1.5 py-1.5 text-left text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                    active ? 'bg-accent/[0.08] ring-1 ring-inset ring-accent/30' : 'hover:bg-elevated/40'
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className="h-2.5 w-2.5 shrink-0 rounded-sm"
                    style={{ background: d.color, boxShadow: `0 0 10px ${d.color}80` }}
                  />
                  <span className="w-20 truncate font-mono font-semibold text-gray-100">{d.name}</span>
                  <div className="progress-track flex-1">
                    <div
                      className="h-full rounded-full transition-[width] duration-300"
                      style={{ width: `${pct.toFixed(1)}%`, background: d.color, boxShadow: active ? `0 0 12px ${d.color}` : undefined }}
                    />
                  </div>
                  <span className="w-12 text-right font-mono text-gray-300">{pct.toFixed(1)}%</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </Card>
  );
}
