import {
  Activity,
  ArrowRight,
  BookOpen,
  ChartNoAxesCombined,
  ShieldCheck,
  TriangleAlert,
  TrendingUp,
} from 'lucide-react';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

interface PlaybookStrategy {
  id: string;
  name: string;
  family: 'Trend following' | 'Mean reversion' | 'Breakout' | 'Multi-factor';
  evidence: string;
  rules: string[];
  goodFor: string;
  watchOut: string;
  backtestId?: string;
  labPreset?: string;
}

const STRATEGIES: PlaybookStrategy[] = [
  {
    id: 'tsmom',
    name: 'Time-series momentum + 200-bar filter',
    family: 'Trend following',
    evidence:
      'One of the most replicated findings in managed futures: assets that rose over the past 1–12 months tend to keep outperforming, and the effect survives across 50+ futures markets and a century of data (Moskowitz, Ooi & Pedersen 2012; Hurst, Ooi & Pedersen 2017).',
    rules: [
      'Long when 60-bar return > 0 AND close > 200-bar SMA',
      'Short when 60-bar return < 0 AND close < 200-bar SMA',
      'Size inversely to 20-bar realised volatility (vol targeting)',
    ],
    goodFor: 'Crypto, index futures, commodities and FX in persistent trends.',
    watchOut: 'Whipsaws in choppy ranges; long drawdowns in trend reversals; returns are fat-tailed, so rely on sizing and diversification.',
    backtestId: 'trend_momentum',
    labPreset: 'ts_momentum_adx',
  },
  {
    id: 'donchian',
    name: 'Donchian / Turtle channel breakout',
    family: 'Breakout',
    evidence:
      'The original Turtle rules: enter on a close beyond the prior 20-bar extreme, exit on the opposite shorter channel. A staple of systematic trend-following programmes with decades of live and academic track records.',
    rules: [
      'Long when close crosses above the prior 20-bar high',
      'Short when close crosses below the prior 20-bar low',
      'Exit long on a close below the prior 20-bar low (mirror for shorts)',
      'Prefer an ADX > 20 filter to skip directionless chop',
    ],
    goodFor: 'Capturing large directional moves early on liquid futures, crypto and large-cap indices.',
    watchOut: 'False breakouts in quiet ranges; many small losses paid for a few large winners — needs discipline and realistic slippage.',
    backtestId: 'donchian',
    labPreset: 'turtle_donchian',
  },
  {
    id: 'supertrend_adx',
    name: 'Supertrend + ADX/DMI regime filter',
    family: 'Trend following',
    evidence:
      'ATR trailing-stop bands (Supertrend) define the trend and an adaptive stop; ADX/DMI is the classic filter for whether a trend is strong enough to trade (ADX > ~20–25 with +DI/−DI agreement). Confluence reduces whipsaws versus either signal alone.',
    rules: [
      'Long when Supertrend direction = +1, ADX ≥ 20 and +DI > −DI',
      'Short when direction = −1, ADX ≥ 20 and −DI > +DI',
      'Exit when Supertrend flips or ADX falls below 15',
    ],
    goodFor: 'Intraday-to-swing trends in crypto, indices and liquid stocks.',
    watchOut: 'Lagging by construction; late entries near exhaustion and stop hunts around the band are common.',
    backtestId: 'supertrend',
    labPreset: 'supertrend_adx',
  },
  {
    id: 'rsi2',
    name: 'Connors RSI-2 pullback',
    family: 'Mean reversion',
    evidence:
      'Larry Connors’ classic short-term mean-reversion rule: in a long-term uptrend (close > 200-bar SMA), a sharp 1–3 day sell-off (2-period RSI < 10) has historically been followed by a bounce. Documented across US equities and indices; sensitive to costs and the trend filter.',
    rules: [
      'Long only when close > 200-bar SMA AND RSI(2) < 10',
      'Exit when close crosses above the 5-bar SMA OR RSI(2) > 70',
      'Long-only; skip when the 200-bar filter is not yet available',
    ],
    goodFor: 'Liquid equity indices, large-cap stocks and crypto in established uptrends.',
    watchOut: 'Averaging down during bear regimes is dangerous — the 200-bar filter is not optional; gaps can jump the stop; edge is smaller after fees.',
    backtestId: 'rsi2',
    labPreset: 'connors_rsi2',
  },
  {
    id: 'macd_trend',
    name: 'MACD crossover + 200-SMA trend filter',
    family: 'Trend following',
    evidence:
      'MACD is a momentum/trend hybrid; gating its crosses with the 200-bar trend direction removes many counter-trend signals that fail in ranges. Simple, transparent and easy to walk-forward test.',
    rules: [
      'Long when MACD crosses above its signal line AND close > 200-bar SMA',
      'Short when MACD crosses below its signal line AND close < 200-bar SMA',
      'Exit on the opposite cross or a close through the 200-bar SMA',
    ],
    goodFor: 'Swing trading equities, indices and FX majors.',
    watchOut: 'Momentum confirmation arrives after the move begins; still produces whipsaws in sideways markets.',
    backtestId: 'macd_trend',
    labPreset: 'macd_trend_filter',
  },
  {
    id: 'keltner',
    name: 'Keltner channel breakout (EMA-20 ± 2×ATR-10)',
    family: 'Breakout',
    evidence:
      'A volatility-normalised channel breakout: ATR adapts the band width to the current regime, so entries are not dominated by a single volatility era. Often paired with a return-to-mean exit at the EMA-20 midline.',
    rules: [
      'Long when close crosses above the upper Keltner band',
      'Short when close crosses below the lower Keltner band',
      'Exit long when close crosses below the EMA-20 midline (mirror for shorts)',
    ],
    goodFor: 'Volatility expansion phases in crypto and high-beta stocks.',
    watchOut: 'Range-bound markets generate repeated small losses; avoid when ADX < 20.',
    backtestId: 'keltner_breakout',
    labPreset: 'keltner_breakout_lab',
  },
  {
    id: 'ensemble',
    name: 'Multi-factor ensemble (flagship)',
    family: 'Multi-factor',
    evidence:
      'Combines four weakly correlated sleeves — trend, momentum, mean reversion and volume — with confidence weighting and volatility-targeted position sizing. Diversifying across signals smooths the equity curve versus any single indicator.',
    rules: [
      'Sleeves: trend (SMA/distance/slope), momentum (20/60-bar + MACD/ATR), mean reversion (z-score/RSI), volume confirmation',
      'Composite score → BUY above threshold, SELL below −threshold, otherwise HOLD',
      'Position = direction × volatility-target scale (target 15% annualised)',
    ],
    goodFor: 'A baseline across all supported markets; walk-forward tested with purged ML variant.',
    watchOut: 'Not a guarantee of profit; sleeve weights and thresholds should be validated with the Optimizer’s untouched holdout and Deflated Sharpe.',
    backtestId: 'ensemble',
  },
];

const INDICATOR_GROUPS: Array<{
  title: string;
  tone: 'success' | 'info' | 'warning' | 'neutral';
  items: Array<[string, string, string]>;
}> = [
  {
    title: 'Trend & structure',
    tone: 'success',
    items: [
      ['SMA / EMA (20, 50, 200)', 'Trend direction and dynamic support/resistance', 'Lagging; crosses whipsaw in ranges'],
      ['MACD (12, 26, 9)', 'Momentum/trend shifts via line, signal and histogram', 'Best with a trend filter; noisy when ADX < 20'],
      ['ADX / DMI (14)', 'Measures trend strength; +DI/−DI shows which side is in control', 'ADX ≥ 20–25 = trending; below 20 = range'],
      ['Supertrend (10, 3×ATR)', 'Adaptive trailing trend line and stop level', 'Flips often in chop; confirm with ADX'],
      ['Ichimoku (9, 26, 52)', 'Multi-timeframe equilibrium and cloud support/resistance', 'Busy; cloud is unshifted in this platform'],
      ['Donchian (20)', 'Breakout channel: highest high / lowest low', 'Use the prior-bar bounds for breakout rules'],
      ['Keltner (EMA-20 ± 2×ATR-10)', 'Volatility-adjusted channel around the mean', 'Breakouts need volatility expansion'],
    ],
  },
  {
    title: 'Momentum oscillators',
    tone: 'info',
    items: [
      ['RSI (14)', 'Overbought/oversold and momentum divergence', 'In strong trends RSI can stay > 70 or < 30 for long'],
      ['RSI (2)', 'Short-term exhaustion for Connors pullbacks', 'Only with a long-term trend filter'],
      ['Stochastic (14, 3, 3)', 'Range position and crossovers', 'Very noisy in trends; use with ADX'],
      ['Stochastic RSI', 'Faster, more sensitive oscillator', 'More false signals than plain RSI'],
      ['Williams %R (14)', 'Short-term overbought/oversold', 'Mirror of Stochastic'],
      ['CCI (20)', 'Cyclical deviation from the mean', 'Thresholds ±100 are regime-dependent'],
      ['ROC / Momentum', 'Rate of change over N bars', 'Larger lookbacks are more robust than 1–3 bar signals'],
    ],
  },
  {
    title: 'Volume & flow',
    tone: 'warning',
    items: [
      ['OBV / OBV EMA-20', 'Cumulative buying vs selling pressure', 'Price/OBV divergence is the useful signal'],
      ['MFI (14)', 'Volume-weighted RSI', 'Thin markets distort it'],
      ['VWAP (20)', 'Average price paid; institutional benchmark', 'Rolling window here — session VWAP is intraday-only'],
      ['Volume ratio (20)', 'Volume vs 20-bar average (spikes, breakouts)', 'News spikes can be one-off'],
      ['OBV, MFI, volume ratio', 'Confirm breakouts and absorption', 'Never use volume alone as a trade trigger'],
    ],
  },
  {
    title: 'Volatility & risk',
    tone: 'neutral',
    items: [
      ['ATR (14)', 'Stop distance, position sizing, volatility filter', 'Wider ATR = smaller size, not wider stops by default'],
      ['ATR %', 'Volatility relative to price across markets', 'Compare within the same asset class'],
      ['Bollinger (20, 2σ)', 'Mean-reversion bands and squeeze detection', 'Band touches are not signals by themselves'],
      ['Realised volatility (20/60)', 'Volatility-target sizing', 'Backward-looking; regime shifts lag'],
      ['Max drawdown / Deflated Sharpe / Monte Carlo', 'Robustness checks in the Optimizer & Results tabs', 'Past simulations never guarantee future returns'],
    ],
  },
];

const RISK_RULES = [
  'Risk 0.5–1% of equity per trade; size positions with ATR (risk ÷ stop distance).',
  'Target 10–20% annualised volatility with volatility scaling rather than fixed notional.',
  'Add a drawdown circuit breaker (e.g. pause trading after −10% to −15%) and a cooldown after stop-outs.',
  'Always include realistic commission, slippage and spread; a strategy that dies at 10 bps is not a strategy.',
  'Validate with walk-forward or the Optimizer’s untouched holdout, Deflated Sharpe and Monte Carlo before trusting it.',
  'Prefer simple rules with few parameters — complexity is where overfitting hides.',
];

interface Props {
  onOpenLab?: () => void;
  onOpenOptimizer?: () => void;
}

export default function StrategyPlaybook({ onOpenLab, onOpenOptimizer }: Props) {
  return (
    <div className="space-y-5" data-testid="strategy-playbook">
      <Card
        title="Evidence-based strategy playbook"
        right={
          <div className="flex items-center gap-2">
            <Badge variant="info">Research notes</Badge>
            <BookOpen size={15} className="text-accent" aria-hidden="true" />
          </div>
        }
      >
        <div className="space-y-3">
          <p className="text-xs leading-relaxed text-gray-400">
            These are the strategy families with the strongest long-run published evidence — trend following and
            time-series momentum across asset classes, channel breakouts, and trend-filtered short-term mean reversion.
            No indicator or rule set is “most profitable” in every regime. Each idea below can be tested directly in the{' '}
            <span className="text-gray-200">Simulator</span> or rebuilt from indicators in the{' '}
            <span className="text-gray-200">Strategy Lab</span>, then validated with the untouched holdout in the{' '}
            <span className="text-gray-200">Optimizer</span>.
          </p>
          <div className="flex flex-wrap gap-2">
            {onOpenLab && (
              <Button type="button" variant="secondary" size="sm" onClick={onOpenLab}>
                Open Strategy Lab <ArrowRight size={13} aria-hidden="true" />
              </Button>
            )}
            {onOpenOptimizer && (
              <Button type="button" variant="secondary" size="sm" onClick={onOpenOptimizer}>
                Open Optimizer <ArrowRight size={13} aria-hidden="true" />
              </Button>
            )}
          </div>
          <div
            role="note"
            className="flex items-start gap-2 rounded-xl border border-warning/35 bg-warning/[0.06] px-3 py-2 text-[11px] leading-relaxed text-warning"
          >
            <TriangleAlert size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>
              Evidence describes historical tendencies, not future profits. Results vary by symbol, timeframe, costs
              and regime — always run your own out-of-sample test. This is research and education, not investment
              advice.
            </span>
          </div>
        </div>
      </Card>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        {STRATEGIES.map((s) => (
          <div
            key={s.id}
            className="flex flex-col rounded-xl border border-border/60 bg-base/30 p-4"
            data-testid={`playbook-${s.id}`}
          >
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-1.5">
                  {s.family === 'Mean reversion' ? (
                    <Activity size={13} className="text-accent" aria-hidden="true" />
                  ) : s.family === 'Multi-factor' ? (
                    <ChartNoAxesCombined size={13} className="text-accent" aria-hidden="true" />
                  ) : (
                    <TrendingUp size={13} className="text-accent" aria-hidden="true" />
                  )}
                  <h3 className="text-sm font-semibold text-gray-100">{s.name}</h3>
                </div>
                <div className="mt-1 font-mono text-[10px] uppercase tracking-[0.14em] text-gray-500">
                  {s.family}
                </div>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {s.backtestId && <Badge variant="neutral">Simulator: {s.backtestId}</Badge>}
                {s.labPreset && <Badge variant="info">Lab preset: {s.labPreset}</Badge>}
              </div>
            </div>

            <p className="mt-2 text-[11px] leading-relaxed text-gray-400">{s.evidence}</p>

            <div className="mt-2.5">
              <div className="mb-1 font-mono text-[9px] font-semibold uppercase tracking-[0.14em] text-gray-500">
                Tested rule template
              </div>
              <ul className="list-inside list-disc space-y-0.5 text-[11px] leading-relaxed text-gray-300">
                {s.rules.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>

            <div className="mt-2.5 grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div className="rounded-lg border border-accent/25 bg-accent/[0.05] px-2.5 py-2 text-[11px] leading-relaxed text-gray-300">
                <span className="font-mono text-[9px] uppercase tracking-[0.12em] text-accent">Good for · </span>
                {s.goodFor}
              </div>
              <div className="rounded-lg border border-warning/25 bg-warning/[0.05] px-2.5 py-2 text-[11px] leading-relaxed text-gray-300">
                <span className="font-mono text-[9px] uppercase tracking-[0.12em] text-warning">Watch out · </span>
                {s.watchOut}
              </div>
            </div>
          </div>
        ))}
      </div>

      <Card
        title="Indicator field guide"
        right={<Badge variant="neutral">{INDICATOR_GROUPS.reduce((n, g) => n + g.items.length, 0)} entries</Badge>}
      >
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {INDICATOR_GROUPS.map((group) => (
            <div key={group.title}>
              <div className="mb-1.5 flex items-center gap-2">
                <Badge variant={group.tone}>{group.title}</Badge>
              </div>
              <div className="overflow-x-auto rounded-lg border border-border/60">
                <table className="table-holo w-full min-w-[420px] text-[11px]">
                  <thead>
                    <tr>
                      <th scope="col" className="p-2 text-left font-semibold">Indicator</th>
                      <th scope="col" className="p-2 text-left font-semibold">Use it for</th>
                      <th scope="col" className="p-2 text-left font-semibold">Caveat</th>
                    </tr>
                  </thead>
                  <tbody>
                    {group.items.map(([name, use, caveat]) => (
                      <tr key={name} className="data-row">
                        <td className="p-2 font-medium text-gray-200">{name}</td>
                        <td className="p-2 text-gray-400">{use}</td>
                        <td className="p-2 text-gray-500">{caveat}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      </Card>

      <Card
        title="Risk rules that matter more than entries"
        right={<ShieldCheck size={15} className="text-accent" aria-hidden="true" />}
      >
        <ul className="grid grid-cols-1 gap-2 md:grid-cols-2">
          {RISK_RULES.map((rule, i) => (
            <li
              key={i}
              className="flex items-start gap-2 rounded-lg border border-border/60 bg-base/30 px-3 py-2 text-[11px] leading-relaxed text-gray-300"
            >
              <span className="mt-0.5 font-mono text-[10px] font-bold text-accent">{String(i + 1).padStart(2, '0')}</span>
              <span>{rule}</span>
            </li>
          ))}
        </ul>
        <p className="mt-3 text-[11px] leading-relaxed text-gray-500">
          Methodology notes: time-series momentum — Moskowitz, Ooi &amp; Pedersen (2012, Journal of Financial
          Economics); century of trend evidence — Hurst, Ooi &amp; Pedersen (2017, AQR); Donchian/Turtle channel rules —
          Richard Donchian / Dennis &amp; Eckhardt; RSI-2 pullback — Connors &amp; Alvarez; ADX/DMI — Wilder. Past
          performance and simulations do not guarantee future results.
        </p>
      </Card>
    </div>
  );
}
