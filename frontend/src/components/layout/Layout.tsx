import { ReactNode, useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import Sidebar from './Sidebar';
import TopBar from './TopBar';
import MobileNav from './MobileNav';
import { useAccountStore } from '../../stores/accountStore';

interface Props {
  children: ReactNode;
}

const SIDEBAR_COLLAPSED_KEY = 'omnitrader-sidebar-collapsed';

/**
 * The navigation rail is hidden by default. It opens automatically when the
 * pointer touches the left edge of the window, and can be pinned open/closed
 * manually from the top-bar toggle or the pin button inside the rail.
 * Legacy value '0' (explicitly pinned open) is honoured.
 */
function readSidebarPinned(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === '0';
  } catch {
    return false;
  }
}

export default function Layout({ children }: Props) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarPinned, setSidebarPinned] = useState(readSidebarPinned);
  const [sidebarHover, setSidebarHover] = useState(false);
  const location = useLocation();
  // The chart terminal is a full-bleed workspace (own toolbars/panels, no page padding).
  const fullBleed = location.pathname.startsWith('/chart');
  const accountMode = useAccountStore((s) => s.mode);
  const accountInfo = useAccountStore((s) => s.info);
  const realReady = !!accountInfo?.real.ready;

  useEffect(() => {
    // No-op placeholder to keep location-driven scroll reset behaviour predictable.
    const main = document.getElementById('main-content');
    if (main) main.scrollTop = 0;
  }, [location.pathname]);

  // Navigating closes a temporary hover-opened rail.
  useEffect(() => {
    setSidebarHover(false);
  }, [location.pathname]);

  const updateSidebarPinned = (pinned: boolean) => {
    setSidebarPinned(pinned);
    try {
      localStorage.setItem(SIDEBAR_COLLAPSED_KEY, pinned ? '0' : '1');
    } catch {
      /* storage unavailable */
    }
  };

  const floating = !sidebarPinned && sidebarHover;

  return (
    <div className="relative flex h-screen w-screen overflow-hidden bg-base font-sans text-gray-100">
      <div className="app-bg" aria-hidden="true" />
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[100] focus:rounded-lg focus:bg-accent focus:px-3 focus:py-2 focus:text-sm focus:font-semibold focus:text-white"
      >
        Skip to main content
      </a>

      {/* Auto-open trigger: a thin strip on the left edge (desktop only). */}
      {!sidebarPinned && !sidebarHover && (
        <div
          aria-hidden="true"
          data-testid="sidebar-reveal"
          className="group absolute inset-y-0 left-0 z-30 hidden w-1.5 cursor-e-resize lg:block"
          onMouseEnter={() => setSidebarHover(true)}
        >
          <span className="absolute left-0 top-1/2 h-14 w-[3px] -translate-y-1/2 rounded-r bg-border transition-colors group-hover:bg-accent" />
        </div>
      )}

      <Sidebar
        isOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        desktopCollapsed={!sidebarPinned && !sidebarHover}
        floating={floating}
        onDesktopCollapse={() => {
          if (floating) {
            updateSidebarPinned(true);
            setSidebarHover(false);
          } else {
            updateSidebarPinned(false);
          }
        }}
        onDesktopHoverEnd={() => {
          if (!sidebarPinned) setSidebarHover(false);
        }}
      />
      <div className="relative z-10 flex min-w-0 flex-1 flex-col overflow-hidden">
        <TopBar
          onMenuClick={() => setSidebarOpen(!sidebarOpen)}
          sidebarPinned={sidebarPinned}
          onToggleSidebar={() => {
            if (sidebarPinned) {
              updateSidebarPinned(false);
            } else {
              updateSidebarPinned(true);
              setSidebarHover(false);
            }
          }}
        />
        {accountMode === 'real' && (
          <div
            role="status"
            aria-live="polite"
            data-testid="account-mode-banner"
            className={`flex flex-shrink-0 flex-wrap items-center justify-center gap-x-2 gap-y-0.5 border-b px-3 py-1.5 text-center font-mono text-[10px] uppercase tracking-[0.1em] ${
              realReady
                ? 'border-danger/30 bg-danger/10 text-danger'
                : 'border-warning/30 bg-warning/10 text-warning'
            }`}
          >
            {realReady ? (
              <span>
                Real account active — orders route to {accountInfo?.real.broker_label ?? 'your live broker'} and use real
                money.
              </span>
            ) : (
              <span>Real account selected but locked — no live orders can be placed until activation is complete.</span>
            )}
            <Link to="/execution" className="underline decoration-dotted underline-offset-2 hover:opacity-80">
              Open Execution
            </Link>
          </div>
        )}
        {fullBleed ? (
          <main
            id="main-content"
            tabIndex={-1}
            className="flex-1 min-h-0 overflow-hidden p-0 pb-14 outline-none lg:pb-0"
          >
            {children}
          </main>
        ) : (
          <main
            id="main-content"
            tabIndex={-1}
            className="flex-1 overflow-y-auto scroll-smooth p-4 pb-24 outline-none md:p-6 md:pb-24 lg:pb-6"
          >
            {children}
          </main>
        )}
        <MobileNav />
      </div>
    </div>
  );
}
