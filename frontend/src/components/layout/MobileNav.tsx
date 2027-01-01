import { NavLink } from 'react-router-dom';
import { LayoutDashboard, Orbit, ChartCandlestick, Video, TrendingUp, Activity, Globe2, Wallet, Bot, BrainCircuit, History, Settings } from 'lucide-react';

const items = [
  { to: '/', icon: LayoutDashboard, label: 'Home' },
  { to: '/desk', icon: Orbit, label: 'Desk' },
  { to: '/chart', icon: ChartCandlestick, label: 'Chart' },
  { to: '/mirror', icon: Video, label: 'Mirror' },
  { to: '/markets', icon: TrendingUp, label: 'Markets' },
  { to: '/signals', icon: Activity, label: 'Signals' },
  { to: '/world-news', icon: Globe2, label: 'News' },
  { to: '/execution', icon: Wallet, label: 'Exec' },
  { to: '/agents', icon: Bot, label: 'Agents' },
  { to: '/community', icon: BrainCircuit, label: 'Hive' },
  { to: '/backtest', icon: History, label: 'Backtest' },
  { to: '/settings', icon: Settings, label: 'Settings' },
];

export default function MobileNav() {
  return (
    <nav
      aria-label="Mobile bottom navigation"
      className="fixed bottom-0 left-0 right-0 z-40 flex items-stretch justify-between gap-0.5 border-t border-border/70 bg-surface px-0.5 pb-[max(0.35rem,env(safe-area-inset-bottom))] pt-1.5 sm:px-1 lg:hidden"
    >
      {items.map((item) => (
        <NavLink
          key={item.to}
          to={item.to}
          end={item.to === '/'}
          aria-label={item.to === '/community' ? 'AI Community' : item.to === '/desk' ? 'Autonomous Desk' : undefined}
          className={({ isActive }) =>
            `relative flex min-w-0 flex-1 flex-col items-center gap-0.5 rounded-lg px-0 py-1 text-[7.5px] font-medium tracking-tight transition-colors min-[380px]:text-[8px] sm:px-0.5 sm:text-[9.5px] sm:tracking-normal ${
              isActive ? 'bg-elevated text-gray-50' : 'text-gray-500 hover:text-gray-200'
            }`
          }
        >
          <item.icon size={17} aria-hidden="true" />
          <span className="max-w-full truncate leading-none">{item.label}</span>
        </NavLink>
      ))}
    </nav>
  );
}
