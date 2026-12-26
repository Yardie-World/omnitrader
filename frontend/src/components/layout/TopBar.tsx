import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import toast from 'react-hot-toast';
import { clsx } from 'clsx';
import { Bell, User, Search, Menu, PanelLeftClose, PanelLeftOpen, FlaskConical, Landmark, Lock } from 'lucide-react';
import { useAuthStore } from '../../stores/authStore';
import { useAccountStore, type AccountMode } from '../../stores/accountStore';
import { normalizeSymbolInput } from '../../features/chart/SymbolSearchModal';
import ThemeToggle from './ThemeToggle';

interface TopBarProps {
  onMenuClick: () => void;
  sidebarPinned: boolean;
  onToggleSidebar: () => void;
}

export default function TopBar({ onMenuClick, sidebarPinned, onToggleSidebar }: TopBarProps) {
  const { user, logout } = useAuthStore();
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const mode = useAccountStore((s) => s.mode);
  const modeInfo = useAccountStore((s) => s.info);
  const modeLoading = useAccountStore((s) => s.loading);
  const fetchModeInfo = useAccountStore((s) => s.fetchInfo);
  const setAccountMode = useAccountStore((s) => s.setMode);
  const resetAccount = useAccountStore((s) => s.reset);

  useEffect(() => {
    if (user?.id) void fetchModeInfo();
  }, [user?.id, fetchModeInfo]);

  const realReady = !!modeInfo?.real.ready;

  const switchAccount = async (next: AccountMode) => {
    if (next === mode || modeLoading) return;
    try {
      const nextInfo = await setAccountMode(next);
      if (next === 'real') {
        if (nextInfo.real.ready) {
          toast.success('Real account active — live orders use real money and need confirmation.');
        } else {
          const n = nextInfo.real.blockers.length;
          toast(
            `Real account locked — ${n} activation step${n === 1 ? '' : 's'} remaining. Open Execution for the checklist.`,
            { duration: 6000 },
          );
        }
      } else {
        toast.success('Demo account active — simulated paper orders only.');
      }
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      toast.error(typeof detail === 'string' ? detail : 'Could not switch account mode.');
    }
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const raw = query.trim();
    if (!raw) {
      navigate('/chart');
      setQuery('');
      return;
    }
    const symbol = normalizeSymbolInput(raw);
    if (!symbol) {
      toast.error('Enter a valid symbol, e.g. AAPL, BTC/USDT, EURUSD, ^GSPC');
      return;
    }
    navigate(`/chart?symbol=${encodeURIComponent(symbol)}`);
    setQuery('');
  };

  return (
    <header className="relative z-10 flex h-14 flex-shrink-0 items-center justify-between gap-3 border-b border-border/70 bg-surface px-3 sm:px-4">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={onToggleSidebar}
          title={sidebarPinned ? 'Hide sidebar' : 'Pin sidebar open'}
          aria-label={sidebarPinned ? 'Hide sidebar' : 'Pin sidebar open'}
          aria-expanded={sidebarPinned}
          aria-controls="desktop-sidebar"
          data-testid="sidebar-toggle"
          className="hidden rounded-lg p-1.5 text-gray-300 transition hover:bg-elevated/60 hover:text-gray-100 lg:flex"
        >
          {sidebarPinned ? <PanelLeftClose size={19} /> : <PanelLeftOpen size={19} />}
        </button>
        <button
          type="button"
          onClick={onMenuClick}
          className="rounded-lg p-1.5 text-gray-300 transition hover:bg-elevated/60 hover:text-gray-100 lg:hidden"
          aria-label="Open menu"
          aria-controls="mobile-sidebar"
        >
          <Menu size={20} />
        </button>
        <form onSubmit={submit} className="group relative hidden w-72 sm:block">
          <Search
            size={15}
            aria-hidden="true"
            className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-gray-500 transition-colors group-focus-within:text-accent"
          />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search symbol — opens chart"
            aria-label="Search symbol and open chart"
            className="w-full rounded-lg border border-border/70 bg-base/60 py-1.5 pl-9 pr-10 text-sm text-gray-100 outline-none transition-colors placeholder:text-gray-500 focus:border-accent/60"
          />
          <kbd
            aria-hidden="true"
            className="pointer-events-none absolute right-2.5 top-1/2 hidden -translate-y-1/2 rounded-md border border-border/70 bg-elevated/60 px-1.5 py-0.5 font-mono text-[9px] text-gray-500 lg:block"
          >
            ↵
          </kbd>
        </form>
        <div
          role="group"
          aria-label="Trading account mode"
          data-testid="account-mode-switch"
          className="inline-flex shrink-0 items-center rounded-lg border border-border/70 bg-base/60 p-0.5"
        >
          <button
            type="button"
            onClick={() => void switchAccount('demo')}
            aria-pressed={mode === 'demo'}
            title="Demo account — built-in paper simulator (no real money)"
            className={clsx(
              'inline-flex items-center gap-1 rounded-md px-2 py-1 font-mono text-[10px] font-semibold uppercase tracking-wider transition-colors',
              mode === 'demo' ? 'bg-elevated text-gray-100' : 'text-gray-500 hover:text-gray-200',
            )}
          >
            <FlaskConical size={11} aria-hidden="true" />
            Demo
          </button>
          <button
            type="button"
            onClick={() => void switchAccount('real')}
            aria-pressed={mode === 'real'}
            title={
              realReady
                ? `Real account — live via ${modeInfo?.real.broker_label ?? 'broker'} (real money)`
                : 'Real account locked — open Execution for the activation checklist'
            }
            className={clsx(
              'inline-flex items-center gap-1 rounded-md px-2 py-1 font-mono text-[10px] font-semibold uppercase tracking-wider transition-colors',
              mode === 'real'
                ? realReady
                  ? 'bg-danger/10 text-danger'
                  : 'bg-warning/10 text-warning'
                : 'text-gray-500 hover:text-gray-200',
            )}
          >
            <Landmark size={11} aria-hidden="true" />
            Real
            {!realReady && <Lock size={9} aria-hidden="true" className={mode === 'real' ? 'text-warning' : 'text-gray-500'} />}
          </button>
        </div>
      </div>

      <div className="flex items-center gap-2 sm:gap-3">
        <ThemeToggle />
        <button
          type="button"
          onClick={() => navigate('/settings?tab=telegram')}
          className="flex items-center gap-1.5 rounded-lg border border-border/70 bg-elevated/40 px-1.5 py-1.5 text-gray-400 transition-colors hover:border-border hover:text-gray-100 sm:px-2.5"
          title="Telegram alerts, active hours & bot commands"
          aria-label="Open Telegram alert settings: active hours and bot commands"
          data-testid="topbar-telegram-alerts"
        >
          <Bell size={15} aria-hidden="true" />
          <span className="hidden text-xs font-semibold tracking-wide md:inline">Telegram Alerts</span>
        </button>
        <div className="flex items-center gap-2">
          <span className="hidden max-w-[11rem] truncate font-mono text-xs text-gray-300 md:inline" title={user?.username}>
            {user?.username}
          </span>
          <button
            type="button"
            onClick={() => {
              resetAccount();
              logout();
            }}
            title="Log out"
            aria-label={`Log out${user?.username ? ` (${user.username})` : ''}`}
            data-testid="topbar-logout"
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-300 transition-colors hover:border-border hover:text-gray-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
          >
            <User size={15} aria-hidden="true" />
          </button>
        </div>
      </div>
    </header>
  );
}
