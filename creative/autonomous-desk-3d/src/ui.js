/**
 * DOM glass layer for the Autonomous Desk 3D reel. All dynamic values are
 * written from `update(state, t)` so a given `t` always produces one frame.
 */
import {
  AGENTS, T_GROW, DURATION, START_BAL, clamp, fmtUSD, fmtSignedUSD, fmtInt, fmtPrice,
  easeOutCubic, easeInOut, lerp,
} from './data.js';

const ICONS = {
  radar: '<circle cx="12" cy="12" r="8.6"/><circle cx="12" cy="12" r="4.4" opacity=".45"/><path d="M12 12l6.6-4.6"/><circle cx="12" cy="12" r="1.4" fill="currentColor" stroke="none"/>',
  shield: '<path d="M12 3.4 19.2 6v5.4c0 4.2-2.8 7.4-7.2 9.2-4.4-1.8-7.2-5-7.2-9.2V6L12 3.4Z"/><path d="m8.8 11.9 2.3 2.3 4.2-4.4"/>',
  chevrons: '<path d="M5.5 5.5 12 12l-6.5 6.5"/><path d="M12.5 5.5 19 12l-6.5 6.5"/>',
  alloc: '<circle cx="12" cy="12" r="8.4"/><path d="M12 3.6V12l7.3 4.2"/>',
  journal: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 9h8M8 12.5h8M8 16h5"/>',
  trend: '<path d="M3.5 16.5 9 11l3.8 3.6L20 6.8"/><path d="M14.6 6.8H20v5.4"/>',
  spark: '<path d="M12 2.8 14.4 9.6 21.2 12l-6.8 2.4L12 21.2l-2.4-6.8L2.8 12l6.8-2.4L12 2.8Z"/>',
};
const icon = (name) =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ''}</svg>`;

/** OmniTrader mark — an isometric wireframe cube inside an orbit ring. */
function markSvg() {
  return `
    <circle class="mark-orbit" r="44" fill="none" stroke="rgba(255,210,140,.36)" stroke-width="1" stroke-dasharray="1.6 5.6"/>
    <circle class="mark-orbit mark-orbit--cool" r="36" fill="none" stroke="rgba(111,227,196,.28)" stroke-width="1" stroke-dasharray="0.8 8" transform="rotate(18)"/>
    <g class="mark-cube" fill="none" stroke="url(#markGrad)" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round">
      <path d="M0 -28 L24.5 -14 L24.5 14 L0 28 L-24.5 14 L-24.5 -14 Z"/>
      <path d="M0 -28 L0 0 M0 0 L24.5 14 M0 0 L-24.5 14"/>
      <path d="M-24.5 -14 L0 0 L24.5 -14" opacity=".45" stroke-width="2.2"/>
    </g>
    <circle class="mark-spark" cx="0" cy="-34" r="2.2" fill="#ffe9b8"/>
    <defs>
      <linearGradient id="markGrad" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="#fff1cc"/><stop offset=".5" stop-color="#ffc65c"/><stop offset="1" stop-color="#e08a24"/>
      </linearGradient>
    </defs>`;
}

function markup() {
  return `
  <div id="deck">
    <header class="topbar">
      <div class="tb-brand">
        <span class="tb-mark"><svg class="brand-svg" viewBox="-50 -50 100 100" aria-hidden="true"></svg></span>
        <span class="tb-name">OmniTrader</span>
        <span class="tb-div"></span>
        <span class="tb-prod">Autonomous Desk</span>
      </div>
      <div class="tb-right">
        <span class="tb-status"><i></i>paper session live</span>
        <span class="tb-clock"><b id="h-timer">10:00:28</b><span>25 DEC 2026</span></span>
      </div>
    </header>

    <section class="stage" id="stage">
      <div class="equity">
        <div class="eq-cap"><span class="eq-dot"></span>Paper equity<span class="paper-tag">illustrative</span></div>
        <div class="eq-val" id="h-balance">$120.00</div>
        <div class="eq-meta"><span class="eq-delta" id="h-delta">+$0.00</span><span class="eq-sep">·</span><span>since $120.00 open</span></div>
      </div>

      <div class="scorecard">
        <div class="sc"><b id="h-trades">0</b><span>trades</span></div>
        <div class="sc win"><b id="h-wins">0</b><span>wins</span></div>
        <div class="sc loss"><b id="h-losses">0</b><span>losses</span></div>
        <div class="sc"><b id="h-winrate">0.0%</b><span>win rate</span></div>
      </div>

      <div class="mesh-tag">
        <span class="mt-ic">${icon('spark')}</span>
        <div><b>Signal mesh</b><span>62 nodes · 6 agents</span></div>
      </div>

      <div class="callout guard" id="co-guard" style="left:186px;top:404px">
        <span class="co-ic">${icon('shield')}</span>
        <div class="co-txt"><b>Guardrail</b><span id="s-guard">48% exposure locked</span></div>
      </div>
      <div class="callout route" id="co-route" style="left:648px;top:404px">
        <span class="co-ic">${icon('chevrons')}</span>
        <div class="co-txt"><b>Router core</b><span id="s-route">paper fill · 12ms</span></div>
      </div>

      <div class="tickers" id="tickers"></div>
    </section>

    <section class="pipeline">
      <div class="pipe-track" id="agent-list"></div>
    </section>

    <section class="midrow">
      <div class="panel lens">
        <div class="ph-row">
          <div class="ph-left">
            <span class="ph">Market lens</span><span class="dot teal"></span><span class="pair" id="lens-pair">BTC/USDT</span>
            <span class="ph-soft">1m · simulated series</span>
          </div>
          <div class="ph-right lens-quote">
            <b id="lens-price">$0.00</b><span class="lens-chg" id="lens-chg">+0.00%</span>
          </div>
        </div>
        <div class="chart-box"><canvas id="trade-chart" width="1174" height="296"></canvas></div>
        <div class="chips-row" id="trade-chips"></div>
      </div>

      <div class="panel tape">
        <div class="ph-row">
          <div class="ph-left"><span class="ph">Decision tape</span></div>
          <div class="ph-right" id="act-count">128 events</div>
        </div>
        <div class="act-rows" id="act-rows"></div>
      </div>
    </section>

    <section class="panel ledger">
      <div class="ph-row">
        <div class="ph-left">
          <span class="ph">Session ledger</span><span class="dot teal"></span><span class="ph-soft">paper fills</span>
        </div>
        <div class="ph-right"><span class="paper-chip">illustrative paper run</span><span class="sep">·</span><span><span id="log-closed">0</span> closed</span></div>
      </div>

      <div class="ledger-sum">
        <div class="ls-cell start"><span>START</span><b>$120.00</b></div>
        <div class="ls-track">
          <div class="ls-track-line"><div class="ls-fill" id="sess-fill"></div><div class="ls-knob" id="sess-knob"></div></div>
          <div class="ls-ticks"><span>open</span><span>25%</span><span>50%</span><span>75%</span><span>close</span></div>
        </div>
        <div class="ls-cell now"><span>NOW · PAPER</span><b class="gold" id="sess-now">$120.00</b></div>
        <div class="ls-stats">
          <div><span>W / L</span><b id="sess-wl">0 W / 0 L</b></div>
          <div><span>WIN RATE</span><b class="gold" id="sess-wr">0.0%</b></div>
          <div><span>P&amp;L</span><b class="gold" id="sess-pnl">+$0.00</b></div>
        </div>
      </div>

      <div class="log-head">
        <span>time</span><span>side</span><span>market · reason</span><span class="r">size</span><span class="r">p&amp;l (usd)</span>
      </div>
      <div class="log-rows" id="log-rows"></div>
    </section>

    <footer class="foot">
      <span>Paper simulation · illustrative only · not live trading · not investment advice</span>
      <span>OmniTrader · Autonomous Desk · 3D render</span>
    </footer>
  </div>`;
}

const ENDCARD = `
  <div id="endcard">
    <div class="ec-mark"><svg class="brand-svg" viewBox="-50 -50 100 100" aria-hidden="true"></svg><div class="ec-halo"></div></div>
    <div class="ec-name">OMNITRADER</div>
    <div class="ec-sub">Autonomous Desk</div>
    <div class="ec-rule"></div>
    <div class="ec-tag">six agents · one desk · paper only</div>
    <div class="ec-note">Illustrative paper simulation. Not live trading. Not investment advice.</div>
  </div>
  <div id="fade"></div>`;

export function createUI(artEl) {
  const ui = artEl.querySelector('#ui');
  ui.innerHTML = markup();
  artEl.insertAdjacentHTML('beforeend', ENDCARD);

  const $ = (sel) => ui.querySelector(sel);
  const $$ = (sel) => Array.from(ui.querySelectorAll(sel));
  artEl.querySelectorAll('.brand-svg').forEach((svg) => { svg.innerHTML = markSvg(); });

  /* ---------- build repeated rows ---------- */
  const agentList = $('#agent-list');
  agentList.innerHTML = AGENTS.map((a, i) => `
    <div class="agent" data-i="${i}" style="--ac:${a.color}">
      <div class="ag-top">
        <span class="ag-ic">${icon(a.icon)}</span>
        <span class="ag-name">${a.name}</span>
        <span class="ag-tag">${a.tag}</span>
      </div>
      <div class="ag-sub">${a.sub}</div>
      <div class="ag-desc">${a.desc}</div>
      <div class="ag-metric"><i></i><span class="metric-text"></span></div>
      <span class="ag-rail"></span>
    </div>`).join('');
  const agentEls = $$('.agent').map((el) => ({ el, metric: el.querySelector('.metric-text') }));

  $('#tickers').innerHTML = Array.from({ length: 5 }, () => `
    <div class="tile"><div class="tile-inner">
      <span class="ticker"></span>
      <span class="tile-status"></span>
      <span class="tile-dot"></span>
      <span class="tile-bar"><i></i></span>
    </div></div>`).join('');
  const tileEls = $$('.tile').map((el) => ({
    el, inner: el.querySelector('.tile-inner'), ticker: el.querySelector('.ticker'),
    dot: el.querySelector('.tile-dot'), status: el.querySelector('.tile-status'),
    bar: el.querySelector('.tile-bar i'),
  }));

  $('#act-rows').innerHTML = Array.from({ length: 5 }, () => `
    <div class="act-row">
      <span class="act-time"></span>
      <span class="act-chip"></span>
      <div class="act-main"><b class="act-ticker"></b><span class="act-note"></span></div>
      <span class="act-val"></span>
    </div>`).join('');
  const actEls = $$('.act-row').map((el) => ({
    el, time: el.querySelector('.act-time'), chip: el.querySelector('.act-chip'),
    ticker: el.querySelector('.act-ticker'), note: el.querySelector('.act-note'),
    val: el.querySelector('.act-val'),
  }));

  $('#log-rows').innerHTML = Array.from({ length: 4 }, () => `
    <div class="log-row">
      <span class="lg-time"></span>
      <span class="lg-side"></span>
      <div class="lg-main"><b class="lg-ticker"></b><span class="lg-note"></span></div>
      <span class="lg-size"></span>
      <span class="lg-pnl"></span>
    </div>`).join('');
  const logEls = $$('.log-row').map((el) => ({
    el, time: el.querySelector('.lg-time'), side: el.querySelector('.lg-side'),
    ticker: el.querySelector('.lg-ticker'), note: el.querySelector('.lg-note'),
    size: el.querySelector('.lg-size'), pnl: el.querySelector('.lg-pnl'),
  }));

  const chipsRow = $('#trade-chips');
  chipsRow.innerHTML = ['', '', '', ''].map(() => `<span class="chip"><i></i><span></span></span>`).join('');
  const chipEls = $$('#trade-chips .chip').map((el) => ({ el, i: el.querySelector('i'), t: el.querySelector('span') }));

  const canvas = $('#trade-chart');
  const cctx = canvas.getContext('2d');

  const el = {
    deck: $('#deck'), balance: $('#h-balance'), delta: $('#h-delta'), trades: $('#h-trades'),
    wins: $('#h-wins'), losses: $('#h-losses'), winrate: $('#h-winrate'), timer: $('#h-timer'),
    sGuard: $('#s-guard'), sRoute: $('#s-route'), coGuard: $('#co-guard'), coRoute: $('#co-route'),
    lensPair: $('#lens-pair'), lensPrice: $('#lens-price'), lensChg: $('#lens-chg'),
    actCount: $('#act-count'), logClosed: $('#log-closed'), sessFill: $('#sess-fill'),
    sessKnob: $('#sess-knob'), sessNow: $('#sess-now'), sessWl: $('#sess-wl'), sessWr: $('#sess-wr'),
    sessPnl: $('#sess-pnl'), endcard: artEl.querySelector('#endcard'), fade: artEl.querySelector('#fade'),
  };
  const orbits = $$('.brand-svg .mark-orbit');

  /* ---------- chart ---------- */
  let lastChartBeat = -1;
  const CW = 587;
  const CH = 148;

  function drawChart(state) {
    const c = cctx;
    const ch = state.chart;
    const W = CW;
    const H = CH;
    c.setTransform(2, 0, 0, 2, 0, 0);
    c.clearRect(0, 0, W, H);

    const L = 4;
    const R = 519; // plot right edge, leaves room for price labels
    const T = 13;
    const B = 100; // price zone bottom
    const VB = 138; // volume zone bottom
    const n = ch.pts.length;
    const X = (i) => L + ((R - L) * i) / (n - 1);
    const Y = (v) => T + (1 - v) * (B - T);
    const px = (i) => X(i);
    const py = (v) => Y(v);

    // horizontal grid + right axis labels
    c.font = '500 8px "JetBrains Mono", monospace';
    c.textBaseline = 'middle';
    for (let g = 0; g <= 4; g++) {
      const y = T + ((B - T) * g) / 4;
      c.strokeStyle = 'rgba(255,255,255,0.055)';
      c.lineWidth = 1;
      c.setLineDash([2, 4]);
      c.beginPath();
      c.moveTo(L, y);
      c.lineTo(R, y);
      c.stroke();
      c.setLineDash([]);
      const v = ch.hi - ((ch.hi - ch.lo) * g) / 4 * 1.35;
      c.fillStyle = 'rgba(140,152,170,0.72)';
      c.textAlign = 'left';
      c.fillText(fmtPrice(Math.max(0.0001, v)), R + 8, y);
    }
    // vertical grid
    for (let g = 1; g <= 5; g++) {
      const x = L + ((R - L) * g) / 6;
      c.strokeStyle = 'rgba(255,255,255,0.04)';
      c.beginPath();
      c.moveTo(x, T);
      c.lineTo(x, VB);
      c.stroke();
    }

    // volume bars
    const bw = Math.max(1.2, ((R - L) / n) * 0.52);
    for (let i = 0; i < n; i++) {
      const up = i === 0 || ch.pts[i] >= ch.pts[i - 1];
      const h = 3 + ch.vols[i] * 19;
      c.fillStyle = up ? 'rgba(111,227,196,0.36)' : 'rgba(255,106,77,0.42)';
      c.fillRect(X(i) - bw / 2, VB - h, bw, h);
    }
    // baseline under volume
    c.strokeStyle = 'rgba(255,255,255,0.08)';
    c.beginPath();
    c.moveTo(L, B + 4);
    c.lineTo(R, B + 4);
    c.stroke();

    // area fill under price
    const trace = (arr) => {
      c.beginPath();
      c.moveTo(px(0), py(arr[0]));
      for (let i = 1; i < n - 1; i++) {
        const mx = (px(i) + px(i + 1)) / 2;
        const my = (py(arr[i]) + py(arr[i + 1])) / 2;
        c.quadraticCurveTo(px(i), py(arr[i]), mx, my);
      }
      c.lineTo(px(n - 1), py(arr[n - 1]));
    };
    trace(ch.pts);
    c.lineTo(px(n - 1), B + 4);
    c.lineTo(px(0), B + 4);
    c.closePath();
    const rising = ch.chgPct >= 0;
    const ag = c.createLinearGradient(0, T, 0, B + 4);
    if (rising) {
      ag.addColorStop(0, 'rgba(111,227,196,0.26)');
      ag.addColorStop(0.55, 'rgba(96,190,220,0.09)');
      ag.addColorStop(1, 'rgba(96,190,220,0)');
    } else {
      ag.addColorStop(0, 'rgba(255,122,92,0.24)');
      ag.addColorStop(0.55, 'rgba(255,122,92,0.08)');
      ag.addColorStop(1, 'rgba(255,122,92,0)');
    }
    c.fillStyle = ag;
    c.fill();

    // gold EMA line
    c.save();
    trace(ch.ema);
    c.strokeStyle = 'rgba(255,205,120,0.58)';
    c.lineWidth = 1.15;
    c.lineJoin = 'round';
    c.stroke();
    c.restore();

    // price line with glow (teal → sky when rising, coral when falling)
    c.save();
    c.shadowColor = rising ? 'rgba(111,227,196,0.8)' : 'rgba(255,122,92,0.8)';
    c.shadowBlur = 9;
    trace(ch.pts);
    const lg = c.createLinearGradient(L, 0, R, 0);
    if (rising) {
      lg.addColorStop(0, '#a9f7e6');
      lg.addColorStop(0.55, '#6fe3c4');
      lg.addColorStop(1, '#64c8ff');
    } else {
      lg.addColorStop(0, '#ffd0b8');
      lg.addColorStop(0.55, '#ff8d6e');
      lg.addColorStop(1, '#ff7058');
    }
    c.strokeStyle = lg;
    c.lineWidth = 2;
    c.lineJoin = 'round';
    c.lineCap = 'round';
    c.stroke();
    c.restore();

    // stop / target dashed levels with pills
    const pill = (x, y, text, bg, fg) => {
      c.font = '700 7.5px "JetBrains Mono", monospace';
      const tw = c.measureText(text).width;
      const w = tw + 10;
      c.fillStyle = bg;
      c.beginPath();
      c.roundRect(x, y - 6.5, w, 13, 3);
      c.fill();
      c.fillStyle = fg;
      c.textAlign = 'left';
      c.textBaseline = 'middle';
      c.fillText(text, x + 5, y + 0.5);
    };
    const stopY = T + (B - T) * 0.84;
    const tgtY = T + (B - T) * 0.14;
    c.setLineDash([3, 4]);
    c.strokeStyle = 'rgba(255,106,77,0.5)';
    c.beginPath();
    c.moveTo(L + 36, stopY);
    c.lineTo(R, stopY);
    c.stroke();
    c.strokeStyle = 'rgba(111,227,196,0.45)';
    c.beginPath();
    c.moveTo(L + 36, tgtY);
    c.lineTo(R, tgtY);
    c.stroke();
    c.setLineDash([]);
    pill(L + 1, stopY, 'STOP', 'rgba(255,106,77,0.92)', '#1c0803');
    pill(L + 1, tgtY, 'TP', 'rgba(111,227,196,0.9)', '#04201a');

    // last price marker + pill
    const lx = px(n - 1);
    const ly = py(ch.pts[n - 1]);
    c.save();
    c.shadowColor = 'rgba(255,220,150,0.95)';
    c.shadowBlur = 12;
    c.fillStyle = '#fff3d8';
    c.beginPath();
    c.arc(lx, ly, 2.8, 0, Math.PI * 2);
    c.fill();
    c.strokeStyle = 'rgba(255,207,107,0.55)';
    c.lineWidth = 1;
    c.beginPath();
    c.arc(lx, ly, 5.6, 0, Math.PI * 2);
    c.stroke();
    c.restore();
    c.strokeStyle = 'rgba(255,207,107,0.35)';
    c.setLineDash([2, 3]);
    c.beginPath();
    c.moveTo(lx, ly + 8);
    c.lineTo(lx, B + 4);
    c.stroke();
    c.setLineDash([]);
    // price pill on right axis (vertically clamped)
    const pillY = clamp(ly, T + 6, B - 6);
    c.fillStyle = '#ffcf6b';
    c.beginPath();
    c.roundRect(R + 4, pillY - 7, 45, 14, 3.5);
    c.fill();
    c.beginPath();
    c.moveTo(R + 1, pillY);
    c.lineTo(R + 5, pillY - 4);
    c.lineTo(R + 5, pillY + 4);
    c.closePath();
    c.fill();
    c.fillStyle = '#1a1206';
    c.font = '700 8px "JetBrains Mono", monospace';
    c.textAlign = 'center';
    c.fillText(fmtPrice(ch.last), R + 26.5, pillY + 0.5);

    // tag top-left inside plot
    c.fillStyle = 'rgba(7,10,16,0.72)';
    c.beginPath();
    c.roundRect(L + 1, T - 5, 112, 13, 3);
    c.fill();
    c.fillStyle = 'rgba(255,225,170,0.92)';
    c.font = '600 7.5px "JetBrains Mono", monospace';
    c.textAlign = 'left';
    c.fillText(`${state.focusTile.pair} · 1m`, L + 6, T + 2);
  }

  /* ---------- end card ---------- */
  const ecName = el.endcard.querySelector('.ec-name');
  const ecSub = el.endcard.querySelector('.ec-sub');
  const ecTag = el.endcard.querySelector('.ec-tag');
  const ecNote = el.endcard.querySelector('.ec-note');
  const ecMark = el.endcard.querySelector('.ec-mark');
  const ecRule = el.endcard.querySelector('.ec-rule');

  /* ---------- update ---------- */
  const T_END_IN = T_GROW + 0.15;
  const T_END_OUT = DURATION - 0.95;

  function update(state, t, pointer = { x: 0, y: 0 }) {
    const s = state;

    /* topbar + equity */
    el.balance.textContent = fmtUSD(s.bal);
    el.delta.textContent = fmtSignedUSD(s.pnl);
    el.trades.textContent = s.trades;
    el.wins.textContent = s.wins;
    el.losses.textContent = s.losses;
    el.winrate.textContent = `${s.winRate.toFixed(1)}%`;
    el.timer.textContent = s.timer;

    /* agent pipeline */
    for (let i = 0; i < agentEls.length; i++) {
      agentEls[i].el.classList.toggle('is-active', i === s.activeAgent);
    }
    const tiles = s.tiles;
    agentEls[0].metric.textContent = `Next ${tiles[(s.focusIndex + 2) % 5].ticker} · ${s.sigma}σ`;
    agentEls[1].metric.textContent = `Exposure capped · ${s.lock}%`;
    agentEls[2].metric.textContent = `${s.alloc}% of ${fmtUSD(s.bal)}`;
    agentEls[3].metric.textContent = `Paper fill · 0.04% slip`;
    agentEls[4].metric.textContent = `Entry #${s.journal} logged`;
    agentEls[5].metric.textContent = `${s.trades} exits reconciled`;

    /* market tape */
    const eBeat = easeOutCubic(clamp(s.pBeat / 0.24, 0, 1));
    for (let i = 0; i < 5; i++) {
      const d = tiles[i];
      const te = tileEls[i];
      te.ticker.textContent = d.ticker;
      te.status.textContent = d.text;
      te.dot.style.background = d.dot;
      te.dot.style.boxShadow = `0 0 10px ${d.dot}`;
      te.bar.style.width = `${Math.round(d.meter * 100)}%`;
      te.bar.style.background = d.dot;
      te.inner.style.opacity = String(0.14 + 0.86 * eBeat);
      te.inner.style.transform = `translateY(${(1 - eBeat) * -5}px)`;
      te.el.classList.toggle('is-focus', i === s.focusIndex);
    }

    /* 3D callouts */
    el.sGuard.textContent = `${s.lock}% exposure locked`;
    el.sRoute.textContent = `paper fill · ${9 + (s.journal % 7)}ms`;
    el.coGuard.classList.toggle('is-live', s.activeAgent === 1);
    el.coRoute.classList.toggle('is-live', s.activeAgent === 3);

    /* market lens */
    el.lensPair.textContent = s.chartPair;
    el.lensPrice.textContent = '$' + fmtPrice(s.chart.last);
    const chg = s.chart.chgPct;
    el.lensChg.textContent = `${chg >= 0 ? '+' : '−'}${Math.abs(chg).toFixed(2)}%`;
    el.lensChg.className = `lens-chg ${chg >= 0 ? 'up' : 'down'}`;
    if (s.beat !== lastChartBeat) {
      lastChartBeat = s.beat;
      drawChart(s);
    }
    const chipTones = [tiles[0].dot, tiles[1].dot, '#ffd58a', '#7cc8ff'];
    const chipTexts = [
      `${tiles[0].ticker} ${tiles[0].text}`,
      `${tiles[1].ticker} ${tiles[1].text}`,
      `size ${s.alloc}%`,
      'paper series',
    ];
    chipEls.forEach((c, i) => {
      c.t.textContent = chipTexts[i];
      c.i.style.background = chipTones[i];
      c.el.style.opacity = String(0.35 + 0.65 * eBeat);
    });

    /* decision tape */
    el.actCount.textContent = `${fmtInt(128 + s.actBeat * 7)} events`;
    for (let i = 0; i < 5; i++) {
      const ev = s.events[i];
      const a = actEls[i];
      a.time.textContent = ev.time;
      a.chip.textContent = ev.tag;
      a.chip.className = `act-chip ${ev.cls}`;
      a.ticker.textContent = ev.ticker;
      a.note.textContent = ev.note;
      a.val.textContent = ev.value;
      a.val.className = `act-val ${ev.tone}`;
      if (i === 0) {
        const e = easeOutCubic(clamp(s.pAct / 0.22, 0, 1));
        a.el.style.opacity = String(0.05 + 0.95 * e);
        a.el.style.transform = `translateY(${(1 - e) * -6}px)`;
      } else {
        a.el.style.opacity = '1';
        a.el.style.transform = 'none';
      }
    }

    /* session ledger */
    el.sessFill.style.width = `${(s.u * 100).toFixed(2)}%`;
    el.sessKnob.style.left = `calc(${(s.u * 100).toFixed(2)}% - 5px)`;
    el.sessNow.textContent = fmtUSD(s.bal);
    el.sessWl.textContent = `${s.wins} W / ${s.losses} L`;
    el.sessWr.textContent = `${s.winRate.toFixed(1)}%`;
    el.sessPnl.textContent = fmtSignedUSD(s.pnl);

    el.logClosed.textContent = s.trades;
    for (let i = 0; i < 4; i++) {
      const r = s.logRows[i];
      const l = logEls[i];
      l.time.textContent = r.time;
      l.side.textContent = r.side;
      l.side.className = `lg-side ${r.sideCls}`;
      l.ticker.textContent = r.ticker;
      l.note.textContent = r.note;
      l.size.textContent = r.size;
      l.pnl.textContent = r.pnlText;
      l.pnl.className = `lg-pnl ${r.pnlCls}`;
      l.el.classList.toggle('is-active', i === 0);
    }
    const lr = easeOutCubic(clamp(s.pBeat / 0.26, 0, 1));
    logEls[0].el.style.opacity = String(0.08 + 0.92 * lr);
    logEls[0].el.style.transform = `translateY(${(1 - lr) * -8}px)`;
    for (let i = 1; i < 4; i++) {
      logEls[i].el.style.opacity = '1';
      logEls[i].el.style.transform = 'none';
    }

    /* end card + dimming + fades */
    const ecIn = clamp((t - T_END_IN) / 0.85, 0, 1);
    const ecOut = clamp((t - T_END_OUT) / 0.8, 0, 1);
    const ec = easeOutCubic(ecIn) * (1 - easeInOut(ecOut));
    el.endcard.style.opacity = ec.toFixed(3);
    el.endcard.style.visibility = ec > 0.002 ? 'visible' : 'hidden';
    const ecRise = (1 - easeOutCubic(ecIn)) * 34 - easeInOut(ecOut) * 18;
    const ecScale = 0.955 + 0.045 * easeOutCubic(ecIn) - 0.025 * easeInOut(ecOut);
    el.endcard.style.transform = `translateY(${ecRise.toFixed(2)}px) scale(${ecScale.toFixed(4)})`;
    ecName.style.letterSpacing = `${(0.34 - 0.16 * easeOutCubic(ecIn)).toFixed(3)}em`;
    ecSub.style.opacity = clamp((ecIn - 0.25) / 0.5, 0, 1).toFixed(3);
    ecTag.style.opacity = clamp((ecIn - 0.45) / 0.45, 0, 1).toFixed(3);
    ecNote.style.opacity = clamp((ecIn - 0.6) / 0.4, 0, 1).toFixed(3);
    ecMark.style.transform = `scale(${(0.8 + 0.2 * easeOutCubic(ecIn)).toFixed(4)})`;
    ecRule.style.transform = `scaleX(${easeOutCubic(clamp((ecIn - 0.15) / 0.6, 0, 1)).toFixed(4)})`;

    // clear the desk slightly ahead of the title so the two never stack legibly
    const dim = easeInOut(clamp((t - T_END_IN + 0.05) / 0.5, 0, 1));
    ui.style.opacity = String(lerp(1, 0.1, dim));
    ui.style.filter = dim > 0.01 ? `blur(${(dim * 3.2).toFixed(2)}px)` : 'none';

    // intro/outro black fade
    const fadeIn = 1 - clamp(t / 0.4, 0, 1);
    const fadeOut = clamp((t - (DURATION - 0.55)) / 0.5, 0, 1);
    el.fade.style.opacity = String(Math.max(fadeIn, easeInOut(fadeOut)));

    /* deck tilt + mark rotation */
    const rx = Math.cos(t * 0.42) * 0.72 + pointer.y * 0.9;
    const ry = Math.sin(t * 0.36) * 1.05 + pointer.x * 1.7;
    const sc = 1 - 0.018 * dim;
    el.deck.style.transform = `rotateX(${rx.toFixed(3)}deg) rotateY(${ry.toFixed(3)}deg) scale(${sc.toFixed(4)})`;
    orbits.forEach((k, i) => { k.setAttribute('transform', `rotate(${(i % 2 ? -1 : 1) * t * 16 + (i % 2) * 18})`); });
  }

  return { update, drawChart };
}
