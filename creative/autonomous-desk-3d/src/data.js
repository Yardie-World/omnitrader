/**
 * Deterministic timeline + content for the Autonomous Desk 3D reel.
 * Nothing here is random at runtime: every value is a pure function of `t`,
 * so the reel can be stepped frame-by-frame for video capture.
 */

export const DURATION = 22.0;
export const T_GROW = 18.0;
export const START_BAL = 120.0;
export const END_BAL = 64827.52;
const GROW_K = Math.log(END_BAL / START_BAL);

export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
export const lerp = (a, b, t) => a + (b - a) * t;
export const fract = (x) => x - Math.floor(x);
export const easeOutCubic = (x) => 1 - Math.pow(1 - clamp(x, 0, 1), 3);
export const easeInOut = (x) => {
  const k = clamp(x, 0, 1);
  return k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
};
export const easeOutBack = (x) => {
  const k = clamp(x, 0, 1);
  const c1 = 1.4;
  const c3 = c1 + 1;
  return 1 + c3 * Math.pow(k - 1, 3) + c1 * Math.pow(k - 1, 2);
};

/** Seedable PRNG (mulberry32). */
export function mulberry32(a) {
  let s = a | 0;
  return function () {
    s = (s + 0x6d2b79f5) | 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const fmtUSD = (n) =>
  '$' + n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const fmtSignedUSD = (n) =>
  (n < 0 ? '−$' : '+$') +
  Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const fmtInt = (n) => Math.round(n).toLocaleString('en-US');
export const pad2 = (n) => String(n).padStart(2, '0');

/* ------------------------------------------------------------------ */
/* Agents — the six seats of the OmniTrader desk                       */
/* ------------------------------------------------------------------ */

export const AGENTS = [
  {
    key: 'scout', name: 'SCOUT', tag: 'SCAN', color: '#ffcf6b',
    sub: 'Sweeps momentum & volume', desc: 'Flags unusual activity',
    icon: 'radar',
  },
  {
    key: 'guardian', name: 'GUARDIAN', tag: 'GATE', color: '#ff8a66',
    sub: 'Checks liquidity & risk', desc: 'Blocks risky orders',
    icon: 'shield',
  },
  {
    key: 'allocator', name: 'ALLOCATOR', tag: 'SIZE', color: '#ffe6bd',
    sub: 'Sizes each position', desc: 'Adapts after every close',
    icon: 'alloc',
  },
  {
    key: 'router', name: 'ROUTER', tag: 'FILL', color: '#ffcf6b',
    sub: 'Routes paper orders', desc: 'Slippage cap 0.12%',
    icon: 'chevrons',
  },
  {
    key: 'scribe', name: 'SCRIBE', tag: 'LOG', color: '#e2c493',
    sub: 'Writes the decision journal', desc: 'Saves the reason why',
    icon: 'journal',
  },
  {
    key: 'ledger', name: 'LEDGER', tag: 'SYNC', color: '#6fe3c4',
    sub: 'Reconciles the account', desc: 'Marks every exit',
    icon: 'trend',
  },
];

/** Which agent is lit on each 2.1s beat (indexes into AGENTS). */
export const AGENT_SEQ = [0, 1, 2, 3, 4, 5, 3, 4, 5];

/* ------------------------------------------------------------------ */
/* Markets                                                             */
/* ------------------------------------------------------------------ */

const TICKERS = [
  'BTC', 'ETH', 'SOL', 'BNB', 'XRP', 'LINK', 'AVAX', 'DOGE',
  'ADA', 'SUI', 'ARB', 'OP', 'TON', 'DOT', 'LTC', 'ATOM',
];

const DOT_COLORS = ['#ffcf6b', '#6fe3c4', '#6fe3c4', '#7cc8ff', '#ffcf6b', '#ffcf6b'];

const tilesCache = new Map();
/** Five market tiles for a beat (0..8). */
export function tilesForBeat(beat) {
  const b = clamp(beat | 0, 0, 8);
  if (tilesCache.has(b)) return tilesCache.get(b);
  const rng = mulberry32(9001 + b * 7919);
  const arr = [...TICKERS];
  for (let i = arr.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1));
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }
  const tiles = arr.slice(0, 5).map((ticker, i) => {
    const r = mulberry32(500 + b * 131 + i * 977)();
    const r2 = mulberry32(77 + b * 53 + i * 31)();
    const kind = Math.floor(r2 * 6) % 6;
    let text;
    if (kind === 0) text = `trend +${(1.8 + r * 2.6).toFixed(1)}σ`;
    else if (kind === 1) text = `liquidity ${Math.round(62 + r * 36)}%`;
    else if (kind === 2) text = `flow ${r > 0.42 ? '+' : '−'}${Math.round(4 + r * 22)}%`;
    else if (kind === 3) text = `spread ${(0.04 + r * 0.22).toFixed(2)}%`;
    else if (kind === 4) text = `size ${[12, 17, 21, 24, 27, 31][Math.floor(r * 6)]}%`;
    else text = `momentum ${(0.42 + r * 0.9).toFixed(2)}×`;
    let dot = DOT_COLORS[kind];
    if (kind === 2 && r <= 0.42) dot = '#ff7a63';
    return { ticker, pair: `${ticker}/USDT`, text, dot, kind, meter: 0.3 + r2 * 0.62 };
  });
  tilesCache.set(b, tiles);
  return tiles;
}

/* ------------------------------------------------------------------ */
/* Focus market chart                                                  */
/* ------------------------------------------------------------------ */

const chartCache = new Map();
/** Price series for the focus market on a beat. */
export function chartForBeat(beat) {
  const b = clamp(beat | 0, 0, 8);
  if (chartCache.has(b)) return chartCache.get(b);
  const rng = mulberry32(4242 + b * 31337);
  const n = 84;
  const up = rng() > 0.32;
  const drift = (up ? 1 : -1) * (0.45 + rng() * 0.55);
  const vol = 0.45 + rng() * 0.75;
  const pts = [];
  let p = 0;
  let slope = 0;
  for (let i = 0; i < n; i++) {
    const k = i / (n - 1);
    const impulse = Math.exp(-Math.pow((k - 0.58) / 0.15, 2)) * drift * 2.6;
    slope = slope * 0.84 + drift * 0.34 + impulse * 0.52 + (rng() - 0.5) * vol * 1.25;
    p += slope;
    pts.push(p);
  }
  const min = Math.min(...pts);
  const max = Math.max(...pts);
  const norm = pts.map((v) => 0.1 + 0.8 * ((v - min) / (max - min || 1)));
  const ema = [];
  let e = norm[0];
  for (const v of norm) {
    e = e * 0.8 + v * 0.2;
    ema.push(0.1 + 0.8 * ((e - min) / (max - min || 1)));
  }
  const vols = [];
  for (let i = 0; i < n; i++) {
    const k = i / (n - 1);
    const burst = 0.55 + 0.9 * Math.exp(-Math.pow((k - 0.62) / 0.2, 2));
    vols.push(clamp((0.18 + rng() * 0.7) * burst, 0.08, 1));
  }
  const base = 18 + rng() * 420;
  const last = base * (1 + (norm[n - 1] - 0.5) * 0.11);
  const lo = base * (1 + (Math.min(...norm) - 0.5) * 0.11);
  const hi = base * (1 + (Math.max(...norm) - 0.5) * 0.11);
  const chgPct = (norm[n - 1] - norm[0]) * 4.4;
  const data = {
    pts: norm, ema, vols, up, base, last, lo, hi, chgPct,
    highIdx: norm.indexOf(Math.max(...norm)),
    lowIdx: norm.indexOf(Math.min(...norm)),
    stop: lo + (hi - lo) * 0.12,
    target: hi - (hi - lo) * 0.08,
  };
  chartCache.set(b, data);
  return data;
}

export const fmtPrice = (v) => (v >= 100 ? v.toFixed(2) : v >= 1 ? v.toFixed(3) : v.toFixed(4));

/* ------------------------------------------------------------------ */
/* Decision tape events                                                */
/* ------------------------------------------------------------------ */

const NOTES = [
  'flow spike · 4.7×', 'VWAP reclaim · 7.8σ', 'range flush · vol 2.1×',
  'liquidity sweep · depth 92%', 'risk folded · stop 0.6%', 'bid depth · 0.6s',
  'momentum burst · 3.4σ', 'spread gate · 0.21%', 'trail locked · +1.8R',
  'size trimmed · 21%', 'order-book skew · 1.9×', 'funding reset · 0.8×',
];
const ACT_TAGS = ['BUY', 'EXIT', 'SELL', 'OPEN', 'SIZE', 'EXIT', 'BUY', 'LOG', 'STOP', 'HEDGE'];
export const TAG_CLASS = {
  BUY: 'buy', OPEN: 'buy', SIZE: 'gold', HEDGE: 'blue',
  EXIT: 'exit', SELL: 'sell', STOP: 'stop', LOG: 'log',
};

const eventCache = new Map();
/** Deterministic event for an integer activity tick (may be negative early on). */
export function eventFor(tick) {
  const b = Math.round(tick);
  if (eventCache.has(b)) return eventCache.get(b);
  const rng = mulberry32(7000 + (b + 128) * 613);
  const ticker = TICKERS[Math.floor(rng() * TICKERS.length)];
  const tag = ACT_TAGS[Math.floor(rng() * ACT_TAGS.length)];
  const note = NOTES[Math.floor(rng() * NOTES.length)];
  let value;
  let tone = 'cream';
  if (tag === 'BUY' || tag === 'OPEN' || tag === 'SIZE' || tag === 'HEDGE') {
    value = `${12 + Math.floor(rng() * 19)}%`;
    tone = tag === 'SIZE' ? 'gold' : 'cream';
  } else if (tag === 'EXIT') {
    value = fmtSignedUSD(38 + rng() * 920);
    tone = rng() > 0.2 ? 'gold' : 'coral';
  } else if (tag === 'SELL' || tag === 'STOP') {
    value = fmtSignedUSD(-(18 + rng() * 190));
    tone = 'coral';
  } else {
    value = 'ok';
    tone = 'dim';
  }
  // session clock ticks faster than real time (reel time-lapse); early ticks sit just before the open
  const secs = 9 * 3600 + 14 * 60 + 6 + Math.floor(b * 17.5);
  const time = `${pad2(Math.floor(secs / 3600))}:${pad2(Math.floor((secs % 3600) / 60))}:${pad2(secs % 60)}`;
  const ev = { time, tag, cls: TAG_CLASS[tag] || 'log', ticker, note, value, tone };
  eventCache.set(b, ev);
  return ev;
}

/* ------------------------------------------------------------------ */
/* Session ledger rows                                                 */
/* ------------------------------------------------------------------ */

const LOG_NOTES = [
  'bid depth · 0.6s · depth 92%', 'flow spike · 4.7× · vol hold',
  'VWAP reclaim · 7.8σ · trail on', 'liquidity sweep · depth 88%',
  'risk folded · stop 0.6%', 'range flush · vol 2.1×',
  'order-book skew · 1.9× · gate ok', 'momentum burst · 3.4σ',
  'size trim · 0.6× · spread ok', 'funding reset · 0.8× · hold',
];

const logCache = new Map();
/** Deterministic ledger row for an integer row index (negative = older rows). */
export function logRowFor(rowIdx) {
  const r = Math.round(rowIdx);
  if (logCache.has(r)) return logCache.get(r);
  const rng = mulberry32(31000 + (r + 128) * 9173);
  const ticker = TICKERS[Math.floor(rng() * TICKERS.length)];
  const side = rng() < 0.56 ? 'LONG' : 'SHORT';
  const note = LOG_NOTES[Math.floor(rng() * LOG_NOTES.length)];
  const size = [17, 21, 24, 27, 31][Math.floor(rng() * 5)];
  const win = rng() < 0.76;
  const pnl = win ? 64 + rng() * 1450 : -(24 + rng() * 240);
  const secs = 9 * 3600 + 14 * 60 + 31 + Math.floor(r * 21.5);
  const time = `${pad2(Math.floor(secs / 3600))}:${pad2(Math.floor((secs % 3600) / 60))}:${pad2(secs % 60)}`;
  const row = {
    time, side, sideCls: side === 'LONG' ? 'long' : 'short',
    ticker: `${ticker}/USDT`, note, size: `${size}%`,
    pnl, pnlText: fmtSignedUSD(pnl), pnlCls: pnl >= 0 ? 'gold' : 'coral',
  };
  logCache.set(r, row);
  return row;
}

/* ------------------------------------------------------------------ */
/* Master state                                                        */
/* ------------------------------------------------------------------ */

const ALLOCS = [21, 27, 33, 41];
const LOCKS = [38, 41, 48, 52, 64, 72];

export function computeState(t) {
  const tg = clamp(t, 0, T_GROW);
  const u = tg / T_GROW;
  const bal = START_BAL * Math.exp(GROW_K * Math.pow(u, 1.12));
  const trades = Math.floor(112 * Math.pow(u, 1.18) + 1e-6);
  const losses = Math.round(trades * 0.223);
  const wins = trades - losses;
  const winRate = trades > 0 ? (wins / trades) * 100 : 0;
  const pnl = bal - START_BAL;
  const checked = 43 + Math.floor(trades * 3.95);
  const blocked = 8 + Math.floor(trades * 0.58);
  const skipped = Math.floor(blocked * 0.61);
  const journal = 118 + Math.floor(trades * 2.67);

  const beat = clamp(Math.floor(tg / 2.1), 0, 8);
  const pBeat = tg - beat * 2.1;
  const tiles = tilesForBeat(beat);
  const focusIndex = 2;
  const focusTile = tiles[focusIndex];
  const chart = chartForBeat(beat);
  const chartPair = focusTile.pair;

  // decision tape ticks every 1.05s
  const actBeat = Math.floor(tg / 1.05);
  const pAct = tg - actBeat * 1.05;
  const events = [];
  for (let i = 0; i < 5; i++) events.push(eventFor(actBeat - i));

  // ledger: top row is born on each 2.1s beat
  const logRows = [];
  for (let i = 0; i < 4; i++) logRows.push(logRowFor(beat - i));

  // deterministic per-beat picks
  const pickRng = (salt) => mulberry32(salt + beat * 911)();
  const alloc = ALLOCS[Math.floor(pickRng(17) * ALLOCS.length)];
  const lock = LOCKS[Math.floor(pickRng(29) * LOCKS.length)];
  const lastRng = mulberry32(53 + beat * 811);
  let lastPnl = 84 + lastRng() * 640;
  if (lastRng() < 0.22) lastPnl = -(28 + lastRng() * 140);
  const sigma = (2.4 + mulberry32(61 + beat * 59)() * 5.6).toFixed(1);
  const activeAgent = AGENT_SEQ[beat];

  // running timer: 10:00:28 + reel seconds
  const timerSecs = 10 * 3600 + 0 * 60 + 28 + Math.floor(t);
  const timer = `${pad2(Math.floor(timerSecs / 3600))}:${pad2(Math.floor((timerSecs % 3600) / 60))}:${pad2(timerSecs % 60)}`;

  return {
    t, tg, u, bal, trades, wins, losses, winRate, pnl, checked, blocked, skipped, journal,
    beat, pBeat, tiles, focusTile, focusIndex, chart, chartPair,
    actBeat, pAct, events, logRows,
    alloc, lock, lastPnl, sigma, activeAgent, timer,
  };
}
