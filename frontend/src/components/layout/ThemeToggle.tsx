import { Moon, Sun } from 'lucide-react';
import { useThemeStore } from '../../stores/themeStore';

interface ThemeToggleProps {
  className?: string;
}

/** Compact sun/moon switch: light mode shows the moon (click for dark), dark shows the sun. */
export default function ThemeToggle({ className = '' }: ThemeToggleProps) {
  const theme = useThemeStore((s) => s.theme);
  const toggleTheme = useThemeStore((s) => s.toggleTheme);
  const isDark = theme === 'dark';
  const label = isDark ? 'Switch to light mode' : 'Switch to dark mode';

  return (
    <button
      type="button"
      onClick={toggleTheme}
      role="switch"
      aria-checked={!isDark}
      aria-label={label}
      title={label}
      className={`flex h-8 w-8 items-center justify-center rounded-xl border border-border/70 bg-elevated/50 text-gray-300 backdrop-blur transition-all hover:border-accent/50 hover:text-accent hover:shadow-[0_0_18px_-6px_rgb(var(--color-accent)/0.8)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${className}`}
    >
      {isDark ? <Sun size={16} /> : <Moon size={16} />}
    </button>
  );
}
