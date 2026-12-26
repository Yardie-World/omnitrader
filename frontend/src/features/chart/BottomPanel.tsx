import type { ComponentProps } from 'react';
import { Activity, Bell, ChevronDown, ChevronUp, ListFilter, Radar, Sparkles, Target, Users } from 'lucide-react';
import { TV } from './lib/format';
import ScreenerPanel from './ScreenerPanel';
import TechnicalsPanel from './TechnicalsPanel';
import EdgePanel from './EdgePanel';
import CouncilPanel from './CouncilPanel';
import AlertsPanel from './AlertsPanel';
import TradePlanPanel from './TradePlanPanel';
import ForecastPanel from './ForecastPanel';
import type { ChartPanelState } from './types';

export type BottomTab = ChartPanelState['bottomTab'];

interface Props {
  open: boolean;
  onToggle: () => void;
  tab: BottomTab;
  onTabChange: (tab: BottomTab) => void;
  activeAlertCount: number;
  screener: ComponentProps<typeof ScreenerPanel>;
  technicals: ComponentProps<typeof TechnicalsPanel>;
  edge: ComponentProps<typeof EdgePanel>;
  council: ComponentProps<typeof CouncilPanel>;
  alerts: ComponentProps<typeof AlertsPanel>;
  plan: ComponentProps<typeof TradePlanPanel>;
  forecast: ComponentProps<typeof ForecastPanel>;
}

const TABS: { id: BottomTab; label: string; icon: React.ComponentType<{ size?: number | string }> }[] = [
  { id: 'screener', label: 'Screener', icon: ListFilter },
  { id: 'technicals', label: 'Technicals', icon: Activity },
  { id: 'edge', label: 'AI Edge', icon: Sparkles },
  { id: 'council', label: 'AI Council', icon: Users },
  { id: 'plan', label: 'Plan', icon: Target },
  { id: 'forecast', label: 'Forecast', icon: Radar },
  { id: 'alerts', label: 'Alerts', icon: Bell },
];

export default function BottomPanel({
  open, onToggle, tab, onTabChange, activeAlertCount, screener, technicals, edge, council, alerts, plan, forecast,
}: Props) {
  return (
    <div className="flex flex-shrink-0 flex-col border-t" style={{ background: TV.panel, borderColor: TV.border }}>
      <div className="flex h-9 flex-shrink-0 items-center gap-1 px-2">
        {TABS.map((t) => {
          const active = open && tab === t.id;
          const Icon = t.icon;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => {
                if (open && tab === t.id) onToggle();
                else {
                  onTabChange(t.id);
                  if (!open) onToggle();
                }
              }}
              aria-pressed={active}
              className="flex h-8 items-center gap-1.5 rounded px-2.5 text-[11px] font-semibold transition-colors"
              style={{
                background: active ? 'rgba(41, 98, 255, 0.16)' : 'transparent',
                color: active ? TV.accentText : TV.textDim,
              }}
              data-testid={`bottom-tab-${t.id}`}
            >
              <Icon size={13} />
              {t.label}
              {t.id === 'alerts' && activeAlertCount > 0 && (
                <span
                  className="rounded-full px-1.5 text-[9px] font-bold"
                  style={{ background: 'rgba(245, 158, 11, 0.22)', color: TV.warning }}
                >
                  {activeAlertCount}
                </span>
              )}
            </button>
          );
        })}
        <button
          type="button"
          onClick={onToggle}
          aria-label={open ? 'Collapse bottom panel' : 'Expand bottom panel'}
          title={open ? 'Collapse panel' : 'Expand panel'}
          className="ml-auto flex h-7 w-7 items-center justify-center rounded hover:bg-overlay/5"
          style={{ color: TV.textDim }}
        >
          {open ? <ChevronDown size={15} /> : <ChevronUp size={15} />}
        </button>
      </div>
      {open && (
        <div className="h-[172px] min-h-0 flex-shrink-0 overflow-hidden border-t" style={{ borderColor: TV.border }}>
          {tab === 'screener' && <ScreenerPanel {...screener} />}
          {tab === 'technicals' && <TechnicalsPanel {...technicals} />}
          {tab === 'edge' && <EdgePanel {...edge} />}
          {tab === 'council' && <CouncilPanel {...council} />}
          {tab === 'plan' && <TradePlanPanel {...plan} />}
          {tab === 'forecast' && <ForecastPanel {...forecast} />}
          {tab === 'alerts' && <AlertsPanel {...alerts} />}
        </div>
      )}
    </div>
  );
}
