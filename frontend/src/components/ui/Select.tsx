import { SelectHTMLAttributes, forwardRef } from 'react';
import { clsx } from 'clsx';

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, children, ...props }, ref) => {
    return (
      <select
        ref={ref}
        className={clsx(
          'w-full cursor-pointer rounded-xl border border-border/80 bg-base/60 px-3.5 py-2 text-sm text-gray-100 outline-none transition-all duration-200 focus:border-accent/80 focus:shadow-[0_0_0_3px_rgb(var(--color-accent)/0.14),0_0_24px_-10px_rgb(var(--color-accent)/0.9)]',
          className
        )}
        {...props}
      >
        {children}
      </select>
    );
  }
);
Select.displayName = 'Select';
