import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Clock,
  Crosshair,
  Layers3,
  Lock,
  ReceiptText,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Wallet,
  XCircle,
} from 'lucide-react';
import { apiHelpers } from '../../lib/api';
import { errorDetail } from '../../hooks/useLLMProviders';
import { Card } from '../ui/Card';
import { Button } from '../ui/Button';
import { Input } from '../ui/Input';
import { Select } from '../ui/Select';
import { Badge } from '../ui/Badge';
import TiltCard from '../fx/TiltCard';
import toast from 'react-hot-toast';
import AccountModePanel from './AccountModePanel';
import AlgoTradingCard from './AlgoTradingCard';
import TcaCard from './TcaCard';
import { useAccountStore, type AccountMode } from '../../stores/accountStore';
import {
  ORDER_TYPE_LABELS,
  type AlgoListResponse,
  type ExecutionOrderRow,
  type ExecutionOrderType,
  type ExecutionSafety,
  type TcaResponse,
} from '../../types/execution';

interface Account {
  broker: string;
  broker_label?: string | null;
  mode?: string;
  cash: number | null;
  equity: number | null;
  buying_power: number | null;
  currency: string;
  connected?: boolean;
  locked?: boolean;
  simulated?: boolean;
  reasons?: string[];
}

type AssetClass = 'stock' | 'crypto' | 'forex' | 'commodity' | 'prediction';

const ASSET_CLASSES: Array<{ value: AssetClass; label: string; placeholder: string }> = [
  { value: 'stock', label: 'Stock / ETF', placeholder: 'AAPL' },
  { value: 'crypto', label: 'Crypto', placeholder: 'BTC/USDT' },
  { value: 'forex', label: 'Forex', placeholder: 'EURUSD' },
  { value: 'commodity', label: 'Commodity', placeholder: 'XAUUSD' },
  { value: 'prediction', label: 'Prediction market', placeholder: 'EVENT-ID' },
];

// Mirrors the backend OrderBody pattern so obviously bad input never leaves the browser.
const SYMBOL_RE = /^[A-Z0-9][A-Z0-9./=\-]{0,19}$/;

const CANCELABLE_STATUSES = new Set([
  'pending',
  'submitted',
  'open',
  'accepted',
  'new',
  'partially_filled',
]);

const FALLBACK_ORDER_TYPES: ExecutionOrderType[] = ['market', 'limit'];
const ALL_ORDER_TYPES: ExecutionOrderType[] = ['market', 'limit', 'stop', 'stop_limit', 'trailing_stop'];
const DEMO_AUTO_REFRESH_MS = 15_000;

function fmtMoney(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: 2 })
    : '—';
}

function fmtQty(value: unknown, digits: number): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: digits })
    : '—';
}

function statusVariant(status: string): 'success' | 'danger' | 'neutral' {
  if (status === 'filled') return 'success';
  if (status === 'rejected' || status === 'canceled') return 'danger';
  return 'neutral';
}

/** Compact trigger description for the orders table's Type / trigger column. */
function triggerSummary(order: ExecutionOrderRow): string {
  const parts: string[] = [];
  if (typeof order.trail_percent === 'number' && Number.isFinite(order.trail_percent)) {
    parts.push(`trail ${fmtQty(order.trail_percent, 2)}%`);
    if (typeof order.stop_trigger === 'number' && Number.isFinite(order.stop_trigger)) {
      parts.push(`level ${fmtQty(order.stop_trigger, 6)}`);
    }
  } else {
    if (typeof order.stop_price === 'number' && Number.isFinite(order.stop_price)) {
      parts.push(`stop ${fmtQty(order.stop_price, 6)}`);
    }
    if (typeof order.limit_price === 'number' && Number.isFinite(order.limit_price)) {
      parts.push(`limit ${fmtQty(order.limit_price, 6)}`);
    }
  }
  return parts.length > 0 ? parts.join(' · ') : '—';
}

export default function ExecutionPanel() {
  const [account, setAccount] = useState<Account | null>(null);
  const [positions, setPositions] = useState<any[]>([]);
  const [orders, setOrders] = useState<ExecutionOrderRow[]>([]);
  const [safety, setSafety] = useState<ExecutionSafety | null>(null);
  const [algosData, setAlgosData] = useState<AlgoListResponse | null>(null);
  const [tcaData, setTcaData] = useState<TcaResponse | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const [symbol, setSymbol] = useState('AAPL');
  const [assetClass, setAssetClass] = useState<AssetClass>('stock');
  const [quantityInput, setQuantityInput] = useState('1');
  const [side, setSide] = useState<'buy' | 'sell'>('buy');
  const [orderType, setOrderType] = useState<ExecutionOrderType>('market');
  const [limitPriceInput, setLimitPriceInput] = useState('');
  const [stopPriceInput, setStopPriceInput] = useState('');
  const [trailPercentInput, setTrailPercentInput] = useState('');
  const [busy, setBusy] = useState<'preview' | 'submit' | null>(null);
  const [preview, setPreview] = useState<any>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [confirmLive, setConfirmLive] = useState(false);
  const [cancelingId, setCancelingId] = useState<string | null>(null);
  const [switchingMode, setSwitchingMode] = useState(false);
  // Guards against an older account/positions response overwriting a newer one
  // (e.g. a slow Demo response landing after the user switched to Real).
  const refreshSeq = useRef(0);
  const mountedRef = useRef(true);

  const mode = useAccountStore((s) => s.mode);
  const modeInfo = useAccountStore((s) => s.info);
  const fetchModeInfo = useAccountStore((s) => s.fetchInfo);
  const setAccountMode = useAccountStore((s) => s.setMode);
  const realReady = !!modeInfo?.real.ready;
  const realLocked = mode === 'real' && !realReady;
  const realActive = mode === 'real' && realReady;
  const accountLocked = realLocked || !!account?.locked;
  const demoActive = mode === 'demo' && !accountLocked;

  const quantity = Number(quantityInput);
  const cleanSymbol = symbol.trim().toUpperCase();
  const symbolValid = SYMBOL_RE.test(cleanSymbol);
  const quantityValid = Number.isFinite(quantity) && quantity > 0;
  const activeClass = ASSET_CLASSES.find((c) => c.value === assetClass) ?? ASSET_CLASSES[0];

  // Demo allows paper-simulated advanced order types; Real is limited to the
  // basic live order types. Fall back to market/limit until /safety responds.
  const paperOrderTypes = safety?.order_types?.paper;
  const liveOrderTypes = safety?.order_types?.live;
  const allowedOrderTypes = useMemo<ExecutionOrderType[]>(() => {
    const serverList = mode === 'real' ? liveOrderTypes : paperOrderTypes;
    if (Array.isArray(serverList)) {
      const filtered = serverList.filter((item): item is ExecutionOrderType =>
        (ALL_ORDER_TYPES as string[]).includes(item),
      );
      if (filtered.length > 0) return filtered;
    }
    return FALLBACK_ORDER_TYPES;
  }, [mode, paperOrderTypes, liveOrderTypes]);

  const needsLimit = orderType === 'limit' || orderType === 'stop_limit';
  const needsStop = orderType === 'stop' || orderType === 'stop_limit';
  const needsTrail = orderType === 'trailing_stop';

  const parsedLimit = Number(limitPriceInput.trim());
  const limitPriceValid =
    !needsLimit || (limitPriceInput.trim() !== '' && Number.isFinite(parsedLimit) && parsedLimit > 0);
  const parsedStop = Number(stopPriceInput.trim());
  const stopPriceValid =
    !needsStop || (stopPriceInput.trim() !== '' && Number.isFinite(parsedStop) && parsedStop > 0);
  const parsedTrail = Number(trailPercentInput.trim());
  const trailPercentValid =
    !needsTrail ||
    (trailPercentInput.trim() !== '' && Number.isFinite(parsedTrail) && parsedTrail > 0 && parsedTrail <= 50);

  const orderParamsError =
    needsLimit && !limitPriceValid
      ? 'Limit price must be greater than 0.'
      : needsStop && !stopPriceValid
        ? 'Stop price must be greater than 0.'
        : needsTrail && !trailPercentValid
          ? 'Trail percent must be greater than 0 and at most 50.'
          : null;
  const inputsValid = symbolValid && quantityValid && orderParamsError === null;

  const buildOrderExtras = (): {
    order_type: ExecutionOrderType;
    limit_price?: number;
    stop_price?: number;
    trail_percent?: number;
  } => {
    const extras: {
      order_type: ExecutionOrderType;
      limit_price?: number;
      stop_price?: number;
      trail_percent?: number;
    } = { order_type: orderType };
    if (needsLimit) extras.limit_price = parsedLimit;
    if (needsStop) extras.stop_price = parsedStop;
    if (needsTrail) extras.trail_percent = parsedTrail;
    return extras;
  };

  const refresh = useCallback(async (manual = false) => {
    const seq = ++refreshSeq.current;
    if (manual) setRefreshing(true);
    try {
      // Algos and TCA are auxiliary: a failure there must not blank the
      // account/ticket state or wipe previously loaded figures (.catch -> null).
      const [acct, pos, ords, saf, algosRes, tcaRes] = await Promise.all([
        apiHelpers.executionAccount(),
        apiHelpers.executionPositions(),
        apiHelpers.listOrders(),
        apiHelpers.executionSafety(),
        apiHelpers.listAlgos().catch(() => null),
        apiHelpers.executionTca(200).catch(() => null),
      ]);
      if (!mountedRef.current || seq !== refreshSeq.current) return;
      setAccount(acct.data);
      setPositions(Array.isArray(pos.data) ? pos.data : []);
      setOrders(Array.isArray(ords.data) ? (ords.data as ExecutionOrderRow[]) : []);
      setSafety(saf.data);
      if (algosRes) setAlgosData(algosRes.data as AlgoListResponse);
      if (tcaRes) setTcaData(tcaRes.data as TcaResponse);
      setLoadError(null);
    } catch (err) {
      if (!mountedRef.current || seq !== refreshSeq.current) return;
      const detail = errorDetail(err) || 'Failed to load execution state';
      setLoadError(detail);
      if (manual) toast.error(detail);
    } finally {
      if (mountedRef.current && seq === refreshSeq.current) {
        setLoaded(true);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh, mode]);

  useEffect(() => {
    void fetchModeInfo();
  }, [fetchModeInfo]);

  // A confirmation, preview and algo/TCA snapshot belong to one account mode only.
  useEffect(() => {
    setConfirmLive(false);
    setPreview(null);
    setPreviewError(null);
    setAlgosData(null);
    setTcaData(null);
  }, [mode]);

  // If the selected order type is not valid for the active account mode
  // (e.g. switching Demo -> Real while a trailing stop is selected), reset it.
  useEffect(() => {
    if (!allowedOrderTypes.includes(orderType)) setOrderType('market');
  }, [allowedOrderTypes, orderType]);

  // Paper state changes without user action (resting orders trigger, algo
  // slices execute, simulated fills age), so poll every 15s on Demo while the
  // tab is visible. Real accounts and hidden tabs are never auto-polled.
  useEffect(() => {
    if (mode !== 'demo') return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh();
    }, DEMO_AUTO_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [mode, refresh]);

  const switchAccount = async (next: AccountMode) => {
    if (next === mode || switchingMode) return;
    setSwitchingMode(true);
    setConfirmLive(false);
    setPreview(null);
    setPreviewError(null);
    try {
      const nextInfo = await setAccountMode(next);
      if (next === 'demo') {
        toast.success('Demo account active — simulated paper fills only.');
      } else if (nextInfo.real.ready) {
        toast.success('Real account active — live orders use real money and need confirmation.');
      } else {
        const n = nextInfo.real.blockers.length;
        toast(`Real account locked — ${n} activation step${n === 1 ? '' : 's'} remaining.`, { duration: 6000 });
      }
    } catch (err) {
      toast.error(errorDetail(err) || 'Could not switch account mode');
    } finally {
      setSwitchingMode(false);
    }
  };

  // A preview only describes the exact order it was computed for. Any edit to
  // the form (including order type and trigger prices) invalidates it so a
  // stale "WOULD PASS" can never be read as approval for a different order.
  useEffect(() => {
    setPreview(null);
    setPreviewError(null);
  }, [
    cleanSymbol,
    side,
    quantityInput,
    assetClass,
    orderType,
    limitPriceInput,
    stopPriceInput,
    trailPercentInput,
  ]);

  const changeAssetClass = (next: AssetClass) => {
    const previousDefault = ASSET_CLASSES.find((c) => c.value === assetClass)?.placeholder;
    const nextDefault = ASSET_CLASSES.find((c) => c.value === next)?.placeholder ?? '';
    setAssetClass(next);
    // Only swap the symbol when it is still the previous class's example.
    if (!symbol.trim() || symbol.trim().toUpperCase() === previousDefault) {
      setSymbol(nextDefault);
    }
  };

  const runPreview = async () => {
    if (realLocked) {
      toast.error('Real account locked — finish the activation checklist first.');
      return;
    }
    if (!symbolValid) {
      toast.error('Enter a valid symbol, e.g. AAPL, BTC/USDT or EURUSD.');
      return;
    }
    if (!quantityValid) {
      toast.error('Quantity must be a positive number.');
      return;
    }
    if (orderParamsError) {
      toast.error(orderParamsError);
      return;
    }
    setBusy('preview');
    setPreviewError(null);
    try {
      const res = await apiHelpers.previewOrder({
        symbol: cleanSymbol,
        side,
        quantity,
        asset_class: assetClass,
        ...buildOrderExtras(),
      });
      setPreview(res.data);
    } catch (err) {
      setPreview(null);
      const detail = errorDetail(err) || 'Preview failed';
      setPreviewError(detail);
      toast.error(detail);
    } finally {
      setBusy(null);
    }
  };

  const submit = async () => {
    if (realLocked) {
      toast.error('Real account locked — no real-money orders can be placed until activation is complete.');
      return;
    }
    if (!symbolValid) {
      toast.error('Enter a valid symbol, e.g. AAPL, BTC/USDT or EURUSD.');
      return;
    }
    if (!quantityValid) {
      toast.error('Quantity must be a positive number.');
      return;
    }
    if (orderParamsError) {
      toast.error(orderParamsError);
      return;
    }
    if (safety?.kill_switch) {
      toast.error('Kill switch is active — no orders allowed.');
      return;
    }
    if (realActive && !confirmLive) {
      toast.error('This is a LIVE account. Tick the confirmation box first.');
      return;
    }
    setBusy('submit');
    try {
      const res = await apiHelpers.placeOrder({
        symbol: cleanSymbol,
        side,
        quantity,
        asset_class: assetClass,
        ...buildOrderExtras(),
        confirm: realActive ? confirmLive : false,
        client_order_id: `ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      });
      toast.success(
        `${side.toUpperCase()} ${quantity} ${cleanSymbol} (${ORDER_TYPE_LABELS[orderType] ?? orderType}) → ${
          res.data.status
        }${realActive ? ' (LIVE)' : ' (demo)'}`,
      );
      setPreview(null);
      setPreviewError(null);
      setConfirmLive(false);
      await refresh();
      void fetchModeInfo();
    } catch (err) {
      toast.error(errorDetail(err) || 'Order rejected');
    } finally {
      setBusy(null);
    }
  };

  const cancel = async (orderId: string) => {
    setCancelingId(orderId);
    try {
      const res = await apiHelpers.cancelOrder(orderId);
      if (res.data?.canceled) {
        toast.success('Order canceled');
      } else {
        toast.error('The broker did not cancel this order (it may already be filled or closed).');
      }
      await refresh();
    } catch (err) {
      toast.error(errorDetail(err) || 'Cancel failed');
    } finally {
      setCancelingId(null);
    }
  };

  const banner = () => {
    if (!safety) {
      return (
        <Badge variant="neutral">
          {loaded && loadError ? 'safety: unavailable' : 'safety: loading…'}
        </Badge>
      );
    }
    if (safety.kill_switch) return <Badge variant="danger">KILL SWITCH ACTIVE</Badge>;
    if (realActive) {
      return (
        <Badge variant="danger">
          <ShieldAlert size={11} aria-hidden="true" /> REAL MONEY · LIVE TRADING ARMED
        </Badge>
      );
    }
    if (realLocked) {
      return (
        <Badge variant="warning">
          <Lock size={11} aria-hidden="true" /> REAL ACCOUNT · LOCKED
        </Badge>
      );
    }
    return (
      <Badge variant="success">
        <ShieldCheck size={11} aria-hidden="true" /> DEMO ACCOUNT · PAPER ONLY
      </Badge>
    );
  };

  const positionsValue = positions.reduce((sum, p) => {
    const mv = typeof p.market_value === 'number' ? p.market_value : 0;
    return sum + (Number.isFinite(mv) ? mv : 0);
  }, 0);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        {banner()}
        {safety && (
          <span className="font-mono text-[11px] text-gray-400">
            broker{' '}
            <span className="text-gray-100">
              {mode === 'demo' ? 'paper (demo)' : (modeInfo?.real.broker_label ?? safety.broker)}
            </span>{' '}
            · max order ${safety.limits?.max_order_notional} · allowlist {safety.allowlist?.length || 0} symbols
            {realLocked ? ' · live orders blocked' : ''}
          </span>
        )}
        {safety?.kill_switch && (
          <span className="flex items-center gap-1 font-mono text-[11px] text-danger">
            <ShieldAlert size={13} aria-hidden="true" /> {safety.kill_reason || 'kill switch engaged'}
          </span>
        )}
        <div className="ml-auto flex items-center gap-2.5">
          {mode === 'demo' && (
            <span
              className="flex items-center gap-1 font-mono text-[10px] uppercase tracking-wider text-gray-500"
              title="Demo account state (orders, positions, algos, TCA) auto-refreshes every 15 seconds while this tab is visible"
            >
              <Clock size={11} aria-hidden="true" /> auto-refresh 15s
            </span>
          )}
          <Button
            type="button"
            variant="secondary"
            size="sm"
            loading={refreshing}
            onClick={() => {
              void refresh(true);
              void fetchModeInfo();
            }}
            aria-label="Refresh account, positions, orders, algos and TCA"
          >
            <RefreshCw size={13} aria-hidden="true" /> Refresh
          </Button>
        </div>
      </div>

      {loadError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-danger/40 bg-danger/10 px-3.5 py-2.5 text-xs text-danger"
        >
          <span>Could not load execution state: {loadError}</span>
          <Button type="button" variant="secondary" size="sm" onClick={() => void refresh(true)}>
            Retry
          </Button>
        </div>
      )}

      <AccountModePanel
        info={modeInfo}
        mode={mode}
        switching={switchingMode}
        onModeChange={(next) => void switchAccount(next)}
      />

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <TiltCard className="h-full" maxTilt={5}>
          <Card
            title={realActive ? 'Real account' : accountLocked ? 'Real account · locked' : 'Demo account'}
            className="h-full"
            right={<Wallet size={15} className={realActive ? 'text-danger' : 'text-accent'} aria-hidden="true" />}
          >
            {accountLocked ? (
              <div className="space-y-3">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-warning/35 bg-warning/10 text-warning">
                    <Lock size={17} aria-hidden="true" />
                  </span>
                  <div>
                    <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">Real account</div>
                    <div className="font-mono text-lg font-bold leading-tight text-gray-100">Locked</div>
                  </div>
                </div>
                <p className="text-xs leading-relaxed text-gray-400">
                  No live broker is connected yet. Equity, buying power and live positions appear here once every
                  activation step is complete and the API has been restarted.
                </p>
                <div className="rounded-lg border border-warning/30 bg-warning/[0.06] px-2.5 py-2 font-mono text-[10px] leading-snug text-warning">
                  {modeInfo?.real.blockers.length ?? 0} step
                  {(modeInfo?.real.blockers.length ?? 0) === 1 ? '' : 's'} remaining — see the checklist above.
                </div>
              </div>
            ) : account && !account.locked ? (
              <div className="space-y-4">
                <div>
                  <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-gray-500">
                    {realActive ? 'Live equity' : 'Virtual equity'}
                  </div>
                  <div className="mt-1 font-mono text-3xl font-bold leading-none text-gray-50">
                    ${fmtMoney(account.equity)}
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <Badge variant={realActive ? 'danger' : 'success'}>{realActive ? 'LIVE · REAL MONEY' : 'SIMULATED'}</Badge>
                    <span className="font-mono text-[10px] uppercase tracking-wider text-gray-500">
                      {account.broker} · {account.currency}
                    </span>
                  </div>
                </div>
                <div className="space-y-2">
                  <div>
                    <div className="flex justify-between font-mono text-[11px] text-gray-400">
                      <span>Cash</span>
                      <span className="text-gray-100">${fmtMoney(account.cash)}</span>
                    </div>
                    <div className="progress-track mt-1">
                      <div
                        className="progress-fill"
                        style={{
                          width: `${
                            typeof account.equity === 'number' && account.equity > 0 && typeof account.cash === 'number'
                              ? Math.min(100, Math.max(0, (account.cash / account.equity) * 100))
                              : 0
                          }%`,
                        }}
                      />
                    </div>
                  </div>
                  <div className="flex justify-between font-mono text-[11px] text-gray-400">
                    <span>Buying power</span>
                    <span className="text-gray-100">${fmtMoney(account.buying_power)}</span>
                  </div>
                  <div className="flex justify-between font-mono text-[11px] text-gray-400">
                    <span>Positions value</span>
                    <span className="text-gray-100">${fmtMoney(positionsValue)}</span>
                  </div>
                </div>
              </div>
            ) : loaded && loadError ? (
              <div className="text-sm text-gray-400">Account unavailable.</div>
            ) : (
              <div className="space-y-3" aria-busy="true">
                <div className="skeleton h-9 w-36 rounded-lg" />
                <div className="skeleton h-3 w-full rounded" />
                <div className="skeleton h-3 w-2/3 rounded" />
              </div>
            )}
          </Card>
        </TiltCard>

        <Card
          title={realActive ? 'Place real order' : accountLocked ? 'Place order · locked' : 'Place demo order'}
          right={
            <Crosshair
              size={15}
              className={realActive ? 'text-danger' : accountLocked ? 'text-warning' : 'text-accent'}
              aria-hidden="true"
            />
          }
        >
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
            }}
          >
            {accountLocked && (
              <div
                role="status"
                className="flex items-start gap-2 rounded-xl border border-warning/40 bg-warning/10 px-3 py-2 text-xs leading-snug text-warning"
              >
                <Lock size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
                <span>Real account is locked — preview and order buttons are disabled until the activation checklist is complete.</span>
              </div>
            )}
            <div className="grid grid-cols-2 gap-2" role="group" aria-label="Order side">
              <Button
                type="button"
                variant={side === 'buy' ? 'primary' : 'secondary'}
                className="w-full"
                aria-pressed={side === 'buy'}
                onClick={() => setSide('buy')}
              >
                Buy
              </Button>
              <Button
                type="button"
                variant={side === 'sell' ? 'danger' : 'secondary'}
                className="w-full"
                aria-pressed={side === 'sell'}
                onClick={() => setSide('sell')}
              >
                Sell
              </Button>
            </div>
            <div>
              <label htmlFor="exec-asset-class" className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
                Asset class
              </label>
              <Select
                id="exec-asset-class"
                value={assetClass}
                onChange={(e) => changeAssetClass(e.target.value as AssetClass)}
              >
                {ASSET_CLASSES.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </Select>
            </div>
            <Input
              label="Symbol"
              value={symbol}
              onChange={(e) => setSymbol(e.target.value.toUpperCase())}
              placeholder={activeClass.placeholder}
              maxLength={20}
              autoComplete="off"
              spellCheck={false}
            />
            <Input
              label="Quantity"
              type="number"
              value={quantityInput}
              min={0.0001}
              step="any"
              inputMode="decimal"
              onChange={(e) => setQuantityInput(e.target.value)}
            />

            <div>
              <label htmlFor="exec-order-type" className="mb-1.5 block font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-gray-400">
                Order type
              </label>
              <Select
                id="exec-order-type"
                value={orderType}
                onChange={(e) => setOrderType(e.target.value as ExecutionOrderType)}
              >
                {allowedOrderTypes.map((t) => (
                  <option key={t} value={t}>
                    {ORDER_TYPE_LABELS[t] ?? t}
                  </option>
                ))}
              </Select>
              {mode === 'real' && (
                <p className="mt-1 text-[10px] leading-snug text-gray-500">
                  Real account orders support market and limit only. Stop, stop-limit and trailing-stop orders are Demo
                  (paper) only.
                </p>
              )}
            </div>

            {orderType === 'limit' && (
              <div>
                <Input
                  label="Limit price"
                  type="number"
                  min={0.0001}
                  step="any"
                  inputMode="decimal"
                  value={limitPriceInput}
                  onChange={(e) => setLimitPriceInput(e.target.value)}
                  placeholder="0.00"
                />
                {mode === 'demo' && (
                  <p className="mt-1 text-[10px] leading-snug text-gray-500">
                    Rests until the market is at or better than your limit; fills at the limit.
                  </p>
                )}
              </div>
            )}

            {orderType === 'stop' && (
              <div>
                <Input
                  label="Stop price (trigger)"
                  type="number"
                  min={0.0001}
                  step="any"
                  inputMode="decimal"
                  value={stopPriceInput}
                  onChange={(e) => setStopPriceInput(e.target.value)}
                  placeholder="0.00"
                />
                <p className="mt-1 text-[10px] leading-snug text-gray-500">
                  Rests until the market trades through the stop, then fills at market with slippage (paper-simulated).
                </p>
              </div>
            )}

            {orderType === 'stop_limit' && (
              <div>
                <div className="grid grid-cols-2 gap-2">
                  <Input
                    label="Stop trigger"
                    type="number"
                    min={0.0001}
                    step="any"
                    inputMode="decimal"
                    value={stopPriceInput}
                    onChange={(e) => setStopPriceInput(e.target.value)}
                    placeholder="0.00"
                  />
                  <Input
                    label="Limit price"
                    type="number"
                    min={0.0001}
                    step="any"
                    inputMode="decimal"
                    value={limitPriceInput}
                    onChange={(e) => setLimitPriceInput(e.target.value)}
                    placeholder="0.00"
                  />
                </div>
                <p className="mt-1 text-[10px] leading-snug text-gray-500">
                  The stop triggers a limit order; it fills if the limit is marketable, otherwise it rests as a limit
                  (paper-simulated).
                </p>
              </div>
            )}

            {orderType === 'trailing_stop' && (
              <div>
                <Input
                  label="Trail percent (%)"
                  type="number"
                  min={0.01}
                  max={50}
                  step="0.1"
                  inputMode="decimal"
                  value={trailPercentInput}
                  onChange={(e) => setTrailPercentInput(e.target.value)}
                  placeholder="e.g. 3"
                />
                <p className="mt-1 text-[10px] leading-snug text-gray-500">
                  Between 0 (exclusive) and 50%. The stop level ratchets with the best price after entry and fills at
                  market when crossed (paper-simulated).
                </p>
              </div>
            )}

            {!inputsValid && (symbol.length > 0 || quantityInput.length > 0 || orderParamsError !== null) && (
              <p className="text-xs text-warning" role="status">
                {!symbolValid
                  ? 'Symbol must be 1–20 chars: letters, digits, . / = -'
                  : !quantityValid
                    ? 'Quantity must be greater than 0.'
                    : orderParamsError}
              </p>
            )}

            {realActive && (
              <label className="flex items-start gap-2 rounded-xl border border-danger/40 bg-danger/[0.07] px-3 py-2 text-xs leading-snug text-danger">
                <input
                  type="checkbox"
                  checked={confirmLive}
                  onChange={(e) => setConfirmLive(e.target.checked)}
                  className="mt-0.5 h-4 w-4 shrink-0 accent-danger"
                />
                <span>
                  I confirm this is a LIVE order with real money
                  {modeInfo?.real.broker_label ? ` routed to ${modeInfo.real.broker_label}` : ''}.
                </span>
              </label>
            )}

            <div className="grid grid-cols-2 gap-2 pt-1">
              <Button
                type="button"
                variant="secondary"
                className="w-full"
                loading={busy === 'preview'}
                disabled={!inputsValid || busy !== null || accountLocked}
                onClick={() => void runPreview()}
              >
                Preview
              </Button>
              <Button
                type="button"
                className="w-full"
                loading={busy === 'submit'}
                disabled={!inputsValid || busy !== null || Boolean(safety?.kill_switch) || accountLocked}
                onClick={() => void submit()}
              >
                {side === 'buy' ? 'Buy' : 'Sell'} {cleanSymbol || '—'}
                {realActive ? ' · real' : ''}
              </Button>
            </div>

            {previewError && !preview && (
              <div role="alert" className="rounded-xl border border-danger/40 bg-danger/10 p-2.5 text-xs text-danger">
                {previewError}
              </div>
            )}

            {preview && (
              <div
                role="status"
                aria-live="polite"
                className={`rounded-xl border p-3 text-xs ${
                  preview.approved
                    ? 'border-accent/40 bg-accent/5 shadow-[0_0_26px_-14px_rgb(var(--color-accent)/0.9)]'
                    : 'border-danger/40 bg-danger/5 shadow-[0_0_26px_-14px_rgb(var(--color-danger)/0.9)]'
                }`}
              >
                <div className="mb-1 flex items-center gap-1.5 font-semibold">
                  {preview.approved ? (
                    <ShieldCheck size={13} className="text-accent" aria-hidden="true" />
                  ) : (
                    <ShieldAlert size={13} className="text-danger" aria-hidden="true" />
                  )}
                  <span className={preview.approved ? 'text-accent' : 'text-danger'}>
                    {preview.approved ? 'Preview: WOULD PASS' : 'Preview: WOULD BE BLOCKED'}
                  </span>
                </div>
                {preview.metrics && (
                  <div className="font-mono text-[11px] text-gray-400">
                    {ORDER_TYPE_LABELS[orderType] ?? orderType}
                    {needsLimit ? ` @ ${fmtQty(parsedLimit, 6)}` : ''}
                    {needsStop ? ` · stop ${fmtQty(parsedStop, 6)}` : ''}
                    {needsTrail ? ` · trail ${fmtQty(parsedTrail, 2)}%` : ''}
                    {' · '}notional ${fmtMoney(preview.metrics.notional)} · exposure {fmtQty(preview.metrics.exposure_pct, 3)}% ·
                    daily P&amp;L {fmtQty(preview.metrics.daily_pnl_pct, 3)}% · drawdown {fmtQty(preview.metrics.drawdown_pct, 3)}%
                  </div>
                )}
                {preview.reasons?.length > 0 && (
                  <ul className="mt-1 list-inside list-disc text-danger">
                    {preview.reasons.map((r: string, i: number) => (
                      <li key={i}>{r}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            <p className="text-xs leading-relaxed text-gray-500">
              {realActive
                ? 'Real order: routes to your live broker and uses real money once confirmed. '
                : accountLocked
                  ? 'Locked: nothing is sent to any broker until the Real account is activated. '
                  : 'Demo order: simulated paper fill, no real money. '}
              Every order passes the safety guard (kill switch, caps, circuit breakers, data-integrity). Use Preview to
              test without submitting; changing any field clears the preview.
            </p>
          </form>
        </Card>

        <Card
          title={realActive ? 'Live broker positions' : 'Broker positions'}
          right={<Layers3 size={15} className={realActive ? 'text-danger' : 'text-accent'} aria-hidden="true" />}
        >
          {positions.length === 0 && (
            <div className="holo-grid-bg flex h-40 flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border/70 px-3 text-center text-sm text-gray-400">
              <Layers3 size={20} className="text-gray-500" aria-hidden="true" />
              {loaded ? (accountLocked ? 'No live positions — real account is locked' : 'No open positions') : 'Loading…'}
            </div>
          )}
          <div className="space-y-1">
            {positions.map((p) => {
              const pnl = typeof p.unrealized_pnl === 'number' && Number.isFinite(p.unrealized_pnl) ? p.unrealized_pnl : null;
              return (
                <div
                  key={`${p.symbol}-${p.side ?? ''}`}
                  className="data-row flex items-center justify-between gap-2 py-2.5 pl-1 pr-1 last:border-b-0"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono text-sm font-semibold text-gray-100">{p.symbol}</span>
                      {p.side && (
                        <Badge variant={p.side === 'short' ? 'danger' : 'success'}>{p.side}</Badge>
                      )}
                    </div>
                    <div className="mt-0.5 font-mono text-[10px] text-gray-500">
                      {fmtQty(p.quantity, 6)} @ {fmtQty(p.avg_price, 6)}
                    </div>
                  </div>
                  <span
                    className={`rounded-lg px-2 py-0.5 font-mono text-xs font-semibold ${
                      pnl === null
                        ? 'text-gray-500'
                        : pnl >= 0
                          ? 'bg-accent/10 text-accent'
                          : 'bg-danger/10 text-danger'
                    }`}
                  >
                    {pnl === null ? '—' : `${pnl >= 0 ? '+' : ''}${fmtMoney(pnl)}`}
                  </span>
                </div>
              );
            })}
          </div>
        </Card>
      </div>

      {demoActive ? (
        <AlgoTradingCard
          symbol={symbol}
          side={side}
          quantityInput={quantityInput}
          assetClass={assetClass}
          data={algosData}
          loaded={loaded}
          killSwitch={Boolean(safety?.kill_switch)}
          rateLimit={safety?.limits?.max_orders_per_minute ?? null}
          onChanged={() => refresh()}
        />
      ) : (
        <Card
          title="Execution algorithms · TWAP / VWAP"
          right={
            <div className="flex items-center gap-2">
              <Badge variant="info">
                <Lock size={11} aria-hidden="true" /> Demo (paper) only
              </Badge>
              <Layers3 size={15} className="text-gray-500" aria-hidden="true" />
            </div>
          }
        >
          <div className="flex items-start gap-3 rounded-xl border border-border/60 bg-base/30 p-3.5">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-elevated/50 text-gray-500">
              <Lock size={16} aria-hidden="true" />
            </span>
            <div>
              <div className="text-sm font-medium text-gray-200">Algo execution is a Demo-only feature</div>
              <p className="mt-1 text-xs leading-relaxed text-gray-500">
                TWAP/VWAP schedules slice an order over time and submit each slice as a simulated paper order through
                the full safety guard. They are available only on the active Demo (paper) account — switch to Demo to
                use them.
                {realActive ? ' Real account orders are limited to market and limit.' : ''}
              </p>
            </div>
          </div>
        </Card>
      )}

      <TcaCard data={tcaData} loaded={loaded} mode={mode} />

      <Card
        title={mode === 'real' ? 'Real account orders' : 'Demo account orders'}
        right={<ReceiptText size={15} className={realActive ? 'text-danger' : 'text-accent'} aria-hidden="true" />}
      >
        <div className="overflow-x-auto">
          <table className="table-holo w-full text-xs font-mono">
            <caption className="sr-only">Recent demo or real orders with type, trigger, status and cancel action</caption>
            <thead>
              <tr>
                <th scope="col" className="p-2 text-left font-semibold">Time</th>
                <th scope="col" className="p-2 text-left font-semibold">Account</th>
                <th scope="col" className="p-2 text-left font-semibold">Symbol</th>
                <th scope="col" className="p-2 text-left font-semibold">Side</th>
                <th scope="col" className="p-2 text-left font-semibold">Type / trigger</th>
                <th scope="col" className="p-2 text-right font-semibold">Qty</th>
                <th scope="col" className="p-2 text-right font-semibold">Fill</th>
                <th scope="col" className="p-2 text-left font-semibold">Status</th>
                <th scope="col" className="p-2 text-left font-semibold">Reason</th>
                <th scope="col" className="p-2 text-right font-semibold">Action</th>
              </tr>
            </thead>
            <tbody>
              {orders.length === 0 && (
                <tr>
                  <td colSpan={10} className="p-6 text-center text-gray-500">
                    {loaded
                      ? accountLocked
                        ? 'No real orders — the real account is locked'
                        : mode === 'real'
                          ? 'No real orders yet'
                          : 'No demo orders yet'
                      : 'Loading…'}
                  </td>
                </tr>
              )}
              {orders.map((o) => (
                <tr key={o.id} className="data-row">
                  <td className="p-2 text-gray-400">{(o.created_at || '').slice(11, 19)}</td>
                  <td className="p-2">
                    <Badge variant={o.broker === 'paper' ? 'neutral' : 'danger'}>
                      {o.broker === 'paper' ? 'demo · paper' : `real · ${o.broker}`}
                    </Badge>
                  </td>
                  <td className="p-2 font-semibold text-gray-100">{o.symbol}</td>
                  <td className={`p-2 font-semibold ${o.side === 'buy' ? 'text-accent' : 'text-danger'}`}>{o.side}</td>
                  <td className="p-2">
                    <div className="flex items-center gap-1.5">
                      <span className="text-gray-200">
                        {ORDER_TYPE_LABELS[o.order_type || 'market'] ?? (o.order_type || 'market')}
                      </span>
                      {o.triggered && <Badge variant="warning">triggered</Badge>}
                    </div>
                    <div className="mt-0.5 text-[10px] text-gray-500">{triggerSummary(o)}</div>
                  </td>
                  <td className="p-2 text-right">{fmtQty(o.quantity, 6)}</td>
                  <td className="p-2 text-right">{fmtQty(o.avg_fill_price, 6)}</td>
                  <td className="p-2">
                    <Badge variant={statusVariant(o.status)}>{o.status}</Badge>
                  </td>
                  <td className="max-w-xs truncate p-2 text-gray-500" title={o.reason || ''}>
                    {o.reason || '—'}
                  </td>
                  <td className="p-2 text-right">
                    {CANCELABLE_STATUSES.has(o.status) ? (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        loading={cancelingId === o.id}
                        disabled={cancelingId !== null}
                        onClick={() => void cancel(o.id)}
                        aria-label={`Cancel order ${o.side} ${o.quantity} ${o.symbol}`}
                      >
                        <XCircle size={12} aria-hidden="true" /> Cancel
                      </Button>
                    ) : (
                      <span className="text-gray-600">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
