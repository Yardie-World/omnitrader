import { useCallback, useEffect, useState } from 'react';
import { AlertTriangle, Loader2, RefreshCw, Server, ShieldCheck } from 'lucide-react';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { Modal } from '../ui/Modal';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import { useToast } from '../../hooks/useToast';

interface SystemStatus {
  supervised: boolean;
  api_pid: number;
  supervisor_pid: number | null;
  self_restart_available: boolean;
  restart_in_flight: boolean;
  restart_rate_limit_seconds: number;
  restart_retry_after_seconds: number;
  last_restart_requested_at: string | null;
  version: string;
  environment: string;
  paper_only: {
    broker: string;
    paper_only: boolean;
    live_trading_enabled: boolean;
    execution_dry_run: boolean;
    require_live_confirm: boolean;
    live_trading_ack_blank: boolean;
  };
  restart_delay_seconds: number;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

export default function SystemSettings() {
  const toast = useToast();
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [restarting, setRestarting] = useState(false);

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    setError(null);
    try {
      const response = await apiHelpers.getSystemStatus();
      setStatus(response.data as SystemStatus);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      if (!quiet) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const confirmRestart = async () => {
    if (!status) return;
    const oldPid = status.api_pid;
    setRestarting(true);
    setConfirmOpen(false);
    try {
      await apiHelpers.restartSystem();
      toast.success('Restart scheduled — waiting for the supervisor to respawn the API…');
    } catch (err) {
      setRestarting(false);
      toast.error(errorDetail(err));
      return;
    }

    const deadline = Date.now() + 90_000;
    let sawNewPid = false;
    while (Date.now() < deadline) {
      await sleep(1500);
      try {
        await apiHelpers.health();
        const response = await apiHelpers.getSystemStatus();
        const next = response.data as SystemStatus;
        setStatus(next);
        if (next.api_pid !== oldPid) {
          sawNewPid = true;
          break;
        }
      } catch {
        // Expected while the API process is exiting / being respawned.
      }
    }
    setRestarting(false);
    if (sawNewPid) {
      toast.success('API restarted without UAC — new process is healthy.');
      void load(true);
    } else {
      setError('The API did not come back within 90s. Check logs\\api.log.');
      toast.error('API did not come back in time. Check logs\\api.log.');
    }
  };

  if (loading && !status) {
    return (
      <Card>
        <div className="flex items-center gap-2 text-sm text-gray-400">
          <Loader2 size={16} className="animate-spin" /> Loading system status…
        </div>
      </Card>
    );
  }

  if (error && !status) {
    return (
      <Card title="System">
        <p className="text-sm text-danger">{error}</p>
        <Button className="mt-3" variant="secondary" onClick={() => void load()}>
          <RefreshCw size={14} className="mr-1.5 inline" /> Retry
        </Button>
      </Card>
    );
  }

  const paper = status?.paper_only;

  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl space-y-1">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-gray-200">
              <Server size={16} className="text-accent" /> System &amp; UAC-free restart
            </h2>
            <p className="text-xs leading-relaxed text-gray-400">
              Production runs under an always-on supervisor (scheduled task). When the supervisor
              flag is present, a restart exits this API process and the supervisor respawns it a few
              seconds later — no Stop-ScheduledTask and no UAC prompt. The optional{' '}
              <code>scripts\restart_api.ps1</code> uses this endpoint automatically when{' '}
              <code>OMNITRADER_ADMIN_PASSWORD</code> is set.
            </p>
          </div>
          <Button size="sm" variant="secondary" onClick={() => void load()} loading={loading}>
            <RefreshCw size={13} className="mr-1 inline" /> Refresh
          </Button>
        </div>

        {error && <p className="mt-3 text-xs text-danger">{error}</p>}

        {status && (
          <div className="mt-4 space-y-3">
            <div className="grid gap-2 sm:grid-cols-2">
              <div className="rounded-lg border border-border bg-base p-3">
                <div className="text-[11px] uppercase tracking-wide text-gray-500">Supervisor</div>
                <div className="mt-1 flex flex-wrap items-center gap-2">
                  <Badge variant={status.supervised ? 'success' : 'warning'}>
                    {status.supervised ? 'Supervised' : 'Not supervised'}
                  </Badge>
                  {status.supervised && (
                    <span className="text-xs text-gray-400">
                      supervisor PID <span className="font-mono text-gray-200">{status.supervisor_pid ?? 'unknown'}</span>
                    </span>
                  )}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-base p-3">
                <div className="text-[11px] uppercase tracking-wide text-gray-500">API process</div>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-gray-400">
                  <span>
                    PID <span className="font-mono text-gray-200">{status.api_pid}</span>
                  </span>
                  <span>v{status.version}</span>
                  <Badge>{status.environment}</Badge>
                  {restarting && <Badge variant="info">Restarting…</Badge>}
                </div>
              </div>
            </div>

            {!status.self_restart_available && (
              <div className="flex items-start gap-2 rounded-lg border border-warning/30 bg-warning/5 p-3 text-xs leading-relaxed text-warning">
                <AlertTriangle size={15} className="mt-0.5 flex-shrink-0" />
                <span>
                  This API process was not launched by the patched supervisor, so UAC-free self-restart
                  is unavailable right now. Run one elevated scheduled-task restart to load the new
                  supervisor; after that the button below works without UAC.
                </span>
              </div>
            )}

            {paper && (
              <div className="rounded-lg border border-border bg-base p-3">
                <div className="flex items-center gap-2 text-xs font-semibold text-gray-200">
                  <ShieldCheck size={14} className="text-accent" /> Safety locks
                </div>
                <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
                  <Badge variant={paper.paper_only ? 'success' : 'danger'}>
                    paper_only: {String(paper.paper_only)}
                  </Badge>
                  <Badge variant={paper.live_trading_enabled ? 'danger' : 'success'}>
                    live_trading_enabled: {String(paper.live_trading_enabled)}
                  </Badge>
                  <Badge variant={paper.execution_dry_run ? 'success' : 'warning'}>
                    execution_dry_run: {String(paper.execution_dry_run)}
                  </Badge>
                  <Badge variant={paper.require_live_confirm ? 'success' : 'warning'}>
                    require_live_confirm: {String(paper.require_live_confirm)}
                  </Badge>
                  <Badge variant={paper.live_trading_ack_blank ? 'success' : 'warning'}>
                    live ACK blank: {String(paper.live_trading_ack_blank)}
                  </Badge>
                  <Badge>broker: {paper.broker}</Badge>
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
              <Button
                size="sm"
                variant="secondary"
                disabled={!status.self_restart_available || restarting}
                loading={restarting}
                onClick={() => setConfirmOpen(true)}
                title={
                  status.self_restart_available
                    ? 'Ask the supervisor to respawn the API process'
                    : 'Only available when the API runs under the supervisor'
                }
              >
                <RefreshCw size={13} className="mr-1 inline" /> Restart API (no UAC)
              </Button>
              {status.last_restart_requested_at && (
                <span className="text-[11px] text-gray-500">
                  Last requested: {new Date(status.last_restart_requested_at).toLocaleString()}
                </span>
              )}
              {status.restart_retry_after_seconds > 0 && (
                <span className="text-[11px] text-warning">
                  Rate limit: wait {status.restart_retry_after_seconds}s
                </span>
              )}
            </div>
          </div>
        )}
      </Card>

      <Modal isOpen={confirmOpen} onClose={() => (restarting ? undefined : setConfirmOpen(false))} title="Restart API?">
        <div className="space-y-3 text-sm text-gray-300">
          <p>
            The API process (PID <span className="font-mono">{status?.api_pid}</span>) exits and the
            supervisor respawns it after about {status?.restart_delay_seconds ?? 1}s. Requests in
            flight may fail; the app reconnects automatically. Paper-only safety locks are reloaded
            from the same environment.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setConfirmOpen(false)}>
              Cancel
            </Button>
            <Button onClick={() => void confirmRestart()}>Confirm restart</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
