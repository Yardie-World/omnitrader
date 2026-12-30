'use strict';

/**
 * OmniTrader Floating AI Analyzer - content-script controller.
 *
 * Owns per-page state: detection, manual symbol, focus timeframe, refresh
 * loop and panel lifecycle. All backend access is delegated to the background
 * service worker (which holds the auth token); this script only ever sees
 * analyzer results. Display-only: it cannot place orders or touch accounts.
 */
(() => {
  if (window.top !== window.self) return;
  if (globalThis.__otAnalyzerController) return;
  globalThis.__otAnalyzerController = true;

  const OT = globalThis.__otAnalyzer;
  if (!OT || !OT.detect || !OT.Panel || !OT.fmt) return;

  const UI_KEY = 'ot_panel_ui';
  const DEFAULTS = {
    backendUrl: 'http://127.0.0.1:8000',
    timeframe: '15m',
    refreshSeconds: 15,
    showOnAllSites: false,
    autoDetect: true,
  };

  const state = {
    settings: { ...DEFAULTS },
    authenticated: false,
    username: '',
    detection: OT.detect.detect(),
    manualSymbol: null,
    focus: null,
    loading: false,
    error: null,
    needsLogin: false,
    data: null,
    updatedAt: null,
    countdown: null,
    dismissed: false,
    forceMount: false,
    ui: { collapsed: false, x: null, y: null },
  };

  let panel = null;
  let requestSeq = 0;
  let lastSuccessKey = '';
  let tickTimer = null;
  let watchTimer = null;
  let watchSig = '';
  let refreshTimer = null;

  function sendToBackground(message) {
    return new Promise((resolve) => {
      try {
        if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.id) {
          resolve({ ok: false, error: 'Extension was reloaded. Refresh this page.' });
          return;
        }
        chrome.runtime.sendMessage(message, (response) => {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: 'Cannot reach the extension background. Refresh this page or reload the extension.' });
            return;
          }
          resolve(response || { ok: false, error: 'No response from the extension background.' });
        });
      } catch (_err) {
        resolve({ ok: false, error: 'Extension was reloaded. Refresh this page.' });
      }
    });
  }

  function storageGet(keys) {
    return new Promise((resolve) => {
      try {
        if (typeof chrome === 'undefined' || !chrome.storage || !chrome.storage.local) {
          resolve({});
          return;
        }
        chrome.storage.local.get(keys, (result) => resolve(result || {}));
      } catch (_err) {
        resolve({});
      }
    });
  }

  function storageSet(obj) {
    try {
      if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.local) {
        chrome.storage.local.set(obj, () => void chrome.runtime.lastError);
      }
    } catch (_err) {
      /* ignore persistence failures */
    }
  }

  function currentSymbol() {
    return state.manualSymbol || state.detection.symbol || '';
  }

  function currentFocus() {
    return state.focus || state.settings.timeframe || '15m';
  }

  function pageMatchesSymbol() {
    const sym = currentSymbol();
    return Boolean(sym) && state.detection.symbol === sym;
  }

  function detectionForPanel() {
    const det = { ...state.detection };
    if (!state.settings.autoDetect && !state.manualSymbol && det.symbolSource !== 'url') {
      det.symbol = '';
    }
    if (!pageMatchesSymbol()) det.pagePrice = null;
    return det;
  }

  function model() {
    return {
      settings: state.settings,
      detection: detectionForPanel(),
      manual: state.manualSymbol,
      loading: state.loading,
      error: state.error,
      needsLogin: state.needsLogin,
      data: state.data,
      focus: currentFocus(),
      countdown: state.countdown,
      updatedAt: state.updatedAt,
    };
  }

  function footerText() {
    const parts = [];
    if (state.data && state.data.generated_at) parts.push('Updated ' + OT.fmt.fmtTime(state.data.generated_at));
    else if (state.updatedAt) parts.push('Updated ' + OT.fmt.fmtTime(new Date(state.updatedAt).toISOString()));
    if (typeof state.countdown === 'number' && currentSymbol()) parts.push('next in ' + state.countdown + 's');
    return parts.length ? parts.join(' · ') : 'Not analyzed yet';
  }

  function render() {
    if (!panel) return;
    panel.render(model());
  }

  function emitUi(ui) {
    state.ui = ui;
    storageSet({ [UI_KEY]: ui });
  }

  function shouldMount() {
    if (state.dismissed) return false;
    if (state.forceMount) return true;
    if (state.settings.showOnAllSites) return true;
    return Boolean(state.detection.isTradingSite);
  }

  function createPanel() {
    if (panel) return panel;
    panel = new OT.Panel({
      onRefresh: () => refreshNow(),
      onSymbolSubmit: (raw) => submitManual(raw),
      onAutoDetect: () => enableAutoDetect(),
      onTimeframeChange: (tf) => setFocus(tf),
      onOpenSettings: () => openPopupHint(),
      onClose: () => dismissPanel(),
      onUiChange: (ui) => emitUi(ui),
    });
    panel.mount(state.ui);
    return panel;
  }

  function ensureMounted() {
    if (!shouldMount()) {
      if (panel) {
        panel.destroy();
        panel = null;
      }
      return;
    }
    createPanel();
    render();
  }

  async function openPopupHint() {
    const resp = await sendToBackground({ type: 'ot:openPopup' });
    if (!resp || !resp.ok) {
      if (panel) panel.showToast('Click the OmniTrader extension icon in the toolbar to sign in / change settings.');
    }
  }

  function dismissPanel() {
    state.dismissed = true;
    if (panel) {
      panel.destroy();
      panel = null;
    }
  }

  function clearRefreshTimer() {
    if (refreshTimer) {
      clearTimeout(refreshTimer);
      refreshTimer = null;
    }
  }

  function resetCountdown() {
    clearRefreshTimer();
    state.countdown = state.settings.refreshSeconds;
    if (panel) panel.setFooterText(footerText());
  }

  /* --------------------------------- analyze -------------------------------- */
  async function analyze(reason) {
    const symbol = currentSymbol();
    if (!symbol) {
      state.loading = false;
      state.error = null;
      if (reason === 'symbol') state.data = null;
      render();
      return;
    }
    if (state.loading) {
      // A request is in flight; remember to run again once it settles.
      pendingRefresh = true;
      return;
    }
    const seq = ++requestSeq;
    const focus = currentFocus();
    const key = symbol + '|' + focus;
    state.loading = true;
    state.error = null;
    if (reason === 'symbol' && lastSuccessKey && lastSuccessKey !== key) {
      state.data = null;
    }
    render();

    const resp = await sendToBackground({ type: 'ot:analyze', symbol, interval: focus });
    if (seq !== requestSeq) return; // superseded
    state.loading = false;
    if (resp && resp.ok && resp.data) {
      state.data = resp.data;
      state.updatedAt = Date.now();
      state.needsLogin = false;
      state.authenticated = true;
      state.error = null;
      lastSuccessKey = key;
    } else {
      if (resp && resp.needsLogin) {
        state.needsLogin = true;
        state.authenticated = false;
        state.data = null;
        lastSuccessKey = '';
        state.error = null;
      } else {
        state.error = (resp && resp.error) || 'Analyzer request failed.';
        if (lastSuccessKey !== key) state.data = null;
      }
    }
    state.countdown = state.settings.refreshSeconds;
    render();
    if (pendingRefresh) {
      pendingRefresh = false;
      const nextSymbol = currentSymbol();
      const nextKey = nextSymbol + '|' + currentFocus();
      if (nextSymbol && nextKey !== key) analyze('pending');
    }
  }

  let pendingRefresh = false;

  function refreshNow() {
    // Re-run page detection on manual refresh so a newly opened chart is picked up.
    if (!state.manualSymbol) {
      const det = OT.detect.detect();
      const changed = det.symbol !== state.detection.symbol;
      state.detection = det;
      if (changed && state.data && state.data.symbol !== det.symbol) {
        state.data = null;
        lastSuccessKey = '';
      }
    } else {
      state.detection = OT.detect.detect();
    }
    resetCountdown();
    analyze('refresh');
  }

  function submitManual(raw) {
    const norm = OT.detect.normalizeSymbol(raw);
    if (!norm) {
      if (panel) {
        panel.showToast('Unrecognized symbol. Try XAUUSD, EURUSD, BTC/USDT or AAPL.');
        render();
      }
      return;
    }
    if (state.manualSymbol === norm) {
      if (panel) panel.showToast('Already analyzing ' + norm + '.');
      return;
    }
    state.manualSymbol = norm;
    state.detection = OT.detect.detect();
    if (!state.data || state.data.symbol !== norm) {
      state.data = null;
      lastSuccessKey = '';
    }
    resetCountdown();
    analyze('symbol');
  }

  function enableAutoDetect() {
    if (!state.manualSymbol) {
      const det = OT.detect.detect();
      if (det.symbol !== state.detection.symbol) {
        state.detection = det;
        state.data = null;
        lastSuccessKey = '';
        analyze('symbol');
      } else if (panel) {
        panel.showToast('Already following page detection.');
      }
      return;
    }
    state.manualSymbol = null;
    state.detection = OT.detect.detect();
    if (!state.data || state.data.symbol !== state.detection.symbol) {
      state.data = null;
      lastSuccessKey = '';
    }
    if (panel) panel.showToast(state.detection.symbol ? 'Auto-detected ' + state.detection.symbol : 'Auto-detect on (no symbol detected).');
    resetCountdown();
    analyze('symbol');
  }

  function setFocus(tf) {
    if (!tf || state.focus === tf) return;
    state.focus = tf;
    state.data = null;
    lastSuccessKey = '';
    resetCountdown();
    analyze('focus');
  }

  /* ------------------------------ page watching ----------------------------- */
  function checkPageChanges() {
    if (!state.settings.autoDetect && !state.manualSymbol) return;
    const sig = (location.href || '') + '|' + (document.title || '');
    if (sig === watchSig) return;
    watchSig = sig;
    const det = OT.detect.detect();
    const prev = state.detection;
    state.detection = det;
    if (state.manualSymbol) {
      // Manual lock: keep the analysis, just refresh the site/page-price info.
      if (panel) render();
      return;
    }
    if (!state.settings.autoDetect) {
      if (panel) render();
      return;
    }
    const symbolChanged = det.symbol !== prev.symbol;
    const siteChanged = det.isTradingSite !== prev.isTradingSite;
    ensureMounted();
    if (symbolChanged) {
      state.data = null;
      lastSuccessKey = '';
      if (panel && det.symbol) {
        resetCountdown();
        analyze('symbol');
      } else if (panel) {
        render();
      }
    } else if (panel && siteChanged) {
      render();
    }
    // Price-only title changes (TradingView updates the tab title every tick)
    // are collected silently; the next refresh redraws the page-price delta.
  }

  function tick() {
    // Countdown toward the next auto refresh (paused while the tab is hidden).
    if (state.loading) return;
    if (document.visibilityState === 'hidden') return;
    if (!panel) return;
    const symbol = currentSymbol();
    if (!symbol) return;
    if (typeof state.countdown !== 'number') {
      state.countdown = state.settings.refreshSeconds;
    } else if (state.countdown > 0) {
      state.countdown -= 1;
      if (panel) panel.setFooterText(footerText());
    }
    if (state.countdown <= 0) {
      state.countdown = state.settings.refreshSeconds;
      analyze('auto');
    }
  }

  function onVisibilityChange() {
    if (document.visibilityState === 'visible' && panel && currentSymbol() && typeof state.countdown === 'number' && state.countdown > 1) {
      // Coming back to the tab: refresh soon instead of waiting out the interval.
      state.countdown = 1;
    }
  }

  /* ------------------------------ storage sync ------------------------------ */
  function applySettings(next) {
    const prev = state.settings;
    const merged = { ...DEFAULTS, ...(next || {}) };
    state.settings = merged;
    const backendChanged = prev.backendUrl !== merged.backendUrl;
    const tfChanged = prev.timeframe !== merged.timeframe;
    const autoChanged = prev.autoDetect !== merged.autoDetect;
    const showAllChanged = prev.showOnAllSites !== merged.showOnAllSites;
    if (backendChanged) {
      state.data = null;
      lastSuccessKey = '';
      state.error = null;
      state.needsLogin = false;
    }
    if (tfChanged) {
      if (!state.focus) state.data = null;
    }
    if (backendChanged || tfChanged || (autoChanged && !state.manualSymbol) || showAllChanged) {
      ensureMounted();
      if (panel && currentSymbol()) {
        resetCountdown();
        analyze('settings');
      } else if (panel) {
        render();
      }
    } else if (panel) {
      render();
    }
  }

  function onStorageChanged(changes, area) {
    // Only non-secret panel settings live in storage.local and are observed
    // here. The auth token lives in the background worker's session storage
    // and is never read by content scripts; the popup triggers a page refresh
    // after sign-in/out instead.
    if (area !== 'local') return;
    if (changes.ot_settings) {
      const value = changes.ot_settings.newValue;
      if (value) applySettings(value);
    }
  }

  /* --------------------------- popup tab commands --------------------------- */
  function commandResult(extra) {
    return {
      ok: true,
      mounted: Boolean(panel),
      symbol: currentSymbol(),
      loading: state.loading,
      authenticated: state.authenticated,
      hasData: Boolean(state.data),
      ...(extra || {}),
    };
  }

  function handlePanelCommand(message, sendResponse) {
    const command = message.command;
    if (command === 'status') {
      sendResponse(commandResult());
      return;
    }
    if (command === 'toggle') {
      if (panel) {
        dismissPanel();
      } else {
        state.dismissed = false;
        state.forceMount = true;
        state.detection = OT.detect.detect();
        ensureMounted();
        if (currentSymbol()) {
          resetCountdown();
          analyze('popup');
        }
      }
      sendResponse(commandResult());
      return;
    }
    if (command === 'show') {
      state.dismissed = false;
      state.forceMount = true;
      state.detection = OT.detect.detect();
      ensureMounted();
      if (currentSymbol()) {
        resetCountdown();
        analyze('popup');
      }
      sendResponse(commandResult());
      return;
    }
    if (command === 'refresh') {
      if (panel) refreshNow();
      sendResponse(commandResult());
      return;
    }
    if (command === 'setSymbol' && typeof message.symbol === 'string') {
      state.dismissed = false;
      state.forceMount = true;
      state.detection = OT.detect.detect();
      ensureMounted();
      submitManual(message.symbol);
      sendResponse(commandResult());
      return;
    }
    sendResponse({ ok: false, error: 'Unknown panel command.' });
  }

  if (typeof chrome !== 'undefined' && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
      if (!message || typeof message !== 'object' || message.type !== 'ot:panelCommand') return false;
      if (sender && sender.id !== chrome.runtime.id) return false;
      try {
        handlePanelCommand(message, sendResponse);
      } catch (_err) {
        sendResponse({ ok: false, error: 'Panel command failed.' });
      }
      return false;
    });
  }

  /* ---------------------------------- init ---------------------------------- */
  async function init() {
    const [resp, stored] = await Promise.all([
      sendToBackground({ type: 'ot:getState' }),
      storageGet([UI_KEY]),
    ]);
    if (resp && resp.ok) {
      state.settings = { ...DEFAULTS, ...(resp.settings || {}) };
      state.authenticated = Boolean(resp.authenticated);
      state.username = resp.username || '';
    }
    const ui = stored && stored[UI_KEY];
    if (ui && typeof ui === 'object') {
      state.ui = {
        collapsed: ui.collapsed === true,
        x: typeof ui.x === 'number' && Number.isFinite(ui.x) ? ui.x : null,
        y: typeof ui.y === 'number' && Number.isFinite(ui.y) ? ui.y : null,
      };
    }
    watchSig = (location.href || '') + '|' + (document.title || '');
    ensureMounted();
    if (panel && currentSymbol()) {
      resetCountdown();
      analyze('init');
    }
    tickTimer = setInterval(tick, 1000);
    watchTimer = setInterval(checkPageChanges, 1200);
    document.addEventListener('visibilitychange', onVisibilityChange);
    if (typeof chrome !== 'undefined' && chrome.storage && chrome.storage.onChanged) {
      chrome.storage.onChanged.addListener(onStorageChanged);
    }
    // Late-rendering SPAs (TradingView etc.) may fill the symbol after load.
    setTimeout(() => {
      if (state.manualSymbol) return;
      const det = OT.detect.detect();
      if (det.symbol && det.symbol !== state.detection.symbol) {
        state.detection = det;
        state.data = null;
        lastSuccessKey = '';
        ensureMounted();
        if (panel) {
          resetCountdown();
          analyze('detect');
        }
      }
    }, 2200);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { init().catch(() => {}); }, { once: true });
  } else {
    init().catch(() => {});
  }
})();
