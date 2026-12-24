/**
 * seat-refresh.js (v5)
 * Adds ⟳ Refresh button to the seat-availability panel.
 *
 * Fixes vs v4.1:
 *  - insertBefore crash when heading is nested (use heading.parentElement)
 *  - prefers #trains-tool selector (the actual panel in RailTools)
 */

(function () {
  "use strict";

  const CONFIG = Object.assign(
    {
      // Panel selectors, in priority order. #trains-tool is the real one.
      hostSelectors: [
        "#trains-tool",
        "#trains-seats-tab",
        "#tab-trains-seats",
        "#seats-panel",
        ".seat-availability",
        '[data-tab-panel="trains"]',
        '[data-tab="seats"]',
      ],
      buttonId: "seat-refresh-btn",
      buttonLabel: "⟳ Refresh",
      renderFnNames: [
        "renderSeatAvailability", "renderSeatTiles", "renderSeats",
        "renderAvailability", "renderSeatResults",
      ],
      panelPollMs: 300,
      panelPollMax: 8000,
    },
    window.SEAT_REFRESH_CONFIG || {}
  );

  const state = { lastCall: null, hookedClients: new WeakSet(), floatingShown: false };

  function findClient() {
    const f = window.RailToolsAvailability || window.AVAIL;
    if (!f) return null;
    if (typeof f.__getLastClient === "function") {
      const c = f.__getLastClient();
      if (c) return c;
    }
    if (typeof f.getAvailability === "function") return f;
    if (window.__RAILTOOLS_CLIENT) return window.__RAILTOOLS_CLIENT;
    return null;
  }

  function hookClient(client) {
    if (!client || state.hookedClients.has(client)) return;
    state.hookedClients.add(client);
    window.__RAILTOOLS_CLIENT = client;

    if (typeof client.searchRoute === "function") {
      const orig = client.searchRoute;
      client.searchRoute = function (...args) {
        const opts = args[4] || {};
        if (!opts.forceRefresh) {
          state.lastCall = { kind: "searchRoute", args: args.slice(0, 4), options: { ...opts } };
        }
        return orig.apply(this, args);
      };
    }
    if (typeof client.getAvailability === "function") {
      const orig = client.getAvailability;
      client.getAvailability = function (...args) {
        const opts = args[6] || {};
        if (!opts.forceRefresh) {
          state.lastCall = { kind: "getAvailability", args: args.slice(0, 6), options: { ...opts } };
        }
        return orig.apply(this, args);
      };
    }
    if (typeof client.getAllClasses === "function") {
      const orig = client.getAllClasses;
      client.getAllClasses = function (...args) {
        const opts = args[6] || {};
        if (!opts.forceRefresh) {
          state.lastCall = { kind: "getAllClasses", args: args.slice(0, 6), options: { ...opts } };
        }
        return orig.apply(this, args);
      };
    }
  }

  function patchFactory() {
    const f = window.RailToolsAvailability;
    if (!f || typeof f.createAvailabilityClient !== "function") return;
    if (f.createAvailabilityClient.__seatRefreshPatched) return;
    const orig = f.createAvailabilityClient;
    const patched = function (...args) {
      const c = orig.apply(this, args);
      hookClient(c);
      return c;
    };
    patched.__seatRefreshPatched = true;
    f.createAvailabilityClient = patched;
  }

  function isVisible(el) {
    if (!el || !el.offsetParent) return false;
    const s = getComputedStyle(el);
    return s.display !== "none" && s.visibility !== "hidden";
  }

  function findHost() {
    for (const sel of CONFIG.hostSelectors) {
      try {
        const el = document.querySelector(sel);
        if (el) return el;
      } catch (_) {}
    }
    // Fallback: visible child of main.app-shell whose text mentions seats
    const main = document.querySelector("main.app-shell") || document.querySelector("main");
    if (main) {
      for (const child of main.children) {
        if (!isVisible(child)) continue;
        const txt = (child.textContent || "").slice(0, 4000);
        if (/(seat|availab)/i.test(txt)) return child;
      }
    }
    return null;
  }

  async function doRefresh(btn) {
    if (!state.lastCall) { alert("Run a seat search first, then click Refresh."); return; }
    const client = findClient();
    if (!client) { alert("Availability API not ready — run a search first."); return; }

    client.clearCache?.();
    const originalHtml = btn.innerHTML;
    btn.disabled = true;
    btn.classList.add("is-loading");
    btn.innerHTML = "⟳ Refreshing…";

    try {
      const { kind, args, options } = state.lastCall;
      const freshOpts = { ...options, forceRefresh: true };
      let result;
      if (kind === "searchRoute") result = await client.searchRoute(...args, freshOpts);
      else if (kind === "getAllClasses") result = await client.getAllClasses(...args, freshOpts);
      else result = await client.getAvailability(...args, freshOpts);

      const renderer = CONFIG.renderFnNames
        .map((n) => ({ name: n, fn: window[n] }))
        .find((r) => typeof r.fn === "function");

      if (renderer) renderer.fn(result);
      else if (typeof window.renderTrainsList === "function") window.renderTrainsList(result.trains || []);
      else document.dispatchEvent(new CustomEvent("seat-availability-refreshed", { detail: { kind, result } }));
    } catch (e) {
      console.error("Refresh failed:", e);
      alert("Refresh failed: " + (e.message || e));
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-loading");
      btn.innerHTML = originalHtml;
    }
  }

  function ensureInlineButton() {
    if (document.getElementById(CONFIG.buttonId)) return true;
    const host = findHost();
    if (!host) return false;

    const btn = document.createElement("button");
    btn.id = CONFIG.buttonId;
    btn.type = "button";
    btn.className = "seat-refresh-btn";
    btn.textContent = CONFIG.buttonLabel;
    btn.title = "Reload live seat availability (bypass cache)";
    btn.addEventListener("click", () => doRefresh(btn));

    // ---- FIX: insert relative to heading's parent, not host ----
    const heading = host.querySelector("h1, h2, h3, .panel-header, .tab-header");
    if (heading && heading.parentElement) {
      try {
        heading.parentElement.insertBefore(btn, heading.nextSibling);
        return true;
      } catch (_) {
        // fall through to fallback
      }
    }
    // Fallback: prepend directly to host
    try {
      host.insertBefore(btn, host.firstChild);
      return true;
    } catch (_) {
      // Last resort: append
      host.appendChild(btn);
      return true;
    }
  }

  function showFloatingButton() {
    if (document.getElementById(CONFIG.buttonId + "-float")) return;
    state.floatingShown = true;
    const btn = document.createElement("button");
    btn.id = CONFIG.buttonId + "-float";
    btn.type = "button";
    btn.className = "seat-refresh-btn";
    btn.textContent = CONFIG.buttonLabel;
    btn.title = "Reload live seat availability (bypass cache)";
    btn.style.cssText =
      "position:fixed;right:20px;bottom:20px;z-index:9999;box-shadow:0 4px 12px rgba(0,0,0,0.25);";
    btn.addEventListener("click", () => doRefresh(btn));
    document.body.appendChild(btn);
  }

  function removeFloatingButton() {
    const el = document.getElementById(CONFIG.buttonId + "-float");
    if (el) el.remove();
    state.floatingShown = false;
  }

  function startPanelPoll() {
    const start = Date.now();
    const tick = () => {
      try {
        if (ensureInlineButton()) { removeFloatingButton(); return; }
      } catch (e) {
        console.warn("[seat-refresh] button insert failed:", e);
      }
      if (Date.now() - start > CONFIG.panelPollMax && state.lastCall) {
        showFloatingButton();
        setTimeout(() => { try { if (ensureInlineButton()) removeFloatingButton(); } catch (_) {} }, 1500);
        return;
      }
      setTimeout(tick, CONFIG.panelPollMs);
    };
    tick();
  }

  function init() {
    patchFactory();
    const c = findClient();
    if (c) hookClient(c);
    startPanelPoll();
  }

  if (document.readyState === "loading") window.addEventListener("DOMContentLoaded", init);
  else init();

  document.addEventListener("click", (e) => {
    const t = e.target;
    if (t && t.closest && t.closest("[data-tab], .tab, .tab-button, .nav-link")) {
      setTimeout(() => {
        try { ensureInlineButton(); } catch (_) {}
        const c = findClient();
        if (c) hookClient(c);
      }, 150);
    }
  });

  window.refreshSeatAvailability = () => {
    const btn = document.getElementById(CONFIG.buttonId) ||
                document.getElementById(CONFIG.buttonId + "-float");
    if (btn) { doRefresh(btn); return true; }
    doRefresh({ innerHTML: CONFIG.buttonLabel, disabled: false, classList: { add() {}, remove() {} } });
    return true;
  };

  window.forceSeatRefresh = (trainNo, from, to, date, cls, quota = "GN") => {
    const client = findClient();
    if (!client) return Promise.reject(new Error("Availability API not loaded"));
    client.clearCache?.();
    return client.getAvailability(trainNo, from, to, date, cls, quota, { forceRefresh: true, days: 6 });
  };

  window.__seatRefreshState = state;
  window.__seatRefreshDiag = () => ({
    availabilityApiReady: !!window.RailToolsAvailability?.__seatRefreshReady,
    client: !!findClient(),
    lastCall: state.lastCall,
    inlineButton: !!document.getElementById(CONFIG.buttonId),
    floatingButton: !!document.getElementById(CONFIG.buttonId + "-float"),
    hostFound: !!findHost(),
    hostSummary: (() => {
      const h = findHost();
      return h ? { tag: h.tagName, id: h.id, cls: h.className } : null;
    })(),
  });
})();