import { ReactNode, useState } from 'react';
import { cn } from '../../lib/utils';

interface Tab {
  id: string;
  label: string;
  content: ReactNode;
}

interface TabsProps {
  tabs: Tab[];
  defaultTab?: string;
  activeTab?: string;
  onTabChange?: (id: string) => void;
  className?: string;
  /** Keep every panel mounted and hide inactive ones (preserves panel state). */
  keepMounted?: boolean;
}

export function Tabs({ tabs, defaultTab, activeTab, onTabChange, className, keepMounted = false }: TabsProps) {
  const [internalTab, setInternalTab] = useState(defaultTab || tabs[0]?.id || '');
  const currentTab = activeTab !== undefined ? activeTab : internalTab;
  const selectTab = (id: string) => {
    if (activeTab === undefined) setInternalTab(id);
    onTabChange?.(id);
  };

  return (
    <div className={cn('w-full', className)}>
      <div role="tablist" className="flex items-center gap-1 overflow-x-auto border-b border-border/70">
        {tabs.map((tab) => {
          const active = currentTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => selectTab(tab.id)}
              className={cn(
                '-mb-px whitespace-nowrap border-b-2 px-3.5 py-2 text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60',
                active
                  ? 'border-accent text-gray-50'
                  : 'border-transparent text-gray-400 hover:text-gray-200',
              )}
            >
              {tab.label}
            </button>
          );
        })}
      </div>
      {keepMounted ? (
        tabs.map((tab) => (
          <div key={tab.id} role="tabpanel" hidden={currentTab !== tab.id} className="pt-4">
            {tab.content}
          </div>
        ))
      ) : (
        <div className="pt-4">{tabs.find((t) => t.id === currentTab)?.content}</div>
      )}
    </div>
  );
}
