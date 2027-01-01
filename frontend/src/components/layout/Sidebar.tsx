import { NavLink } from 'react-router-dom';
import {
  LayoutDashboard,
  Orbit,
  ChartCandlestick,
  Video,
  TrendingUp,
  Activity,
  Bot,
  BrainCircuit,
  History,
  MessageSquare,
  Globe2,
  PieChart,
  Wallet,
  Settings,
  X,
  PanelLeftClose,
  Pin,
  type LucideIcon,
} from 'lucide-react';
import BrandMark from '../fx/BrandMark';

type NavItem = {
  to: string;
  icon: LucideIcon;
  label: string;
};

const items: NavItem[] = [
  { to: '/', icon: LayoutDashboard, label: 'Dashboard' },
  { to: '/desk', icon: Orbit, label: 'Autonomous Desk' },
  { to: '/chart', icon: ChartCandlestick, label: 'Chart Terminal' },
  { to: '/mirror', icon: Video, label: 'Extension Live Mirror' },
  { to: '/markets', icon: TrendingUp, label: 'Markets' },
  { to: '/signals', icon: Activity, label: 'Signals' },
  { to: '/execution', icon: Wallet, label: 'Execution' },
  { to: '/agents', icon: Bot, label: 'Agents' },
  { to: '/community', icon: BrainCircuit, label: 'AI Community' },
  { to: '/backtest', icon: History, label: 'Backtest' },
  { to: '/sentiment', icon: MessageSquare, label: 'Sentiment' },
  { to: '/world-news', icon: Globe2, label: 'World News' },
  { to: '/portfolio', icon: PieChart, label: 'Portfolio' },
  { to: '/settings', icon: Settings, label: 'Settings' },
];

interface SidebarProps {
  isOpen: boolean;
  onClose: () => void;
  desktopCollapsed: boolean;
  onDesktopCollapse: () => void;
  /** True while the sidebar is auto-opened on hover (not pinned into the layout). */
  floating?: boolean;
  onDesktopHoverEnd?: () => void;
}

export default function Sidebar({
  isOpen,
  onClose,
  desktopCollapsed,
  onDesktopCollapse,
  floating = false,
  onDesktopHoverEnd,
}: SidebarProps) {
  return (
    <>
      {!desktopCollapsed && (
        <aside
          id="desktop-sidebar"
          aria-label="Primary navigation rail"
          data-floating={floating ? 'true' : 'false'}
          onMouseLeave={floating ? onDesktopHoverEnd : undefined}
          className={`${
            floating ? 'absolute inset-y-0 left-0 z-50 shadow-2xl' : 'relative z-10'
          } hidden w-[60px] flex-shrink-0 flex-col items-center gap-2 border-r border-border/70 bg-surface py-3 lg:flex`}
        >
          <div
            className="mb-1 flex h-9 w-9 items-center justify-center rounded-lg border border-border/70 bg-elevated/50"
            title="OmniTrader AI"
          >
            <BrandMark />
          </div>
          <nav aria-label="Primary" className="flex flex-col items-center gap-0.5">
            {items.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === '/'}
                aria-label={item.label}
                className={({ isActive }) =>
                  `group relative flex h-10 w-10 items-center justify-center rounded-lg transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 ${
                    isActive ? 'bg-elevated text-gray-50' : 'text-gray-500 hover:bg-elevated/60 hover:text-gray-200'
                  }`
                }
              >
                {({ isActive }) => (
                  <>
                    {isActive && (
                      <span
                        aria-hidden="true"
                        className="absolute -left-[10px] top-1/2 h-5 w-[2px] -translate-y-1/2 rounded-r bg-accent"
                      />
                    )}
                    <item.icon size={18} aria-hidden="true" />
                    <span className="pointer-events-none absolute left-[48px] z-50 whitespace-nowrap rounded-md border border-border/80 bg-surface px-2 py-1 text-[11px] font-medium text-gray-200 opacity-0 shadow-lg transition-opacity duration-100 group-hover:opacity-100">
                      {item.label}
                    </span>
                  </>
                )}
              </NavLink>
            ))}
          </nav>
          <button
            type="button"
            onClick={onDesktopCollapse}
            title={floating ? 'Pin sidebar open' : 'Hide sidebar'}
            aria-label={floating ? 'Pin sidebar open' : 'Hide sidebar'}
            data-testid={floating ? 'sidebar-pin' : 'sidebar-hide'}
            className="mt-auto flex h-10 w-10 items-center justify-center rounded-lg text-gray-500 transition-colors hover:bg-elevated/60 hover:text-gray-200"
          >
            {floating ? <Pin size={16} aria-hidden="true" /> : <PanelLeftClose size={17} aria-hidden="true" />}
          </button>
        </aside>
      )}

      {isOpen && (
        <div className="fixed inset-0 z-50 bg-black/60 lg:hidden" onClick={onClose} aria-hidden="true" />
      )}

      <aside
        id="mobile-sidebar"
        aria-label="Mobile navigation"
        aria-hidden={!isOpen}
        className={`fixed left-0 top-0 z-50 h-full w-64 border-r border-border/70 bg-surface transition-transform duration-200 lg:hidden ${
          isOpen ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <div className="flex items-center justify-between border-b border-border/70 px-4 py-3.5">
          <div className="flex items-center gap-2.5">
            <BrandMark />
            <span className="font-display text-[15px] font-semibold tracking-tight text-gray-50">OmniTrader AI</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-gray-400 hover:bg-elevated/60 hover:text-gray-100"
            aria-label="Close menu"
            title="Close menu"
          >
            <X size={19} aria-hidden="true" />
          </button>
        </div>
        <nav className="space-y-0.5 p-2.5" aria-label="Mobile primary">
          {items.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === '/'}
              onClick={onClose}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors ${
                  isActive ? 'bg-elevated text-gray-50' : 'text-gray-400 hover:bg-elevated/60 hover:text-gray-100'
                }`
              }
            >
              <item.icon size={17} aria-hidden="true" />
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>
      </aside>
    </>
  );
}
