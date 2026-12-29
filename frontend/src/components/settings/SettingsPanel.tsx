import { useSearchParams } from 'react-router-dom';
import { Tabs } from '../ui/Tabs';
import ProfileSettings from './ProfileSettings';
import APISettings from './APISettings';
import ConnectionsSettings from './ConnectionsSettings';
import SystemSettings from './SystemSettings';
import AgentSettings from './AgentSettings';
import TelegramAlertsSettings from './TelegramAlertsSettings';
import LiveDataSettings from './LiveDataSettings';
import { useAuthStore } from '../../stores/authStore';

export default function SettingsPanel() {
  const user = useAuthStore((state) => state.user);
  const [searchParams, setSearchParams] = useSearchParams();
  const tabs = [
    // Prominent first tab (and default): the active-hours window the alert
    // watcher obeys lives here, alongside bot commands and a test button.
    { id: 'telegram', label: 'Telegram Alerts', content: <TelegramAlertsSettings /> },
    { id: 'live', label: 'Live Data', content: <LiveDataSettings /> },
    { id: 'profile', label: 'Profile', content: <ProfileSettings /> },
    { id: 'api', label: 'AI Agent Integrations', content: <APISettings /> },
    // Credential management writes provider/broker secrets to .env and is
    // restricted to superusers on the backend; hide the tab for other users.
    ...(user?.is_superuser
      ? [
          { id: 'connections', label: 'Data & Brokers', content: <ConnectionsSettings /> },
          { id: 'system', label: 'System', content: <SystemSettings /> },
        ]
      : []),
    { id: 'agents', label: 'Agents', content: <AgentSettings /> },
  ];
  const requested = searchParams.get('tab') ?? '';
  const activeTab = tabs.some((tab) => tab.id === requested) ? requested : 'telegram';

  const changeTab = (id: string) => {
    const next = new URLSearchParams(searchParams);
    if (id === 'telegram') next.delete('tab');
    else next.set('tab', id);
    setSearchParams(next, { replace: true });
  };

  return <Tabs tabs={tabs} activeTab={activeTab} onTabChange={changeTab} />;
}
