import { useEffect, useState, type ComponentType, type ReactNode } from 'react';
import { Box } from 'lucide-react';
import { supportsWebGL } from './three/env';
import type { SeriesScene3DProps } from './SeriesScene3D';

interface SeriesChartProps {
  spec: SeriesScene3DProps;
  /** False keeps the 2D fallback (e.g. not enough points to plot honestly). */
  hasData: boolean;
  /** Tailwind height class for the chart body. */
  heightClass?: string;
  /** Recharts (or empty-state) fallback rendered when 3D is off/unavailable. */
  children: ReactNode;
}

/**
 * SeriesChart — lazy-loads the three.js series scene (its own chunk) and
 * renders the caller's Recharts chart when WebGL is missing, the chunk fails
 * to load, or the user toggles back to the flat view. The toggle stays out of
 * the way (top-right pill) and the 3D scene pauses off-screen.
 */
export default function SeriesChart({ spec, hasData, heightClass = 'h-64', children }: SeriesChartProps) {
  const [webgl] = useState<boolean>(() => supportsWebGL());
  const [Scene, setScene] = useState<ComponentType<SeriesScene3DProps> | null>(null);
  const [failed, setFailed] = useState(false);
  const [enabled, setEnabled] = useState(true);

  useEffect(() => {
    if (!webgl) return;
    let alive = true;
    import('./SeriesScene3D')
      .then((mod) => {
        if (alive) setScene(() => mod.default);
      })
      .catch(() => {
        if (alive) setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [webgl]);

  const live = webgl && !failed && enabled && hasData;

  return (
    <div className={`relative w-full ${heightClass}`} data-series-renderer={live ? (Scene ? '3d' : 'loading') : '2d'}>
      {live ? (
        Scene ? (
          <Scene {...spec} onError={() => setFailed(true)} />
        ) : (
          <div
            className="holo-grid-bg flex h-full w-full items-center justify-center rounded-xl border border-dashed border-border/40"
            aria-hidden="true"
          >
            <div className="h-16 w-16 animate-pulse rounded-full border-2 border-dashed border-accent/30 bg-accent/[0.04]" />
          </div>
        )
      ) : (
        children
      )}

      {webgl && !failed && hasData && (
        <button
          type="button"
          className="series-chart-toggle"
          onClick={() => setEnabled((v) => !v)}
          aria-pressed={live}
          aria-label={live ? 'Switch chart to flat 2D view' : 'Switch chart to 3D view'}
          title={
            live
              ? '3D view — drag to orbit, scroll to zoom, double-click to reset. Click for the flat chart.'
              : 'Switch to the interactive 3D view'
          }
        >
          <Box size={10} aria-hidden="true" />
          {live ? '2D' : '3D'}
        </button>
      )}
    </div>
  );
}
