/**
 * RailTools Local Web UI Controller (app.js).
 * Coordinates the 6 core railway tools, local catalog autocomplete/explorer,
 * cross-tool navigation, and live bridge communication.
 */
(function () {
  "use strict";

  const configuredApiBase = (document.querySelector('meta[name="rail-api-base"]')?.content || "").trim().replace(/\/$/, "");
  const API_BASE = configuredApiBase || (window.location.protocol === "file:" ? "http://127.0.0.1:8765" : "");
  const TOOLS = ["fare", "refund", "live", "station", "trains", "pnr", "catalog"];

  const state = {
    catalog: null,
    trainsByNo: new Map(),
    stationsByCode: new Map(),
    activeTool: "fare",
    refundMode: "ticket",
    catalogTab: "trains",
    catalogPage: 1,
    lastStationLiveData: null,
    lastStationTimetableData: null,
    stationMode: "live",
    lastTrainsSearch: null,
    routeStops: { fare: null, refund: null },
    hydratedTrainNo: { fare: "", refund: "" },
    farePrevTotal: 0,
    refundPrevTotal: 0,
  };

  const Icons = window.RailIcons;
  const Anim = window.RailAnim;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtINR(num, decimals = 0) {
    const val = Number(num) || 0;
    return `₹${val.toLocaleString("en-IN", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    })}`;
  }

  function extractTrainNumber(raw) {
    const m = String(raw || "").trim().match(/\b(\d{5})\b/);
    return m ? m[1] : String(raw || "").trim();
  }

  function extractStationCode(raw) {
    const text = String(raw || "").trim().toUpperCase();
    if (!text) return "";
    if (text.includes(" - ")) {
      return text.split(" - ", 1)[0].trim();
    }
    const paren = text.match(/\(([A-Z]{2,5})\)/);
    if (paren) return paren[1];
    if (state.stationsByCode.has(text)) return text;
    if (state.catalog && Array.isArray(state.catalog.stations)) {
      const exactName = state.catalog.stations.find((s) => (s.name || "").toUpperCase() === text);
      if (exactName) return exactName.code;
      const prefixName = state.catalog.stations.find((s) => (s.name || "").toUpperCase().startsWith(text));
      if (prefixName) return prefixName.code;
      if (text.length >= 3) {
        const subName = state.catalog.stations.find((s) => (s.name || "").toUpperCase().includes(text));
        if (subName) return subName.code;
      }
    }
    return text.split(/\s+/)[0].replace(/[^A-Z]/g, "");
  }

  async function apiGet(path, params = {}) {
    const url = new URL(`${API_BASE}${path}`, window.location.href);
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") {
        url.searchParams.set(k, String(v).trim());
      }
    });
    const res = await fetch(url.toString(), { headers: { Accept: "application/json" } });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    if (data && data.error) {
      throw new Error(data.error);
    }
    return data;
  }

  function setButtonLoading(btn, loading, busyText = "Loading…") {
    if (!btn) return;
    if (loading) {
      if (!btn.dataset.origHtml) btn.dataset.origHtml = btn.innerHTML;
      btn.disabled = true;
      btn.textContent = busyText;
    } else {
      btn.disabled = false;
      if (btn.dataset.origHtml) {
        btn.innerHTML = btn.dataset.origHtml;
      }
    }
  }

  function renderError(container, message) {
    container.innerHTML = `<div class="alert-box alert-error">${Icons.get("alert")}<div>${esc(message)}</div></div>`;
  }

  function renderSkeleton(container, rows = 3) {
    let lines = "";
    for (let i = 0; i < rows; i++) {
      lines += `<div class="skeleton" style="width:${95 - i * 12}%;margin-bottom:10px;"></div>`;
    }
    container.innerHTML = `<div class="boarding-card"><div class="boarding-body">${lines}</div></div>`;
  }

  function statusClass(text) {
    const up = String(text || "").toUpperCase();
    if (up.includes("CNF") || up.includes("AVAILABLE") || up.includes("AVL") || up.includes("ON TIME")) {
      return "badge-cnf";
    }
    if (up.includes("RAC")) {
      return "badge-rac";
    }
    if (up.includes("WL") || up.includes("REGRET") || up.includes("CANCEL") || up.includes("LATE") || up.includes("DELAY")) {
      return "badge-wl";
    }
    return "badge-info";
  }

  /* ------------------------------------------------------------------
   * Icon & Theme Initialization
   * ------------------------------------------------------------------ */
  function hydrateIcons() {
    $("#brandLogoMount").innerHTML = Icons.get("express", "rail-icon-lg");
    $("#topbarSearchIcon").innerHTML = Icons.get("search", "rail-icon-sm");
    $$("[data-icon]").forEach((el) => {
      const name = el.getAttribute("data-icon");
      el.innerHTML = Icons.get(name, el.classList.contains("panel-icon") ? "rail-icon-lg" : "");
    });
  }

  function initTheme() {
    const saved = localStorage.getItem("railtools_theme") || "light";
    applyTheme(saved);
    $("#themeToggleBtn").addEventListener("click", () => {
      const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      applyTheme(next);
      localStorage.setItem("railtools_theme", next);
    });
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const isDark = theme === "dark";
    $("#themeIconMount").innerHTML = Icons.get(isDark ? "sun" : "moon", "rail-icon-sm");
    $("#themeLabel").textContent = isDark ? "Light" : "Dark";
  }

  /* ------------------------------------------------------------------
   * Tool Navigation & URL Hash Routing
   * ------------------------------------------------------------------ */
  function switchTool(toolName, pushHash = true) {
    if (!TOOLS.includes(toolName)) toolName = "fare";
    state.activeTool = toolName;

    $$(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tool === toolName);
    });
    const activeBtn = $(`.nav-item[data-tool="${toolName}"]`);
    Anim.morphNavIndicator(activeBtn, $("#navIndicator"), $("#navTrack"));

    $$(".tool-panel").forEach((panel) => {
      const isMatch = panel.dataset.tool === toolName;
      panel.classList.toggle("active", isMatch);
      if (isMatch) {
        Anim.animateTabEnter(panel);
      }
    });

    if (pushHash) {
      history.replaceState(null, "", `#${toolName}`);
    }
  }

  function initNavigation() {
    $$(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchTool(btn.dataset.tool));
    });
    $("#brandHomeLink").addEventListener("click", (ev) => {
      ev.preventDefault();
      switchTool("fare");
    });

    const initialHash = window.location.hash.replace("#", "").trim();
    switchTool(TOOLS.includes(initialHash) ? initialHash : "fare", false);

    window.addEventListener("resize", () => {
      const activeBtn = $(`.nav-item[data-tool="${state.activeTool}"]`);
      Anim.morphNavIndicator(activeBtn, $("#navIndicator"), $("#navTrack"));
    });
  }

  /* ------------------------------------------------------------------
   * Catalog Loading & Autocomplete
   * ------------------------------------------------------------------ */
  async function loadCatalogAndPing() {
    const pill = $("#bridgeStatusPill");
    const pillText = $("#bridgeStatusText");
    try {
      const [ping, catalog] = await Promise.all([
        apiGet("/ping"),
        apiGet("/api/catalog"),
      ]);
      state.catalog = catalog;
      catalog.trains.forEach((t) => state.trainsByNo.set(t.n, t));
      catalog.stations.forEach((s) => state.stationsByCode.set(s.code, s));

      pill.classList.remove("offline");
      pill.classList.add("online");
      pillText.textContent = ping.ok ? "Local Bridge Ready" : "Connected";

      const meta = catalog.meta || {};
      const tCount = Number(meta.total_trains || catalog.trains.length).toLocaleString("en-IN");
      const sCount = Number(meta.total_stations || catalog.stations.length).toLocaleString("en-IN");

      $("#catalogSummarySub").textContent = `${tCount} Trains · ${sCount} Stations · Offline + Live`;
      $("#statTrains").textContent = tCount;
      $("#statStations").textContent = sCount;
      $("#catTrainCount").textContent = tCount;
      $("#catStationCount").textContent = sCount;

      populateReferenceSelects();
      renderCatalogExplorer();
    } catch (err) {
      pill.classList.remove("online");
      pill.classList.add("offline");
      pillText.textContent = "Server Offline";
      $("#catalogSummarySub").textContent = "Run: python live_server.py";
      Anim.showToast(`Bridge connection failed: ${err.message}`, "error", 5000);
    }
  }

  const PMT_OPTIONS = [
    ["upi", "BHIM / UPI"],
    ["upi_cc", "UPI via RuPay Credit Card"],
    ["upi_cl", "UPI Credit Line"],
    ["credit", "Credit Card"],
    ["debit", "Debit Card"],
    ["rupay", "RuPay Debit Card"],
    ["net_banking", "Net Banking"],
    ["wallet", "Mobile Wallet"],
    ["autopay", "IRCTC iPay AutoPay"],
    ["international", "International Card"],
    ["irctc_ewallet", "IRCTC eWallet"],
  ];

  const TIER_METHODS = {
    2: ["upi", "upi_cc", "upi_cl"],
    1: ["credit", "debit", "rupay", "net_banking", "wallet", "autopay", "international", "irctc_ewallet"],
  };

  const PMT_CHARGE_KEY = {
    upi: "upi",
    upi_cc: "upi_cc",
    upi_cl: "upi_cl",
    debit: "domestic_debit_up_to_2000",
    credit: "domestic_credit",
    rupay: "rupay_debit",
    net_banking: "net_banking",
    wallet: "wallets",
    autopay: "autopay",
    international: "international_cards",
    irctc_ewallet: "irctc_ewallet",
  };

  const MODE_GATEWAYS = {
    1: ["irctc_ipay", "plural", "payu", "phonepe", "paytm", "razorpay", "hdfc", "kotak", "ntt_data", "amex", "amazon_pay", "mobikwik", "irctc_ewallet"],
    2: ["irctc_ipay", "razorpay", "payu", "phonepe", "paytm"],
  };

  const GW_LABELS = {
    irctc_ipay: "IRCTC iPay",
    plural: "Plural",
    payu: "PayU",
    phonepe: "PhonePe",
    paytm: "Paytm",
    razorpay: "Razorpay",
    hdfc: "HDFC Bank",
    kotak: "Kotak Bank",
    ntt_data: "NTT Data",
    amex: "American Express",
    amazon_pay: "Amazon Pay",
    mobikwik: "MobiKwik",
    irctc_ewallet: "IRCTC eWallet",
  };

  function syncFarePaymentMethods(keepCurrent = true) {
    const mode = Number($("#farePMode").value || 2);
    const methodSel = $("#farePayMethod");
    const prevMethod = methodSel.value;
    const allowedSet = new Set(TIER_METHODS[mode] || TIER_METHODS[1]);
    const gatewaysData = state.catalog?.surcharges?.payment_gateway_charges?._gateways || {};
    const modeGws = MODE_GATEWAYS[mode] || MODE_GATEWAYS[1];

    const availableMethods = PMT_OPTIONS.filter(([code]) => {
      if (!allowedSet.has(code)) return false;
      if (!Object.keys(gatewaysData).length) return true;
      const chargeKey = PMT_CHARGE_KEY[code];
      return modeGws.some((gw) => chargeKey in (gatewaysData[gw] || {}));
    });

    methodSel.innerHTML = availableMethods
      .map(([code, label]) => `<option value="${esc(code)}">${esc(label)}</option>`)
      .join("");

    if (keepCurrent && availableMethods.some(([c]) => c === prevMethod)) {
      methodSel.value = prevMethod;
    } else if (availableMethods.length) {
      methodSel.value = availableMethods[0][0];
    }
    syncFareGateways(keepCurrent);
  }

  function syncFareGateways(keepCurrent = true) {
    const mode = Number($("#farePMode").value || 2);
    const method = $("#farePayMethod").value || "upi";
    const gwSel = $("#fareGateway");
    const prevGw = gwSel.value;
    const gatewaysData = state.catalog?.surcharges?.payment_gateway_charges?._gateways || {};

    if (method === "irctc_ewallet") {
      gwSel.innerHTML = `<option value="irctc_ewallet">IRCTC eWallet (₹10 flat + GST)</option>`;
      gwSel.value = "irctc_ewallet";
      return;
    }

    const chargeKey = PMT_CHARGE_KEY[method] || "upi";
    const modeGws = MODE_GATEWAYS[mode] || MODE_GATEWAYS[1];
    let availGws = modeGws.filter((gw) => chargeKey in (gatewaysData[gw] || {}));
    if (!availGws.length) availGws = ["irctc_ipay"];

    gwSel.innerHTML = availGws
      .map((gw) => {
        const feeVal = gatewaysData[gw]?.[chargeKey];
        let feeHint = "";
        if (feeVal && typeof feeVal === "object" && feeVal.type === "flat") {
          feeHint = ` (₹${feeVal.amount} + GST)`;
        } else if (typeof feeVal === "number") {
          feeHint = feeVal === 0 ? " (0% fee)" : ` (${feeVal}% + GST)`;
        }
        return `<option value="${esc(gw)}">${esc((GW_LABELS[gw] || gw) + feeHint)}</option>`;
      })
      .join("");

    if (keepCurrent && availGws.includes(prevGw)) {
      gwSel.value = prevGw;
    } else {
      gwSel.value = availGws[0];
    }
  }

  function populateReferenceSelects() {
    const cat = state.catalog;
    if (!cat) return;

    const classOpts = Object.entries(cat.class_labels || {})
      .map(([code, label]) => `<option value="${esc(code)}">${esc(code)} · ${esc(label)}</option>`)
      .join("");
    $("#fareClass").innerHTML = classOpts;
    $("#fareClass").value = "3A";
    $("#refundClass").innerHTML = classOpts;
    $("#refundClass").value = "3A";

    const trainCats = (cat.categories || [])
      .map((c) => `<option value="${esc(c)}">${esc(c)}</option>`)
      .join("");
    $("#trainsCategory").innerHTML = `<option value="">All Categories</option>${trainCats}`;

    syncFarePaymentMethods(false);
    refreshCatalogSubFilter();
  }

  function searchTrains(query, limit = 14) {
    if (!state.catalog) return [];
    const q = query.trim().toUpperCase();
    if (!q) return [];
    const exact = [];
    const starts = [];
    const contains = [];
    for (const t of state.catalog.trains) {
      const no = t.n;
      const name = t.name.toUpperCase();
      if (no === q) {
        exact.push(t);
      } else if (no.startsWith(q) || name.startsWith(q)) {
        starts.push(t);
      } else if (no.includes(q) || name.includes(q) || t.orig.toUpperCase().includes(q) || t.dest.toUpperCase().includes(q)) {
        contains.push(t);
      }
      if (exact.length + starts.length + contains.length >= limit * 3) break;
    }
    return [...exact, ...starts, ...contains].slice(0, limit);
  }

  function searchStations(query, limit = 14) {
    if (!state.catalog) return [];
    const q = query.trim().toUpperCase();
    if (!q) return [];
    const exact = [];
    const codePrefix = [];
    const nameMatch = [];
    for (const s of state.catalog.stations) {
      const code = s.code;
      const name = s.name.toUpperCase();
      if (code === q) {
        exact.push(s);
      } else if (code.startsWith(q)) {
        codePrefix.push(s);
      } else if (name.includes(q)) {
        nameMatch.push(s);
      }
      if (exact.length + codePrefix.length + nameMatch.length >= limit * 3) break;
    }
    return [...exact, ...codePrefix, ...nameMatch].slice(0, limit);
  }

  function buildRouteStopItems(route, prefix, role, queryText) {
    if (!Array.isArray(route) || !route.length) return [];
    let fromIdx = -1;
    let fromDist = 0;
    if (role === "to") {
      const fromCode = extractStationCode($(`#${prefix}From`)?.value || "");
      fromIdx = route.findIndex((s) => s.station_code === fromCode);
      if (fromIdx >= 0) {
        fromDist = Number(route[fromIdx].distance_km || 0);
      }
    }

    const q = (queryText || "").trim().toUpperCase();
    const out = [];
    for (let i = 0; i < route.length; i++) {
      if (role === "to" && fromIdx >= 0 && i <= fromIdx) continue;
      if (role === "from" && i === route.length - 1 && route.length > 1) {
        // Still allow last stop if user explicitly filters for it, otherwise omit boarding at terminal
        if (!q) continue;
      }
      const s = route[i];
      const code = (s.station_code || "").toUpperCase();
      const name = (s.station_name || "").toUpperCase();
      if (q && !code.includes(q) && !name.includes(q)) continue;

      const timeStr = role === "from"
        ? (s.departure && s.departure !== "-" ? `Dep ${s.departure}` : `Arr ${s.arrival}`)
        : (s.arrival && s.arrival !== "-" ? `Arr ${s.arrival}` : `Dep ${s.departure}`);
      const distLabel = role === "to" && fromIdx >= 0
        ? `+${Math.max(0, Number(s.distance_km || 0) - fromDist)} km`
        : `${s.distance_km ?? 0} km`;

      out.push({
        value: `${s.station_code} - ${s.station_name}`,
        title: `#${i + 1} · ${s.station_name}`,
        sub: `${timeStr} · Day ${s.day || 1} · ${distLabel}`,
        badge: s.station_code,
        raw: s,
        kind: "route_stop",
      });
    }
    return out;
  }

  function attachAutocomplete(inputEl, menuEl, mode, onPick, opts = {}) {
    let items = [];
    let activeIdx = -1;
    const { routePrefix = null, role = null, chevronBtn = null } = opts;

    function close() {
      menuEl.classList.remove("open");
      activeIdx = -1;
    }

    function render(showAllStops = false) {
      const route = routePrefix ? state.routeStops[routePrefix] : null;
      const rawVal = inputEl.value.trim();

      if (mode === "station" && Array.isArray(route) && route.length) {
        const filterQuery = showAllStops ? "" : rawVal;
        items = buildRouteStopItems(route, routePrefix, role, filterQuery);
        if (!items.length) {
          close();
          return;
        }
        const curCode = extractStationCode(rawVal);
        activeIdx = Math.max(0, items.findIndex((it) => it.badge === curCode));
        menuEl.innerHTML = items
          .map(
            (item, i) => `
            <button type="button" class="ac-item${i === activeIdx ? " highlighted" : ""}" data-idx="${i}">
              <span class="ac-main">
                <span class="ac-title">${esc(item.title)}</span>
                <span class="ac-sub">${esc(item.sub)}</span>
              </span>
              <span class="ac-badge">${esc(item.badge)}</span>
            </button>`
          )
          .join("");
        menuEl.classList.add("open");
        const hi = $(".ac-item.highlighted", menuEl);
        if (hi && typeof hi.scrollIntoView === "function") {
          hi.scrollIntoView({ block: "nearest" });
        }
        return;
      }

      const q = rawVal;
      if (!q || !state.catalog) {
        close();
        return;
      }

      if (mode === "train") {
        items = searchTrains(q).map((t) => ({
          value: `${t.n} - ${t.name}`,
          title: t.name,
          sub: `${t.cat} · ${t.orig_code || t.orig} → ${t.dest_code || t.dest} (${t.stops} stops)`,
          badge: t.n,
          raw: t,
          kind: "train",
        }));
      } else if (mode === "station") {
        items = searchStations(q).map((s) => ({
          value: `${s.code} - ${s.name}`,
          title: s.name || s.code,
          sub: [s.zone, s.district, s.state, s.passing ? `${s.passing} trains` : ""].filter(Boolean).join(" · "),
          badge: s.code,
          raw: s,
          kind: "station",
        }));
      } else {
        // global combined mode
        const tHits = searchTrains(q, 6).map((t) => ({
          value: t.n,
          title: `${t.n} · ${t.name}`,
          sub: `Train · ${t.cat} · ${t.orig_code || t.orig} → ${t.dest_code || t.dest}`,
          badge: "TRAIN",
          raw: t,
          kind: "train",
        }));
        const sHits = searchStations(q, 6).map((s) => ({
          value: s.code,
          title: `${s.name || s.code} (${s.code})`,
          sub: `Station · ${[s.zone, s.state, `${s.passing} trains`].filter(Boolean).join(" · ")}`,
          badge: "STN",
          raw: s,
          kind: "station",
        }));
        items = [...tHits, ...sHits];
      }

      if (!items.length) {
        close();
        return;
      }

      activeIdx = 0;
      menuEl.innerHTML = items
        .map(
          (item, i) => `
          <button type="button" class="ac-item${i === 0 ? " highlighted" : ""}" data-idx="${i}">
            <span class="ac-main">
              <span class="ac-title">${esc(item.title)}</span>
              <span class="ac-sub">${esc(item.sub)}</span>
            </span>
            <span class="ac-badge">${esc(item.badge)}</span>
          </button>`
        )
        .join("");
      menuEl.classList.add("open");
    }

    function pick(idx) {
      const item = items[idx];
      if (!item) return;
      inputEl.value = item.value;
      close();
      if (onPick) onPick(item);
    }

    inputEl.addEventListener("input", () => render(false));
    inputEl.addEventListener("focus", () => {
      const route = routePrefix ? state.routeStops[routePrefix] : null;
      if (mode === "station" && Array.isArray(route) && route.length) {
        render(true);
      } else if (inputEl.value.trim()) {
        render(false);
      }
    });
    inputEl.addEventListener("click", () => {
      const route = routePrefix ? state.routeStops[routePrefix] : null;
      if (mode === "station" && Array.isArray(route) && route.length && !menuEl.classList.contains("open")) {
        render(true);
      }
    });
    if (chevronBtn) {
      chevronBtn.addEventListener("click", () => {
        if (menuEl.classList.contains("open")) {
          close();
          return;
        }
        inputEl.focus();
        render(true);
      });
    }
    inputEl.addEventListener("keydown", (ev) => {
      if (!menuEl.classList.contains("open")) return;
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        activeIdx = (activeIdx + 1) % items.length;
        $$(".ac-item", menuEl).forEach((el, i) => el.classList.toggle("highlighted", i === activeIdx));
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        activeIdx = (activeIdx - 1 + items.length) % items.length;
        $$(".ac-item", menuEl).forEach((el, i) => el.classList.toggle("highlighted", i === activeIdx));
      } else if (ev.key === "Enter" && activeIdx >= 0) {
        ev.preventDefault();
        pick(activeIdx);
      } else if (ev.key === "Escape") {
        close();
      }
    });

    menuEl.addEventListener("mousedown", (ev) => {
      const btn = ev.target.closest(".ac-item");
      if (!btn) return;
      ev.preventDefault();
      pick(Number(btn.dataset.idx));
    });

    document.addEventListener("click", (ev) => {
      const insideChevron = chevronBtn && chevronBtn.contains(ev.target);
      if (!menuEl.contains(ev.target) && ev.target !== inputEl && !insideChevron) {
        close();
      }
    });
  }

  /* ------------------------------------------------------------------
   * Helper: Hydrate Train Route Stops & Classes for Fare & Refund
   * ------------------------------------------------------------------ */
  async function hydrateTrainSelection(trainNo, targetPrefix, opts = {}) {
    const cleanNo = extractTrainNumber(trainNo);
    const { preserveStations = false } = opts;
    if (!/^\d{5}$/.test(cleanNo)) {
      state.routeStops[targetPrefix] = null;
      state.hydratedTrainNo[targetPrefix] = "";
      if (targetPrefix === "fare") $("#fareRouteChips").innerHTML = "";
      return;
    }

    try {
      const data = await apiGet("/api/train", { number: cleanNo });
      const route = data.route || [];
      const changedTrain = state.hydratedTrainNo[targetPrefix] !== cleanNo;
      state.routeStops[targetPrefix] = route;
      state.hydratedTrainNo[targetPrefix] = cleanNo;

      if (route.length >= 2) {
        const fromEl = $(`#${targetPrefix}From`);
        const toEl = $(`#${targetPrefix}To`);
        fromEl.placeholder = `Pick from ${route.length} stops (${route[0].station_code}…)`;
        toEl.placeholder = `Pick from ${route.length} stops (…${route[route.length - 1].station_code})`;
        if (!preserveStations && (changedTrain || !fromEl.value.trim())) {
          fromEl.value = `${route[0].station_code} - ${route[0].station_name}`;
        }
        if (!preserveStations && (changedTrain || !toEl.value.trim())) {
          const last = route[route.length - 1];
          toEl.value = `${last.station_code} - ${last.station_name}`;
        }
      }

      const clsSel = $(`#${targetPrefix}Class`);
      if (clsSel && Array.isArray(data.classes) && data.classes.length && state.catalog) {
        const current = clsSel.value;
        const labels = state.catalog.class_labels || {};
        const trainSet = new Set(data.classes);
        const ordered = [
          ...data.classes,
          ...Object.keys(labels).filter((c) => !trainSet.has(c)),
        ];
        clsSel.innerHTML = ordered
          .map((c) => {
            const tag = trainSet.has(c) ? " (On Train)" : " (Other)";
            return `<option value="${esc(c)}">${esc(c)} · ${esc(labels[c] || c)}${tag}</option>`;
          })
          .join("");
        clsSel.value = trainSet.has(current) ? current : data.classes[0];
      }

      if (targetPrefix === "fare") {
        renderFareRouteChips(data);
      }
    } catch {
      state.routeStops[targetPrefix] = null;
      state.hydratedTrainNo[targetPrefix] = "";
    }
  }

  function renderFareRouteChips(trainData) {
    const wrap = $("#fareRouteChips");
    const route = trainData.route || [];
    if (!route.length) {
      wrap.innerHTML = "";
      return;
    }
    const orig = route[0];
    const dest = route[route.length - 1];
    const mid = route.length > 4 ? route[Math.floor(route.length / 2)] : null;
    const chips = [
      {
        label: `Full Route: ${orig.station_code} → ${dest.station_code} (${dest.distance_km} km)`,
        from: `${orig.station_code} - ${orig.station_name}`,
        to: `${dest.station_code} - ${dest.station_name}`,
      },
    ];
    if (mid) {
      chips.push({
        label: `Midpoint: ${orig.station_code} → ${mid.station_code} (${mid.distance_km} km)`,
        from: `${orig.station_code} - ${orig.station_name}`,
        to: `${mid.station_code} - ${mid.station_name}`,
      });
    }
    wrap.innerHTML = `<span class="chip-label">Quick Route:</span>` +
      chips
        .map(
          (c, i) => `<button type="button" class="chip-btn" data-chip-idx="${i}">${esc(c.label)}</button>`
        )
        .join("");

    $$("[data-chip-idx]", wrap).forEach((btn) => {
      btn.addEventListener("click", () => {
        const picked = chips[Number(btn.dataset.chipIdx)];
        $("#fareFrom").value = picked.from;
        $("#fareTo").value = picked.to;
      });
    });
  }

  /* ------------------------------------------------------------------
   * TOOL 1: Fare Calculator
   * ------------------------------------------------------------------ */
  function bindTrainInputHydration(inputEl, prefix) {
    let timer = null;
    const trigger = () => {
      const no = extractTrainNumber(inputEl.value);
      if (/^\d{5}$/.test(no)) {
        if (state.hydratedTrainNo[prefix] !== no) {
          hydrateTrainSelection(no, prefix);
        }
      } else if (state.hydratedTrainNo[prefix]) {
        state.routeStops[prefix] = null;
        state.hydratedTrainNo[prefix] = "";
        $(`#${prefix}From`).placeholder = "Origin code (e.g. HWH)";
        $(`#${prefix}To`).placeholder = "Destination code (e.g. NDLS)";
        if (prefix === "fare") $("#fareRouteChips").innerHTML = "";
      }
    };
    inputEl.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(trigger, 140);
    });
    inputEl.addEventListener("change", trigger);
  }

  function handleFromStopPicked(prefix, pickedItem) {
    const route = state.routeStops[prefix];
    if (!Array.isArray(route) || !route.length) return;
    const toEl = $(`#${prefix}To`);
    const fromCode = pickedItem.badge;
    const fromIdx = route.findIndex((s) => s.station_code === fromCode);
    const toCode = extractStationCode(toEl.value);
    const toIdx = route.findIndex((s) => s.station_code === toCode);
    if (fromIdx >= 0 && (toIdx <= fromIdx || toIdx < 0)) {
      const nextStop = route[route.length - 1];
      if (nextStop && route.length - 1 > fromIdx) {
        toEl.value = `${nextStop.station_code} - ${nextStop.station_name}`;
      }
    }
  }

  function initFareTool() {
    attachAutocomplete($("#fareTrain"), $("#fareTrainMenu"), "train", (item) => {
      hydrateTrainSelection(item.raw.n, "fare");
    });
    bindTrainInputHydration($("#fareTrain"), "fare");
    attachAutocomplete(
      $("#fareFrom"),
      $("#fareFromMenu"),
      "station",
      (item) => handleFromStopPicked("fare", item),
      { routePrefix: "fare", role: "from", chevronBtn: $("#fareFromChevron") }
    );
    attachAutocomplete(
      $("#fareTo"),
      $("#fareToMenu"),
      "station",
      null,
      { routePrefix: "fare", role: "to", chevronBtn: $("#fareToChevron") }
    );

    $("#fareSwapBtn").addEventListener("click", () => {
      Anim.animateSwapButton($("#fareSwapBtn"));
      const a = $("#fareFrom").value;
      $("#fareFrom").value = $("#fareTo").value;
      $("#fareTo").value = a;
    });

    $("#farePMode").addEventListener("change", () => syncFarePaymentMethods(true));
    $("#farePayMethod").addEventListener("change", () => syncFareGateways(true));
    syncFarePaymentMethods(false);

    $("#fareInspectTrainBtn").addEventListener("click", () => {
      const no = extractTrainNumber($("#fareTrain").value);
      if (!/^\d{5}$/.test(no)) {
        Anim.showToast("Enter a 5-digit train number first.", "warn");
        return;
      }
      openTrainDrawer(no);
    });

    $("#fareForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const btn = $("#fareSubmitBtn");
      const out = $("#fareResult");
      setButtonLoading(btn, true, "Calculating…");
      renderSkeleton(out, 4);
      try {
        const data = await apiGet("/api/fare", {
          train: extractTrainNumber($("#fareTrain").value),
          from: extractStationCode($("#fareFrom").value),
          to: extractStationCode($("#fareTo").value),
          class: $("#fareClass").value,
          quota: $("#fareQuota").value,
          date: $("#fareDate").value,
          peak_season: $("#farePeak").value,
          adults: $("#fareAdults").value,
          children: $("#fareChildren").value,
          payment_method: $("#farePayMethod").value,
          gateway: $("#fareGateway").value,
          pmode: $("#farePMode").value,
        });
        renderFareResult(data);
      } catch (err) {
        renderError(out, err.message);
      } finally {
        setButtonLoading(btn, false);
      }
    });
  }

  function fareQuotaFromSeat(quota) {
    const q = String(quota || "GN").trim().toUpperCase();
    if (q === "TQ" || q === "TATKAL") return "TATKAL";
    if (q === "PREMIUM_TATKAL" || q === "PT") return "PREMIUM_TATKAL";
    return "GN";
  }

  function renderPeakLeanTable(pl) {
    const rows = (pl && pl.classes ? pl.classes : []).filter((row) => row.has_peak_lean);
    if (!rows.length) return "";
    return `
      <div class="table-scroll" style="margin-bottom:14px;">
        <table class="breakdown-table">
          <thead>
            <tr>
              <th>Class</th>
              <th>Fare table</th>
              <th class="num-col">Peak @ ${esc(pl.sample_distance_km)} km</th>
              <th class="num-col">Lean @ ${esc(pl.sample_distance_km)} km</th>
            </tr>
          </thead>
          <tbody>
            ${rows
              .map(
                (row) => `<tr>
                  <td><strong>${esc(row.class)}</strong></td>
                  <td>${esc(row.fare_table || "")}</td>
                  <td class="num-col">${fmtINR(row.peak_fare)}</td>
                  <td class="num-col">${fmtINR(row.lean_fare)}</td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
  }

  function renderFareResult(d) {
    const out = $("#fareResult");
    const total = Number(d.total || 0);
    const baseTotal = Number(d.base_total ?? d.base_fare ?? 0);
    const tatkalTotal = Number(d.tatkal_total ?? d.tatkal_charge ?? 0);
    const surchargeTotal = Number(d.superfast_total ?? d.superfast_surcharge ?? 0) + Number(d.reservation_total ?? d.reservation_fee ?? 0);
    const gstTotal = Number(d.gst_on_fare_total ?? d.gst_on_fare ?? 0);
    const convPgTotal =
      Number(d.convenience_fee || 0) +
      Number(d.convenience_fee_gst || 0) +
      Number(d.payment_gateway_charge || 0) +
      Number(d.payment_gateway_gst || 0);

    const sumBar = Math.max(1, baseTotal + tatkalTotal + surchargeTotal + gstTotal + convPgTotal);
    const pct = (v) => ((v / sumBar) * 100).toFixed(2);

    const rows = [
      ["Base Fare", `${d.num_adults} Adult${d.num_adults > 1 ? "s" : ""}${d.num_children ? ` + ${d.num_children} Child` : ""}`, fmtINR(baseTotal)],
      ["Tatkal / Premium Tatkal", d.quota, fmtINR(tatkalTotal)],
      ["Superfast Surcharge", d.category, fmtINR(d.superfast_total ?? d.superfast_surcharge)],
      ["Reservation Fee", `Class ${d.class}`, fmtINR(d.reservation_total ?? d.reservation_fee)],
      ["GST on Railway Fare (5%)", d.gst_on_fare > 0 ? "AC / Executive" : "Exempt / Non-AC", fmtINR(gstTotal, 2)],
      ["Rounding Adjustment", "Nearest ₹5 rule", fmtINR(d.rounding_adjustment, 2)],
      ["IRCTC Convenience Fee + 18% GST", `Gateway: ${d.gateway}`, fmtINR((d.convenience_fee || 0) + (d.convenience_fee_gst || 0), 2)],
      ["Payment Gateway + 18% GST", d.gateway, fmtINR((d.payment_gateway_charge || 0) + (d.payment_gateway_gst || 0), 2)],
    ];

    const peakBanner = d.has_peak_lean
      ? `<div class="alert-box alert-info" style="margin-bottom:14px;">
          ${Icons.get("info")}
          <div>
            Dynamic Peak/Lean pricing applies to <strong>${esc(d.fare_table)}</strong>.
            ${d.lean_base_fare ? `Lean Base Fare: <strong>${fmtINR(d.lean_base_fare)}</strong> vs Current Base: <strong>${fmtINR(d.base_fare)}</strong>.` : ""}
          </div>
        </div>`
      : "";
    const peakTable = renderPeakLeanTable(d.peak_lean);

    out.innerHTML = `
      <div class="boarding-card">
        <div class="boarding-head">
          <div class="boarding-train">
            <div class="boarding-title">
              <span class="train-no-pill">${esc(d.train_number)}</span>
              <span>${esc(d.train_name)}</span>
            </div>
            <div class="meta-badges">
              <span class="meta-pill">${esc(d.from_station)} → ${esc(d.to_station)}</span>
              <span class="meta-pill">${esc(d.distance_km)} km (Chargeable: ${esc(d.chargeable_distance_km)} km)</span>
              <span class="meta-pill">Class ${esc(d.class)} · ${esc(d.quota)}</span>
              ${d.fare_table ? `<span class="meta-pill">${esc(d.fare_table)}</span>` : ""}
            </div>
          </div>
          <div class="hero-amount">
            <div class="hero-amount-label">Grand Total Payable</div>
            <div class="hero-amount-val" id="fareHeroTotal">${fmtINR(total, 2)}</div>
          </div>
        </div>

        <div class="boarding-body">
          ${peakBanner}
          ${peakTable}
          <div class="kpi-grid">
            <div class="kpi-box"><div class="kpi-label">Base Fare / Adult</div><div class="kpi-value">${fmtINR(d.base_fare)}</div></div>
            <div class="kpi-box"><div class="kpi-label">Taxes &amp; Surcharges</div><div class="kpi-value">${fmtINR(surchargeTotal + gstTotal, 2)}</div></div>
            <div class="kpi-box"><div class="kpi-label">IRCTC + PG Fees</div><div class="kpi-value">${fmtINR(convPgTotal, 2)}</div></div>
            <div class="kpi-box"><div class="kpi-label">Distance Slab</div><div class="kpi-value">${esc(d.chargeable_distance_km)} km</div></div>
          </div>

          <div class="stacked-bar" title="Fare Composition">
            <div class="stacked-seg seg-base" style="width:${pct(baseTotal)}%"></div>
            <div class="stacked-seg seg-tatkal" style="width:${pct(tatkalTotal)}%"></div>
            <div class="stacked-seg seg-surcharge" style="width:${pct(surchargeTotal)}%"></div>
            <div class="stacked-seg seg-gst" style="width:${pct(gstTotal)}%"></div>
            <div class="stacked-seg seg-pg" style="width:${pct(convPgTotal)}%"></div>
          </div>

          <div class="table-scroll">
            <table class="breakdown-table">
              <thead>
                <tr><th>Component</th><th>Rule / Detail</th><th class="num-col">Amount</th></tr>
              </thead>
              <tbody>
                ${rows.map(([k, v, amt]) => `<tr><td><strong>${esc(k)}</strong></td><td>${esc(v)}</td><td class="num-col">${esc(amt)}</td></tr>`).join("")}
              </tbody>
            </table>
          </div>

          <div class="chip-row" style="margin-top:14px;">
            <button type="button" class="btn btn-ghost btn-sm" id="jumpFareToRefund">${Icons.get("refund")} Simulate Refund</button>
            <button type="button" class="btn btn-ghost btn-sm" id="jumpFareToLive">${Icons.get("live")} Live Status</button>
            <button type="button" class="btn btn-ghost btn-sm" id="jumpFareToTimetable">${Icons.get("route")} Full Timetable</button>
          </div>
        </div>
      </div>`;

    Anim.animateNumber($("#fareHeroTotal"), state.farePrevTotal, total, {
      prefix: "₹",
      decimals: Number.isInteger(total) ? 0 : 2,
    });
    state.farePrevTotal = total;
    Anim.animateListStagger(out, ".kpi-box, tbody tr", 28);

    $("#jumpFareToRefund").addEventListener("click", () => {
      $("#refundTrain").value = `${d.train_number} - ${d.train_name}`;
      $("#refundFrom").value = d.from_station;
      $("#refundTo").value = d.to_station;
      hydrateTrainSelection(d.train_number, "refund", { preserveStations: true });
      $("#refundClass").value = d.class;
      $("#refundQuota").value = d.quota;
      $("#refundPax").value = String(d.num_adults || 1);
      setRefundMode("ticket");
      switchTool("refund");
      $("#refundForm").requestSubmit();
    });
    $("#jumpFareToLive").addEventListener("click", () => {
      $("#liveTrain").value = `${d.train_number} - ${d.train_name}`;
      switchTool("live");
      $("#liveForm").requestSubmit();
    });
    $("#jumpFareToTimetable").addEventListener("click", () => openTrainDrawer(d.train_number));
  }

  /* ------------------------------------------------------------------
   * TOOL 2: Refund Calculator
   * ------------------------------------------------------------------ */
  function setRefundMode(mode) {
    state.refundMode = mode;
    $$("[data-refund-mode]").forEach((b) => b.classList.toggle("active", b.dataset.refundMode === mode));
    $("#refundTicketFields").style.display = mode === "ticket" ? "grid" : "none";
    $("#refundManualFields").style.display = mode === "manual" ? "grid" : "none";
  }

  function initRefundTool() {
    attachAutocomplete($("#refundTrain"), $("#refundTrainMenu"), "train", (item) => {
      hydrateTrainSelection(item.raw.n, "refund");
    });
    bindTrainInputHydration($("#refundTrain"), "refund");
    attachAutocomplete(
      $("#refundFrom"),
      $("#refundFromMenu"),
      "station",
      (item) => handleFromStopPicked("refund", item),
      { routePrefix: "refund", role: "from", chevronBtn: $("#refundFromChevron") }
    );
    attachAutocomplete(
      $("#refundTo"),
      $("#refundToMenu"),
      "station",
      null,
      { routePrefix: "refund", role: "to", chevronBtn: $("#refundToChevron") }
    );

    $("#refundSwapBtn").addEventListener("click", () => {
      Anim.animateSwapButton($("#refundSwapBtn"));
      const a = $("#refundFrom").value;
      $("#refundFrom").value = $("#refundTo").value;
      $("#refundTo").value = a;
    });

    $$("[data-refund-mode]").forEach((btn) => {
      btn.addEventListener("click", () => setRefundMode(btn.dataset.refundMode));
    });

    $$("[data-hours]", $("#refundHourPresets")).forEach((btn) => {
      btn.addEventListener("click", () => {
        $("#refundHours").value = btn.dataset.hours;
      });
    });

    $("#refundForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const btn = $("#refundSubmitBtn");
      const out = $("#refundResult");
      setButtonLoading(btn, true, "Calculating…");
      renderSkeleton(out, 3);
      try {
        const params =
          state.refundMode === "manual"
            ? {
                base_fare: $("#refundBaseFare").value,
                class: $("#refundClass").value,
                quota: $("#refundQuota").value,
                status: $("#refundStatus").value,
                hours: $("#refundHours").value,
                pax: $("#refundPax").value,
              }
            : {
                train: extractTrainNumber($("#refundTrain").value),
                from: extractStationCode($("#refundFrom").value),
                to: extractStationCode($("#refundTo").value),
                class: $("#refundClass").value,
                quota: $("#refundQuota").value,
                status: $("#refundStatus").value,
                hours: $("#refundHours").value,
                pax: $("#refundPax").value,
              };
        const data = await apiGet("/api/refund", params);
        renderRefundResult(data);
      } catch (err) {
        renderError(out, err.message);
      } finally {
        setButtonLoading(btn, false);
      }
    });
  }

  function renderRefundResult(d) {
    const out = $("#refundResult");
    const netTotal = Number(d.net_refund_total || 0);
    const totalPaid = Number(d.total_paid || 0);
    const recoveryPct = totalPaid > 0 ? Math.round((netTotal / totalPaid) * 100) : 0;

    const forfeitedRows = d.forfeited_components
      ? Object.entries(d.forfeited_components)
          .map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num-col">${fmtINR(v)}</td></tr>`)
          .join("")
      : "";

    out.innerHTML = `
      <div class="boarding-card">
        <div class="boarding-head">
          <div class="boarding-train">
            <div class="boarding-title">
              ${d.train_number ? `<span class="train-no-pill">${esc(d.train_number)}</span><span>${esc(d.train_name)}</span>` : `<span>Quick Base Fare Refund</span>`}
            </div>
            <div class="meta-badges">
              ${d.from_station ? `<span class="meta-pill">${esc(d.from_station)} → ${esc(d.to_station)}</span>` : ""}
              <span class="meta-pill">Class ${esc(d.class)} · ${esc(d.quota)}</span>
              <span class="meta-pill">${esc(String(d.status).toUpperCase())}</span>
              <span class="meta-pill">${esc(d.cancellation_hours)}h before departure</span>
              <span class="meta-pill">${esc(d.num_passengers)} Pax</span>
            </div>
          </div>
          <div class="hero-amount">
            <div class="hero-amount-label">Net Refund (${recoveryPct}% Recovered)</div>
            <div class="hero-amount-val" id="refundHeroTotal">${fmtINR(netTotal, 2)}</div>
          </div>
        </div>

        <div class="boarding-body">
          ${d.note ? `<div class="alert-box alert-info">${Icons.get("info")}<div>${esc(d.note)}</div></div>` : ""}
          ${pax.length
            ? `<div class="table-scroll">
                <table class="data-table">
                  <thead>
                    <tr>
                      <th>Passenger</th>
                      <th>Booking Status</th>
                      <th>Current Status</th>
                      <th>Coach</th>
                      <th>Berth</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${pax
                      .map(
                        (p) => `
                          <tr>
                            <td><strong>Pax ${esc(p.number)}</strong></td>
                            <td>${esc(p.booking_status || "-")}</td>
                            <td><span class="status-badge ${statusClass(p.current_status || p.kind)}">${esc(p.current_status || "-")}</span></td>
                            <td><span style="font-family:var(--font-mono);font-weight:700;">${esc(p.coach || "-")}</span></td>
                            <td><span style="font-family:var(--font-mono);font-weight:700;">${esc(p.berth || "-")}</span></td>
                          </tr>`
                      )
                      .join("")}
                  </tbody>
                </table>
              </div>`
            : `<div class="alert-box alert-info">${Icons.get("info")}<div>Statuses: ${esc((d.statuses || []).join(", ") || "N/A")}</div></div>`}

          <div class="chip-row" style="margin-top:14px;">
            <button type="button" class="btn btn-ghost btn-sm" id="pnrJumpFare">${Icons.get("fare")} Exact Fare</button>
            <button type="button" class="btn btn-ghost btn-sm" id="pnrJumpRefund">${Icons.get("refund")} Refund Estimate</button>
            <button type="button" class="btn btn-ghost btn-sm" id="pnrJumpLive">${Icons.get("live")} Track Live Train</button>
          </div>
        </div>
      </div>`;

    Anim.animateListStagger(out, "tbody tr", 28);

    const trainNo = extractTrainNumber(d.train_number || "");
    const fromCode = extractStationCode(d.source_station || "");
    const toCode = extractStationCode(d.destination_station || "");
    const clsCode = String(d.travel_class || "3A").trim().toUpperCase();
    const quotaCode = String(d.quota || "GN").trim().toUpperCase().includes("TQ") ? "TATKAL" : "GN";

    const ttBtn = $("#pnrOpenTimetable");
    if (ttBtn) ttBtn.addEventListener("click", () => openTrainDrawer(trainNo));

    $("#pnrJumpFare").addEventListener("click", () => {
      if (trainNo) $("#fareTrain").value = trainNo;
      if (fromCode) $("#fareFrom").value = fromCode;
      if (toCode) $("#fareTo").value = toCode;
      if (trainNo) hydrateTrainSelection(trainNo, "fare", { preserveStations: true });
      $("#fareClass").value = clsCode;
      $("#fareQuota").value = quotaCode;
      $("#fareAdults").value = String(Math.max(1, pax.length));
      switchTool("fare");
      $("#fareForm").requestSubmit();
    });

    $("#pnrJumpRefund").addEventListener("click", () => {
      if (trainNo) $("#refundTrain").value = trainNo;
      if (fromCode) $("#refundFrom").value = fromCode;
      if (toCode) $("#refundTo").value = toCode;
      if (trainNo) hydrateTrainSelection(trainNo, "refund", { preserveStations: true });
      $("#refundClass").value = clsCode;
      $("#refundQuota").value = quotaCode;
      $("#refundPax").value = String(Math.max(1, pax.length));
      const firstKind = String(pax[0]?.kind || "").toUpperCase();
      $("#refundStatus").value = firstKind.includes("WL") ? "waitlisted" : firstKind.includes("RAC") ? "rac" : "confirmed";
      setRefundMode("ticket");
      switchTool("refund");
      $("#refundForm").requestSubmit();
    });

    $("#pnrJumpLive").addEventListener("click", () => {
      if (trainNo) $("#liveTrain").value = trainNo;
      switchTool("live");
      if (trainNo) $("#liveForm").requestSubmit();
    });
  }

  /* ------------------------------------------------------------------
   * TOOL 3: Live Train Status
   * ------------------------------------------------------------------ */
  function initLiveTool() {
    attachAutocomplete($("#liveTrain"), $("#liveTrainMenu"), "train");

    $("#liveForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const btn = $("#liveSubmitBtn");
      const out = $("#liveResult");
      setButtonLoading(btn, true, "Tracking…");
      renderSkeleton(out, 5);
      try {
        const data = await apiGet("/api/live", {
          train: extractTrainNumber($("#liveTrain").value),
          start_day: $("#liveStartDay").value,
        });
        renderLiveResult(data);
      } catch (err) {
        renderError(out, err.message);
      } finally {
        setButtonLoading(btn, false);
      }
    });
  }

  function renderLiveResult(d) {
    const out = $("#liveResult");
    const stations = d.stations || [];
    const statusMap = {
      running: { label: "Running", cls: "badge-cnf" },
      yet_to_start: { label: "Yet to Start", cls: "badge-info" },
      reached_destination: { label: "Arrived at Destination", cls: "badge-cnf" },
      cancelled: { label: "Cancelled", cls: "badge-wl" },
      terminated: { label: "Short Terminated", cls: "badge-rac" },
    };
    const st = statusMap[d.train_status] || { label: d.train_status || "Live", cls: "badge-info" };

    const curIdx = stations.findIndex(
      (s) => s.station_code && d.current_station_code && s.station_code === d.current_station_code
    );

    out.innerHTML = `
      <div class="boarding-card">
        <div class="boarding-head">
          <div class="boarding-train">
            <div class="boarding-title">
              <span class="train-no-pill">${esc(d.train_number)}</span>
              <span>${esc(d.train_name)}</span>
              <span class="status-badge ${st.cls}">${esc(st.label)}</span>
            </div>
            <div class="meta-badges">
              ${d.route ? `<span class="meta-pill">${esc(d.route)}</span>` : ""}
              ${d.date ? `<span class="meta-pill">Start Date: ${esc(d.date)}</span>` : ""}
              ${d.current_station_code ? `<span class="meta-pill">Current: ${esc(d.current_station_code)}</span>` : ""}
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button type="button" class="btn btn-ghost btn-sm" id="liveViewTimetable">${Icons.get("route")} Full Timetable</button>
          </div>
        </div>

        <div class="boarding-body">
          <div class="timeline" id="liveTimeline">
            ${stations
              .map((s, idx) => {
                const isCur = idx === curIdx || s.status === "current";
                const isPassed = curIdx >= 0 ? idx < curIdx : s.status === "passed";
                const delay = s.delay_departure || s.delay_arrival || "On Time";
                const delayBadge = String(delay).toLowerCase().includes("late") || /\d+\s*m/i.test(String(delay))
                  ? "badge-wl"
                  : "badge-cnf";
                return `
                  <div class="tl-stop ${isCur ? "current" : isPassed ? "passed" : ""}">
                    <span class="tl-dot ${isCur ? "live-pin-dot" : ""}"></span>
                    <div>
                      <button type="button" class="clickable-link" data-open-station="${esc(s.station_code)}">${esc(s.station_code)}</button>
                      <strong> ${esc(s.station_name)}</strong>
                      <div style="font-size:11.5px;color:var(--text-muted);">Day ${esc(s.day || "-")} · ${esc(s.distance_km ?? 0)} km · PF ${esc(s.platform || "-")}</div>
                    </div>
                    <div>
                      <div class="kpi-label">Arrival</div>
                      <div><strong>${esc(s.actual_arrival || s.scheduled_arrival || "-")}</strong></div>
                      ${s.scheduled_arrival && s.actual_arrival && s.scheduled_arrival !== s.actual_arrival ? `<div style="font-size:11px;color:var(--text-muted);">Sch: ${esc(s.scheduled_arrival)}</div>` : ""}
                    </div>
                    <div>
                      <div class="kpi-label">Departure</div>
                      <div><strong>${esc(s.actual_departure || s.scheduled_departure || "-")}</strong></div>
                      ${s.scheduled_departure && s.actual_departure && s.scheduled_departure !== s.actual_departure ? `<div style="font-size:11px;color:var(--text-muted);">Sch: ${esc(s.scheduled_departure)}</div>` : ""}
                    </div>
                    <div>
                      <span class="status-badge ${delayBadge}">${esc(delay)}</span>
                    </div>
                  </div>`;
              })
              .join("")}
          </div>
        </div>
      </div>`;

    const pin = $(".live-pin-dot", out);
    if (pin) Anim.animateRouteTrainPin(pin);
    Anim.animateListStagger(out, ".tl-stop", 24, 16);

    $$("[data-open-station]", out).forEach((el) => {
      el.addEventListener("click", () => openStationDrawer(el.dataset.openStation));
    });
    $("#liveViewTimetable").addEventListener("click", () => openTrainDrawer(d.train_number));
  }

  /* ------------------------------------------------------------------
   * TOOL 4: Live Station Board (Live Trains / Timetable Toggle)
   * ------------------------------------------------------------------ */
  function setStationMode(mode) {
    state.stationMode = mode === "timetable" ? "timetable" : "live";
    $$("[data-station-mode]").forEach((b) =>
      b.classList.toggle("active", b.dataset.stationMode === state.stationMode)
    );
    const winField = $("#stationLiveWindowField");
    if (winField) {
      winField.style.display = state.stationMode === "live" ? "" : "none";
    }
    const submitBtn = $("#stationLiveSubmitBtn");
    if (submitBtn) {
      submitBtn.dataset.origHtml = `${Icons.get(state.stationMode === "live" ? "station" : "catalog")} ${state.stationMode === "live" ? "Fetch Board" : "Load Timetable"}`;
      submitBtn.innerHTML = submitBtn.dataset.origHtml;
    }

    const code = extractStationCode($("#stationLiveCode").value);
    if (!code) return;
    if (state.stationMode === "live" && state.lastStationLiveData?.station_code === code) {
      renderStationLiveTable(state.lastStationLiveData, false);
    } else if (state.stationMode === "timetable" && state.lastStationTimetableData?.code === code) {
      renderStationTimetableTable(state.lastStationTimetableData, false);
    } else {
      $("#stationLiveForm").requestSubmit();
    }
  }

  function initStationLiveTool() {
    attachAutocomplete($("#stationLiveCode"), $("#stationLiveMenu"), "station");

    $$("[data-station-mode]").forEach((btn) => {
      btn.addEventListener("click", () => setStationMode(btn.dataset.stationMode));
    });

    $("#stationLiveFilter").addEventListener("input", () => {
      if (state.stationMode === "timetable") {
        if (state.lastStationTimetableData) renderStationTimetableTable(state.lastStationTimetableData, false);
      } else if (state.lastStationLiveData) {
        renderStationLiveTable(state.lastStationLiveData, false);
      }
    });

    $("#stationLiveForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const btn = $("#stationLiveSubmitBtn");
      const out = $("#stationLiveResult");
      const code = extractStationCode($("#stationLiveCode").value);
      if (!code) {
        renderError(out, "Enter a valid station code or pick one from suggestions.");
        return;
      }
      setButtonLoading(btn, true, state.stationMode === "live" ? "Fetching…" : "Loading…");
      renderSkeleton(out, 5);
      try {
        if (state.stationMode === "timetable") {
          const cachedLive = state.lastStationLiveData;
          if (cachedLive && cachedLive.station_code === code && Array.isArray(cachedLive.daily_schedule) && cachedLive.daily_schedule.length) {
            const stnInfo = state.stationsByCode.get(code) || {};
            const synthesized = {
              ...stnInfo,
              code,
              name: cachedLive.station_name || stnInfo.name || code,
              schedule_source: "railradar",
              trains: cachedLive.daily_schedule,
            };
            state.lastStationTimetableData = synthesized;
            renderStationTimetableTable(synthesized, true);
          } else {
            const data = await apiGet("/api/station", { code, live_schedule: 1 });
            state.lastStationTimetableData = data;
            renderStationTimetableTable(data, true);
          }
        } else {
          const data = await apiGet("/api/station-live", {
            station: code,
            window: $("#stationLiveWindow").value,
          });
          state.lastStationLiveData = data;
          renderStationLiveTable(data, true);
        }
      } catch (err) {
        renderError(out, err.message);
      } finally {
        setButtonLoading(btn, false);
      }
    });
  }

  function formatStationStatus(t) {
    const delayMin = Number(t.delay_arrival_min || t.delay_departure_min || 0);
    const atStn = t.live_type === "at-station";
    if (t.status === "cancelled") {
      return { text: "Cancelled", cls: "badge-wl" };
    }
    if (t.status === "late" || delayMin > 0) {
      const txt = delayMin > 0 ? `Late +${delayMin}m` : "Late";
      return { text: atStn ? `At Station · ${txt}` : txt, cls: "badge-wl" };
    }
    if (atStn) {
      return { text: "At Station", cls: "badge-cnf" };
    }
    if (t.status === "scheduled") {
      return { text: "Scheduled (TT)", cls: "badge-info" };
    }
    if (t.scheduled_arrival === "SRC" || t.status === "departed") {
      return { text: "Starts · On Time", cls: "badge-info" };
    }
    if (t.scheduled_departure === "DSTN" || t.status === "arrived") {
      return { text: "Terminates · On Time", cls: "badge-cnf" };
    }
    if (t.status === "on_time") {
      return { text: "On Time", cls: "badge-cnf" };
    }
    return { text: t.status || "Scheduled", cls: "badge-info" };
  }

  function parseLiveDelayMinutes(delayStr) {
    if (!delayStr) return 0;
    const s = String(delayStr);
    if (/on\s*time/i.test(s)) return 0;
    const hm = s.match(/(\d+)\s*h[^\d]*(\d+)\s*m/i);
    if (hm) return Number(hm[1]) * 60 + Number(hm[2]);
    const hOnly = s.match(/(\d+)\s*h/i);
    const mOnly = s.match(/(\d+)\s*m/i);
    if (hOnly || mOnly) return (hOnly ? Number(hOnly[1]) * 60 : 0) + (mOnly ? Number(mOnly[1]) : 0);
    return 0;
  }

  async function syncSingleTrainEtaAtStation(trainRow, stationCode) {
    const startDay = Number(trainRow.suggested_start_day ?? 0);
    let data = await apiGet("/api/live", { train: trainRow.train_number, start_day: startDay });
    let stop = (data.stations || []).find((s) => s.station_code === stationCode);
    if ((!stop || data.train_status === "yet_to_start") && startDay > 0) {
      const alt = await apiGet("/api/live", { train: trainRow.train_number, start_day: 0 }).catch(() => null);
      if (alt && Array.isArray(alt.stations)) {
        const altStop = alt.stations.find((s) => s.station_code === stationCode);
        if (altStop && alt.train_status !== "yet_to_start") {
          data = alt;
          stop = altStop;
        }
      }
    }
    if (!stop) return false;
    const delayArr = parseLiveDelayMinutes(stop.delay_arrival);
    const delayDep = parseLiveDelayMinutes(stop.delay_departure);
    const maxDelay = Math.max(delayArr, delayDep);

    trainRow.source = "live_ry";
    if (stop.platform) trainRow.platform = stop.platform;
    trainRow.actual_arrival = stop.actual_arrival || "";
    trainRow.actual_departure = stop.actual_departure || "";
    trainRow.delay_arrival_min = delayArr;
    trainRow.delay_departure_min = delayDep;
    if (data.train_status === "cancelled") {
      trainRow.status = "cancelled";
    } else if (maxDelay > 0) {
      trainRow.status = "late";
    } else {
      trainRow.status = "on_time";
    }
    return true;
  }

  function formatIstHeaderTime(rawDate) {
    if (!rawDate) return "";
    const dt = new Date(rawDate);
    if (Number.isNaN(dt.getTime())) return rawDate;
    return dt.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Kolkata" }) + " IST";
  }

  function renderStationLiveTable(d, animateRows = true) {
    const out = $("#stationLiveResult");
    const stnLocal = state.stationsByCode.get(d.station_code);
    const q = $("#stationLiveFilter").value.trim().toUpperCase();
    const allTrains = d.trains || [];
    const trains = allTrains.filter((t) => {
      if (!q) return true;
      return (
        String(t.train_number).includes(q) ||
        String(t.train_name).toUpperCase().includes(q) ||
        String(t.origin).toUpperCase().includes(q) ||
        String(t.destination).toUpperCase().includes(q)
      );
    });

    const fetchedIst = formatIstHeaderTime(d.fetch_time);
    const liveCount = allTrains.filter((t) => t.source === "railradar" || t.source === "live" || t.source === "live_ry").length;
    const ttCount = allTrains.filter((t) => t.source === "timetable").length;

    out.innerHTML = `
      <div class="boarding-card">
        <div class="boarding-head">
          <div class="boarding-train">
            <div class="boarding-title">
              <span class="train-no-pill">${esc(d.station_code)}</span>
              <span>${esc(d.station_name || stnLocal?.name || d.station_code)}</span>
            </div>
            <div class="meta-badges">
              <span class="meta-pill">Next ${esc(d.window_hours)}h · ${trains.length} Trains</span>
              ${ttCount > 0 ? `<span class="meta-pill">${liveCount} Live · ${ttCount} Scheduled</span>` : `<span class="meta-pill">RailRadar Live</span>`}
              ${fetchedIst ? `<span class="meta-pill">Updated ${esc(fetchedIst)}</span>` : ""}
              ${stnLocal?.zone ? `<span class="meta-pill">Zone: ${esc(stnLocal.zone)}</span>` : ""}
              ${stnLocal?.division ? `<span class="meta-pill">Div: ${esc(stnLocal.division)}</span>` : ""}
              ${stnLocal?.state ? `<span class="meta-pill">${esc(stnLocal.state)}</span>` : ""}
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            ${ttCount > 0 ? `<button type="button" class="btn btn-primary btn-sm" id="stnSyncAllBtn">${Icons.get("live")} Sync Live Delays (${ttCount})</button>` : ""}
            <button type="button" class="btn btn-ghost btn-sm" id="stnLiveRefresh">${Icons.get("refresh")} Refresh</button>
            <button type="button" class="btn btn-ghost btn-sm" id="stnLiveOpenTimetable">${Icons.get("catalog")} Switch to Timetable</button>
          </div>
        </div>

        <div class="boarding-body">
          ${d.notice ? `<div class="alert-box alert-info" style="margin-bottom:12px;">${Icons.get("info")}<div>${esc(d.notice)}</div></div>` : ""}
          ${trains.length === 0
            ? `<div class="empty-state">
                <h3>${q ? `No trains match "${esc(q)}"` : `No trains found at ${esc(d.station_code)} in the next ${esc(d.window_hours)} hours`}</h3>
                <p>${q ? "Clear the filter box to see all fetched trains." : "Try increasing the Time Window to 12 hours or click All Passing Trains above."}</p>
              </div>`
            : `<div class="table-scroll">
                <table class="data-table">
                  <thead>
                    <tr>
                      <th>Train</th>
                      <th>Route</th>
                      <th>Arr</th>
                      <th>Dep</th>
                      <th>Platform</th>
                      <th>Status</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${trains
                      .map((t) => {
                        const st = formatStationStatus(t);
                        const pfLabel = t.platform ? String(t.platform).replace(/^PF\s*/i, "PF ") : "PF -";
                        const isTimetable = t.source === "timetable";

                        const srcTag = isTimetable
                          ? "Timetable"
                          : t.source === "live_ry"
                          ? "Live · RailYatri"
                          : t.source === "railradar"
                          ? "Live · RailRadar"
                          : "Live";
                        const arrDisplay = t.actual_arrival || t.scheduled_arrival || "-";
                        const depDisplay = t.actual_departure || t.scheduled_departure || "-";
                        return `
                          <tr>
                            <td>
                              <button type="button" class="clickable-link" data-open-train="${esc(t.train_number)}">${esc(t.train_number)}</button>
                              <div style="font-weight:700;">${esc(t.train_name)}</div>
                              <div style="font-size:11px;color:var(--text-muted);">${esc([t.category, srcTag].filter(Boolean).join(" · "))}</div>
                            </td>
                            <td>${esc(t.origin)} → ${esc(t.destination)}</td>
                            <td>
                              <strong>${esc(arrDisplay)}</strong>
                              ${t.actual_arrival && t.scheduled_arrival && t.actual_arrival !== t.scheduled_arrival ? `<div style="font-size:11px;color:var(--text-muted);">Sch: ${esc(t.scheduled_arrival)}</div>` : ""}
                            </td>
                            <td>
                              <strong>${esc(depDisplay)}</strong>
                              ${t.actual_departure && t.scheduled_departure && t.actual_departure !== t.scheduled_departure ? `<div style="font-size:11px;color:var(--text-muted);">Sch: ${esc(t.scheduled_departure)}</div>` : ""}
                            </td>
                            <td><span class="status-badge badge-info">${esc(pfLabel)}</span></td>
                            <td><span class="status-badge ${st.cls}">${esc(st.text)}</span></td>
                            <td>
                              <div style="display:flex;gap:5px;flex-wrap:wrap;">
                                ${isTimetable ? `<button type="button" class="btn btn-ghost btn-sm" data-sync-eta="${esc(t.train_number)}">Sync ETA</button>` : ""}
                                <button type="button" class="btn btn-ghost btn-sm" data-track-train="${esc(t.train_number)}">Live</button>
                              </div>
                            </td>
                          </tr>`;
                      })
                      .join("")}
                  </tbody>
                </table>
              </div>`}
        </div>
      </div>`;

    if (animateRows) {
      Anim.animateListStagger(out, "tbody tr", 20, 20);
    }
    $("#stnLiveRefresh").addEventListener("click", () => $("#stationLiveForm").requestSubmit());
    $("#stnLiveOpenTimetable").addEventListener("click", () => setStationMode("timetable"));
    const syncAllBtn = $("#stnSyncAllBtn");
    if (syncAllBtn) {
      syncAllBtn.addEventListener("click", async () => {
        const targets = allTrains.filter((t) => t.source === "timetable").slice(0, 10);
        if (!targets.length) return;
        setButtonLoading(syncAllBtn, true, `Syncing ${targets.length}…`);
        let updated = 0;
        for (const row of targets) {
          try {
            if (await syncSingleTrainEtaAtStation(row, d.station_code)) updated += 1;
          } catch {
            // keep timetable row if train not running today
          }
        }
        renderStationLiveTable(d, false);
        Anim.showToast(`Synced live ETA for ${updated} train${updated === 1 ? "" : "s"}.`, updated ? "success" : "info");
      });
    }
    $$("[data-sync-eta]", out).forEach((btn) => {
      btn.addEventListener("click", async () => {
        const tn = btn.dataset.syncEta;
        const row = allTrains.find((t) => t.train_number === tn);
        if (!row) return;
        setButtonLoading(btn, true, "…");
        try {
          const ok = await syncSingleTrainEtaAtStation(row, d.station_code);
          if (!ok) Anim.showToast(`No live stop data returned for ${tn} at ${d.station_code}.`, "warn");
          renderStationLiveTable(d, false);
        } catch (err) {
          Anim.showToast(err.message, "warn");
          setButtonLoading(btn, false);
        }
      });
    });
    $$("[data-open-train]", out).forEach((el) => el.addEventListener("click", () => openTrainDrawer(el.dataset.openTrain)));
    $$("[data-track-train]", out).forEach((el) => {
      el.addEventListener("click", () => {
        $("#liveTrain").value = el.dataset.trackTrain;
        switchTool("live");
        $("#liveForm").requestSubmit();
      });
    });
  }

  function parseTimeMinutes24(str) {
    const m = String(str || "").match(/\b(\d{1,2}):(\d{2})\b/);
    if (!m) return null;
    return Number(m[1]) * 60 + Number(m[2]);
  }

  function renderFrequencyCell(t) {
    const freq = String(t.frequency || "").trim();
    const days = Array.isArray(t.run_days) ? t.run_days : [];
    if (!freq && !days.length) {
      return `<span style="color:var(--text-muted);font-size:12px;">—</span>`;
    }
    const cls = freq === "Daily" ? "badge-cnf" : freq === "Weekly" ? "badge-rac" : "badge-info";
    const sub = freq && freq !== "Daily" && days.length ? `<div style="font-size:11px;color:var(--text-muted);margin-top:3px;">${esc(days.join(", "))}</div>` : "";
    return `<span class="status-badge ${cls}">${esc(freq || `${days.length} Days/Wk`)}</span>${sub}`;
  }

  function renderStationTimetableTable(s, animateRows = true) {
    const out = $("#stationLiveResult");
    const q = $("#stationLiveFilter").value.trim().toUpperCase();
    const allTrains = [...(s.trains || [])].sort((a, b) => {
      const ma = parseTimeMinutes24(a.arrival) ?? parseTimeMinutes24(a.departure) ?? 9999;
      const mb = parseTimeMinutes24(b.arrival) ?? parseTimeMinutes24(b.departure) ?? 9999;
      if (ma !== mb) return ma - mb;
      return String(a.train_number || "").localeCompare(String(b.train_number || ""));
    });
    const trains = allTrains.filter((t) => {
      if (!q) return true;
      return (
        String(t.train_number).includes(q) ||
        String(t.train_name).toUpperCase().includes(q) ||
        String(t.origin).toUpperCase().includes(q) ||
        String(t.destination).toUpperCase().includes(q) ||
        String(t.category || "").toUpperCase().includes(q) ||
        String(t.frequency || "").toUpperCase().includes(q)
      );
    });

    out.innerHTML = `
      <div class="boarding-card">
        <div class="boarding-head">
          <div class="boarding-train">
            <div class="boarding-title">
              <span class="train-no-pill">${esc(s.code)}</span>
              <span>${esc(s.name || s.code)}</span>
            </div>
            <div class="meta-badges">
              <span class="meta-pill">Station Timetable · ${trains.length} Trains</span>
              ${s.schedule_source === "railradar" ? `<span class="meta-pill">RailRadar Verified</span>` : ""}
              ${s.zone ? `<span class="meta-pill">Zone: ${esc(s.zone)}</span>` : ""}
              ${s.division ? `<span class="meta-pill">Div: ${esc(s.division)}</span>` : ""}
              ${s.district || s.state ? `<span class="meta-pill">${esc([s.district, s.state].filter(Boolean).join(", "))}</span>` : ""}
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button type="button" class="btn btn-primary btn-sm" id="stnTtBackToLive">${Icons.get("station")} Switch to Live Trains</button>
          </div>
        </div>

        <div class="boarding-body">
          ${trains.length === 0
            ? `<div class="empty-state">
                <h3>${q ? `No timetable trains match "${esc(q)}"` : `No timetable trains indexed at ${esc(s.code)}`}</h3>
                <p>${q ? "Clear the filter box to see all passing trains." : "Try checking Live Trains or verify the station code."}</p>
              </div>`
            : `<div class="table-scroll">
                <table class="data-table">
                  <thead>
                    <tr>
                      <th>Train</th>
                      <th>Route</th>
                      <th>Arr</th>
                      <th>Dep</th>
                      <th>Runs</th>
                      <th>Day / Stop</th>
                      <th>Classes</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${trains
                      .slice(0, 250)
                      .map((t) => `
                        <tr>
                          <td>
                            <button type="button" class="clickable-link" data-open-train="${esc(t.train_number)}">${esc(t.train_number)}</button>
                            <div style="font-weight:700;">${esc(t.train_name)}</div>
                            <div style="font-size:11px;color:var(--text-muted);">${esc(t.category || "")}</div>
                          </td>
                          <td>${esc(t.origin)} → ${esc(t.destination)}</td>
                          <td><strong>${esc(t.arrival || "-")}</strong></td>
                          <td><strong>${esc(t.departure || "-")}</strong></td>
                          <td>${renderFrequencyCell(t)}</td>
                          <td>Day ${esc(t.day || 1)} · #${esc(t.stop_index)}${t.total_stops ? `/${esc(t.total_stops)}` : ""}</td>
                          <td>${(t.classes || []).map((c) => `<span class="meta-pill" style="background:var(--bg-surface-3);color:var(--text-primary);">${esc(c)}</span>`).join(" ")}</td>
                          <td>
                            <button type="button" class="btn btn-ghost btn-sm" data-track-train="${esc(t.train_number)}">Live</button>
                          </td>
                        </tr>`)
                      .join("")}
                  </tbody>
                </table>
              </div>`}
        </div>
      </div>`;

    if (animateRows) {
      Anim.animateListStagger(out, "tbody tr", 18, 20);
    }
    $("#stnTtBackToLive").addEventListener("click", () => setStationMode("live"));
    $$("[data-open-train]", out).forEach((el) => el.addEventListener("click", () => openTrainDrawer(el.dataset.openTrain)));
    $$("[data-track-train]", out).forEach((el) => {
      el.addEventListener("click", () => {
        $("#liveTrain").value = el.dataset.trackTrain;
        switchTool("live");
        $("#liveForm").requestSubmit();
      });
    });
  }

  /* ------------------------------------------------------------------
   * TOOL 5: Trains Between Stations + Inline Seat Availability
   * ------------------------------------------------------------------ */
  function initTrainsTool() {
    attachAutocomplete($("#trainsFrom"), $("#trainsFromMenu"), "station");
    attachAutocomplete($("#trainsTo"), $("#trainsToMenu"), "station");

    const tmrw = new Date(Date.now() + 86400000).toISOString().slice(0, 10);
    $("#trainsDate").value = tmrw;

    $("#trainsSwapBtn").addEventListener("click", () => {
      Anim.animateSwapButton($("#trainsSwapBtn"));
      const a = $("#trainsFrom").value;
      $("#trainsFrom").value = $("#trainsTo").value;
      $("#trainsTo").value = a;
    });

    $("#trainsForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const btn = $("#trainsSubmitBtn");
      const out = $("#trainsResult");
      setButtonLoading(btn, true, "Searching…");
      renderSkeleton(out, 5);
      try {
        const data = await apiGet("/api/trains", {
          from: extractStationCode($("#trainsFrom").value),
          to: extractStationCode($("#trainsTo").value),
          category: $("#trainsCategory").value,
        });
        state.lastTrainsSearch = data;
        renderTrainsResults(data);
      } catch (err) {
        renderError(out, err.message);
      } finally {
        setButtonLoading(btn, false);
      }
    });
  }

  function renderTrainsResults(d) {
    const out = $("#trainsResult");
    const list = d.trains || [];
    if (!list.length) {
      out.innerHTML = `<div class="boarding-card"><div class="empty-state">${Icons.get("train", "rail-icon-lg")}<h3>No direct trains found</h3><p>Try a nearby junction or remove the category filter.</p></div></div>`;
      return;
    }

    const journeyDate = $("#trainsDate").value;
    const quota = $("#trainsQuota").value;

    out.innerHTML = `
      <div class="boarding-card">
        <div class="boarding-head">
          <div class="boarding-train">
            <div class="boarding-title">${esc(d.from)} → ${esc(d.to)}</div>
            <div class="meta-badges">
              <span class="meta-pill">${list.length} Direct Trains</span>
              <span class="meta-pill">Date: ${esc(journeyDate)}</span>
              <span class="meta-pill">Quota: ${esc(quota)}</span>
            </div>
          </div>
        </div>
        <div class="boarding-body" style="display:flex;flex-direction:column;gap:12px;">
          ${list
            .map((t) => {
              const clsList = t.classes && t.classes.length ? t.classes : ["1A", "2A", "3A", "SL"];
              return `
                <div class="boarding-card" style="box-shadow:none;" data-train-row="${esc(t.train_number)}">
                  <div class="boarding-body" style="padding:14px 16px;">
                    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
                      <div>
                        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                          <button type="button" class="train-no-pill clickable-link" style="color:#fff;text-decoration:none;" data-open-train="${esc(t.train_number)}">${esc(t.train_number)}</button>
                          <strong style="font-size:15px;">${esc(t.train_name)}</strong>
                          <span class="status-badge badge-info">${esc(t.category)}</span>
                        </div>
                        <div style="margin-top:6px;font-size:13px;color:var(--text-secondary);">
                          <strong>${esc(t.from_station)}</strong> ${esc(t.from_departure || t.from_arrival)}
                          <span style="color:var(--text-muted);"> ── ${esc(t.duration || "?")} (${esc(t.distance_km)} km) ──▶ </span>
                          <strong>${esc(t.to_station)}</strong> ${esc(t.to_arrival || t.to_departure)}
                        </div>
                      </div>
                      <div style="display:flex;gap:6px;flex-wrap:wrap;">
                        <button type="button" class="btn btn-ghost btn-sm" data-row-fare="${esc(t.train_number)}">Fare</button>
                        <button type="button" class="btn btn-ghost btn-sm" data-row-live="${esc(t.train_number)}">Live</button>
                        <button type="button" class="btn btn-ghost btn-sm" data-row-all="${esc(t.train_number)}">All Classes</button>
                      </div>
                    </div>

                    <div class="chip-row" style="margin-top:10px;">
                      <span class="chip-label">Check Seats:</span>
                      ${clsList
                        .map(
                          (c) => `<button type="button" class="chip-btn" data-check-cls="${esc(c)}" data-train="${esc(t.train_number)}">${esc(c)}</button>`
                        )
                        .join("")}
                    </div>
                    <div class="avail-mount" id="avail-${esc(t.train_number)}"></div>
                  </div>
                </div>`;
            })
            .join("")}
        </div>
      </div>`;

    Anim.animateListStagger(out, "[data-train-row]", 25, 16);

    $$("[data-open-train]", out).forEach((el) =>
      el.addEventListener("click", () => openTrainDrawer(el.dataset.openTrain))
    );
    $$("[data-row-fare]", out).forEach((el) =>
      el.addEventListener("click", () => {
        const tn = el.dataset.rowFare;
        const t = list.find((x) => x.train_number === tn);
        $("#fareTrain").value = `${tn} - ${t?.train_name || ""}`;
        $("#fareFrom").value = d.from;
        $("#fareTo").value = d.to;
        hydrateTrainSelection(tn, "fare", { preserveStations: true });
        $("#fareDate").value = journeyDate;
        $("#fareQuota").value = fareQuotaFromSeat(quota);
        if (t?.classes?.length) $("#fareClass").value = t.classes[0];
        switchTool("fare");
        $("#fareForm").requestSubmit();
      })
    );
    $$("[data-row-live]", out).forEach((el) =>
      el.addEventListener("click", () => {
        $("#liveTrain").value = el.dataset.rowLive;
        switchTool("live");
        $("#liveForm").requestSubmit();
      })
    );
    $$("[data-check-cls]", out).forEach((btn) =>
      btn.addEventListener("click", () =>
        fetchInlineAvailability(btn.dataset.train, d.from, d.to, journeyDate, btn.dataset.checkCls, quota)
      )
    );
    $$("[data-row-all]", out).forEach((btn) =>
      btn.addEventListener("click", () =>
        fetchInlineAvailability(btn.dataset.rowAll, d.from, d.to, journeyDate, "ALL", quota)
      )
    );
  }

  async function fetchInlineAvailability(trainNo, fromCode, toCode, dateStr, clsCode, quota) {
    const mount = $(`#avail-${trainNo}`);
    if (!mount) return;
    mount.innerHTML = `<div class="avail-box"><div class="skeleton" style="width:70%;"></div></div>`;
    try {
      const data = await apiGet("/api/availability", {
        train: trainNo,
        from: fromCode,
        to: toCode,
        date: dateStr,
        class: clsCode,
        quota,
      });

      if (data.classes && typeof data.classes === "object") {
        const panels = Object.entries(data.classes)
          .map(([c, info]) => renderAvailabilitySingleClass(c, info))
          .join("");
        mount.innerHTML = `<div class="avail-box">${panels}</div>`;
      } else {
        mount.innerHTML = `<div class="avail-box">${renderAvailabilitySingleClass(clsCode, data)}</div>`;
      }
      Anim.animateListStagger(mount, ".avail-tile", 24, 18);
    } catch (err) {
      mount.innerHTML = `<div class="avail-box"><span style="color:var(--red-500);font-weight:700;">${esc(err.message)}</span></div>`;
    }
  }

  function renderAvailabilitySingleClass(clsCode, info) {
    if (!info || info.error) {
      return `<div style="margin-bottom:8px;"><strong>${esc(clsCode)}:</strong> <span style="color:var(--text-muted);">${esc(info?.error || "Unavailable")}</span></div>`;
    }
    const dates = info.dates || [];
    return `
      <div style="margin-bottom:10px;">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <strong>Class ${esc(clsCode)} · ${esc(info.quota || "")}</strong>
          <span style="font-size:11.5px;color:var(--text-muted);">${esc(info.from_stn_name || "")} → ${esc(info.to_stn_name || "")}</span>
        </div>
        <div class="avail-grid">
          ${dates
            .map((dt) => {
              const prob = dt.cp_percentage ?? dt.cp_perc ?? dt.cp_prob;
              return `
                <div class="avail-tile">
                  <div class="avail-tile-date">${esc(dt.date_label || dt.date)}</div>
                  <div class="avail-tile-status"><span class="status-badge ${statusClass(dt.status)}">${esc(dt.status || dt.raw_status)}</span></div>
                  <div class="avail-tile-meta">
                    <span>${dt.total_fare ? fmtINR(dt.total_fare) : "Fare N/A"}</span>
                    <span>${prob ? `${esc(prob)}% odds` : ""}</span>
                  </div>
                </div>`;
            })
            .join("")}
        </div>
      </div>`;
  }

  /* ------------------------------------------------------------------
   * TOOL 6: PNR Status
   * ------------------------------------------------------------------ */
  function getPnrSlots() {
    return $$("#pnrDigits .pnr-slot");
  }

  function getPnrValue() {
    return getPnrSlots().map((el) => el.value.trim()).join("");
  }

  function setPnrValue(pnrStr) {
    const digits = String(pnrStr || "").replace(/\D/g, "").slice(0, 10);
    const slots = getPnrSlots();
    slots.forEach((el, i) => {
      el.value = digits[i] || "";
      el.classList.toggle("filled", Boolean(el.value));
    });
  }

  function initPnrTool() {
    const slots = getPnrSlots();
    slots.forEach((slot, idx) => {
      slot.addEventListener("focus", () => slot.select());

      slot.addEventListener("input", () => {
        const clean = slot.value.replace(/\D/g, "");
        if (!clean) {
          slot.value = "";
          slot.classList.remove("filled");
          return;
        }
        if (clean.length > 1) {
          // Handle browser autofill / mobile IME pasting multiple digits
          for (let j = 0; j < clean.length && idx + j < slots.length; j++) {
            slots[idx + j].value = clean[j];
            slots[idx + j].classList.add("filled");
          }
          const nextPos = Math.min(slots.length - 1, idx + clean.length);
          slots[nextPos].focus();
          return;
        }
        slot.value = clean;
        slot.classList.add("filled");
        if (idx < slots.length - 1) {
          slots[idx + 1].focus();
        }
      });

      slot.addEventListener("keydown", (ev) => {
        if (ev.key === "Backspace") {
          if (slot.value) {
            slot.value = "";
            slot.classList.remove("filled");
          } else if (idx > 0) {
            slots[idx - 1].value = "";
            slots[idx - 1].classList.remove("filled");
            slots[idx - 1].focus();
          }
          ev.preventDefault();
        } else if (ev.key === "ArrowLeft" && idx > 0) {
          slots[idx - 1].focus();
          ev.preventDefault();
        } else if (ev.key === "ArrowRight" && idx < slots.length - 1) {
          slots[idx + 1].focus();
          ev.preventDefault();
        } else if (ev.key === "Home") {
          slots[0].focus();
          ev.preventDefault();
        } else if (ev.key === "End") {
          slots[slots.length - 1].focus();
          ev.preventDefault();
        }
      });

      slot.addEventListener("paste", (ev) => {
        const text = (ev.clipboardData || window.clipboardData)?.getData("text") || "";
        const digits = text.replace(/\D/g, "");
        if (!digits) return;
        ev.preventDefault();
        const start = digits.length >= 10 ? 0 : idx;
        for (let j = 0; j < digits.length && start + j < slots.length; j++) {
          slots[start + j].value = digits[j];
          slots[start + j].classList.add("filled");
        }
        const target = Math.min(slots.length - 1, start + digits.length - 1);
        slots[target].focus();
      });
    });

    $("#pnrClearBtn").addEventListener("click", () => {
      setPnrValue("");
      if (slots[0]) slots[0].focus();
    });

    renderRecentPnrChips();
    $("#pnrForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const pnr = getPnrValue();
      const btn = $("#pnrSubmitBtn");
      const out = $("#pnrResult");
      if (!/^\d{10}$/.test(pnr)) {
        const firstEmpty = slots.find((el) => !/^\d$/.test(el.value));
        if (firstEmpty) firstEmpty.focus();
        renderError(out, "Enter all 10 digits of the PNR number.");
        return;
      }
      setButtonLoading(btn, true, "Fetching PNR…");
      renderSkeleton(out, 4);
      try {
        let data;
        try {
          data = await apiGet("/api/pnr", { pnr });
        } catch (liveErr) {
          const cached = await fetch("./pnr_state.json", { cache: "no-store" }).then((r) => r.ok ? r.json() : {}).catch(() => ({}));
          if (cached && cached[pnr]) {
            data = {
              found: true,
              pnr,
              source: "cached",
              statuses: cached[pnr].statuses || [],
              passengers: Object.entries(cached[pnr].map || {}).map(([number, status]) => ({ number, current_status: status, booking_status: status })),
              note: "Showing the latest locally saved PNR snapshot. Live API connection is unavailable.",
              updated_at: cached[pnr].updated_at,
            };
          } else {
            throw liveErr;
          }
        }
        saveRecentPnr(pnr);
        renderPnrResult(data);
      } catch (err) {
        renderError(out, err.message);
      } finally {
        setButtonLoading(btn, false);
      }
    });
  }

  function saveRecentPnr(pnr) {
    if (!/^\d{10}$/.test(pnr)) return;
    const prev = JSON.parse(localStorage.getItem("railtools_recent_pnrs") || "[]").filter((x) => x !== pnr);
    const next = [pnr, ...prev].slice(0, 6);
    localStorage.setItem("railtools_recent_pnrs", JSON.stringify(next));
    renderRecentPnrChips();
  }

  function renderRecentPnrChips() {
    const wrap = $("#recentPnrChips");
    const list = JSON.parse(localStorage.getItem("railtools_recent_pnrs") || "[]");
    if (!list.length) {
      wrap.innerHTML = "";
      return;
    }
    wrap.innerHTML =
      `<span class="chip-label">Recent PNRs:</span>` +
      list.map((p) => `<button type="button" class="chip-btn" data-recent-pnr="${esc(p)}">${esc(p)}</button>`).join("");
    $$("[data-recent-pnr]", wrap).forEach((b) => {
      b.addEventListener("click", () => {
        setPnrValue(b.dataset.recentPnr);
        $("#pnrForm").requestSubmit();
      });
    });
  }

  function renderPnrResult(d) {
    const out = $("#pnrResult");
    if (!d.found) {
      renderError(out, d.error || "PNR not found or flushed.");
      return;
    }

    const pax = d.passengers || [];
    const chartBadge =
      d.chart_prepared === true
        ? `<span class="status-badge badge-cnf">Chart Prepared</span>`
        : d.chart_prepared === false
        ? `<span class="status-badge badge-rac">Chart Not Prepared</span>`
        : `<span class="status-badge badge-info">Chart Unknown</span>`;

    out.innerHTML = `
      <div class="boarding-card">
        <div class="boarding-head">
          <div class="boarding-train">
            <div class="boarding-title">
              <span class="train-no-pill">PNR ${esc(d.pnr)}</span>
              <span>${esc(d.train_number || "")} ${esc(d.train_name || "")}</span>
              ${chartBadge}
            </div>
            <div class="meta-badges">
              <span class="meta-pill">${esc(d.source_station || "?")} → ${esc(d.destination_station || "?")}</span>
              ${d.journey_date ? `<span class="meta-pill">Date: ${esc(d.journey_date)}</span>` : ""}
              ${d.travel_class ? `<span class="meta-pill">Class: ${esc(d.travel_class)}</span>` : ""}
              ${d.quota ? `<span class="meta-pill">Quota: ${esc(d.quota)}</span>` : ""}
            </div>
          </div>
          ${d.train_number ? `<button type="button" class="btn btn-ghost btn-sm" id="pnrOpenTimetable">${Icons.get("route")} Timetable</button>` : ""}
        </div>

        <div class="boarding-body">
          ${pax.length
            ? `<div class="table-scroll">
                <table class="data-table">
                  <thead>
                    <tr>
                      <th>Passenger</th>
                      <th>Booking Status</th>
                      <th>Current Status</th>
                      <th>Coach</th>
                      <th>Berth</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${pax
                      .map(
                        (p) => `
                          <tr>
                            <td><strong>Pax ${esc(p.number)}</strong></td>
                            <td>${esc(p.booking_status || "-")}</td>
                            <td><span class="status-badge ${statusClass(p.current_status || p.kind)}">${esc(p.current_status || "-")}</span></td>
                            <td><span style="font-family:var(--font-mono);font-weight:700;">${esc(p.coach || "-")}</span></td>
                            <td><span style="font-family:var(--font-mono);font-weight:700;">${esc(p.berth || "-")}</span></td>
                          </tr>`
                      )
                      .join("")}
                  </tbody>
                </table>
              </div>`
            : `<div class="alert-box alert-info">${Icons.get("info")}<div>Statuses: ${esc((d.statuses || []).join(", ") || "N/A")}</div></div>`}

          <div class="chip-row" style="margin-top:14px;">
            <button type="button" class="btn btn-ghost btn-sm" id="pnrJumpFare">${Icons.get("fare")} Exact Fare</button>
            <button type="button" class="btn btn-ghost btn-sm" id="pnrJumpRefund">${Icons.get("refund")} Refund Estimate</button>
            <button type="button" class="btn btn-ghost btn-sm" id="pnrJumpLive">${Icons.get("live")} Track Live Train</button>
          </div>
        </div>
      </div>`;

    Anim.animateListStagger(out, "tbody tr", 28);

    const trainNo = extractTrainNumber(d.train_number || "");
    const fromCode = extractStationCode(d.source_station || "");
    const toCode = extractStationCode(d.destination_station || "");
    const clsCode = String(d.travel_class || "3A").trim().toUpperCase();
    const quotaCode = String(d.quota || "GN").trim().toUpperCase().includes("TQ") ? "TATKAL" : "GN";

    const ttBtn = $("#pnrOpenTimetable");
    if (ttBtn) ttBtn.addEventListener("click", () => openTrainDrawer(trainNo));

    $("#pnrJumpFare").addEventListener("click", () => {
      if (trainNo) $("#fareTrain").value = trainNo;
      if (fromCode) $("#fareFrom").value = fromCode;
      if (toCode) $("#fareTo").value = toCode;
      if (trainNo) hydrateTrainSelection(trainNo, "fare", { preserveStations: true });
      $("#fareClass").value = clsCode;
      $("#fareQuota").value = quotaCode;
      $("#fareAdults").value = String(Math.max(1, pax.length));
      switchTool("fare");
      $("#fareForm").requestSubmit();
    });

    $("#pnrJumpRefund").addEventListener("click", () => {
      if (trainNo) $("#refundTrain").value = trainNo;
      if (fromCode) $("#refundFrom").value = fromCode;
      if (toCode) $("#refundTo").value = toCode;
      if (trainNo) hydrateTrainSelection(trainNo, "refund", { preserveStations: true });
      $("#refundClass").value = clsCode;
      $("#refundQuota").value = quotaCode;
      $("#refundPax").value = String(Math.max(1, pax.length));
      const firstKind = String(pax[0]?.kind || "").toUpperCase();
      $("#refundStatus").value = firstKind.includes("WL") ? "waitlisted" : firstKind.includes("RAC") ? "rac" : "confirmed";
      setRefundMode("ticket");
      switchTool("refund");
      $("#refundForm").requestSubmit();
    });

    $("#pnrJumpLive").addEventListener("click", () => {
      if (trainNo) $("#liveTrain").value = trainNo;
      switchTool("live");
      if (trainNo) $("#liveForm").requestSubmit();
    });
  }

  /* ------------------------------------------------------------------
   * CATALOG EXPLORER (8,930 Trains + 11,031 Stations Offline Browser)
   * ------------------------------------------------------------------ */
  function initCatalogExplorer() {
    $$("[data-cat-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.catalogTab = btn.dataset.catTab;
        state.catalogPage = 1;
        $$("[data-cat-tab]").forEach((b) => b.classList.toggle("active", b === btn));
        refreshCatalogSubFilter();
        renderCatalogExplorer();
      });
    });

    $("#catalogFilterInput").addEventListener("input", () => {
      state.catalogPage = 1;
      renderCatalogExplorer();
    });
    $("#catalogSubFilter").addEventListener("change", () => {
      state.catalogPage = 1;
      renderCatalogExplorer();
    });
    $("#catalogPageSize").addEventListener("change", () => {
      state.catalogPage = 1;
      renderCatalogExplorer();
    });
    $("#catalogPrevBtn").addEventListener("click", () => {
      if (state.catalogPage > 1) {
        state.catalogPage -= 1;
        renderCatalogExplorer();
      }
    });
    $("#catalogNextBtn").addEventListener("click", () => {
      state.catalogPage += 1;
      renderCatalogExplorer();
    });
  }

  function refreshCatalogSubFilter() {
    const sel = $("#catalogSubFilter");
    if (!state.catalog) return;
    if (state.catalogTab === "trains") {
      const opts = (state.catalog.categories || [])
        .map((c) => `<option value="${esc(c)}">${esc(c)}</option>`)
        .join("");
      sel.innerHTML = `<option value="">All Train Categories</option>${opts}`;
    } else {
      const zones = Array.from(new Set(state.catalog.stations.map((s) => s.zone).filter(Boolean))).sort();
      sel.innerHTML = `<option value="">All Railway Zones</option>` +
        zones.map((z) => `<option value="${esc(z)}">${esc(z)}</option>`).join("");
    }
  }

  function renderCatalogExplorer() {
    const wrap = $("#catalogTableWrap");
    const info = $("#catalogPagerInfo");
    if (!state.catalog) return;

    const q = $("#catalogFilterInput").value.trim().toUpperCase();
    const sub = $("#catalogSubFilter").value;
    const pageSize = Number($("#catalogPageSize").value || 50);

    let filtered = [];
    if (state.catalogTab === "trains") {
      filtered = state.catalog.trains.filter((t) => {
        if (sub && t.cat !== sub) return false;
        if (!q) return true;
        return (
          t.n.includes(q) ||
          t.name.toUpperCase().includes(q) ||
          t.orig.toUpperCase().includes(q) ||
          t.dest.toUpperCase().includes(q)
        );
      });
    } else {
      filtered = state.catalog.stations.filter((s) => {
        if (sub && s.zone !== sub) return false;
        if (!q) return true;
        return (
          s.code.includes(q) ||
          s.name.toUpperCase().includes(q) ||
          s.state.toUpperCase().includes(q) ||
          s.district.toUpperCase().includes(q)
        );
      });
    }

    const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
    if (state.catalogPage > totalPages) state.catalogPage = totalPages;
    const start = (state.catalogPage - 1) * pageSize;
    const rows = filtered.slice(start, start + pageSize);

    info.textContent = `Showing ${filtered.length ? start + 1 : 0}–${start + rows.length} of ${filtered.length.toLocaleString("en-IN")} records (Page ${state.catalogPage}/${totalPages})`;
    $("#catalogPrevBtn").disabled = state.catalogPage <= 1;
    $("#catalogNextBtn").disabled = state.catalogPage >= totalPages;

    if (state.catalogTab === "trains") {
      wrap.innerHTML = `
        <table class="data-table">
          <thead>
            <tr>
              <th>Train No</th>
              <th>Train Name</th>
              <th>Category</th>
              <th>Origin → Destination</th>
              <th class="num-col">Stops</th>
              <th class="num-col">Distance</th>
              <th>Classes</th>
            </tr>
          </thead>
          <tbody>
            ${rows
              .map(
                (t) => `
                  <tr>
                    <td><button type="button" class="clickable-link" data-open-train="${esc(t.n)}">${esc(t.n)}</button></td>
                    <td><strong>${esc(t.name)}</strong></td>
                    <td><span class="status-badge badge-info">${esc(t.cat)}</span></td>
                    <td>${esc(t.orig)} → ${esc(t.dest)}</td>
                    <td class="num-col">${esc(t.stops)}</td>
                    <td class="num-col">${esc(t.dist)} km</td>
                    <td>${(t.classes || []).map((c) => `<span class="meta-pill" style="background:var(--bg-surface-3);color:var(--text-primary);">${esc(c)}</span>`).join(" ")}</td>
                  </tr>`
              )
              .join("")}
          </tbody>
        </table>`;
      $$("[data-open-train]", wrap).forEach((b) =>
        b.addEventListener("click", () => openTrainDrawer(b.dataset.openTrain))
      );
    } else {
      wrap.innerHTML = `
        <table class="data-table">
          <thead>
            <tr>
              <th>Code</th>
              <th>Station Name</th>
              <th>Zone / Division</th>
              <th>District</th>
              <th>State</th>
              <th class="num-col">Trains</th>
            </tr>
          </thead>
          <tbody>
            ${rows
              .map(
                (s) => `
                  <tr>
                    <td><button type="button" class="clickable-link" data-open-station="${esc(s.code)}">${esc(s.code)}</button></td>
                    <td><strong>${esc(s.name)}</strong></td>
                    <td>${esc([s.zone, s.division].filter(Boolean).join(" / ") || "-")}</td>
                    <td>${esc(s.district || "-")}</td>
                    <td>${esc(s.state || "-")}</td>
                    <td class="num-col">${esc(s.passing)}</td>
                  </tr>`
              )
              .join("")}
          </tbody>
        </table>`;
      $$("[data-open-station]", wrap).forEach((b) =>
        b.addEventListener("click", () => openStationDrawer(b.dataset.openStation))
      );
    }
  }

  /* ------------------------------------------------------------------
   * SLIDE-OVER TIMETABLE & STATION DETAILS DRAWER
   * ------------------------------------------------------------------ */
  function openDrawer(eyebrow, title, bodyHtml) {
    $("#drawerEyebrow").textContent = eyebrow;
    $("#drawerTitle").textContent = title;
    $("#drawerBody").innerHTML = bodyHtml;
    $("#inspectorDrawer").classList.add("open");
    Anim.animateDrawerOpen($("#drawerPanel"));
  }

  function closeDrawer() {
    $("#inspectorDrawer").classList.remove("open");
  }

  async function openTrainDrawer(trainNo) {
    const clean = extractTrainNumber(trainNo);
    openDrawer("Train Timetable", `Train ${clean}`, `<div class="skeleton" style="width:85%;"></div>`);
    try {
      const t = await apiGet("/api/train", { number: clean });
      const route = t.route || [];
      const html = `
        <div class="kpi-grid">
          <div class="kpi-box"><div class="kpi-label">Category</div><div class="kpi-value" style="font-size:15px;">${esc(t.category)}</div></div>
          <div class="kpi-box"><div class="kpi-label">Total Stops</div><div class="kpi-value">${esc(t.total_stations)}</div></div>
          <div class="kpi-box"><div class="kpi-label">Route Length</div><div class="kpi-value">${esc(t.distance_km)} km</div></div>
          <div class="kpi-box"><div class="kpi-label">Fare Table</div><div class="kpi-value" style="font-size:13px;">${esc(t.fare_table || "Standard")}</div></div>
        </div>

        <div class="chip-row" style="margin-bottom:14px;">
          <button type="button" class="btn btn-primary btn-sm" id="drawerUseFare">${Icons.get("fare")} Calc Fare</button>
          <button type="button" class="btn btn-navy btn-sm" id="drawerUseLive">${Icons.get("live")} Track Live</button>
          <button type="button" class="btn btn-ghost btn-sm" id="drawerUseRefund">${Icons.get("refund")} Refund Rules</button>
        </div>

        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>#</th><th>Station</th><th>Arr</th><th>Dep</th><th>Day</th><th class="num-col">Dist</th></tr>
            </thead>
            <tbody>
              ${route
                .map(
                  (stop, idx) => `
                    <tr>
                      <td>${idx + 1}</td>
                      <td>
                        <button type="button" class="clickable-link" data-drawer-stn="${esc(stop.station_code)}">${esc(stop.station_code)}</button>
                        <strong> ${esc(stop.station_name)}</strong>
                      </td>
                      <td>${esc(stop.arrival)}</td>
                      <td>${esc(stop.departure)}</td>
                      <td>Day ${esc(stop.day || 1)}</td>
                      <td class="num-col">${esc(stop.distance_km)} km</td>
                    </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;

      openDrawer(`Train · ${t.category}`, `${t.train_number} · ${t.train_name}`, html);

      $$("[data-drawer-stn]", $("#drawerBody")).forEach((b) =>
        b.addEventListener("click", () => openStationDrawer(b.dataset.drawerStn))
      );

      const orig = route[0]?.station_code || "";
      const dest = route[route.length - 1]?.station_code || "";
      $("#drawerUseFare").addEventListener("click", () => {
        $("#fareTrain").value = `${t.train_number} - ${t.train_name}`;
        $("#fareFrom").value = orig;
        $("#fareTo").value = dest;
        hydrateTrainSelection(t.train_number, "fare", { preserveStations: true });
        if (t.classes?.length) $("#fareClass").value = t.classes[0];
        closeDrawer();
        switchTool("fare");
        $("#fareForm").requestSubmit();
      });
      $("#drawerUseLive").addEventListener("click", () => {
        $("#liveTrain").value = `${t.train_number} - ${t.train_name}`;
        closeDrawer();
        switchTool("live");
        $("#liveForm").requestSubmit();
      });
      $("#drawerUseRefund").addEventListener("click", () => {
        $("#refundTrain").value = `${t.train_number} - ${t.train_name}`;
        $("#refundFrom").value = orig;
        $("#refundTo").value = dest;
        hydrateTrainSelection(t.train_number, "refund", { preserveStations: true });
        if (t.classes?.length) $("#refundClass").value = t.classes[0];
        setRefundMode("ticket");
        closeDrawer();
        switchTool("refund");
        $("#refundForm").requestSubmit();
      });
    } catch (err) {
      $("#drawerBody").innerHTML = `<div class="alert-box alert-error">${Icons.get("alert")}<div>${esc(err.message)}</div></div>`;
    }
  }

  async function openStationDrawer(code) {
    const clean = extractStationCode(code);
    openDrawer("Station Details", `Station ${clean}`, `<div class="skeleton" style="width:85%;"></div>`);
    try {
      const s = await apiGet("/api/station", { code: clean });
      const trains = s.trains || [];
      const html = `
        <div class="kpi-grid">
          <div class="kpi-box"><div class="kpi-label">Zone</div><div class="kpi-value" style="font-size:15px;">${esc(s.zone || "N/A")}</div></div>
          <div class="kpi-box"><div class="kpi-label">Division</div><div class="kpi-value" style="font-size:15px;">${esc(s.division || "N/A")}</div></div>
          <div class="kpi-box"><div class="kpi-label">Location</div><div class="kpi-value" style="font-size:14px;">${esc([s.district, s.state].filter(Boolean).join(", ") || "N/A")}</div></div>
          <div class="kpi-box"><div class="kpi-label">Trains Stopping</div><div class="kpi-value">${esc(trains.length || s.passing || 0)}</div></div>
        </div>

        <div class="chip-row" style="margin-bottom:14px;">
          <button type="button" class="btn btn-primary btn-sm" id="drawerStationLive">${Icons.get("station")} Live Station Board</button>
          <button type="button" class="btn btn-ghost btn-sm" id="drawerStationFrom">Use as Origin</button>
          <button type="button" class="btn btn-ghost btn-sm" id="drawerStationTo">Use as Destination</button>
        </div>

        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>Train</th><th>Route</th><th>Arr</th><th>Dep</th><th>Stop</th></tr>
            </thead>
            <tbody>
              ${trains
                .slice(0, 200)
                .map(
                  (t) => `
                    <tr>
                      <td>
                        <button type="button" class="clickable-link" data-drawer-train="${esc(t.train_number)}">${esc(t.train_number)}</button>
                        <strong> ${esc(t.train_name)}</strong>
                      </td>
                      <td>${esc(t.origin)} → ${esc(t.destination)}</td>
                      <td>${esc(t.arrival)}</td>
                      <td>${esc(t.departure)}</td>
                      <td>#${esc(t.stop_index)}/${esc(t.total_stops)}</td>
                    </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;

      openDrawer("Station Master + Timetable", `${s.code} · ${s.name || s.code}`, html);

      $$("[data-drawer-train]", $("#drawerBody")).forEach((b) =>
        b.addEventListener("click", () => openTrainDrawer(b.dataset.drawerTrain))
      );

      $("#drawerStationLive").addEventListener("click", () => {
        $("#stationLiveCode").value = `${s.code} - ${s.name}`;
        closeDrawer();
        switchTool("station");
        setStationMode("live");
      });
      $("#drawerStationFrom").addEventListener("click", () => {
        $("#trainsFrom").value = `${s.code} - ${s.name}`;
        closeDrawer();
        switchTool("trains");
      });
      $("#drawerStationTo").addEventListener("click", () => {
        $("#trainsTo").value = `${s.code} - ${s.name}`;
        closeDrawer();
        switchTool("trains");
      });
    } catch (err) {
      $("#drawerBody").innerHTML = `<div class="alert-box alert-error">${Icons.get("alert")}<div>${esc(err.message)}</div></div>`;
    }
  }

  function initDrawerAndGlobalSearch() {
    $("#drawerCloseBtn").addEventListener("click", closeDrawer);
    $("#inspectorDrawer").addEventListener("click", (ev) => {
      if (ev.target === $("#inspectorDrawer")) closeDrawer();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") closeDrawer();
    });

    attachAutocomplete($("#globalInspectorInput"), $("#globalInspectorMenu"), "all", (item) => {
      $("#globalInspectorInput").value = "";
      if (item.kind === "train") {
        openTrainDrawer(item.raw.n);
      } else {
        openStationDrawer(item.raw.code);
      }
    });
  }

  /* ------------------------------------------------------------------
   * Bootstrap
   * ------------------------------------------------------------------ */
  function init() {
    hydrateIcons();
    initTheme();
    Anim.attachRipples(document.body);
    initNavigation();
    initFareTool();
    initRefundTool();
    initLiveTool();
    initStationLiveTool();
    initTrainsTool();
    initPnrTool();
    initCatalogExplorer();
    initDrawerAndGlobalSearch();
    loadCatalogAndPing();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
