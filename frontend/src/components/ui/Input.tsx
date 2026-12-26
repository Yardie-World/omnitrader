import { InputHTMLAttributes, ReactNode, forwardRef } from 'react';
import { clsx } from 'clsx';

interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  icon?: ReactNode;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ className, label, icon, ...props }, ref) => {
    return (
      <div className="w-full">
        {label && (
          <label className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
            {label}
          </label>
        )}
        <div className="relative">
          {icon && (
            <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-gray-500">
              {icon}
            </span>
          )}
          <input
            ref={ref}
            className={clsx(
              'w-full rounded-xl border border-border/80 bg-base/60 px-3.5 py-2 text-sm text-gray-100 shadow-[inset_0_1px_2px_rgba(0,0,0,0.22)] outline-none transition-all duration-200 placeholder:text-gray-500 focus:border-accent/80 focus:bg-base/80 focus:shadow-[0_0_0_3px_rgb(var(--color-accent)/0.14),0_0_24px_-10px_rgb(var(--color-accent)/0.9)]',
              icon && 'pl-9',
              className
            )}
            {...props}
          />
        </div>
      </div>
    );
  }
);
Input.displayName = 'Input';
