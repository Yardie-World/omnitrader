import { ReactNode } from 'react';
import { clsx } from 'clsx';

interface CardProps {
  children: ReactNode;
  className?: string;
  title?: string;
  /** Optional element rendered at the right end of the title row. */
  right?: ReactNode;
}

export function Card({ children, className, title, right }: CardProps) {
  return (
    <div className={clsx('holo-panel p-4', className)}>
      {(title || right) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          {title && (
            <h3 className="panel-title !mb-0 text-[11px] font-semibold uppercase tracking-[0.18em] text-gray-400">
              {title}
            </h3>
          )}
          {right}
        </div>
      )}
      {children}
    </div>
  );
}
