'use strict';

/** Shadow-DOM floating panel for the OmniTrader AI Analyzer. */
(() => {
  const OT = (globalThis.__otAnalyzer = globalThis.__otAnalyzer || {});
  if (OT.Panel) return;
  const F = OT.fmt;
  const TIMEFRAMES = ['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M'];
  const EXTRA_CSS = `
.mini-price { display: none; font-size: 11.5px; font-weight: 700; color: #f5c451; white-space: nowrap; font-variant-numeric: tabular-nums; }
.wrap.collapsed .mini-price { display: inline; }
.toast { position: absolute; left: 50%; bottom: 12px; transform: translateX(-50%); background: #1e293b; color: #f8fafc; font-size: 11px; padding: 5px 10px; border-radius: 999px; border: 1px solid rgba(148,163,184,0.35); box-shadow: 0 6px 18px rgba(0,0,0,0.4); pointer-events: none; opacity: 0; transition: opacity 0.2s; white-space: nowrap; max-width: 92%; overflow: hidden; text-overflow: ellipsis; }
.toast.show { opacity: 1; }
.banner { border-radius: 9px; padding: 7px 9px; font-size: 11px; margin-bottom: 8px; display: flex; align-items: flex-start; gap: 7px; }
.banner.warn { background: rgba(251,191,36,0.08); border: 1px solid rgba(251,191,36,0.28); color: #fde68a; }
.banner.err { background: rgba(248,113,113,0.08); border: 1px solid rgba(248,113,113,0.32); color: #fecaca; }
.banner button { margin: 0 0 0 auto; flex: 0 0 auto; }
.mini-btn { appearance: none; background: rgba(255,255,255,0.06); border: 1px solid rgba(148,163,184,0.3); color: #e7ecf3; border-radius: 6px; padding: 2px 7px; font-size: 10.5px; font-weight: 600; cursor: pointer; }
.mini-btn:hover { background: rgba(255,255,255,0.12); }
`;

  class Panel {
    constructor(options) {
      this.o = options || {};
      this.mounted = false;
      this.collapsed = false;
      this.model = null;
      this.wrap = null;
      this.host = null;
      this.shadow = null;
      this.symbolFocused = false;
      this.toastTimer = null;
      this._onResize = () => this.clampPosition();
      this._onHeadMove = (e) => this.onHeadMove(e);
      this._onHeadUp = (e) => this.onHeadUp(e);
    }

    mount(ui) {
      if (this.mounted) return;
      // Remove any stale panel left by an orphaned content script (after an
      // extension reload/update) so the fresh panel is the only one on screen.
      try {
        const stale = document.querySelectorAll('#omnitrader-ai-analyzer-root');
        for (const node of stale) node.remove();
      } catch (_err) {
        /* ignore cleanup errors */
      }
      const host = document.createElement('div');
      host.id = 'omnitrader-ai-analyzer-root';
      host.setAttribute('data-omnitrader-analyzer', '1');
      const shadow = host.attachShadow({ mode: 'open' });
      const style = document.createElement('style');
      style.textContent = (OT.PANEL_CSS || '') + EXTRA_CSS;
      shadow.appendChild(style);

      const wrap = F.el('div', 'wrap');
      const card = F.el('div', 'card');

      // Header
      const head = F.el('div', 'head');
      head.title = 'Drag to move';
      const logo = F.el('div', 'logo', 'OT');
      const title = F.el('div', 'title', 'OmniTrader AI');
      const mini = F.el('span', 'mini-price');
      mini.id = 'otMiniPrice';
      const pill = F.el('span', 'paper-pill', 'Paper only');
      const spacer = F.el('div', 'spacer');
      const refreshBtn = F.el('button', 'icon-btn hide-collapsed', '↻');
      refreshBtn.type = 'button';
      refreshBtn.title = 'Refresh analysis now';
      refreshBtn.setAttribute('aria-label', 'Refresh analysis');
      refreshBtn.addEventListener('click', () => this.o.onRefresh && this.o.onRefresh());
      const collapseBtn = F.el('button', 'icon-btn', '–');
      collapseBtn.type = 'button';
      collapseBtn.title = 'Collapse / expand';
      collapseBtn.setAttribute('aria-label', 'Collapse or expand panel');
      collapseBtn.addEventListener('click', () => this.setCollapsed(!this.collapsed, true));
      const settingsBtn = F.el('button', 'icon-btn hide-collapsed', '⚙');
      settingsBtn.type = 'button';
      settingsBtn.title = 'Sign in / extension settings (opens extension popup)';
      settingsBtn.setAttribute('aria-label', 'Open extension settings');
      settingsBtn.addEventListener('click', () => this.o.onOpenSettings && this.o.onOpenSettings());
      const closeBtn = F.el('button', 'icon-btn hide-collapsed', '✕');
      closeBtn.type = 'button';
      closeBtn.title = 'Hide until reload (reopen from the extension icon)';
      closeBtn.setAttribute('aria-label', 'Hide analyzer panel');
      closeBtn.addEventListener('click', () => this.o.onClose && this.o.onClose());
      head.append(logo, title, mini, pill, spacer, refreshBtn, collapseBtn, settingsBtn, closeBtn);
      head.addEventListener('pointerdown', (e) => this.onHeadDown(e));

      // Subbar: symbol + auto toggle + site
      const subbar = F.el('div', 'subbar');
      const input = F.el('input', 'symbol-input');
      input.type = 'text';
      input.id = 'otSymbolInput';
      input.placeholder = 'Symbol, e.g. XAUUSD (Enter)';
      input.maxLength = 40;
      input.autocomplete = 'off';
      input.spellcheck = false;
      input.setAttribute('aria-label', 'Symbol to analyze');
      input.addEventListener('focus', () => { this.symbolFocused = true; });
      input.addEventListener('blur', () => { this.symbolFocused = false; });
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          input.blur();
          const raw = input.value.trim();
          if (raw && this.o.onSymbolSubmit) this.o.onSymbolSubmit(raw);
        } else if (e.key === 'Escape') {
          input.blur();
          if (this.model) this.syncSymbolInput(this.model);
        }
      });
      const autoBtn = F.el('button', 'tag auto btn-like on', 'AUTO');
      autoBtn.type = 'button';
      autoBtn.id = 'otAutoBtn';
      autoBtn.title = 'Auto-detect symbol from the host page';
      autoBtn.addEventListener('click', () => this.o.onAutoDetect && this.o.onAutoDetect());
      const siteTag = F.el('span', 'tag');
      siteTag.id = 'otSiteTag';
      subbar.append(input, autoBtn, siteTag);

      // Body + footer
      const body = F.el('div', 'body');
      body.id = 'otBody';
      body.addEventListener('click', (e) => this.onBodyClick(e));
      const foot = F.el('div', 'footer');
      const disc = F.el('div', 'disc', 'Paper-only educational analysis · Not investment advice · No orders are placed.');
      const footRow = F.el('div', 'foot-row');
      const updated = F.el('span', '', 'Not analyzed yet');
      updated.id = 'otUpdated';
      const link = F.el('a', '', 'Open OmniTrader');
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.id = 'otOpenApp';
      const mirrorLink = F.el('a', '', 'Live Mirror');
      mirrorLink.target = '_blank';
      mirrorLink.rel = 'noopener noreferrer';
      mirrorLink.id = 'otOpenMirror';
      mirrorLink.title = 'Open the OmniTrader Live Mirror tab — streams this chart page live feed from the extension';
      const footSettings = F.el('button', 'mini-btn', 'Settings');
      footSettings.type = 'button';
      footSettings.addEventListener('click', () => this.o.onOpenSettings && this.o.onOpenSettings());
      footRow.append(updated, F.el('span', '', '·'), link, F.el('span', '', '·'), mirrorLink, F.el('span', '', '·'), footSettings);
      foot.append(disc, footRow);

      const toast = F.el('div', 'toast');
      toast.id = 'otToast';
      card.append(head, subbar, body, foot, toast);
      wrap.appendChild(card);
      shadow.appendChild(wrap);

      (document.documentElement || document.body).appendChild(host);

      this.host = host;
      this.shadow = shadow;
      this.wrap = wrap;
      this.head = head;
      this.body = body;
      this.input = input;
      this.autoBtn = autoBtn;
      this.siteTag = siteTag;
      this.mini = mini;
      this.refreshBtn = refreshBtn;
      this.updated = updated;
      this.link = link;
      this.mirrorLink = mirrorLink;
      this.toast = toast;
      this.mounted = true;

      window.addEventListener('resize', this._onResize, { passive: true });
      if (ui) {
        if (typeof ui.x === 'number' && typeof ui.y === 'number') this.applyPosition(ui.x, ui.y);
        if (ui.collapsed === true) this.setCollapsed(true, false);
      }
      this._submittedRaw = null;
    }

    destroy() {
      if (!this.mounted) return;
      window.removeEventListener('resize', this._onResize);
      if (this.head) {
        this.head.removeEventListener('pointermove', this._onHeadMove);
        this.head.removeEventListener('pointerup', this._onHeadUp);
        this.head.removeEventListener('pointercancel', this._onHeadUp);
      }
      if (this.host && this.host.parentNode) this.host.parentNode.removeChild(this.host);
      this.mounted = false;
      this.host = this.shadow = this.wrap = null;
    }

    setFooterText(text) {
      if (this.updated) this.updated.textContent = String(text || '');
    }

    showToast(text) {
      if (!this.toast) return;
      this.toast.textContent = String(text || '');
      this.toast.classList.add('show');
      if (this.toastTimer) clearTimeout(this.toastTimer);
      this.toastTimer = setTimeout(() => {
        if (this.toast) this.toast.classList.remove('show');
      }, 2600);
    }

    /* ----------------------------- drag / UI ----------------------------- */
    onHeadDown(e) {
      if (e.button !== 0) return;
      if (e.target && e.target.closest && e.target.closest('button, input, a, select')) return;
      const rect = this.wrap.getBoundingClientRect();
      this.drag = { dx: e.clientX - rect.left, dy: e.clientY - rect.top, moved: false };
      this.head.classList.add('dragging');
      try { this.head.setPointerCapture(e.pointerId); } catch (_err) { /* ignore */ }
      this.head.addEventListener('pointermove', this._onHeadMove);
      this.head.addEventListener('pointerup', this._onHeadUp);
      this.head.addEventListener('pointercancel', this._onHeadUp);
      e.preventDefault();
    }

    onHeadMove(e) {
      if (!this.drag) return;
      const rect = this.wrap.getBoundingClientRect();
      const maxX = Math.max(4, window.innerWidth - rect.width - 4);
      const maxY = Math.max(4, window.innerHeight - rect.height - 4);
      const x = Math.min(maxX, Math.max(4, e.clientX - this.drag.dx));
      const y = Math.min(maxY, Math.max(4, e.clientY - this.drag.dy));
      this.drag.moved = true;
      this.applyPosition(x, y);
    }

    onHeadUp(e) {
      if (!this.drag) return;
      const moved = this.drag.moved;
      this.drag = null;
      this.head.classList.remove('dragging');
      try { this.head.releasePointerCapture(e.pointerId); } catch (_err) { /* ignore */ }
      this.head.removeEventListener('pointermove', this._onHeadMove);
      this.head.removeEventListener('pointerup', this._onHeadUp);
      this.head.removeEventListener('pointercancel', this._onHeadUp);
      if (moved) this.emitUi();
    }

    applyPosition(x, y) {
      if (!this.wrap) return;
      this.wrap.style.left = Math.round(x) + 'px';
      this.wrap.style.top = Math.round(y) + 'px';
      this.wrap.style.right = 'auto';
    }

    clampPosition() {
      if (!this.wrap || !this.wrap.style.left) return;
      const rect = this.wrap.getBoundingClientRect();
      const maxX = Math.max(4, window.innerWidth - rect.width - 4);
      const maxY = Math.max(4, window.innerHeight - rect.height - 4);
      this.applyPosition(Math.min(maxX, Math.max(4, rect.left)), Math.min(maxY, Math.max(4, rect.top)));
    }

    currentUi() {
      let x = null;
      let y = null;
      if (this.wrap && this.wrap.style.left) {
        const rect = this.wrap.getBoundingClientRect();
        x = Math.round(rect.left);
        y = Math.round(rect.top);
      }
      return { collapsed: this.collapsed, x, y };
    }

    emitUi() {
      if (this.o.onUiChange) this.o.onUiChange(this.currentUi());
    }

    setCollapsed(collapsed, persist) {
      this.collapsed = Boolean(collapsed);
      if (this.wrap) this.wrap.classList.toggle('collapsed', this.collapsed);
      const btn = this.head && this.head.querySelectorAll('button')[1];
      if (btn) {
        btn.textContent = this.collapsed ? '+' : '–';
        btn.title = this.collapsed ? 'Expand panel' : 'Collapse panel';
      }
      if (this.collapsed) this.clampPosition();
      if (persist) this.emitUi();
    }

    /* ------------------------------ input -------------------------------- */
    syncSymbolInput(model) {
      if (!this.input || this.symbolFocused) return;
      const value = model.manual || model.detection.symbol || '';
      if (this.input.value !== value) this.input.value = value;
    }

    onBodyClick(e) {
      const target = e.target && e.target.closest ? e.target : null;
      if (!target) return;
      const tfBtn = target.closest('[data-tf]');
      if (tfBtn) {
        const tf = tfBtn.getAttribute('data-tf');
        if (tf && this.o.onTimeframeChange) this.o.onTimeframeChange(tf);
        return;
      }
      const retry = target.closest('[data-action="retry"]');
      if (retry && this.o.onRefresh) this.o.onRefresh();
    }

    /* ------------------------------ rendering ----------------------------- */
    render(model) {
      if (!this.mounted) return;
      this.model = model;
      const det = model.detection || {};
      const settings = model.settings || {};
      const data = model.data || null;

      // Header mini price + refresh spinner
      if (data && data.live && typeof data.live.price === 'number') {
        this.mini.textContent = (data.symbol || '') + ' ' + F.fmtPrice(data.live.price, data.precision);
      } else {
        this.mini.textContent = det.symbol || '';
      }
      this.refreshBtn.classList.toggle('spin', Boolean(model.loading));
      this.refreshBtn.disabled = Boolean(model.loading);

      // Subbar
      this.syncSymbolInput(model);
      this.autoBtn.classList.toggle('on', !model.manual);
      this.autoBtn.textContent = model.manual ? 'MANUAL' : 'AUTO';
      this.autoBtn.title = model.manual
        ? 'Manual symbol is locked — click to follow page detection again'
        : 'Following page detection — type a symbol and press Enter to lock manually';
      this.siteTag.textContent = det.siteLabel || 'Page';
      this.siteTag.title = 'Detected via ' + (det.symbolSource || 'none') + ' on ' + (det.host || 'page');

      // Footer link + updated
      const safeUrl = F.safeHttpUrl(settings.backendUrl || '');
      if (safeUrl) {
        this.link.href = safeUrl;
        this.link.style.display = '';
        if (this.mirrorLink) {
          this.mirrorLink.href = safeUrl.replace(/\/+$/, '') + '/mirror';
          this.mirrorLink.style.display = '';
        }
      } else {
        this.link.removeAttribute('href');
        this.link.style.display = 'none';
        if (this.mirrorLink) {
          this.mirrorLink.removeAttribute('href');
          this.mirrorLink.style.display = 'none';
        }
      }
      const parts = [];
      if (data && data.generated_at) parts.push('Updated ' + F.fmtTime(data.generated_at));
      else if (model.updatedAt) parts.push('Updated ' + F.fmtTime(new Date(model.updatedAt).toISOString()));
      if (typeof model.countdown === 'number' && settings.autoRefresh !== false) parts.push('next in ' + model.countdown + 's');
      this.updated.textContent = parts.length ? parts.join(' · ') : 'Not analyzed yet';
      const disc = this.shadow.querySelector('.disc');
      if (disc) disc.title = (data && data.disclaimer) || '';

      this.renderBody(model);
    }

    renderBody(model) {
      const body = this.body;
      F.clear(body);
      const data = model.data;

      if (model.needsLogin) {
        const box = F.el('div', 'auth-box');
        box.append(F.el('strong', '', 'Sign in to OmniTrader'));
        box.append(document.createTextNode(
          'Click the OmniTrader extension icon in your browser toolbar, sign in once with your local app account, then press ↻ here. ' +
          'Credentials are only entered in the extension popup, never on this page.'
        ));
        const btn = F.el('button', 'btn gold', 'Retry');
        btn.type = 'button';
        btn.setAttribute('data-action', 'retry');
        box.append(btn);
        body.append(box);
        if (!data) return;
      }

      if (model.error) {
        const banner = F.el('div', 'banner err');
        const txt = F.el('span', '', model.error);
        txt.style.flex = '1 1 auto';
        const retry = F.el('button', 'mini-btn', 'Retry');
        retry.type = 'button';
        retry.setAttribute('data-action', 'retry');
        banner.append(txt, retry);
        body.append(banner);
      }

      if (model.loading && !data) {
        const loading = F.el('div', 'loading');
        loading.append(F.el('span', 'spin', '◌'), F.el('span', '', 'Reading host page feed + multi-timeframe analysis…'));
        body.append(loading);
        body.append(F.el('div', 'skeleton'));
        body.append(F.el('div', 'skeleton'));
        body.append(F.el('div', 'skeleton'));
        return;
      }

      if (!data) {
        if (!model.error && !model.needsLogin) {
          body.append(F.el('div', 'empty',
            'No symbol detected on this page yet. Type one above (e.g. XAUUSD, EURUSD, BTC/USDT) and press Enter — ' +
            'or open a chart on TradingView, HFM, Exness, MT5 WebTrader or HeatCharting.'));
        }
        return;
      }

      this.renderAnalysis(data, model);
    }

    section(titleText) {
      const sec = F.el('div', 'section');
      if (titleText) sec.append(F.el('div', 'section-title', titleText));
      return sec;
    }

    renderAnalysis(data, model) {
      const body = this.body;
      const precision = Number.isInteger(data.precision) ? data.precision : 2;
      const live = data.live || {};
      const focus = data.interval || (model.settings && model.settings.timeframe) || '15m';

      // Heading
      const headSec = this.section();
      const nameLine = F.el('div', 'section-title', (data.symbol || '') + (data.name ? ' · ' + data.name : ''));
      nameLine.style.color = '#cbd5e1';
      nameLine.style.letterSpacing = '0.3px';
      nameLine.style.fontSize = '10.5px';
      nameLine.style.textTransform = 'none';
      nameLine.style.marginBottom = '2px';
      headSec.append(nameLine);

      // --- Hero: price captured from the host chart page's own feed ---
      const hostMode = data.feed_source === 'host_page' || live.feed_origin === 'host_chart_page';
      const hero = F.el('div', 'hero');
      const pcol = F.el('div', 'price-col');
      const priceLine = F.el('div', 'price');
      priceLine.append(document.createTextNode(F.fmtPrice(live.price, precision)));
      if (data.currency) priceLine.append(F.el('small', '', data.currency));
      pcol.append(priceLine);

      const meta1 = F.el('div', 'price-meta');
      const change = typeof live.change === 'number' ? live.change : null;
      const changePct = typeof live.change_pct === 'number' ? live.change_pct : null;
      if (change !== null || changePct !== null) {
        const cls = (changePct || 0) > 0 ? 'up' : (changePct || 0) < 0 ? 'down' : '';
        meta1.append(F.el('span', 'chg ' + cls,
          F.fmtSigned(change === null ? 0 : change, precision) + ' (' + F.fmtPct(changePct === null ? 0 : changePct) + ')'));
      }
      const stCls = F.statusClass(live.unverified ? 'unknown' : live.status);
      const stPill = F.el('span', 'live-pill ' + stCls);
      const dot = F.el('span', 'dot' + (stCls === 'live' ? ' pulse' : ''));
      const stTxt = live.unverified ? 'unverified' : (live.market_closed ? 'closed' : String(live.status || 'unknown'));
      stPill.append(dot, document.createTextNode(' ' + stTxt));
      if (live.unverified) stPill.title = 'Price read from displayed page text (DOM/title); freshness cannot be verified from an update stream.';
      meta1.append(stPill);
      pcol.append(meta1);

      const meta2 = F.el('div', 'price-meta');
      const srcTxt = hostMode ? 'Host chart page' : F.sourceLabel(live.source || live.quote_source);
      const hostSrcTxt = hostMode && typeof live.host_source === 'string' ? live.host_source.trim() : '';
      const ageTxt = typeof live.tick_age_seconds === 'number' ? 'tick ' + F.fmtAge(live.tick_age_seconds) : 'tick age n/a';
      meta2.append(F.el('span', '', 'Feed: ' + srcTxt + (hostSrcTxt ? ' · ' + hostSrcTxt : '') + ' · ' + ageTxt));
      pcol.append(meta2);
      if (hostMode) {
        const prov = F.el('div', 'page-delta');
        prov.textContent = 'Host chart page feed only · OmniTrader market feed not used';
        pcol.append(prov);
      }
      if (hostMode && live.price_from === 'host_bars_last_close') {
        const barLine = F.el('div', 'page-delta');
        barLine.textContent = 'No host quote captured · price is the last close of the host bars';
        pcol.append(barLine);
      }

      if (typeof live.bid === 'number' && typeof live.ask === 'number') {
        const bbo = F.el('div', 'price-meta');
        bbo.append(F.el('span', '', 'BBO ' + F.fmtPrice(live.bid, precision) + ' / ' + F.fmtPrice(live.ask, precision) + ' (mid shown)'));
        pcol.append(bbo);
      }

      // Approximate page text vs the captured feed (display only; never used
      // in analysis). Skipped when the feed price itself came from page text.
      const pagePrice = model.detection && model.detection.pagePrice;
      if (
        !live.unverified &&
        typeof pagePrice === 'number' && Number.isFinite(pagePrice) && pagePrice > 0 &&
        typeof live.price === 'number' && live.price > 0 &&
        Math.abs(pagePrice - live.price) / live.price < 0.25
      ) {
        const diff = live.price - pagePrice;
        const deltaLine = F.el('div', 'page-delta');
        deltaLine.title = 'Approximate price text read from the host page (best effort, display only), compared with the captured host feed price. The analysis uses the captured feed only.';
        deltaLine.append(document.createTextNode('Page text ~' + F.fmtPrice(pagePrice, precision) + ' · '));
        deltaLine.append(F.el('b', '', (diff >= 0 ? '+' : '') + F.fmtPrice(diff, precision) + ' vs captured feed'));
        pcol.append(deltaLine);
      }
      hero.append(pcol);
      headSec.append(hero);
      body.append(headSec);

      // --- Signal / consensus ---
      const sig = data.signal || {};
      const sigSec = this.section('Multi-timeframe lean · paper only');
      const card = F.el('div', 'signal-card');
      const sigHead = F.el('div', 'signal-head');
      const action = String(sig.action || 'HOLD').toUpperCase();
      sigHead.append(F.el('span', 'badge ' + F.actionClass(action), action));
      sigHead.append(F.el('span', 'signal-label', sig.label || 'Neutral / wait'));
      card.append(sigHead);
      if (sig.summary) card.append(F.el('div', 'signal-summary', sig.summary));

      const meter = F.el('div', 'meter');
      const addMeter = (label, value, isPct) => {
        const row = F.el('div', 'meter-row');
        const pct = Math.max(0, Math.min(100, Math.round((Number(value) || 0) * (isPct ? 100 : 50))));
        const top = F.el('div', '', label + ' ' + (Number(value) || 0).toFixed(2));
        const bar = F.el('div', 'meter-bar');
        const fill = F.el('div', 'meter-fill');
        fill.style.width = pct + '%';
        bar.append(fill);
        row.append(top, bar);
        meter.append(row);
      };
      addMeter('Confidence', sig.confidence, true);
      addMeter('Agreement', sig.agreement, true);
      card.append(meter);

      const tfGrid = F.el('div', 'tf-grid');
      const frames = data.timeframes || {};
      for (const iv of Object.keys(frames)) {
        const frame = frames[iv] || {};
        const cell = F.el('div', 'tf-cell');
        cell.append(F.el('span', 'tf', iv));
        const act = frame.available ? String(frame.action || 'HOLD').toUpperCase() : '—';
        cell.append(F.el('span', 'act ' + (frame.available ? F.actionClass(act) : 'hold'), act));
        const hc = frame.high_conviction || {};
        let note = '';
        if (frame.available) {
          if (hc.passed) note = 'HC ✓';
          else note = F.fmtSigned(Number(frame.score) || 0, 2);
        } else {
          note = frame.error === 'not_provided_by_host' ? 'not on page' : 'no host data';
        }
        const noteEl = F.el('span', 'tfnote', note);
        if (hc.passed) noteEl.style.color = '#f5c451';
        if (frame.available) {
          const originTxt = frame.origin === 'host_derived' && frame.derived_from
            ? ' · derived from host ' + frame.derived_from
            : ' · host page';
          cell.title = iv + ': ' + act + ' · score ' + F.fmtSigned(Number(frame.score) || 0, 2) + ' · confidence ' + Math.round((Number(frame.confidence) || 0) * 100) + '%' + originTxt;
        } else {
          cell.title = iv + ': ' + (frame.note || (frame.error === 'not_provided_by_host' ? 'Not provided by the host chart page.' : 'No host chart bars for this timeframe.'));
        }
        cell.append(noteEl);
        tfGrid.append(cell);
      }
      card.append(tfGrid);
      const hcSummary = sig.high_conviction || {};
      const hcLine = F.el('div', 'news-meta');
      hcLine.style.marginTop = '6px';
      hcLine.textContent = 'Strict high-conviction filter passed on ' + (hcSummary.passed || 0) + '/' + (hcSummary.total || 0) + ' timeframes. Raw lean is informational, not a trade signal.';
      card.append(hcLine);
      sigSec.append(card);
      body.append(sigSec);

      // --- Focus timeframe ---
      const tfSec = this.section('Focus timeframe (levels + plan)');
      const chips = F.el('div', 'chips');
      for (const iv of TIMEFRAMES) {
        const chip = F.el('button', 'chip' + (iv === focus ? ' active' : ''), iv);
        chip.type = 'button';
        chip.setAttribute('data-tf', iv);
        chip.title = 'Re-analyze with ' + iv + ' as the focus timeframe';
        chips.append(chip);
      }
      tfSec.append(chips);
      body.append(tfSec);

      // --- Levels + illustrative paper plan ---
      const levels = data.levels;
      const plan = data.paper_plan;
      if (levels) {
        const lvSec = this.section('Structure levels');
        const ind = ((data.timeframes || {})[focus] || {}).indicators || {};
        const atrTxt = typeof levels.atr === 'number'
          ? 'ATR ' + F.fmtPrice(levels.atr, precision) + (typeof ind.atr_pct === 'number' ? ' (' + ind.atr_pct.toFixed(2) + '%)' : '')
          : '';
        if (atrTxt) {
          const meta = F.el('div', 'news-meta', atrTxt + ' on ' + focus);
          meta.style.marginBottom = '6px';
          lvSec.append(meta);
        }
        const grid = F.el('div', 'levels-grid');
        const mkBox = (title, rows, cls) => {
          const box = F.el('div', 'level-box');
          box.append(el4('h4', title));
          if (!rows || !rows.length) {
            box.append(F.el('div', 'empty', 'None nearby'));
            return box;
          }
          for (const row of rows.slice(0, 3)) {
            const r = F.el('div', 'level-row');
            r.append(F.el('span', 'k', (row.kind || 'level') + (row.touches ? ' ×' + row.touches : '')));
            r.append(F.el('span', 'v ' + cls, F.fmtPrice(row.price, precision)));
            box.append(r);
          }
          return box;
        };
        grid.append(mkBox('Resistance', levels.resistances, 'res'));
        grid.append(mkBox('Support', levels.supports, 'sup'));
        lvSec.append(grid);

        if (plan && plan.entry) {
          const planBox = F.el('div', 'plan');
          const ph = F.el('div', 'plan-head');
          ph.append(F.el('span', '', 'Illustrative ATR plan · paper only'));
          const bias = String(plan.bias || '').toLowerCase();
          ph.append(F.el('span', '', bias === 'long' ? 'Long bias' : bias === 'short' ? 'Short bias' : ''));
          planBox.append(ph);
          const pg = F.el('div', 'plan-grid');
          const pcell = (k, v) => {
            const c = F.el('div', 'plan-cell');
            c.append(F.el('span', 'k', k), F.el('span', 'v', v));
            return c;
          };
          pg.append(pcell('Entry', F.fmtPrice(plan.entry, precision)));
          pg.append(pcell('Stop', F.fmtPrice(plan.stop, precision)));
          pg.append(pcell('Target 1', F.fmtPrice(plan.tp1, precision)));
          pg.append(pcell('Target 2', F.fmtPrice(plan.tp2, precision)));
          planBox.append(pg);
          const rr = F.el('div', 'news-meta');
          rr.style.marginTop = '5px';
          rr.textContent = 'Reward:risk ' + (typeof plan.risk_reward === 'number' ? plan.risk_reward.toFixed(2) : '—') + ' · ' +
            'structure + ATR scenario, not a prediction or an order. No position is placed.';
          planBox.append(rr);
          lvSec.append(planBox);
        }
        body.append(lvSec);
      }

      // --- Insights ---
      const insights = Array.isArray(data.insights) ? data.insights : [];
      if (insights.length) {
        const sec = this.section('What the data says');
        const ul = F.el('ul', 'insights');
        for (const line of insights) ul.append(F.el('li', '', line));
        sec.append(ul);
        body.append(sec);
      }

      // --- Factors ---
      const factors = Array.isArray(data.factors) ? data.factors : [];
      if (factors.length) {
        const sec = this.section('Factor snapshot');
        for (const factor of factors) {
          const row = F.el('div', 'factor-row');
          row.append(F.el('span', 'fl', factor.label || ''));
          const bar = F.el('div', 'fbar');
          const barVal = typeof factor.bar === 'number' && Number.isFinite(factor.bar) ? Math.max(-1, Math.min(1, factor.bar)) : null;
          if (barVal !== null) {
            const span = F.el('span', barVal >= 0 ? 'pos' : 'neg');
            const half = Math.abs(barVal) * 50;
            if (barVal >= 0) {
              span.style.left = '50%';
              span.style.width = half + '%';
            } else {
              span.style.left = (50 - half) + '%';
              span.style.width = half + '%';
            }
            bar.append(span);
          }
          row.append(bar);
          const v = factor.value;
          let valueTxt = '—';
          if (typeof v === 'number' && Number.isFinite(v)) {
            valueTxt = barVal !== null ? F.fmtSigned(v, 2) : v.toFixed(1);
          } else if (typeof v === 'string') {
            valueTxt = v;
          }
          row.append(F.el('span', 'fv', valueTxt));
          row.title = (factor.label || '') + ': ' + valueTxt + (factor.direction ? ' (' + factor.direction + ')' : '');
          sec.append(row);
        }
        body.append(sec);
      }

      // --- Context: news / macro / calendar ---
      const ctx = data.context || {};
      const news = ctx.news || {};
      const macro = ctx.macro || {};
      const cal = ctx.forex_factory || {};
      const hasNews = news.available && (news.headlines || []).length;
      const hasMacro = macro.available && ((macro.drivers || []).length || Math.abs(Number(macro.score) || 0) >= 0.05);
      const hasCal = cal.available && ((cal.events || []).length || cal.risk_note);
      if (hasNews || hasMacro || hasCal) {
        const sec = this.section('Context · informational');
        if (hasNews) {
          const nHead = F.el('div', 'kv');
          nHead.append(F.el('span', 'k', 'News'));
          const sent = String(news.sentiment || 'neutral');
          const color = sent === 'bullish' ? '#4ade80' : sent === 'bearish' ? '#f87171' : '#cbd5e1';
          const val = F.el('span', '');
          val.append(F.el('span', '', sent + ' ' + F.fmtSigned(Number(news.score) || 0, 2) + ' · ' + (news.count || 0) + ' headlines'));
          val.style.color = color;
          nHead.append(val);
          sec.append(nHead);
          for (const item of (news.headlines || []).slice(0, 4)) {
            const url = F.safeHttpUrl(item.url);
            const row = url ? F.el('a', 'news-item') : F.el('div', 'news-item');
            if (url) {
              row.href = url;
              row.target = '_blank';
              row.rel = 'noopener noreferrer nofollow';
            }
            row.append(F.el('span', 'news-title', item.headline || ''));
            const metaBits = [item.source, item.label, F.fmtTime(item.datetime)].filter(Boolean);
            if (metaBits.length) row.append(F.el('span', 'news-meta', metaBits.join(' · ')));
            sec.append(row);
          }
        }
        if (hasMacro) {
          const m = F.el('div', 'kv');
          m.append(F.el('span', 'k', 'Macro'));
          const drivers = (macro.drivers || []).slice(0, 2).join('; ');
          m.append(F.el('span', '', (macro.stance || 'neutral') + ' ' + F.fmtSigned(Number(macro.score) || 0, 2) + (drivers ? ' — ' + drivers : '')));
          sec.append(m);
        }
        if (hasCal) {
          if (cal.risk_note) sec.append(F.el('div', 'risk-note', cal.risk_note));
          for (const ev of (cal.events || []).slice(0, 3)) {
            const bits = [ev.title, ev.currency, ev.impact];
            if (typeof ev.minutes_until === 'number') {
              bits.push(ev.minutes_until >= 0 ? 'in ' + Math.round(ev.minutes_until) + 'm' : Math.round(-ev.minutes_until) + 'm ago');
            }
            const row = F.el('div', 'kv');
            row.append(F.el('span', 'k', 'Event'), F.el('span', '', bits.filter(Boolean).join(' · ')));
            sec.append(row);
          }
        }
        body.append(sec);
      }

      // --- Notes ---
      const notes = Array.isArray(data.notes) ? data.notes : [];
      if (notes.length) {
        const sec = F.el('div', 'section');
        const ul = F.el('ul', 'notes');
        for (const note of notes) ul.append(F.el('li', '', '⚠ ' + note));
        sec.append(ul);
        body.append(sec);
      }
    }
  }

  function el4(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  OT.Panel = Panel;
})();
