import { useRef, type PointerEvent, type ReactNode } from 'react';
import { clsx } from 'clsx';

interface TiltCardProps {
  children: ReactNode;
  className?: string;
  /** Maximum rotation in degrees on each axis. */
  maxTilt?: number;
  glare?: boolean;
}

/**
 * Pointer-reactive 3D card. It only tilts for mouse pointers (touch devices get
 * a normal card) and does nothing when the user prefers reduced motion.
 */
export default function TiltCard({ children, className, maxTilt = 7, glare = true }: TiltCardProps) {
  const ref = useRef<HTMLDivElement>(null);

  const handleMove = (e: PointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== 'mouse') return;
    const el = ref.current;
    if (!el) return;
    if (typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const px = (e.clientX - rect.left) / rect.width;
    const py = (e.clientY - rect.top) / rect.height;
    el.style.setProperty('--tilt-ry', `${((px - 0.5) * maxTilt * 2).toFixed(2)}deg`);
    el.style.setProperty('--tilt-rx', `${((0.5 - py) * maxTilt * 2).toFixed(2)}deg`);
    el.style.setProperty('--tilt-mx', `${(px * 100).toFixed(1)}%`);
    el.style.setProperty('--tilt-my', `${(py * 100).toFixed(1)}%`);
    el.classList.add('is-tilting');
  };

  const handleLeave = () => {
    const el = ref.current;
    if (!el) return;
    el.style.setProperty('--tilt-rx', '0deg');
    el.style.setProperty('--tilt-ry', '0deg');
    el.classList.remove('is-tilting');
  };

  return (
    <div
      ref={ref}
      className={clsx('tilt-shell', className)}
      onPointerMove={handleMove}
      onPointerLeave={handleLeave}
      onPointerCancel={handleLeave}
    >
      {glare && <span className="tilt-glare" aria-hidden="true" />}
      {children}
    </div>
  );
}
