import { clsx } from 'clsx';

/** Animated 3D wireframe cube used as the OmniTrader brand mark. */
export default function BrandMark({ className }: { className?: string }) {
  return (
    <div className={clsx('logo-cube', className)} aria-hidden="true">
      <div className="logo-cube-inner">
        <span className="logo-cube-face logo-cube-face--front" />
        <span className="logo-cube-face logo-cube-face--back" />
        <span className="logo-cube-face logo-cube-face--right" />
        <span className="logo-cube-face logo-cube-face--left" />
        <span className="logo-cube-face logo-cube-face--top" />
        <span className="logo-cube-face logo-cube-face--bottom" />
      </div>
    </div>
  );
}
