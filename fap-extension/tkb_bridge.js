/* ==========================================================================
   QLHT TKB <-> FAP Connector Bridge (Runs strictly on authorized TKB origins)
   Relays safe postMessage commands between TKB Web App and Extension Worker.
   ========================================================================== */

(function () {
  'use strict';

  try {
    document.documentElement.dataset.qlhtFapExt = '1.2.1';
  } catch (e) {}

  function announcePresence() {
    chrome.runtime.sendMessage({ type: 'QLHT_FAP_PING' }, (res) => {
      if (chrome.runtime.lastError || !res) return;
      window.postMessage({
        source: 'QLHT_FAP_EXTENSION',
        type: 'EXTENSION_READY',
        extensionVersion: res.extensionVersion || '1.2.0',
        state: res.state || {}
      }, '*');
      if (res.pendingPayload) {
        window.postMessage({
          source: 'QLHT_FAP_EXTENSION',
          type: 'SYNC_RESULT',
          ok: true,
          payload: res.pendingPayload,
          state: res.state || {}
        }, '*');
      }
    });
  }

  // If already injected on this tab, simply re-announce presence without duplicating listeners
  if (window.__QLHT_FAP_BRIDGE_LOADED__) {
    announcePresence();
    return;
  }
  window.__QLHT_FAP_BRIDGE_LOADED__ = true;

  // Listen to requests initiated from TKB Web App UI
  window.addEventListener('message', (event) => {
    if (event.source !== window || !event.data || event.data.source !== 'QLHT_TKB_APP') return;
    const { type, requestId } = event.data;

    if (type === 'PING_EXTENSION') {
      announcePresence();
      return;
    }

    if (type === 'REQUEST_FAP_SYNC') {
      chrome.runtime.sendMessage({ type: 'QLHT_FAP_TRIGGER_SYNC', trigger: event.data.trigger || 'manual' }, (res) => {
        const err = chrome.runtime.lastError ? chrome.runtime.lastError.message : '';
        window.postMessage({
          source: 'QLHT_FAP_EXTENSION',
          type: 'SYNC_RESULT',
          requestId,
          ok: !err && Boolean(res && res.ok),
          reason: res ? res.reason : 'EXTENSION_ERROR',
          error: err || (res && res.error) || '',
          payload: res ? res.payload : null,
          state: res ? res.state : null
        }, '*');
      });
      return;
    }

    if (type === 'UPDATE_FAP_SETTINGS') {
      chrome.runtime.sendMessage({
        type: 'QLHT_FAP_UPDATE_SETTINGS',
        autoSyncEnabled: event.data.autoSyncEnabled,
        autoSyncIntervalMin: event.data.autoSyncIntervalMin
      }, (res) => {
        window.postMessage({
          source: 'QLHT_FAP_EXTENSION',
          type: 'SETTINGS_UPDATED',
          requestId,
          ok: Boolean(res && res.ok),
          state: res ? res.state : null
        }, '*');
      });
      return;
    }

    if (type === 'DISCONNECT_FAP') {
      chrome.runtime.sendMessage({ type: 'QLHT_FAP_DISCONNECT' }, (res) => {
        window.postMessage({
          source: 'QLHT_FAP_EXTENSION',
          type: 'DISCONNECTED',
          requestId,
          ok: Boolean(res && res.ok),
          state: res ? res.state : null
        }, '*');
      });
    }
  });

  // Listen for background auto-sync pushes
  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === 'QLHT_FAP_SYNC_PAYLOAD') {
      window.postMessage({
        source: 'QLHT_FAP_EXTENSION',
        type: 'SYNC_RESULT',
        ok: true,
        payload: msg.payload,
        state: msg.state
      }, '*');
    }
  });

  announcePresence();
})();
