import { clsx } from 'clsx';

interface SpinnerProps {
  size?: 'sm' | 'md' | 'lg';
  className?: string;
}

export function Spinner({ size = 'md', className }: SpinnerProps) {
  const sizes = {
    sm: 'w-4 h-4 border-2',
    md: 'w-6 h-6 border-3',
    lg: 'w-8 h-8 border-4',
  };
  return (
    <div
      className={clsx(
        'inline-block animate-spin rounded-full border-solid border-accent border-t-transparent',
        sizes[size],
        className
      )}
    />
  );
}