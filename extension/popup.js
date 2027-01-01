'use strict';

/**
 * OmniTrader Floating AI Analyzer - toolbar popup controller.
 *
 * The popup is the ONLY place credentials are typed. It forwards them to the
 * background worker for the login call and never stores the password. All
 * dynamic text is written with textContent (no HTML injection).
 */
(() => {
  const $ = (id) => document.getElementById(id);

  const els = {
    backendUrl: $('backendUrl'),
    testBtn: $('testBtn'),
    versionTag: $('versionTag'),
    connStatus: $('connStatus'),
    signedOut: $('signedOut'),
    signedIn: $('signedIn'),
    username: $('username'),
    password: $('password'),
    loginBtn: $('loginBtn'),
    logoutBtn: $('logoutBtn'),
    whoami: $('whoami'),
    toggleBtn: $('toggleBtn'),
    refreshBtn: $('refreshBtn'),
    tabStatus: $('tabStatus'),
    timeframe: $('timeframe'),
    refreshSeconds: $('refreshSeconds'),
    autoDetect: $('autoDetect'),
    showOnAllSites: $('showOnAllSites'),
    saveBtn: $('saveBtn'),
    saveNote: $('saveNote'),
    footNote: $('footNote'),
  };

  const TIMEFRAMES = ['1m', '5m', '15m', '30m', '45m', '1h', '4h', '1d', '1w', '1M'];
  const DEFAULT_BACKEND = 'http://127.0.0.1:8000';
  const BUILTIN_ORIGINS = new Set(['http://127.0.0.1:8000', 'http://localhost:8000']);
  // Order matters for the isolated-world UI bundle (format -> styles ->
  // detect -> panel -> main -> mirror relay).
  const CONTENT_UI_FILES = [
    'content/format.js',
    'content/styles.js',
    'content/detect.js',
    'content/panel.js',
    'content/main.js',
    'content/mirror.js',
  ];
  const HOST_BRIDGE_FILE = 'content/hostbridge.js';

  let settings = {
    backendUrl: DEFAULT_BACKEND,
    timeframe: '15m',
    refreshSeconds: 15,
    showOnAllSites: false,
    autoDetect: true,
  };
  let authenticated = false;
  let activeTab = null;
  let panelState = null;

  function send(message) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(message, (response) => {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: 'Extension background is unavailable. Reload the extension.' });
            return;
          }
          resolve(response || { ok: false, error: 'No response from the extension background.' });
        });
      } catch (_err) {
        resolve({ ok: false, error: 'Extension background is unavailable.' });
      }
    });
  }

  function setStatus(node, text, kind) {
    node.textContent = text || '';
    node.classList.remove('ok', 'bad', 'warn');
    if (kind) node.classList.add(kind);
  }

  function normalizeBackendInput() {
    let text = String(els.backendUrl.value || '').trim();
    if (!text) text = DEFAULT_BACKEND;
    if (!/^https?:\/\//i.test(text)) text = 'http://' + text;
    try {
      const url = new URL(text);
      if (url.protocol !== 'http:' && url.protocol !== 'https:') throw new Error('bad protocol');
      if (url.username || url.password) throw new Error('credentials in URL');
      const path = url.pathname.replace(/\/+$/, '');
      return (url.origin + (path && path !== '/' ? path : '')).replace(/\/+$/, '');
    } catch (_err) {
      return null;
    }
  }

  /** Ensure the extension has host permission to call a non-default backend. */
  async function ensureBackendPermission(backendUrl) {
    let origin;
    try {
      origin = new URL(backendUrl).origin;
    } catch (_err) {
      return { ok: false, error: 'Backend URL is not valid.' };
    }
    if (BUILTIN_ORIGINS.has(origin)) return { ok: true };
    const permissions = { origins: [origin + '/*'] };
    try {
      const has = await chrome.permissions.contains(permissions);
      if (has) return { ok: true };
      const granted = await chrome.permissions.request(permissions);
      return granted
        ? { ok: true }
        : { ok: false, error: 'Access to ' + origin + ' was not granted. Allow it to use that backend.' };
    } catch (_err) {
      return { ok: false, error: 'Could not request access to ' + origin + '.' };
    }
  }

  async function activeTabInfo() {
    try {
      const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      activeTab = tabs && tabs.length ? tabs[0] : null;
    } catch (_err) {
      activeTab = null;
    }
  }

  function isRestrictedPageUrl(url) {
    const text = String(url || '').trim();
    if (!text) return false;
    if (!/^https?:\/\//i.test(text)) return true;
    return /^https:\/\/(chromewebstore\.google\.com|chrome\.google\.com\/webstore|microsoftedge\.microsoft\.com\/addons)/i.test(text);
  }

  let injectionPromise = null;

  async function probeHostBridge(tabId) {
    try {
      const res = await chrome.scripting.executeScript({
        target: { tabId },
        world: 'MAIN',
        func: () => ({
          v1: Boolean(window.__otHostFeedBridgeV1),
          live: Boolean(window.__otHostFeedBridgeLive),
        }),
      });
      const value = res && res[0] && res[0].result;
      if (value && typeof value === 'object') return value;
      return { v1: false, live: false };
    } catch (_err) {
      return null;
    }
  }

  /**
   * Re-attach the content scripts to an already-open tab.
   *
   * Chrome orphans content scripts in existing tabs whenever the extension is
   * reloaded/updated (or the extension was installed after the tab opened).
   * With the activeTab grant from the toolbar click, `chrome.scripting` can
   * inject the bridge + UI bundle into that tab without a manual page reload.
   */
  async function injectContentScripts(tabId) {
    if (!chrome.scripting || typeof chrome.scripting.executeScript !== 'function') {
      return { ok: false, error: 'scripting API unavailable; reload the extension.' };
    }
    // Drop any stale panel root left behind by an orphaned content script.
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        func: () => {
          try {
            const roots = document.querySelectorAll('#omnitrader-ai-analyzer-root');
            for (const el of roots) el.remove();
          } catch (_err) {
            /* ignore cleanup errors */
          }
        },
      });
    } catch (_err) {
      /* best-effort cleanup */
    }
    const bridge = await probeHostBridge(tabId);
    try {
      // Keep a live-capable MAIN-world bridge; inject the current bridge when
      // the tab was opened before the extension (or has an older bridge).
      if (!bridge || !bridge.live) {
        await chrome.scripting.executeScript({
          target: { tabId },
          world: 'MAIN',
          files: [HOST_BRIDGE_FILE],
        });
      }
      await chrome.scripting.executeScript({
        target: { tabId },
        files: CONTENT_UI_FILES,
      });
      return { ok: true };
    } catch (err) {
      return { ok: false, error: (err && err.message) ? err.message : 'content-script injection failed.' };
    }
  }

  async function sendPanelCommand(command, extra, allowInject) {
    if (!activeTab || typeof activeTab.id !== 'number') {
      return { ok: false, error: 'No active tab.' };
    }
    const tabId = activeTab.id;
    const trySend = () =>
      new Promise((resolve) => {
        try {
          chrome.tabs.sendMessage(tabId, { type: 'ot:panelCommand', command, ...(extra || {}) }, (response) => {
            const lastError = chrome.runtime.lastError;
            if (lastError) {
              resolve({
                ok: false,
                noContentScript: true,
                rawError: lastError.message || 'Receiving end does not exist.',
                error: 'Content script not connected (' + (lastError.message || 'Receiving end does not exist.') + ').',
              });
              return;
            }
            resolve(response || { ok: false, error: 'The page did not answer.' });
          });
        } catch (err) {
          resolve({
            ok: false,
            noContentScript: true,
            rawError: String((err && err.message) || err),
            error: 'Could not reach the page.',
          });
        }
      });

    let result = await trySend();
    if (!result || !result.noContentScript || allowInject === false) {
      return result;
    }
    if (isRestrictedPageUrl(activeTab.url)) {
      return {
        ok: false,
        restricted: true,
        rawError: result.rawError,
        error: 'This page does not allow extensions (browser-internal or web-store page). Open a regular http/https trading page and reload it.',
      };
    }
    // An older MAIN-world bridge (pre-live-mirror) keeps its already-attached
    // page sockets in closure and cannot be upgraded in place. A normal tab
    // reload loads the current content scripts/bridge at document_start, which
    // restores the panel and makes the live mirror receive the host stream.
    const bridge = await probeHostBridge(tabId);
    if (bridge && bridge.v1 && !bridge.live) {
      try {
        await chrome.tabs.reload(tabId);
      } catch (_err) {
        /* fall through to injection attempt */
      }
      let reloaded = null;
      for (let i = 0; i < 30; i += 1) {
        await new Promise((r) => setTimeout(r, 300));
        const attempt = await trySend();
        if (attempt && attempt.ok) {
          reloaded = attempt;
          break;
        }
        if (attempt && !attempt.noContentScript) {
          reloaded = attempt;
          break;
        }
      }
      if (reloaded && reloaded.ok) {
        if (command === 'status' && !reloaded.mounted) {
          for (let i = 0; i < 6 && reloaded && reloaded.ok && !reloaded.mounted; i += 1) {
            await new Promise((r) => setTimeout(r, 150));
            reloaded = await trySend();
          }
        }
        return reloaded;
      }
      if (reloaded) return reloaded;
      return {
        ok: false,
        rawError: result.rawError,
        error: 'Refreshed the tab to load the updated bridge, but it did not answer in time. Try again in a moment.',
      };
    }
    // The tab was open before the extension was installed/reloaded: re-attach
    // the content scripts with the activeTab grant instead of failing.
    if (!injectionPromise) {
      injectionPromise = injectContentScripts(tabId).finally(() => {
        injectionPromise = null;
      });
    }
    const injected = await injectionPromise;
    if (!injected || !injected.ok) {
      return {
        ok: false,
        rawError: result.rawError,
        error:
          'Could not attach to this tab (' + ((injected && injected.error) || 'injection failed') +
          '). Reload the page (F5) and try again.',
      };
    }
    // Allow the freshly injected controller to finish its async init/mount.
    await new Promise((r) => setTimeout(r, 140));
    result = await trySend();
    if (result && result.ok && command === 'status' && !result.mounted) {
      for (let i = 0; i < 4 && result && result.ok && !result.mounted; i += 1) {
        await new Promise((r) => setTimeout(r, 120));
        result = await trySend();
      }
    }
    if (result && result.noContentScript) {
      return {
        ok: false,
        rawError: result.rawError,
        error:
          'The page content script was re-injected but did not answer (' + result.rawError +
          '). Reload the page (F5) and try again.',
      };
    }
    return result;
  }

  function renderAuth() {
    els.signedOut.classList.toggle('hidden', authenticated);
    els.signedIn.classList.toggle('hidden', !authenticated);
  }

  function renderSettingsForm() {
    els.backendUrl.value = settings.backendUrl || DEFAULT_BACKEND;
    els.timeframe.value = TIMEFRAMES.includes(settings.timeframe) ? settings.timeframe : '15m';
    els.refreshSeconds.value = String(settings.refreshSeconds || 15);
    els.autoDetect.checked = settings.autoDetect !== false;
    els.showOnAllSites.checked = settings.showOnAllSites === true;
  }

  function renderTabState() {
    if (!panelState) {
      els.toggleBtn.textContent = 'Show panel';
      setStatus(els.tabStatus, activeTab && activeTab.url ? '' : '', null);
      return;
    }
    if (!panelState.ok) {
      els.toggleBtn.textContent = 'Show panel';
      setStatus(els.tabStatus, panelState.error || 'Panel unavailable on this page.', 'warn');
      return;
    }
    els.toggleBtn.textContent = panelState.mounted ? 'Hide panel' : 'Show panel';
    const bits = [];
    bits.push(panelState.mounted ? 'Panel is visible on this tab.' : 'Panel is hidden on this tab.');
    if (panelState.symbol) bits.push('Detected symbol: ' + panelState.symbol + '.');
    else bits.push('No symbol detected yet — open a chart or enter one manually in the panel.');
    if (!authenticated) bits.push('Sign in above to load the analysis.');
    setStatus(els.tabStatus, bits.join(' '), panelState.mounted ? 'ok' : null);
  }

  async function loadInitialState() {
    const [stateResp] = await Promise.all([send({ type: 'ot:getState' }), activeTabInfo()]);
    if (stateResp && stateResp.ok) {
      settings = { ...settings, ...(stateResp.settings || {}) };
      authenticated = Boolean(stateResp.authenticated);
      if (stateResp.version) els.versionTag.textContent = 'v' + stateResp.version;
    }
    renderSettingsForm();
    renderAuth();
    panelState = await sendPanelCommand('status');
    renderTabState();
  }

  async function onTestConnection() {
    const backendUrl = normalizeBackendInput();
    if (!backendUrl) {
      setStatus(els.connStatus, 'Backend URL is not valid. Use e.g. http://127.0.0.1:8000', 'bad');
      return;
    }
    els.backendUrl.value = backendUrl;
    els.testBtn.disabled = true;
    setStatus(els.connStatus, 'Testing connection…', null);
    try {
      const perm = await ensureBackendPermission(backendUrl);
      if (!perm.ok) {
        setStatus(els.connStatus, perm.error, 'bad');
        return;
      }
      const saved = await send({ type: 'ot:saveSettings', settings: { backendUrl } });
      if (!saved.ok) {
        setStatus(els.connStatus, saved.error || 'Could not save the backend URL.', 'bad');
        return;
      }
      settings = { ...settings, ...(saved.settings || {}) };
      const resp = await send({ type: 'ot:testConnection' });
      if (!resp.ok) {
        setStatus(els.connStatus, resp.error || 'Connection failed.', 'bad');
        return;
      }
      const lines = [];
      lines.push('Backend reachable' + (resp.health && resp.health.version ? ' (v' + resp.health.version + ')' : '') + '.');
      if (resp.authenticated) {
        authenticated = true;
        lines.push('Signed in' + (resp.username ? ' as ' + resp.username : '') + '.');
        lines.push('Host-feed analyzer endpoint ready.');
        setStatus(els.connStatus, lines.join(' '), 'ok');
      } else if (resp.authError) {
        authenticated = false;
        lines.push(resp.authError);
        setStatus(els.connStatus, lines.join(' '), 'warn');
      } else {
        authenticated = false;
        lines.push('Not signed in yet.');
        setStatus(els.connStatus, lines.join(' '), 'warn');
      }
      renderAuth();
      panelState = await sendPanelCommand('status');
      renderTabState();
      if (panelState && panelState.ok) await sendPanelCommand('refresh');
    } finally {
      els.testBtn.disabled = false;
    }
  }

  async function onLogin() {
    const username = els.username.value.trim();
    const password = els.password.value;
    const backendUrl = normalizeBackendInput();
    if (!backendUrl) {
      setStatus(els.connStatus, 'Backend URL is not valid.', 'bad');
      return;
    }
    if (!username || !password) {
      setStatus(els.connStatus, 'Enter your OmniTrader username and password.', 'warn');
      return;
    }
    els.loginBtn.disabled = true;
    setStatus(els.connStatus, 'Signing in…', null);
    try {
      const perm = await ensureBackendPermission(backendUrl);
      if (!perm.ok) {
        setStatus(els.connStatus, perm.error, 'bad');
        return;
      }
      els.backendUrl.value = backendUrl;
      const resp = await send({ type: 'ot:login', username, password, backendUrl });
      els.password.value = '';
      if (!resp || !resp.ok) {
        setStatus(els.connStatus, (resp && resp.error) || 'Sign-in failed.', 'bad');
        return;
      }
      authenticated = true;
      settings.backendUrl = backendUrl;
      renderAuth();
      setStatus(els.connStatus, 'Signed in' + (resp.username ? ' as ' + resp.username : '') + '. Host-feed analyzer ready.', 'ok');
      panelState = await sendPanelCommand('status');
      renderTabState();
      if (panelState && panelState.ok) await sendPanelCommand('refresh');
    } finally {
      els.loginBtn.disabled = false;
    }
  }

  async function onLogout() {
    els.logoutBtn.disabled = true;
    try {
      const resp = await send({ type: 'ot:logout' });
      authenticated = false;
      renderAuth();
      setStatus(els.connStatus, resp && resp.ok ? 'Signed out. The stored token was removed.' : 'Sign out failed.', resp && resp.ok ? null : 'bad');
      panelState = await sendPanelCommand('status');
      renderTabState();
      if (resp && resp.ok && panelState && panelState.ok) await sendPanelCommand('refresh');
    } finally {
      els.logoutBtn.disabled = false;
    }
  }

  async function onSaveSettings() {
    const backendUrl = normalizeBackendInput();
    if (!backendUrl) {
      setStatus(els.saveNote, 'Backend URL is not valid.', 'bad');
      return;
    }
    const perm = await ensureBackendPermission(backendUrl);
    if (!perm.ok) {
      setStatus(els.saveNote, perm.error, 'bad');
      return;
    }
    const rawSeconds = Number(els.refreshSeconds.value);
    const refreshSeconds = Number.isFinite(rawSeconds) ? Math.min(120, Math.max(8, Math.round(rawSeconds))) : 15;
    const payload = {
      backendUrl,
      timeframe: TIMEFRAMES.includes(els.timeframe.value) ? els.timeframe.value : '15m',
      refreshSeconds,
      autoDetect: els.autoDetect.checked === true,
      showOnAllSites: els.showOnAllSites.checked === true,
    };
    els.saveBtn.disabled = true;
    try {
      const resp = await send({ type: 'ot:saveSettings', settings: payload });
      if (!resp || !resp.ok) {
        setStatus(els.saveNote, (resp && resp.error) || 'Could not save preferences.', 'bad');
        return;
      }
      settings = { ...settings, ...(resp.settings || payload) };
      renderSettingsForm();
      setStatus(els.saveNote, 'Saved.', 'ok');
      setTimeout(() => {
        if (els.saveNote.textContent === 'Saved.') els.saveNote.textContent = '';
      }, 2200);
    } finally {
      els.saveBtn.disabled = false;
    }
  }

  async function onTogglePanel() {
    els.toggleBtn.disabled = true;
    try {
      panelState = await sendPanelCommand('toggle');
      renderTabState();
    } finally {
      els.toggleBtn.disabled = false;
    }
  }

  async function onRefreshPanel() {
    if (!panelState || !panelState.ok || !panelState.mounted) {
      setStatus(els.tabStatus, 'Show the panel first.', 'warn');
      return;
    }
    els.refreshBtn.disabled = true;
    try {
      const resp = await sendPanelCommand('refresh');
      if (resp && resp.ok) setStatus(els.tabStatus, 'Refresh requested.', 'ok');
      else setStatus(els.tabStatus, (resp && resp.error) || 'Refresh failed.', 'warn');
    } finally {
      els.refreshBtn.disabled = false;
    }
  }

  function bind() {
    els.testBtn.addEventListener('click', () => { onTestConnection().catch(() => {}); });
    els.loginBtn.addEventListener('click', () => { onLogin().catch(() => {}); });
    els.logoutBtn.addEventListener('click', () => { onLogout().catch(() => {}); });
    els.saveBtn.addEventListener('click', () => { onSaveSettings().catch(() => {}); });
    els.toggleBtn.addEventListener('click', () => { onTogglePanel().catch(() => {}); });
    els.refreshBtn.addEventListener('click', () => { onRefreshPanel().catch(() => {}); });
    els.password.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        onLogin().catch(() => {});
      }
    });
    els.username.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        els.password.focus();
      }
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    bind();
    els.footNote.textContent = 'OmniTrader Floating AI Analyzer · paper-only · not investment advice';
    loadInitialState().catch(() => {
      setStatus(els.connStatus, 'Could not load extension state. Reload the extension.', 'bad');
    });
  });
})();
