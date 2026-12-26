import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bell,
  Clock,
  RefreshCw,
  Save,
  Send,
  Terminal,
  Trash2,
} from 'lucide-react';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { Input } from '../ui/Input';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import { useToast } from '../../hooks/useToast';
import { useAuthStore } from '../../stores/authStore';

interface AlertWindow {
  enabled: boolean;
  start: string;
  end: string;
}

interface AlertConfigResponse {
  symbols: string[];
  timeframes: string[];
  available_timeframes: string[];
  window?: AlertWindow;
  window_active?: boolean;
  server_time?: string;
  server_utc_offset_minutes?: number;
  bot_configured?: boolean;
  alerts_enabled?: boolean;
  bot_commands_enabled?: boolean;
  daily_summary_enabled?: boolean;
  daily_summary_hour_utc?: number;
}

const DEFAULT_WINDOW: AlertWindow = { enabled: false, start: '09:00', end: '17:00' };
const DEFAULT_TIMEFRAMES = ['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M'];

const COMMANDS: { cmd: string; desc: string }[] = [
  { cmd: '/price SYMBOL', desc: 'Live quote with change and source provenance (LIVE / DELAYED / SYNTHETIC). Example: /price AAPL' },
  { cmd: '/plan SYMBOL [tf]', desc: 'Structure trade plan: bias, entry, stop, TP1, TP2 and R:R. Default timeframe 1d.' },
  { cmd: '/analyze SYMBOL [tf,tf,...]', desc: 'Multi-timeframe confluence vote (alias /multi); default 15m,45m,1h,4h,1d.' },
  { cmd: '/summary', desc: 'Build and send the daily summary for your alert symbols now.' },
  { cmd: '/alerts', desc: 'Show alert symbols, timeframes, active hours and server time.' },
  { cmd: '/timeframes [list]', desc: 'Show or set alert timeframes. Example: /timeframes 45m,1h,4h,1d' },
  { cmd: '/window [HH:MM-HH:MM | on | off]', desc: 'Show or set the alert active-hours window (server local time).' },
  { cmd: '/help', desc: 'List all commands.' },
];

const SYMBOL_RE = /^[A-Z0-9][A-Z0-9./=\-]{0,19}$/;

const pad2 = (n: number) => String(n).padStart(2, '0');

function serverWall(nowMs: number, offsetMinutes: number): Date {
  return new Date(nowMs + offsetMinutes * 60000);
}

function serverHhmm(nowMs: number, offsetMinutes: number): string {
  const wall = serverWall(nowMs, offsetMinutes);
  return `${pad2(wall.getUTCHours())}:${pad2(wall.getUTCMinutes())}`;
}

function serverTimeLabel(nowMs: number, offsetMinutes: number): string {
  const wall = serverWall(nowMs, offsetMinutes);
  return `${pad2(wall.getUTCHours())}:${pad2(wall.getUTCMinutes())}:${pad2(wall.getUTCSeconds())}`;
}

function offsetLabel(offsetMinutes: number): string {
  const sign = offsetMinutes >= 0 ? '+' : '-';
  const abs = Math.abs(offsetMinutes);
  return `UTC${sign}${pad2(Math.floor(abs / 60))}:${pad2(abs % 60)}`;
}

function windowState(windowConfig: AlertWindow, hhmm: string): 'off' | 'active' | 'outside' {
  if (!windowConfig.enabled) return 'off';
  if (!windowConfig.start || !windowConfig.end || windowConfig.start === windowConfig.end) return 'active';
  if (windowConfig.start < windowConfig.end) {
    return hhmm >= windowConfig.start && hhmm < windowConfig.end ? 'active' : 'outside';
  }
  return hhmm >= windowConfig.start || hhmm < windowConfig.end ? 'active' : 'outside';
}

export default function TelegramAlertsSettings() {
  const toast = useToast();
  const isSuperuser = useAuthStore((state) => state.user?.is_superuser ?? false);

  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [summarizing, setSummarizing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [symbols, setSymbols] = useState<string[]>([]);
  const [timeframes, setTimeframes] = useState<string[]>(['1d']);
  const [availableTimeframes, setAvailableTimeframes] = useState<string[]>(DEFAULT_TIMEFRAMES);
  const [windowConfig, setWindowConfig] = useState<AlertWindow>(DEFAULT_WINDOW);
  const [serverOffset, setServerOffset] = useState<number>(() => -new Date().getTimezoneOffset());
  const [meta, setMeta] = useState({
    botConfigured: false,
    alertsEnabled: false,
    commandsEnabled: false,
    summaryEnabled: false,
    summaryHourUtc: 13,
  });
  const [symbolDraft, setSymbolDraft] = useState('');
  const [symbolError, setSymbolError] = useState('');
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [savedSnapshot, setSavedSnapshot] = useState('');

  const apply = useCallback((cfg: AlertConfigResponse) => {
    const cleanSymbols = Array.isArray(cfg.symbols) ? cfg.symbols : [];
    const cleanTimeframes = Array.isArray(cfg.timeframes) && cfg.timeframes.length ? cfg.timeframes : ['1d'];
    const win = cfg.window ?? DEFAULT_WINDOW;
    const cleanWindow: AlertWindow = {
      enabled: Boolean(win.enabled),
      start: win.start || '09:00',
      end: win.end || '17:00',
    };
    setSymbols(cleanSymbols);
    setTimeframes(cleanTimeframes);
    if (Array.isArray(cfg.available_timeframes) && cfg.available_timeframes.length) {
      setAvailableTimeframes(cfg.available_timeframes);
    }
    setWindowConfig(cleanWindow);
    if (typeof cfg.server_utc_offset_minutes === 'number') {
      setServerOffset(cfg.server_utc_offset_minutes);
    }
    setMeta({
      botConfigured: Boolean(cfg.bot_configured),
      alertsEnabled: Boolean(cfg.alerts_enabled),
      commandsEnabled: Boolean(cfg.bot_commands_enabled),
      summaryEnabled: Boolean(cfg.daily_summary_enabled),
      summaryHourUtc: typeof cfg.daily_summary_hour_utc === 'number' ? cfg.daily_summary_hour_utc : 13,
    });
    setSavedSnapshot(JSON.stringify({ symbols: cleanSymbols, timeframes: cleanTimeframes, window: cleanWindow }));
    setLoaded(true);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await apiHelpers.getAlertConfig();
      apply(res.data as AlertConfigResponse);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setLoading(false);
    }
  }, [apply]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const dirty = useMemo(
    () => savedSnapshot !== '' && JSON.stringify({ symbols, timeframes, window: windowConfig }) !== savedSnapshot,
    [symbols, timeframes, windowConfig, savedSnapshot],
  );

  const currentHhmm = serverHhmm(nowMs, serverOffset);
  const activeState = windowState(windowConfig, currentHhmm);

  const toggleTimeframe = (tf: string) => {
    if (!isSuperuser) return;
    setTimeframes((prev) => {
      if (prev.includes(tf)) {
        if (prev.length === 1) {
          toast.info('Keep at least one alert timeframe.');
          return prev;
        }
        return prev.filter((item) => item !== tf);
      }
      return availableTimeframes.filter((item) => prev.includes(item) || item === tf);
    });
  };

  const addSymbol = () => {
    if (!isSuperuser) return;
    const sym = symbolDraft.trim().toUpperCase();
    if (!SYMBOL_RE.test(sym)) {
      setSymbolError('Enter a valid symbol, e.g. AAPL, BTC/USDT, EURUSD, XAUUSD.');
      return;
    }
    if (symbols.includes(sym)) {
      setSymbolError(`${sym} is already in the alert list.`);
      return;
    }
    if (symbols.length >= 40) {
      setSymbolError('Maximum 40 alert symbols.');
      return;
    }
    setSymbols((prev) => [...prev, sym]);
    setSymbolDraft('');
    setSymbolError('');
  };

  const removeSymbol = (sym: string) => {
    if (!isSuperuser) return;
    setSymbols((prev) => prev.filter((item) => item !== sym));
  };

  const save = async () => {
    if (!isSuperuser) {
      toast.error('Only admin accounts can change the shared Telegram alert settings.');
      return;
    }
    if (timeframes.length === 0) {
      toast.error('Keep at least one alert timeframe.');
      return;
    }
    if (windowConfig.enabled && (!windowConfig.start || !windowConfig.end)) {
      toast.error('Choose both a From and To time for the active window.');
      return;
    }
    setSaving(true);
    try {
      await apiHelpers.updateAlertConfig(symbols, timeframes, windowConfig);
      const res = await apiHelpers.getAlertConfig();
      apply(res.data as AlertConfigResponse);
      setNowMs(Date.now());
      toast.success('Telegram alert settings saved — active immediately (no restart needed).');
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setSaving(false);
    }
  };

  const sendTest = async () => {
    setTesting(true);
    try {
      await apiHelpers.sendTelegramTest();
      toast.success('Test message sent to Telegram.');
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setTesting(false);
    }
  };

  const sendSummary = async () => {
    setSummarizing(true);
    try {
      await apiHelpers.sendTelegramSummary();
      toast.success('Summary built and sent to Telegram.');
    } catch (err) {
      toast.error(errorDetail(err));
    } finally {
      setSummarizing(false);
    }
  };

  if (loading && !loaded) {
    return (
      <Card>
        <div className="flex items-center gap-2 text-sm text-gray-400">
          <RefreshCw size={14} className="animate-spin" /> Loading Telegram alert settings...
        </div>
      </Card>
    );
  }

  if (error && !loaded) {
    return (
      <Card>
        <p className="text-sm text-danger">{error}</p>
        <Button className="mt-3" variant="secondary" onClick={() => void load()}>
          <RefreshCw size={14} className="mr-1.5 inline" /> Retry
        </Button>
      </Card>
    );
  }

  const badges: { label: string; variant: 'success' | 'warning' | 'neutral' | 'info' }[] = [
    meta.botConfigured
      ? { label: 'Telegram bot configured', variant: 'success' }
      : { label: 'Telegram bot not configured', variant: 'warning' },
    {
      label: meta.alertsEnabled && meta.botConfigured ? 'Level alerts: on' : 'Level alerts: off',
      variant: meta.alertsEnabled && meta.botConfigured ? 'success' : 'neutral',
    },
    {
      label: meta.commandsEnabled && meta.botConfigured ? 'Bot commands: on' : 'Bot commands: off',
      variant: meta.commandsEnabled && meta.botConfigured ? 'success' : 'neutral',
    },
    {
      label: meta.summaryEnabled
        ? `Daily summary: on at ${pad2(meta.summaryHourUtc)}:00 UTC`
        : 'Daily summary: off',
      variant: meta.summaryEnabled ? 'info' : 'neutral',
    },
  ];

  const stateLabel =
    activeState === 'active' ? 'Active now' : activeState === 'off' ? '24/7 (window off)' : 'Outside active hours';
  const stateVariant: 'success' | 'warning' | 'neutral' =
    activeState === 'active' ? 'success' : activeState === 'off' ? 'neutral' : 'warning';

  return (
    <div className="space-y-4" data-testid="telegram-alerts-settings">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl space-y-1">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-200">
              <Bell size={16} className="text-accent" /> Telegram alerts &amp; active hours
            </h2>
            <p className="text-xs leading-relaxed text-gray-400">
              Control exactly when OmniTrader may message you on Telegram. The level watcher checks the
              structure plan on your selected timeframes and sends an alert when price crosses Entry, Stop,
              TP1 or TP2 — but only inside the active-hours window below. Outside the window prices are
              still tracked (so no stale cross fires later) and nothing is sent. This page and the
              bell icon in the top bar are the quickest way here.
            </p>
            {!isSuperuser && (
              <p className="rounded-lg border border-warning/30 bg-warning/5 px-3 py-2 text-xs leading-relaxed text-warning">
                These alert settings are shared with the admin&apos;s Telegram bot. Your account can view
                them read-only; ask an admin to change symbols, timeframes or the active-hours window.
              </p>
            )}
            <div className="flex flex-wrap gap-2 pt-1">
              {badges.map((badge) => (
                <Badge key={badge.label} variant={badge.variant}>{badge.label}</Badge>
              ))}
            </div>
          </div>
          <Button size="sm" variant="secondary" onClick={() => void load()} loading={loading}>
            <RefreshCw size={13} className="mr-1 inline" /> Refresh
          </Button>
        </div>
      </Card>

      {/* Active hours: the control the user needs to press to limit alerts to a time range */}
      <Card className="border-accent/50">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-2xl">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-gray-100">
              <Clock size={15} className="text-accent" /> Active hours — only send alerts in this time range
            </h3>
            <p className="mt-1 text-xs leading-relaxed text-gray-400">
              Times use the server&apos;s local clock ({offsetLabel(serverOffset)}), shown live on the right.
              If To is earlier than From the window wraps past midnight (e.g. 22:00–06:00); From equal to To
              means all day. Bot commands always answer, even outside the window.
            </p>
          </div>
          <div className="flex items-center gap-2 rounded-lg border border-border bg-base px-3 py-2">
            <Clock size={14} className="text-accent" />
            <div>
              <div className="text-[10px] uppercase tracking-wide text-gray-500">Server time now</div>
              <div className="text-sm font-semibold tabular-nums text-gray-100">
                {serverTimeLabel(nowMs, serverOffset)}{' '}
                <span className="text-[10px] font-normal text-gray-500">{offsetLabel(serverOffset)}</span>
              </div>
            </div>
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-end gap-4">
          <label htmlFor="alert-window-enabled" className="flex cursor-pointer items-center gap-2 pb-2 text-sm text-gray-200">
            <input
              id="alert-window-enabled"
              data-testid="alert-window-enabled"
              type="checkbox"
              checked={windowConfig.enabled}
              disabled={!isSuperuser}
              onChange={(e) => setWindowConfig((prev) => ({ ...prev, enabled: e.target.checked }))}
              className="h-4 w-4 accent-accent disabled:opacity-50"
            />
            Only send alerts between these times
          </label>
          <div>
            <label htmlFor="alert-window-start" className="mb-1 block text-xs text-gray-400">From</label>
            <input
              id="alert-window-start"
              data-testid="alert-window-start"
              type="time"
              value={windowConfig.start}
              disabled={!isSuperuser || !windowConfig.enabled}
              onChange={(e) => setWindowConfig((prev) => ({ ...prev, start: e.target.value }))}
              className="rounded-lg border border-border bg-base px-3 py-2 text-sm tabular-nums text-gray-100 outline-none focus:border-accent disabled:opacity-50"
            />
          </div>
          <span className="pb-2 text-gray-500">to</span>
          <div>
            <label htmlFor="alert-window-end" className="mb-1 block text-xs text-gray-400">To</label>
            <input
              id="alert-window-end"
              data-testid="alert-window-end"
              type="time"
              value={windowConfig.end}
              disabled={!isSuperuser || !windowConfig.enabled}
              onChange={(e) => setWindowConfig((prev) => ({ ...prev, end: e.target.value }))}
              className="rounded-lg border border-border bg-base px-3 py-2 text-sm tabular-nums text-gray-100 outline-none focus:border-accent disabled:opacity-50"
            />
          </div>
          <span data-testid="alert-window-status" className="pb-1">
            <Badge variant={stateVariant}>{stateLabel}</Badge>
          </span>
        </div>

        <p className="mt-2 text-xs text-gray-400" data-testid="alert-window-hint">
          {windowConfig.enabled && activeState === 'active'
            ? `Alerts can be sent now. They pause at ${windowConfig.end} server time.`
            : windowConfig.enabled && activeState === 'outside'
              ? `Alerts are paused now. They resume at ${windowConfig.start} server time.`
              : 'Active hours are off — alerts can be sent any time (24/7).'}
        </p>

        <div className="mt-4 flex flex-wrap items-center gap-3">
          <Button
            data-testid="alert-window-save"
            onClick={() => void save()}
            loading={saving}
            disabled={!isSuperuser}
            title={isSuperuser ? undefined : 'Admin only — alert settings are shared'}
          >
            <Save size={14} className="mr-1.5 inline" /> Save alert settings
          </Button>
          {dirty && isSuperuser && <span className="text-xs font-semibold text-warning">Unsaved changes</span>}
          <span className="text-xs text-gray-500">
            {isSuperuser
              ? "Saves the active window, timeframes and symbols together — applied on the watcher's next check."
              : 'Read-only for your account — only admins can save changes to the shared bot.'}
          </span>
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Alert timeframes">
          <p className="mb-3 text-xs leading-relaxed text-gray-400">
            Each selected timeframe is checked against its own structure plan (Entry / Stop / TP1 / TP2).
            The same chips also appear in the chart&apos;s Plan tab.
          </p>
          <div className="flex flex-wrap gap-1.5">
            {availableTimeframes.map((tf) => {
              const on = timeframes.includes(tf);
              return (
                <button
                  key={tf}
                  type="button"
                  data-testid={`settings-alert-tf-${tf}`}
                  aria-pressed={on}
                  disabled={!isSuperuser}
                  onClick={() => toggleTimeframe(tf)}
                  className={`rounded-lg border px-2.5 py-1 text-xs font-semibold tabular-nums transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
                    on
                      ? 'border-accent bg-accent/10 text-accent'
                      : 'border-border text-gray-400 hover:text-gray-200'
                  }`}
                >
                  {tf}
                </button>
              );
            })}
          </div>
          <p className="mt-3 text-xs text-gray-500">
            Active: <span className="font-semibold text-gray-300">{timeframes.join(', ') || 'none'}</span>
          </p>
        </Card>

        <Card title="Alert symbols">
          <p className="mb-3 text-xs leading-relaxed text-gray-400">
            Kept in sync with the chart watchlist (adding a market there starts alerts for it). You can
            also add or remove symbols here; maximum 40.
          </p>
          <div className="flex flex-wrap gap-1.5">
            {symbols.length === 0 ? (
              <span className="text-xs text-gray-500">No alert symbols yet — add one below or from the chart watchlist.</span>
            ) : (
              symbols.map((sym) => (
                <span
                  key={sym}
                  className="flex items-center gap-1 rounded-lg border border-border bg-base px-2 py-1 text-xs font-semibold text-gray-200"
                >
                  {sym}
                  <button
                    type="button"
                    aria-label={`Remove ${sym}`}
                    title={isSuperuser ? `Remove ${sym}` : 'Admin only'}
                    disabled={!isSuperuser}
                    onClick={() => removeSymbol(sym)}
                    className="text-gray-500 hover:text-danger disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <Trash2 size={11} />
                  </button>
                </span>
              ))
            )}
          </div>
          <div className="mt-3 flex max-w-md items-start gap-2">
            <Input
              value={symbolDraft}
              onChange={(e) => {
                setSymbolDraft(e.target.value);
                if (symbolError) setSymbolError('');
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  addSymbol();
                }
              }}
              placeholder="Add symbol, e.g. GOLD or EURUSD"
              data-testid="alert-symbol-input"
              disabled={!isSuperuser}
            />
            <Button
              type="button"
              variant="secondary"
              onClick={addSymbol}
              disabled={!isSuperuser}
              data-testid="alert-symbol-add"
            >
              Add
            </Button>
          </div>
          {symbolError && <p className="mt-1 text-xs text-danger">{symbolError}</p>}
        </Card>
      </div>

      <Card title="Telegram delivery">
        <p className="mb-3 text-xs leading-relaxed text-gray-400">
          Test the bot connection or send the daily summary immediately. The summary uses the saved alert
          symbols, so press <strong>Save alert settings</strong> first if you just changed them.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            onClick={() => void sendTest()}
            loading={testing}
            disabled={!isSuperuser}
            data-testid="telegram-test-btn"
          >
            <Send size={14} className="mr-1.5 inline" /> Send test message
          </Button>
          <Button
            variant="secondary"
            onClick={() => void sendSummary()}
            loading={summarizing}
            disabled={!isSuperuser}
            data-testid="telegram-summary-btn"
          >
            <Send size={14} className="mr-1.5 inline" />
            {summarizing ? 'Building & sending summary (can take 1–2 min)...' : 'Send summary now'}
          </Button>
        </div>
        {!isSuperuser && (
          <p className="mt-2 text-xs text-gray-500">
            Changing the shared alert settings, sending test messages and sending summaries are restricted
            to admin accounts.
          </p>
        )}
        <p className="mt-2 text-xs text-gray-500">
          If delivery fails, open your bot in Telegram and press Start, then confirm the bot token and chat
          id under Settings → Data &amp; Brokers → Notifications. Secrets are never shown here.
        </p>
      </Card>

      <Card title="Telegram bot commands">
        <p className="mb-3 text-xs leading-relaxed text-gray-400">
          Type these commands in your Telegram chat with the bot. Only the configured chat id is answered;
          other chats are ignored. Analysis is structure-based confluence — not a prediction and never a
          guaranteed win rate.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-border text-[10px] uppercase tracking-wide text-gray-500">
                <th className="py-1.5 pr-3">Command</th>
                <th className="py-1.5">What it returns</th>
              </tr>
            </thead>
            <tbody>
              {COMMANDS.map((entry) => (
                <tr key={entry.cmd} className="border-b border-border/60 last:border-0">
                  <td className="whitespace-nowrap py-1.5 pr-3 font-mono text-[11px] text-accent">{entry.cmd}</td>
                  <td className="py-1.5 text-gray-300">{entry.desc}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 flex items-start gap-1.5 text-xs text-gray-500">
          <Terminal size={13} className="mt-0.5 flex-shrink-0 text-accent" />
          Examples: <code>/plan AAPL 1h</code> · <code>/analyze BTC/USDT 15m,1h,4h,1d</code> ·{' '}
          <code>/window 09:30-16:00</code> · <code>/summary</code>
        </p>
      </Card>
    </div>
  );
}
