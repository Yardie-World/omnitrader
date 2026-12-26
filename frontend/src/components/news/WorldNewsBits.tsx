import { ReactNode } from 'react';
import { clsx } from 'clsx';
import { Info, RotateCcw, WifiOff } from 'lucide-react';
import { avatarStyle, initials } from './worldNewsUtils';
import { Button } from '../ui/Button';

export function SourceAvatar({
  label,
  seed,
  size = 'md',
}: {
  label: string;
  seed?: string;
  size?: 'sm' | 'md' | 'lg';
}) {
  const style = avatarStyle(seed || label || 'source');
  const dims = {
    sm: 'h-7 w-7 text-[10px]',
    md: 'h-9 w-9 text-xs',
    lg: 'h-10 w-10 text-xs',
  }[size];
  return (
    <span
      className={clsx('flex flex-shrink-0 items-center justify-center rounded-lg border font-bold', dims)}
      style={style}
      aria-hidden="true"
    >
      {initials(label || '?')}
    </span>
  );
}

export function FilterPill({
  active,
  onClick,
  children,
  testId,
  title,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
  testId?: string;
  title?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      data-testid={testId}
      title={title}
      aria-pressed={active}
      className={clsx(
        'inline-flex flex-shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold transition',
        active
          ? 'border-accent/60 bg-accent/10 text-accent'
          : 'border-border bg-surface text-gray-400 hover:border-gray-500 hover:text-gray-200',
      )}
    >
      {children}
    </button>
  );
}

export function StaleNote({ error }: { error: string }) {
  if (!error) return null;
  return (
    <div className="flex items-start gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
      <Info size={14} className="mt-0.5 flex-shrink-0" />
      <span>{error}</span>
    </div>
  );
}

export function SectionUnavailable({
  title,
  message,
  onRetry,
}: {
  title: string;
  message: string;
  onRetry: () => void;
}) {
  return (
    <div
      className="flex flex-col items-center justify-center gap-3 rounded-xl border border-border bg-surface px-6 py-12 text-center"
      data-testid="section-unavailable"
    >
      <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-warning/10 text-warning">
        <WifiOff size={22} />
      </div>
      <div>
        <h3 className="text-sm font-semibold text-gray-100">{title}</h3>
        <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-gray-400">
          {message || 'This feed is temporarily unavailable. Please try again in a moment.'}
        </p>
      </div>
      <Button variant="secondary" size="sm" onClick={onRetry}>
        Try again
      </Button>
    </div>
  );
}

export function EmptyFiltered({ message, onReset }: { message: string; onReset: () => void }) {
  return (
    <div
      className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-border bg-surface/60 px-4 py-10 text-center"
      data-testid="filtered-empty"
    >
      <p className="text-xs text-gray-400">{message}</p>
      <Button variant="secondary" size="sm" className="inline-flex items-center gap-1.5" onClick={onReset}>
        <RotateCcw size={12} /> Clear filters
      </Button>
    </div>
  );
}
