import { ReactNode } from 'react';
import { ShieldCheck, Activity, Globe2 } from 'lucide-react';
import ThemeToggle from './ThemeToggle';
import BrandMark from '../fx/BrandMark';

interface AuthShellProps {
  title: string;
  subtitle: string;
  children: ReactNode;
  footer: ReactNode;
}

/** Shared split-screen frame for the login and registration pages. */
export default function AuthShell({ title, subtitle, children, footer }: AuthShellProps) {
  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-base p-4 text-gray-100">
      <div className="app-bg" aria-hidden="true" />
      <ThemeToggle className="absolute right-4 top-4 z-20" />

      <div className="relative z-10 grid w-full max-w-4xl items-center gap-10 lg:grid-cols-2">
        <div className="hidden flex-col items-start gap-5 lg:flex">
          <div className="flex items-center gap-2.5">
            <BrandMark />
            <span className="font-display text-lg font-semibold tracking-tight text-gray-50">OmniTrader AI</span>
          </div>
          <div className="space-y-2.5">
            <span className="eyebrow">Trading terminal</span>
            <h2 className="font-display text-3xl font-semibold leading-[1.15] tracking-tight text-gray-50">
              Multi-asset data, AI-assisted research and paper trading in one workspace.
            </h2>
            <p className="max-w-md text-sm leading-relaxed text-gray-400">
              Live quotes across crypto, forex, metals, energy, indices and stocks, with a paper trading desk and
              optional demo or live brokerage execution.
            </p>
          </div>
          <div className="flex flex-wrap gap-2 border-t border-border/60 pt-4">
            <span className="holo-chip">
              <ShieldCheck size={12} className="text-gray-400" aria-hidden="true" /> Paper guardrails
            </span>
            <span className="holo-chip">
              <Activity size={12} className="text-gray-400" aria-hidden="true" /> Multi-asset feeds
            </span>
            <span className="holo-chip">
              <Globe2 size={12} className="text-gray-400" aria-hidden="true" /> World news
            </span>
          </div>
        </div>

        <div className="holo-panel mx-auto w-full max-w-md p-7 md:p-8">
          <div className="mb-6 flex items-center gap-2.5 lg:hidden">
            <BrandMark />
            <span className="font-display text-base font-semibold tracking-tight text-gray-50">OmniTrader AI</span>
          </div>
          <h1 className="font-display text-xl font-semibold tracking-tight text-gray-50">{title}</h1>
          <p className="mb-6 mt-1 text-sm text-gray-400">{subtitle}</p>
          {children}
          <div className="mt-5 text-center text-sm text-gray-400">{footer}</div>
        </div>
      </div>
    </div>
  );
}
