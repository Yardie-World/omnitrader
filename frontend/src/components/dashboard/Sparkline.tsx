import { useId } from 'react';

interface SparklineProps {
  data: number[];
  className?: string;
  tone?: 'up' | 'down' | 'neutral';
}

const TONES: Record<string, { line: string; stop: string }> = {
  up: { line: 'rgb(var(--color-accent))', stop: 'rgb(var(--color-accent))' },
  down: { line: 'rgb(var(--color-danger))', stop: 'rgb(var(--color-danger))' },
  neutral: { line: 'rgb(var(--color-info))', stop: 'rgb(var(--color-info))' },
};

export default function Sparkline({ data, className = '', tone = 'up' }: SparklineProps) {
  const rawId = useId();
  const gradId = `spark-${rawId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const clean = (data || []).filter((v) => typeof v === 'number' && Number.isFinite(v));
  if (clean.length < 2) return null;

  const max = Math.max(...clean);
  const min = Math.min(...clean);
  const range = max - min || 1;
  const W = 100;
  const H = 32;
  const pts = clean.map((v, i) => ({
    x: (i / (clean.length - 1)) * W,
    y: H - 3 - ((v - min) / range) * (H - 6),
  }));
  const line = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' ');
  const area = `${line} L${W},${H} L0,${H} Z`;
  const last = pts[pts.length - 1];
  const palette = TONES[tone] ?? TONES.up;

  return (
    <div className={className}>
      <svg
        width="100%"
        height="100%"
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        role="img"
        aria-label="Trend sparkline"
      >
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" style={{ stopColor: palette.stop, stopOpacity: 0.38 }} />
            <stop offset="100%" style={{ stopColor: palette.stop, stopOpacity: 0 }} />
          </linearGradient>
        </defs>
        <path d={area} fill={`url(#${gradId})`} stroke="none" />
        <path
          d={line}
          fill="none"
          style={{ stroke: palette.line, filter: 'drop-shadow(0 0 4px rgb(var(--color-accent) / 0.55))' }}
          strokeWidth="1.6"
          vectorEffect="non-scaling-stroke"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx={last.x} cy={last.y} r="2" style={{ fill: palette.line }} vectorEffect="non-scaling-stroke" />
      </svg>
    </div>
  );
}
