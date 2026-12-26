import { useEffect, useState, type ComponentType } from 'react';
import { clsx } from 'clsx';
import { supportsWebGL } from './three/env';

interface MarketCore3DProps {
  /** Decorative orbit labels (asset classes / modes) — no fabricated numbers. */
  labels?: string[];
  className?: string;
}

interface WebGLProps {
  labels?: string[];
  className?: string;
  onError?: () => void;
}

/**
 * Pure CSS 3D gyroscope/atom visual (the no-WebGL fallback). Decorative only
 * (aria-hidden) and animation is disabled under prefers-reduced-motion.
 */
function MarketCoreFallback({ labels = ['EQUITIES', 'FX', 'CRYPTO', 'MACRO'], className }: MarketCore3DProps) {
  return (
    <div className={clsx('core-stage', className)} aria-hidden="true">
      <div className="core-halo" />
      <div className="core-rotor">
        <div className="core-ring core-ring--a">
          <span className="core-dot" />
        </div>
        <div className="core-ring core-ring--b">
          <span className="core-dot" />
        </div>
        <div className="core-ring core-ring--c">
          <span className="core-dot" />
        </div>
      </div>
      <div className="core-orb" />
      {labels.slice(0, 4).map((label, i) => (
        <span key={`${label}-${i}`} className={`core-label core-label--${i + 1}`}>
          {label}
        </span>
      ))}
    </div>
  );
}

/**
 * Photorealistic WebGL market core (lazy-loaded three.js chunk), falling back
 * to the CSS gyroscope when WebGL is unavailable or the 3D scene fails.
 */
export default function MarketCore3D({ labels = ['EQUITIES', 'FX', 'CRYPTO', 'MACRO'], className }: MarketCore3DProps) {
  const [Scene, setScene] = useState<ComponentType<WebGLProps> | null>(null);
  const [failed, setFailed] = useState(false);
  const [webgl] = useState<boolean>(() => supportsWebGL());

  useEffect(() => {
    let alive = true;
    if (!webgl) return;
    import('./MarketCoreWebGL')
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

  if (Scene && !failed) {
    return <Scene labels={labels} className={className} onError={() => setFailed(true)} />;
  }
  return <MarketCoreFallback labels={labels} className={className} />;
}
