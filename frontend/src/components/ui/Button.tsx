import { ButtonHTMLAttributes, ReactNode } from 'react';
import { clsx } from 'clsx';
import { Spinner } from './Spinner';

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'danger' | 'ghost';
  size?: 'sm' | 'md' | 'lg';
  loading?: boolean;
  children: ReactNode;
}

export function Button({ variant = 'primary', size = 'md', loading = false, children, className, ...props }: ButtonProps) {
  const baseStyles =
    'relative inline-flex select-none items-center justify-center gap-1.5 rounded-xl font-semibold tracking-wide transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/70 focus-visible:ring-offset-2 focus-visible:ring-offset-base active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45 disabled:active:scale-100 [&>svg]:shrink-0';
  const variants = {
    primary: 'btn-glow focus-visible:ring-accent',
    secondary:
      'border border-border/80 bg-elevated/70 text-gray-200 shadow-[inset_0_1px_0_rgb(255_255_255/0.06)] hover:border-accent/50 hover:bg-elevated hover:text-gray-50 focus-visible:ring-border',
    danger: 'btn-danger-glow focus-visible:ring-danger',
    ghost: 'bg-transparent text-gray-400 hover:bg-elevated/60 hover:text-gray-100 focus-visible:ring-gray-600',
  };
  const sizes = {
    sm: 'px-3 py-1.5 text-xs',
    md: 'px-4 py-2 text-sm',
    lg: 'px-6 py-3 text-base',
  };
  return (
    <button
      className={clsx(baseStyles, variants[variant], sizes[size], className)}
      disabled={loading || props.disabled}
      {...props}
    >
      {loading ? <Spinner size="sm" className="inline" /> : null}
      {children}
    </button>
  );
}
