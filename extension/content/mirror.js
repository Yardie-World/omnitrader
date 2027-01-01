'use strict';

/**
 * OmniTrader extension live-mirror relay (isolated world).
 *
 * Two jobs, both over the page's own window message bus:
 *  1. Source pages (chart tabs): receive the MAIN-world host bridge's live
 *     feed batches (`__otHostBridge: 'live'`) and forward them to the
 *     extension background stream hub over a dedicated port.
 *  2. Viewer pages (OmniTrader app `/mirror` tab): when the page subscribes
 *     (`__otMirror: 'subscribe'`), connect to the stream hub and relay the
 *     live stream state back to the page (`__otMirror: 'stream'`).
 *
 * Only host-page live data flows through here. No backend market feed, no
 * auth token and no historical snapshot are ever sent to the page.
 */
(() => {
  if (window.top !== window.self) return;
  if (globalThis.__otMirrorRelay) return;
  globalThis.__otMirrorRelay = true;
  if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.id) return;

  let sourcePort = null;
  let viewerPort = null;
  let viewerWanted = false;
  let viewerPingTimer = null;
  let viewerRetryTimer = null;

  function postToPage(message) {
    try {
      window.postMessage(message, '*');
    } catch (_err) {
      /* ignore */
    }
  }

  function connectSource() {
    if (sourcePort) return sourcePort;
    try {
      const port = chrome.runtime.connect({ name: 'ot-mirror-source' });
      sourcePort = port;
      port.onDisconnect.addListener(() => {
        if (sourcePort === port) sourcePort = null;
      });
    } catch (_err) {
      sourcePort = null;
    }
    return sourcePort;
  }

  function connectViewer() {
    if (viewerPort) return viewerPort;
    try {
      const port = chrome.runtime.connect({ name: 'ot-mirror-viewer' });
      viewerPort = port;
      port.onMessage.addListener((message) => {
        if (!message || message.__otMirrorRelay !== 'stream') return;
        const stream =
          message.stream && typeof message.stream === 'object'
            ? message.stream
            : { sources: Array.isArray(message.sources) ? message.sources : [], ts: message.ts };
        postToPage({ __otMirror: 'stream', stream, ts: Date.now() });
      });
      port.onDisconnect.addListener(() => {
        if (viewerPort === port) viewerPort = null;
        postToPage({ __otMirror: 'disconnected' });
        if (viewerWanted && !viewerRetryTimer) {
          viewerRetryTimer = setTimeout(() => {
            viewerRetryTimer = null;
            if (viewerWanted && !viewerPort) connectViewer();
          }, 900);
        }
      });
      try {
        port.postMessage({ type: 'hello' });
      } catch (_err) {
        /* ignore */
      }
      if (viewerPingTimer) clearInterval(viewerPingTimer);
      viewerPingTimer = setInterval(() => {
        try {
          if (viewerPort) viewerPort.postMessage({ type: 'ping' });
        } catch (_err) {
          /* ignore */
        }
      }, 3000);
    } catch (_err) {
      viewerPort = null;
    }
    return viewerPort;
  }

  // Viewer page -> extension stream hub.
  window.addEventListener('message', (event) => {
    try {
      if (!event || event.source !== window) return;
      const data = event.data;
      if (!data || typeof data !== 'object') return;
      if (data.__otMirror === 'subscribe' || data.__otMirror === 'ping') {
        viewerWanted = true;
        if (!viewerPort) {
          connectViewer();
        } else {
          try {
            viewerPort.postMessage({ type: 'ping' });
          } catch (_err) {
            /* ignore */
          }
        }
      } else if (data.__otMirror === 'unsubscribe') {
        viewerWanted = false;
        if (viewerRetryTimer) {
          clearTimeout(viewerRetryTimer);
          viewerRetryTimer = null;
        }
        if (viewerPingTimer) {
          clearInterval(viewerPingTimer);
          viewerPingTimer = null;
        }
        if (viewerPort) {
          const port = viewerPort;
          viewerPort = null;
          try {
            port.disconnect();
          } catch (_err) {
            /* ignore */
          }
        }
      }
    } catch (_err) {
      /* ignore */
    }
  });

  // Host chart page bridge (MAIN world) -> extension stream hub.
  window.addEventListener('message', (event) => {
    try {
      if (!event || event.source !== window) return;
      const data = event.data;
      if (!data || typeof data !== 'object' || data.__otHostBridge !== 'live') return;
      const events = Array.isArray(data.events) ? data.events.slice(0, 200) : [];
      if (!events.length) return;
      const port = connectSource();
      if (!port) return;
      port.postMessage({
        type: 'live',
        batch: {
          ts: Number(data.ts) || Date.now(),
          adapter: String(data.adapter || '').slice(0, 24),
          adapter_label: String(data.adapter_label || '').slice(0, 40),
          page_host: String(data.page_host || '').slice(0, 80),
          page_url: String(data.page_url || '').slice(0, 300),
          chart_symbol: String(data.chart_symbol || '').slice(0, 48),
          chart_tf: String(data.chart_tf || '').slice(0, 8),
          page_title: String(document.title || '').slice(0, 120),
          events,
        },
      });
    } catch (_err) {
      /* mirroring must never disturb the page */
    }
  });
})();
