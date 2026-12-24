/**
 * seat-refresh.js
 * Adds a ⟳ Refresh button to the seat-availability panel.
 *
 * - Wraps RailToolsAvailability.getAvailability / getAllClasses / searchRoute
 *   to remember the last search, so Refresh can replay it with
 *   { forceRefresh: true } — which bypasses both the client cache and
 *   ConfirmTkt's upstream cache.
 * - Injects a button into the Trains+Seats panel automatically.
 * - Re-renders via a common render function name if one exists, or
 *   dispatches a CustomEvent("seat-availability-refreshed") otherwise.
 *
 * Must be included AFTER availability-api.js.
 */

(function () {
  "use strict";

  // ============================================================
  // Config — override via window.SEAT_REFRESH_CONFIG before this
  // script loads if your selectors / render function names differ.
  // ============================================================
  const CONFIG = Object.assign(
    {
      hostSelectors: [
        "#trains-seats-tab",
        "#tab-trains-seats",
        "#seats-panel",
        ".seat-availability",
        '[data-tab-panel="seats"]',
        '[data-tab="seats"]',
        '[data-tab="trains-seats"]',
      ],
      buttonId: "seat-refresh-btn",
      buttonLabel: "⟳ Refresh",
      buttonTitle: "Reload live seat availability (bypass cache)",
      renderFnNames: [
        "renderSeatAvailability",
        "renderSeatTiles",
        "renderSeats",
        "renderAvailability",
        "renderSeatResults",
        "updateSeatUI",
        "__seatRender",
      ],
    },
    window.SEAT_REFRESH_CONFIG || {}
  );

  // ============================================================
  // State
  // ============================================================
  const state = {
    lastCall: null, // { kind, args, options }
    hooked: false,
  };

  // ============================================================
  // Hook availability client to capture the last call
  // ============================================================
  function hookClient() {
    const avail = window.RailToolsAvailability || window.AVAIL;
    if (!avail || state.hooked) return;
    state.hooked = true;

    if (typeof avail.searchRoute === "function") {
      const orig = avail.searchRoute;
      avail.searchRoute = function (...args) {
        const opts = args[4] || {};
        if (!opts.forceRefresh) {
          state.lastCall = {
            kind: "searchRoute",
            args: args.slice(0, 4),
            options: { ...opts },
          };
        }
        return orig.apply(this, args);
      };
    }

    if (typeof avail.getAvailability === "function") {
      const orig = avail.getAvailability;
      avail.getAvailability = function (...args) {
        const opts = args[6] || {};
        if (!opts.forceRefresh) {
          state.lastCall = {
            kind: "getAvailability",
            args: args.slice(0, 6),
            options: { ...opts },
          };
        }
        return orig.apply(this, args);
      };
    }

    if (typeof avail.getAllClasses === "function") {
      const orig = avail.getAllClasses;
      avail.getAllClasses = function (...args) {
        const opts = args[6] || {};
        if (!opts.forceRefresh) {
          state.lastCall = {
            kind: "getAllClasses",
            args: args.slice(0, 6),
            options: { ...opts },
          };
        }
        return orig.apply(this, args);
      };
    }
  }

  // ============================================================
  // Find a render function to hand the refreshed data to
  // ============================================================
  function findRenderFn() {
    for (const name of CONFIG.renderFnNames) {
      if (typeof window[name] === "function") {
        return { name, fn: window[name] };
      }
    }
    return null;
  }

  // ============================================================
  // Refresh handler
  // ============================================================
  async function doRefresh(btn) {
    if (!state.lastCall) {
      alert("Run a seat search first, then click Refresh.");
      return;
    }

    const avail = window.RailToolsAvailability || window.AVAIL;
    if (!avail) {
      alert("Availability API not loaded.");
      return;
    }

    // 1. Clear the in-memory cache
    avail.clearCache?.();

    const originalHtml = btn.innerHTML;
    btn.disabled = true;
    btn.classList.add("is-loading");
    btn.innerHTML = "⟳ Refreshing…";

    try {
      const { kind, args, options } = state.lastCall;
      const freshOpts = { ...options, forceRefresh: true };

      let result;
      if (kind === "searchRoute") {
        result = await avail.searchRoute(...args, freshOpts);
      } else if (kind === "getAllClasses") {
        result = await avail.getAllClasses(...args, freshOpts);
      } else {
        result = await avail.getAvailability(...args, freshOpts);
      }

      // 2. Re-render
      const renderer = findRenderFn();
      if (renderer) {
        renderer.fn(result);
      } else if (typeof window.renderTrainsList === "function") {
        window.renderTrainsList(result.trains || []);
      } else {
        // Fallback: notify any listener
        document.dispatchEvent(
          new CustomEvent("seat-availability-refreshed", {
            detail: { kind, result },
          })
        );
        console.log("Refreshed availability (no render fn found):", result);
      }
    } catch (e) {
      console.error("Refresh failed:", e);
      alert("Refresh failed: " + (e.message || e));
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-loading");
      btn.innerHTML = originalHtml;
    }
  }

  // ============================================================
  // Button injection
  // ============================================================
  function findHost() {
    for (const sel of CONFIG.hostSelectors) {
      const el = document.querySelector(sel);
      if (el) return el;
    }
    return null;
  }

  function ensureButton() {
    if (document.getElementById(CONFIG.buttonId)) return;

    const host = findHost();
    if (!host) return;

    const btn = document.createElement("button");
    btn.id = CONFIG.buttonId;
    btn.type = "button";
    btn.className = "seat-refresh-btn";
    btn.textContent = CONFIG.buttonLabel;
    btn.title = CONFIG.buttonTitle;
    btn.addEventListener("click", () => doRefresh(btn));

    // Try to insert just after a heading inside the host
    const heading = host.querySelector("h1, h2, h3, .panel-header, .tab-header");
    if (heading && heading.nextSibling) {
      host.insertBefore(btn, heading.nextSibling);
    } else {
      host.insertBefore(btn, host.firstChild);
    }
  }

  // ============================================================
  // Init
  // ============================================================
  function init() {
    hookClient();
    ensureButton();
  }

  if (document.readyState === "loading") {
    window.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }

  // Re-check on tab switches and after dynamic renders
  document.addEventListener("click", (e) => {
    const t = e.target;
    if (t && t.closest && t.closest("[data-tab], .tab, .tab-button, .nav-link")) {
      setTimeout(init, 150);
      setTimeout(init, 500);
    }
  });

  // If the app dispatches this after rendering seats, re-inject
  document.addEventListener("seat-availability-rendered", () =>
    setTimeout(init, 100)
  );

  // Global helpers for console / custom UI use
  window.refreshSeatAvailability = () => {
    const btn = document.getElementById(CONFIG.buttonId);
    if (btn) return doRefresh(btn);
    return false;
  };

  window.forceSeatRefresh = (trainNo, from, to, date, cls, quota = "GN") => {
    const avail = window.RailToolsAvailability || window.AVAIL;
    if (!avail) return Promise.reject(new Error("API not loaded"));
    avail.clearCache?.();
    return avail.getAvailability(trainNo, from, to, date, cls, quota, {
      forceRefresh: true,
      days: 6,
    });
  };

  window.__seatRefreshState = state;
})();