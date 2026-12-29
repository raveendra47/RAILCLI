(() => {
  "use strict";

  const LIVE_API = (document.querySelector('meta[name="rail-live-api"]')?.content || "").trim().replace(/\/+$/, "");
  const STATIC = window.RailToolsStatic.createStaticApi({
    baseURL: new URL(document.querySelector('meta[name="rail-data-base"]')?.content || "data/", document.baseURI)
  });
  const AVAIL = window.RailToolsAvailability.createAvailabilityClient();
  const LIVE = window.RailToolsLiveTrain.createLiveTrainClient({ proxyBase: LIVE_API });

  const state = {
    trains: [],
    catalogLoaded: false,
    fareRoute: null,
    refundRoute: null,
    loadedTrain: { fare: "", refund: "" }
  };
  const autocompleteRefreshers = [];
  let toastTimer = null;

  const routeReqToken = { fare: 0, refund: 0 };
  const calcReqToken = { fare: 0, refund: 0 };
  let pnrReqToken = 0;
  let pendingCoachHighlight = null;
  let liveReqToken = 0;
  let trainsReqToken = 0;
  let altReqToken = 0;
  let lastAltScan = null;
  let trainInfoReqToken = 0;

  const $ = (id) => document.getElementById(id);
  const esc = (value) =>
    String(value ?? "").replace(/[&<>'"]/g, (c) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      "'": "&#39;",
      '"': "&quot;"
    }[c]));

  /* ---------- OBSIDIAN / DAYLIGHT THEME TOGGLE ---------- */
  function syncThemeToggle() {
    const btn = $("theme-toggle");
    if (!btn) return;
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    btn.querySelector(".theme-icon").textContent = isLight ? "☾" : "☀";
    btn.querySelector(".theme-label").textContent = isLight ? "Obsidian" : "Daylight";
    btn.setAttribute("aria-label", isLight ? "Switch to Obsidian dark theme" : "Switch to Daylight Paper theme");
  }
  syncThemeToggle();
  $("theme-toggle")?.addEventListener("click", () => {
    const root = document.documentElement;
    const next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
    if (next === "light") root.setAttribute("data-theme", "light");
    else root.removeAttribute("data-theme");
    localStorage.setItem("railtools-theme", next);
    syncThemeToggle();
    window.dispatchEvent(new Event("railtools:themechange"));
  });

  function inr(value) {
    const num = Number(value || 0);
    const abs = Math.abs(num);
    const isWhole = Math.abs(abs - Math.round(abs)) < 1e-6;
    const formatted = abs.toLocaleString(
      "en-IN",
      isWhole
        ? { maximumFractionDigits: 0 }
        : { minimumFractionDigits: 2, maximumFractionDigits: 2 }
    );
    return `${num < 0 ? "-" : ""}₹${formatted}`;
  }

  function formatQuota(code) {
    const map = {
      GN: "General",
      GENERAL: "General",
      TQ: "Tatkal",
      TATKAL: "Tatkal",
      PT: "Premium Tatkal",
      PREMIUM_TATKAL: "Premium Tatkal"
    };
    const key = String(code || "GN").toUpperCase();
    return map[key] || String(code || "General");
  }

  function normalizeQuotaValue(raw) {
    const text = String(raw || "").toUpperCase();
    if (/PT|PREMIUM/.test(text)) return "PREMIUM_TATKAL";
    if (/TQ|TATKAL/.test(text)) return "TATKAL";
    return "GN";
  }

  function formatStatusShort(status) {
    const key = String(status || "confirmed").toLowerCase();
    if (key.startsWith("conf") || key === "cnf") return "CONF";
    if (key.startsWith("rac")) return "RAC";
    if (key.startsWith("wait") || key === "wl") return "WL";
    return key.toUpperCase();
  }

  function selectedOptionLabel(selectEl) {
    return selectEl?.selectedOptions?.[0]?.textContent?.trim() || selectEl?.value || "";
  }

  function toIsoDate(raw) {
    const text = String(raw || "").trim();
    if (!text) return "";
    let m = text.match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (m) return `${m[1]}-${m[2]}-${m[3]}`;
    m = text.match(/^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$/);
    if (m) return `${m[3]}-${m[2].padStart(2, "0")}-${m[1].padStart(2, "0")}`;
    const months = {
      jan: "01", feb: "02", mar: "03", apr: "04", may: "05", jun: "06",
      jul: "07", aug: "08", sep: "09", oct: "10", nov: "11", dec: "12"
    };
    m = text.match(/^(\d{1,2})[-\s]+([A-Za-z]{3})[a-z]*[-\s,]+(\d{4})$/);
    if (m && months[m[2].toLowerCase()]) {
      return `${m[3]}-${months[m[2].toLowerCase()]}-${m[1].padStart(2, "0")}`;
    }
    m = text.match(/^([A-Za-z]{3})[a-z]*[-\s]+(\d{1,2})[-\s,]+(\d{4})$/);
    if (m && months[m[1].toLowerCase()]) {
      return `${m[3]}-${months[m[1].toLowerCase()]}-${m[2].padStart(2, "0")}`;
    }
    return "";
  }

  function toast(message) {
    const el = $("toast");
    if (!el) return;
    el.textContent = message;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2800);
  }

  function extractTrainNumber(value) {
    const match = String(value || "").match(/\b\d{5}\b/);
    return match ? match[0] : String(value || "").trim();
  }

  function stationLabel(station) {
    if (typeof station === "string") return station;
    const code = station.code || station.station_code || "";
    return `${code}${station.name ? ` - ${station.name}` : ""}`;
  }

  /* ---------- EMPTY GHOST STATES ---------- */
  const PNR_TICKET_SVG = `<svg class="pnr-ticket-svg" viewBox="0 0 132 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path d="M15 4H117A11 11 0 0 1 128 15V23A9 9 0 0 0 128 41V49A11 11 0 0 1 117 60H15A11 11 0 0 1 4 49V41A9 9 0 0 0 4 23V15A11 11 0 0 1 15 4Z" stroke="currentColor" stroke-width="4.2" stroke-linejoin="round"/>
    <line x1="96" y1="6.5" x2="96" y2="57.5" stroke="currentColor" stroke-width="3.6" stroke-linecap="round" stroke-dasharray="4.2 5.2"/>
    <text x="52" y="39.5" text-anchor="middle" font-family="Instrument Sans, Inter, system-ui, sans-serif" font-weight="800" font-size="21" letter-spacing="1.5" fill="currentColor">PNR</text>
  </svg>`;
  const STATION_BOARD_SVG = `<svg class="station-board-svg" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <rect x="8" y="48" width="12" height="8" rx="1.5" fill="var(--surface)" stroke="currentColor" stroke-width="4" stroke-linejoin="round"/>
    <rect x="44" y="48" width="12" height="8" rx="1.5" fill="var(--surface)" stroke="currentColor" stroke-width="4" stroke-linejoin="round"/>
    <path d="M10 48V12a4 4 0 0 1 8 0v29" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M54 48V12a4 4 0 0 0-8 0v29" stroke="currentColor" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
    <line x1="18" y1="16" x2="46" y2="16" stroke="currentColor" stroke-width="4"/>
    <line x1="18" y1="37" x2="46" y2="37" stroke="currentColor" stroke-width="4"/>
    <path d="M23 22.5h4.5l9 8H41" stroke="currentColor" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M23 30.5h4.5l9-8H41" stroke="currentColor" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
  const LIVE_GPS_SVG = `<svg class="live-gps-svg" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path d="M37.4 11.7A21 21 0 0 1 52.3 26.6" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"/>
    <path d="M52.3 37.4A21 21 0 0 1 37.4 52.3" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"/>
    <path d="M26.6 52.3A21 21 0 0 1 11.7 37.4" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"/>
    <path d="M11.7 26.6A21 21 0 0 1 26.6 11.7" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"/>
    <line x1="32" y1="6.5" x2="32" y2="15.5" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"/>
    <line x1="32" y1="48.5" x2="32" y2="57.5" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"/>
    <line x1="6.5" y1="32" x2="15.5" y2="32" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"/>
    <line x1="48.5" y1="32" x2="57.5" y2="32" stroke="currentColor" stroke-width="3.6" stroke-linecap="round"/>
    <path d="M32 22.5L39.5 38.5L32 35.2L24.5 38.5Z" stroke="currentColor" stroke-width="3.6" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
  const TRAINS_SEAT_SVG = `<svg class="trains-seat-svg" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <circle cx="21.5" cy="11.5" r="4.6" fill="currentColor"/>
    <path d="M8.5 12.6a3.1 3.1 0 0 1 6.1-.6l3.4 21.5h13.2a2.2 2.2 0 0 1 0 4.4H18.7l1.2 7.1h11.3a2 2 0 0 1 2 2v3.2h.6a1.6 1.6 0 0 1 1.6 1.6V56H14.2v-4.2a1.6 1.6 0 0 1 1.4-1.6L8.5 12.6Z" fill="currentColor"/>
    <path d="M20.2 20.5l1.6 10.6" stroke="currentColor" stroke-width="5.2" stroke-linecap="round"/>
    <path d="M20.8 21.2l3.8 8h8.6" stroke="currentColor" stroke-width="4.6" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M22.5 42.2h13.2l.8 11.3" stroke="currentColor" stroke-width="5.2" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M47.6 39v-2.2a1.8 1.8 0 0 1 1.8-1.8h3.2a1.8 1.8 0 0 1 1.8 1.8V39" stroke="currentColor" stroke-width="2.4"/>
    <path fill-rule="evenodd" clip-rule="evenodd" d="M46.2 38.5h9.6a3.2 3.2 0 0 1 3.2 3.2v11.1a3.2 3.2 0 0 1-3.2 3.2h-9.6a3.2 3.2 0 0 1-3.2-3.2V41.7a3.2 3.2 0 0 1 3.2-3.2Zm1.9 2.2a.9.9 0 0 0-.9.9v11.3a.9.9 0 0 0 1.8 0V41.6a.9.9 0 0 0-.9-.9Zm5.8 0a.9.9 0 0 0-.9.9v11.3a.9.9 0 0 0 1.8 0V41.6a.9.9 0 0 0-.9-.9Z" fill="currentColor"/>
  </svg>`;
  const FARE_TICKET_SVG = `<svg class="fare-ticket-svg" viewBox="0 0 132 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <path d="M15 4H117A11 11 0 0 1 128 15V23A9 9 0 0 0 128 41V49A11 11 0 0 1 117 60H15A11 11 0 0 1 4 49V41A9 9 0 0 0 4 23V15A11 11 0 0 1 15 4Z" stroke="currentColor" stroke-width="4.2" stroke-linejoin="round"/>
    <line x1="96" y1="6.5" x2="96" y2="57.5" stroke="currentColor" stroke-width="3.6" stroke-linecap="round" stroke-dasharray="4.2 5.2"/>
    <path fill-rule="evenodd" clip-rule="evenodd" d="M39 10H61A6 6 0 0 1 67 16V34A6 6 0 0 1 61 40H39A6 6 0 0 1 33 34V16A6 6 0 0 1 39 10ZM42.6 13.5H57.4A1.6 1.6 0 0 1 59 15.1A1.6 1.6 0 0 1 57.4 16.7H42.6A1.6 1.6 0 0 1 41 15.1A1.6 1.6 0 0 1 42.6 13.5ZM39 19H46.8A2 2 0 0 1 48.8 21V27.5A2 2 0 0 1 46.8 29.5H39A2 2 0 0 1 37 27.5V21A2 2 0 0 1 39 19ZM53.2 19H61A2 2 0 0 1 63 21V27.5A2 2 0 0 1 61 29.5H53.2A2 2 0 0 1 51.2 27.5V21A2 2 0 0 1 53.2 19ZM39.5 32.2A2.3 2.3 0 1 0 39.5 36.8A2.3 2.3 0 1 0 39.5 32.2ZM60.5 32.2A2.3 2.3 0 1 0 60.5 36.8A2.3 2.3 0 1 0 60.5 32.2Z" fill="currentColor"/>
    <path d="M40.5 42L34.5 53.5M59.5 42L65.5 53.5" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/>
    <path d="M39.2 44.5H60.8M37.4 48H62.6M35.6 51.5H64.4" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
  </svg>`;
  const REFUND_ICON_SVG = `<svg class="refund-icon-svg" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <g transform="translate(19 44) rotate(-45)">
      <rect x="-7" y="-4.5" width="14" height="9" rx="2" stroke="currentColor" stroke-width="3.2" stroke-linejoin="round"/>
      <circle cx="-3.4" cy="0" r="1.5" fill="currentColor"/>
    </g>
    <path d="M21.5 36.5C24 34 26.5 33.8 29.5 34.5H38.5A2.6 2.6 0 0 1 38.5 39.7H31.5" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M40.5 34.8L45.5 30.8A2.7 2.7 0 0 1 49.3 34.6L41.2 42.4C39.8 43.7 38.2 44.2 36 44.2H26.5" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M28.8 20.2A8.2 8.2 0 1 1 31.8 29.7" stroke="currentColor" stroke-width="3.2" stroke-linecap="round"/>
    <path d="M36.5 17.5V28.5M39 19.6C39 18.4 34 18.4 34 20.3C34 22.3 39 22.1 39 24.3C39 26.3 34 26.3 34 25" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/>
    <path d="M50.1 23A13.6 13.6 0 1 0 22.9 24.2" stroke="currentColor" stroke-width="3.2" stroke-linecap="round"/>
    <path d="M19.4 21.2L22.9 25L26.8 21.6" stroke="currentColor" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="49.7" cy="26.8" r="1.5" fill="currentColor"/>
    <circle cx="48.5" cy="30.2" r="1.5" fill="currentColor"/>
  </svg>`;
  const EMPTY_STATES = {
    fare: {
      code: "₹",
      iconHtml: FARE_TICKET_SVG,
      title: "No fare calculated yet",
      desc: "Select a train, boarding station, destination, and travel class above—or try a sample route below.",
      samples: [
        { label: "12301 · HWH → NDLS (3A)", train: "12301", from: "HWH", to: "NDLS", cls: "3A" },
        { label: "12951 · MMCT → NDLS (3A)", train: "12951", from: "MMCT", to: "NDLS", cls: "3A" },
        { label: "22436 · NDLS → BSB (CC)", train: "22436", from: "NDLS", to: "BSB", cls: "CC" }
      ]
    },
    refund: {
      code: "%",
      iconHtml: REFUND_ICON_SVG,
      title: "Estimate your IRCTC refund",
      desc: "Enter your train, ticket class, and drag the cancellation slider to inspect exact clerkage and cutoff slabs.",
      samples: [
        { label: "12951 · MMCT → NDLS (3A)", train: "12951", from: "MMCT", to: "NDLS", cls: "3A" },
        { label: "12301 · HWH → NDLS (3A)", train: "12301", from: "HWH", to: "NDLS", cls: "3A" }
      ]
    },
    pnr: {
      code: "PNR",
      iconHtml: PNR_TICKET_SVG,
      title: "Enter a 10-digit PNR number",
      desc: "Check live passenger confirmation status, chart preparation, and coach/berth allocation directly.",
      samples: []
    },
    station: {
      code: "FIDS",
      iconHtml: STATION_BOARD_SVG,
      title: "Inspect any station departure board",
      desc: "Search by station name or code to view live arrivals, platform signals, delays, and offline station insights.",
      samples: [
        { label: "NDLS · New Delhi", station: "NDLS" },
        { label: "SC · Secunderabad Jn", station: "SC" },
        { label: "AAM · Angadippuram", station: "AAM" }
      ]
    },
    "station-info": {
      code: "INFO",
      iconHtml: STATION_BOARD_SVG,
      title: "Explore any station profile",
      desc: "Search by station name or code to inspect grade, platforms, nearby hubs by grade, 24-hour halting pulse, and local timetable.",
      samples: [
        { label: "NDLS · New Delhi", station: "NDLS" },
        { label: "MMCT · Mumbai Central", station: "MMCT" },
        { label: "HWH · Howrah Jn", station: "HWH" }
      ]
    },
    live: {
      code: "GPS",
      iconHtml: LIVE_GPS_SVG,
      title: "Track a running train in real time",
      desc: "Enter a 5-digit train number to view its corridor position, next halt ETA, and station-by-station delays.",
      samples: [
        { label: "12951 · Mumbai Rajdhani", train: "12951" },
        { label: "12723 · Telangana Express", train: "12723" }
      ]
    },
    trains: {
      code: "⇄",
      iconHtml: TRAINS_SEAT_SVG,
      title: "Find direct trains & 6-day seat odds",
      desc: "Search any origin and destination pair to compare travel times and expand live class availability.",
      samples: [
        { label: "NDLS → MMCT", from: "NDLS", to: "MMCT" },
        { label: "SC → NDLS", from: "SC", to: "NDLS" }
      ]
    },
    train: {
      code: "INFO",
      iconHtml: LIVE_GPS_SVG,
      title: "Inspect any train route & telemetry",
      desc: "Search a 5-digit train number or name to open its interactive route map, commercial halts, and zone metadata.",
      samples: [
        { label: "12951 · Mumbai Rajdhani", train: "12951" },
        { label: "12301 · Howrah Rajdhani", train: "12301" },
        { label: "22436 · Vande Bharat Exp", train: "22436" }
      ]
    }
  };

  function renderEmptyState(kind) {
    const container = $(kind === "train" ? "train-info-result" : `${kind}-result`);
    const cfg = EMPTY_STATES[kind];
    if (!container || !cfg) return;
    const samplesHtml = cfg.samples.length
      ? `<div class="ghost-samples">${cfg.samples
          .map(
            (s, idx) =>
              `<button type="button" class="chip-btn" data-sample-kind="${esc(kind)}" data-sample-idx="${idx}">${esc(s.label)}</button>`
          )
          .join("")}</div>`
      : "";
    const iconMarkup = cfg.iconHtml
      ? `<div class="ghost-icon is-ticket">${cfg.iconHtml}</div>`
      : `<div class="ghost-icon">${esc(cfg.code)}</div>`;

    const emptyInner = `<div class="ghost-empty">
      ${iconMarkup}
      <h3>${esc(cfg.title)}</h3>
      <p>${esc(cfg.desc)}</p>
      ${samplesHtml}
    </div>`;

    container.innerHTML =
      kind === "fare" || kind === "refund"
        ? `<article class="bp-card"><div class="bp-accent-bar${kind === "refund" ? " is-refund" : ""}"></div><div class="bp-empty">${emptyInner}</div></article>`
        : emptyInner;

    container.querySelectorAll("[data-sample-kind]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sample = EMPTY_STATES[btn.dataset.sampleKind]?.samples[Number(btn.dataset.sampleIdx)];
        if (!sample) return;
        if (kind === "fare" || kind === "refund") {
          $(`${kind}-train`).value = sample.train;
          const loaded = await loadTrainRoute(kind, { force: true });
          if (loaded && sample.from) {
            $(`${kind}-from`).value = sample.from;
            populateTo(kind, sample.from);
            if (sample.to) $(`${kind}-to`).value = sample.to;
            if (sample.cls) $(`${kind}-class`).value = sample.cls;
            syncCalcBadges(kind);
            renderCalcClassTiles(kind);
            $(`${kind}-form`)?.requestSubmit();
          }
        } else if (kind === "station") {
          $("station-code").value = sample.station;
          $("station-form").requestSubmit();
        } else if (kind === "station-info") {
          openStationProfile(sample.station);
        } else if (kind === "live") {
          $("live-train").value = sample.train;
          $("live-form").requestSubmit();
        } else if (kind === "trains") {
          $("trains-from").value = sample.from;
          $("trains-to").value = sample.to;
          $("trains-form").requestSubmit();
        } else if (kind === "train") {
          openTrainInfo(sample.train);
        }
      });
    });
  }

  /* ---------- CATALOG & TRAIN AUTOCOMPLETE ---------- */
  async function loadCatalog() {
    try {
      const catalog = await STATIC.loadCatalog();
      state.trains = (catalog.trains || [])
        .map((train) => {
          const number = extractTrainNumber(train.n || train.train_number);
          const name = String(train.name || train.train_name || "").trim();
          return {
            number,
            name,
            nameLower: name.toLowerCase(),
            search: `${number} ${name}`.toLowerCase(),
            category: String(train.cat || train.category || "").trim(),
            classes: train.classes || []
          };
        })
        .filter((train) => train.number);
      state.catalogLoaded = true;
      state.surcharges = catalog.surcharges || null;
      populateTrainsCategories();
      ["fare", "refund"].forEach((k) => syncPay(k));
      autocompleteRefreshers.forEach((refresh) => refresh());
    } catch (error) {
      state.catalogLoaded = true;
      toast(`Catalog unavailable: ${error.message}`);
    }
  }

  function searchTrains(rawQuery, limit = 20) {
    const q = String(rawQuery || "")
      .replace(/[-–—]+/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
    if (!q) return state.trains.slice(0, limit);

    const tokens = q.split(" ").filter(Boolean);
    const exact = [];
    const prefix = [];
    const contains = [];

    for (const train of state.trains) {
      if (train.number === q || train.nameLower === q) exact.push(train);
      else if (train.number.startsWith(q) || train.nameLower.startsWith(q)) prefix.push(train);
      else if (tokens.every((token) => train.search.includes(token))) contains.push(train);
      if (exact.length + prefix.length >= limit && contains.length >= limit) break;
    }

    return [...exact, ...prefix, ...contains].slice(0, limit);
  }

  function initTrainAutocomplete(kind, onPick, customInputId = "", customMenuId = "") {
    const input = $(customInputId || `${kind}-train`);
    const menu = $(customMenuId || `${kind}-train-menu`);
    if (!input || !menu) return;

    let matches = [];
    let activeIndex = -1;

    function close() {
      menu.classList.remove("open");
      input.setAttribute("aria-expanded", "false");
      activeIndex = -1;
    }

    function selectTrain(train) {
      input.value = train.name ? `${train.number} - ${train.name}` : train.number;
      close();
      if (onPick) onPick(train);
      else loadTrainRoute(kind, { force: true });
    }

    function highlight(index) {
      const items = [...menu.querySelectorAll(".combo-item")];
      if (!items.length) return;
      activeIndex = (index + items.length) % items.length;
      items.forEach((el, i) => el.classList.toggle("active", i === activeIndex));
      items[activeIndex].scrollIntoView({ block: "nearest" });
    }

    function render() {
      matches = searchTrains(input.value, 20);
      activeIndex = -1;

      if (!state.catalogLoaded && !state.trains.length) {
        menu.innerHTML = `<div class="combo-empty">Loading train catalog…</div>`;
      } else if (!matches.length) {
        menu.innerHTML = `<div class="combo-empty">No matching trains found</div>`;
      } else {
        menu.innerHTML = matches
          .map(
            (train, idx) => `<button type="button" class="combo-item" role="option" data-idx="${idx}">
              <span class="combo-num">${esc(train.number)}</span>
              <span class="combo-name">${esc(train.name || "Unnamed Train")}</span>
            </button>`
          )
          .join("");
      }

      menu.classList.add("open");
      input.setAttribute("aria-expanded", "true");
    }

    autocompleteRefreshers.push(() => {
      if (menu.classList.contains("open")) render();
    });

    input.addEventListener("focus", render);
    input.addEventListener("input", render);

    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        if (!menu.classList.contains("open")) render();
        highlight(activeIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        if (!menu.classList.contains("open")) render();
        highlight(activeIndex - 1);
      } else if (event.key === "Enter" && menu.classList.contains("open")) {
        if (activeIndex >= 0 && matches[activeIndex]) {
          event.preventDefault();
          selectTrain(matches[activeIndex]);
        } else if (matches.length === 1) {
          event.preventDefault();
          selectTrain(matches[0]);
        } else {
          close();
        }
      } else if (event.key === "Escape") {
        close();
      }
    });

    menu.addEventListener("mousedown", (event) => {
      const btn = event.target.closest(".combo-item");
      if (!btn) return;
      event.preventDefault();
      const train = matches[Number(btn.dataset.idx)];
      if (train) selectTrain(train);
    });

    document.addEventListener("click", (event) => {
      if (!input.contains(event.target) && !menu.contains(event.target)) close();
    });
  }

  function routeStations(data) {
    const route = data.route || data.timetable || data.stations || [];
    const parsed = route
      .map((item) => {
        if (typeof item === "string") return { code: item.toUpperCase(), name: "" };
        const code = String(item.station_code || item.code || item.station || "").toUpperCase();
        const name = item.station_name || item.name || "";
        return {
          code,
          name,
          distance: item.distance_km ?? item.distance ?? "",
          arrival: item.arrival || "",
          departure: item.departure || "",
          day: item.day ?? ""
        };
      })
      .filter((item) => item.code);

    const norm = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const halts = parsed.filter((st, idx) => {
      if (idx === 0 || idx === parsed.length - 1) return true;
      const arr = norm(st.arrival);
      const dep = norm(st.departure);
      if (!arr || !dep || arr === "-" || dep === "-") return false;
      return arr !== dep;
    });
    return halts.length >= 2 ? halts : parsed;
  }

  function setOptions(select, stations, placeholder = "Select station") {
    select.innerHTML =
      `<option value="">${esc(placeholder)}</option>` +
      stations
        .map(
          (station) =>
            `<option value="${esc(station.code)}"${
              station.distance !== undefined && station.distance !== "" ? ` data-sub="${esc(station.distance)} km"` : ""
            }>${esc(stationLabel(station))}</option>`
        )
        .join("");
  }

  async function loadTrainRoute(kind, { force = false } = {}) {
    const input = $(`${kind}-train`);
    const from = $(`${kind}-from`);
    const to = $(`${kind}-to`);
    const classSelect = $(`${kind}-class`);
    const routeKey = kind === "fare" ? "fareRoute" : "refundRoute";

    let number = extractTrainNumber(input.value);
    if (!/^\d{5}$/.test(number)) {
      const query = String(input.value || "")
        .replace(/[-–—]+/g, " ")
        .replace(/\s+/g, " ")
        .trim()
        .toLowerCase();
      const match = state.trains.find(
        (train) => train.nameLower === query || train.nameLower.includes(query) || train.number === query
      );
      if (match) number = match.number;
    }

    if (!/^\d{5}$/.test(number)) {
      routeReqToken[kind]++;
      state[routeKey] = null;
      state.loadedTrain[kind] = "";
      calcUi.loadedTrainData[kind] = null;
      setOptions(from, [], "Select train first");
      setOptions(to, [], "Select from first");
      classSelect.innerHTML = `<option value="">Select class</option>`;
      syncCalcBadges(kind);
      renderCalcClassTiles(kind);
      return false;
    }

    if (!force && state.loadedTrain[kind] === number && (state[routeKey] || []).length) {
      return true;
    }

    const token = ++routeReqToken[kind];
    try {
      const data = await STATIC.loadTrain(number);
      if (token !== routeReqToken[kind]) return false;
      if (!data) throw new Error(`Train ${number} not found in static timetable.`);
      const route = routeStations(data);
      state[routeKey] = route;
      state.loadedTrain[kind] = number;
      calcUi.loadedTrainData[kind] = data;
      setOptions(from, route, "Select station");
      setOptions(to, [], "Select from first");

      const classes = data.classes || data.available_classes || [];
      classSelect.innerHTML =
        `<option value="">Select class</option>` +
        classes
          .map((cls) => {
            const code = String(cls).trim().toUpperCase();
            return `<option value="${esc(code)}">${esc(cls)}</option>`;
          })
          .join("");
      if (classes.length) {
        const firstCode = String(classes[0]).trim().toUpperCase();
        classSelect.value = firstCode;
      }

      input.value = data.train_name ? `${number} - ${data.train_name}` : number;
      if (route.length >= 2) {
        from.value = route[0].code;
        populateTo(kind, route[0].code);
        to.value = route[route.length - 1].code;
      }
      syncCalcBadges(kind);
      renderCalcClassTiles(kind);
      scheduleAutoCalc(kind);
      toast(`Loaded ${route.length} stops for ${number}`);
      return true;
    } catch (error) {
      if (token !== routeReqToken[kind]) return false;
      state[routeKey] = null;
      state.loadedTrain[kind] = "";
      calcUi.loadedTrainData[kind] = null;
      setOptions(from, [], "Select train first");
      setOptions(to, [], "Select from first");
      classSelect.innerHTML = `<option value="">Select class</option>`;
      syncCalcBadges(kind);
      renderCalcClassTiles(kind);
      toast(error.message);
      return false;
    }
  }

  function populateTo(kind, fromCode) {
    const route = state[kind === "fare" ? "fareRoute" : "refundRoute"] || [];
    const to = $(`${kind}-to`);
    const code = String(fromCode || "").toUpperCase();
    if (!route.length || !code) {
      setOptions(to, [], "Select from first");
      syncCalcBadges(kind);
      return;
    }
    const index = route.findIndex((station) => station.code === code);
    const prevTo = to.value;
    setOptions(to, route, "Select station");
    [...to.options].forEach((option) => {
      if (!option.value) return;
      const optionIndex = route.findIndex((station) => station.code === option.value);
      option.disabled = optionIndex <= index;
    });
    const prevIdx = route.findIndex((station) => station.code === prevTo);
    if (prevTo && prevIdx > index) {
      to.value = prevTo;
    } else {
      to.value = "";
    }
    syncCalcBadges(kind);
  }

  /* ---------- TAB SWITCHING & POLLING LIFECYCLE ---------- */
  let mapExplorer = null;

  function ensureMapExplorer() {
    const host = $("map-tool");
    if (!host || !window.RailMapExplorer) return null;
    if (!mapExplorer) {
      mapExplorer = new window.RailMapExplorer.MapExplorer(host, {
        loadData: () => ensureMapData(),
        onOpenInfo: (code) => openStationByCode(code),
        onOpenDepartures: (code, name) => {
          setTab("station");
          const input = $("station-code");
          if (input) input.value = name ? `${code} - ${name}` : code;
          showStation({ code, name: name || code });
        },
        onOpenTrainsFrom: (code, name) => {
          setTab("trains");
          const fromInput = $("trains-from");
          if (fromInput) fromInput.value = name ? `${code} - ${name}` : code;
          $("trains-to")?.focus();
        }
      });
    }
    return mapExplorer;
  }

  function setTab(tab, updateHash = true) {
    const validTabs = ["fare", "refund", "pnr", "station", "station-info", "live", "trains"];
    if ($("train-tool")) validTabs.push("train");
    if ($("map-tool")) validTabs.push("map");
    const valid = validTabs.includes(tab) ? tab : "fare";
    document.querySelectorAll(".tab").forEach((button) => {
      button.classList.toggle("active", button.dataset.tab === valid);
    });

    document.querySelectorAll(".tool").forEach((tool) => tool.classList.remove("active"));
    $(`${valid}-tool`)?.classList.add("active");
    document.querySelector(".app-shell")?.classList.toggle("is-map-tab", valid === "map");

    if (valid === "map") {
      ensureMapExplorer()?.init();
    }

    if (valid !== "live") {
      pauseLiveTimer();
    } else if ($("live-auto-refresh")?.checked && lastLiveSearch && !liveTimer) {
      startLiveTimer();
    }

    if (updateHash && location.hash !== `#${valid}`) {
      history.pushState(null, "", `#${valid}`);
    }

    if (window.matchMedia("(max-width: 820px)").matches) {
      document.querySelector(".mnav-btn.tab.active")?.scrollIntoView({ inline: "nearest", block: "nearest" });
    }
    updateMobileSummary();
  }

  /* ---------- MOBILE CHROME (scrollable bottom nav + sticky summaries) ---------- */
  // Sticky summary mirrors the rendered result (fare/refund hero, live stats
  // tiles); no fare or live-state logic lives here, it only reads the DOM.
  function updateMobileSummary() {
    const bar = $("mobile-summary-bar");
    if (!bar) return;
    const activeId = document.querySelector(".tool.active")?.id || "";
    let value = null;
    let label = "";
    let statusCls = "";
    if (activeId === "fare-tool") {
      value = document.querySelector("#fare-result .bp-hero-value")?.textContent.trim() || null;
      label = "Fare total";
    } else if (activeId === "refund-tool") {
      value = document.querySelector("#refund-result .bp-refund-hero-value")?.textContent.trim() || null;
      label = "Net refund";
    } else if (activeId === "live-tool") {
      const stat = (name) => {
        const tile = [...document.querySelectorAll("#live-result .rr-stat")].find(
          (el) => el.querySelector(".rr-stat-label")?.textContent.trim() === name
        );
        const valEl = tile?.querySelector(".rr-stat-value");
        return { text: valEl?.textContent.trim() || "", cls: valEl?.className || "" };
      };
      const status = stat("Live Status");
      const loc = stat("Current Location");
      const next = stat("Next Halt + ETA");
      const trainNo = document.querySelector("#live-result .train-no-pill")?.textContent.trim() || "";
      if (loc.text && loc.text !== "—") {
        label = [trainNo, status.text].filter(Boolean).join(" · ") || "Live train";
        value = loc.text;
        if (next.text && next.text !== "—" && next.text !== "Destination Reached") {
          const withNext = `${loc.text} · Next ${next.text}`;
          const codeMatch = loc.text.match(/\(([^)]+)\)$/);
          value = withNext.length > 28 && codeMatch ? `${codeMatch[1]} · Next ${next.text}` : withNext;
        }
        statusCls = ["is-late", "is-severe", "is-ontime"].find((c) => status.cls.includes(c)) || "";
      }
    }
    bar.hidden = !value;
    document.body.classList.toggle("has-mobile-summary", Boolean(value));
    if (value) {
      const labelEl = $("mobile-summary-label");
      const valueEl = $("mobile-summary-value");
      const goEl = $("mobile-summary-go");
      if (labelEl) labelEl.textContent = label;
      if (valueEl) {
        valueEl.textContent = value;
        valueEl.className = `mobile-summary-value${activeId === "live-tool" ? " is-live" : ""}${statusCls ? ` ${statusCls}` : ""}`;
      }
      if (goEl) goEl.textContent = activeId === "live-tool" ? "Details ↓" : "Breakdown ↓";
    }
  }

  // Centre the train's current-station row in the live timeline. Shared by
  // the summary strip's Details button and the timeline's floating jump.
  function scrollToLiveCurrent() {
    const row = $("rr-current-row") || document.querySelector("#live-result .rr-row.is-current");
    if (!row) return false;
    row.scrollIntoView({ behavior: "smooth", block: "center" });
    return true;
  }

  function initMobileChrome() {
    $("mobile-summary-go")?.addEventListener("click", () => {
      const activeId = document.querySelector(".tool.active")?.id || "";
      if (activeId === "live-tool" && scrollToLiveCurrent()) return;
      const targetId = activeId === "refund-tool" ? "refund-result" : activeId === "live-tool" ? "live-result" : "fare-result";
      $(targetId)?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    const observer = new MutationObserver(() => updateMobileSummary());
    ["fare-result", "refund-result", "live-result"].forEach((id) => {
      const host = $(id);
      if (host) observer.observe(host, { childList: true, subtree: true, characterData: true });
    });
    updateMobileSummary();
  }

  /* ---------- FARE & REFUND SPLIT-PANE + BOARDING-PASS STATEMENTS ---------- */
  const CLASS_LABELS = {
    "1A": "AC First Class",
    "2A": "AC 2-Tier",
    "3A": "AC 3-Tier",
    "3E": "AC 3 Economy",
    SL: "Sleeper",
    CC: "AC Chair Car",
    EC: "Exec Chair Car",
    "2S": "Second Sitting",
    FC: "First Class",
    EA: "Anubhuti",
    EV: "Vistadome",
    VS: "Vistadome AC"
  };

  const calcUi = {
    fareShowUnused: false,
    refundOriginalExpanded: false,
    refundOnlineExpanded: false,
    loadedTrainData: { fare: null, refund: null },
    lastFareCtx: null,
    lastRefundCtx: null,
    swapRot: { fare: 0, refund: 0 },
    autoTimer: { fare: null, refund: null },
    classTileToken: { fare: 0, refund: 0 },
    decayToken: 0,
    decayCacheKey: "",
    decayCacheSims: null,
    modalTrigger: null
  };

  function inrFmt(value, forceDecimals = false) {
    const num = Number(value);
    if (!Number.isFinite(num)) return "—";
    const abs = Math.abs(num);
    const hasDec = forceDecimals || Math.abs(abs % 1) > 0.004;
    return `₹${abs.toLocaleString("en-IN", {
      minimumFractionDigits: hasDec ? 2 : 0,
      maximumFractionDigits: 2
    })}`;
  }

  function isGsr41eTrain(trainData, clsCode) {
    if (!trainData) return false;
    const cat = String(trainData.category || "").trim().toLowerCase();
    const name = String(trainData.train_name || "").trim().toLowerCase();
    const cls = String(clsCode || "").trim().toUpperCase();
    if (cat === "amrit bharat" || cat === "amrit bharat ii" || /amrit\s*bharat/i.test(name)) return true;
    if (cat === "vande bharat sleeper") return true;
    if (/vande\s*bharat.*sleeper|vb\s*sleeper/i.test(name)) return true;
    if (cat === "vande bharat" && (["SL", "3A", "3E", "2A", "1A"].includes(cls) || /sleeper/i.test(name))) return true;
    return false;
  }

  function getRouteStop(kind, code) {
    const route = state[kind === "fare" ? "fareRoute" : "refundRoute"] || [];
    const target = String(code || "").toUpperCase();
    return route.find((st) => st.code === target) || null;
  }

  function getRouteDistance(kind, fromCode, toCode) {
    const a = getRouteStop(kind, fromCode);
    const b = getRouteStop(kind, toCode);
    if (!a || !b) return null;
    const d1 = Number(a.distance);
    const d2 = Number(b.distance);
    if (!Number.isFinite(d1) || !Number.isFinite(d2)) return null;
    const diff = Math.round(Math.abs(d2 - d1));
    return diff > 0 ? diff : null;
  }

  function formatPaxLabel(adults, children) {
    return `${adults} Adult${adults === 1 ? "" : "s"}${children > 0 ? `, ${children} Child${children === 1 ? "" : "ren"}` : ""}`;
  }

  function syncPillGroup(groupSelector, dataAttr, value) {
    const target = String(value || "").trim();
    document.querySelectorAll(groupSelector).forEach((btn) => {
      const match = String(btn.getAttribute(dataAttr) || "") === target;
      btn.classList.toggle("is-active", match);
      btn.setAttribute("aria-pressed", match ? "true" : "false");
    });
  }

  function syncCalcBadges(kind) {
    const trainData = calcUi.loadedTrainData[kind];
    const fromCode = $(`${kind}-from`)?.value || "";
    const toCode = $(`${kind}-to`)?.value || "";
    const clsCode = $(`${kind}-class`)?.value || "";
    const quota = $(`${kind}-quota`)?.value || "GN";
    const dist = getRouteDistance(kind, fromCode, toCode);

    const trainBadge = $(`${kind}-train-badge`);
    if (trainBadge) {
      if (trainData) {
        const parts = [trainData.category || `Train ${trainData.train_number || ""}`];
        if (trainData.zone_code) parts.push(trainData.zone_code);
        if (trainData.train_status === "HISTORICAL") parts.push("Historical");
        trainBadge.textContent = parts.join(" · ");
      } else {
        trainBadge.textContent = "Select train";
      }
      trainBadge.classList.toggle("is-accent", Boolean(trainData) && trainData.train_status !== "HISTORICAL");
      trainBadge.classList.toggle("is-warn", trainData?.train_status === "HISTORICAL");
    }

    const swapBtn = $(`${kind}-swap`);
    if (swapBtn) {
      swapBtn.title = trainData?.return_train
        ? `Switch to return train ${trainData.return_train}`
        : "Swap stations (if available)";
    }

    const distPill = $(`${kind}-distance-pill`);
    if (distPill) distPill.textContent = dist ? `${dist.toLocaleString("en-IN")} km` : "— km";

    syncPillGroup(`[data-${kind}-quota]`, `data-${kind}-quota`, quota);

    if (kind === "fare") {
      const adults = Math.max(1, parseInt($("fare-adults")?.value, 10) || 1);
      const children = Math.max(0, parseInt($("fare-children")?.value, 10) || 0);
      const paxHint = $("fare-pax-hint");
      if (paxHint) paxHint.textContent = formatPaxLabel(adults, children);
      const clsHint = $("fare-class-hint");
      if (clsHint) {
        clsHint.textContent = fromCode && toCode ? `${fromCode} → ${toCode}` : "Pick route for fares";
      }
    } else {
      const status = $("refund-status")?.value || "confirmed";
      syncPillGroup("[data-refund-status]", "data-refund-status", status);
      const gsrBadge = $("refund-gsr-badge");
      if (gsrBadge) gsrBadge.hidden = !isGsr41eTrain(trainData, clsCode);
      const warn = $("refund-tatkal-warn");
      if (warn) {
        warn.hidden = !(status === "confirmed" && (quota === "TATKAL" || quota === "PREMIUM_TATKAL"));
      }
    }
  }

  function scheduleAutoCalc(kind, delayMs = 90) {
    clearTimeout(calcUi.autoTimer[kind]);
    calcUi.autoTimer[kind] = setTimeout(() => {
      const train = extractTrainNumber($(`${kind}-train`)?.value || "");
      const from = $(`${kind}-from`)?.value || "";
      const to = $(`${kind}-to`)?.value || "";
      const cls = $(`${kind}-class`)?.value || "";
      if (!train || !from || !to || !cls) return;
      if (kind === "fare") calculateFare(null, { silentEmpty: true });
      else calculateRefund(null, { silentEmpty: true });
    }, delayMs);
  }

  async function renderCalcClassTiles(kind) {
    const grid = $(`${kind}-class-grid`);
    const select = $(`${kind}-class`);
    if (!grid || !select) return;

    const trainData = calcUi.loadedTrainData[kind];
    const classes = [...select.options].map((o) => o.value).filter(Boolean);
    if (!trainData || !classes.length) {
      grid.innerHTML = `<div class="calc-class-empty">${
        kind === "fare"
          ? "Choose a train above to load its available travel classes and live per-adult fares."
          : "Choose a train above to load its classes and applicable flat cancellation charges."
      }</div>`;
      return;
    }

    const activeCls = select.value || classes[0];
    if (!select.value && classes[0]) select.value = classes[0];

    const fromCode = $(`${kind}-from`)?.value || "";
    const toCode = $(`${kind}-to`)?.value || "";
    const quota = $(`${kind}-quota`)?.value || "GN";
    const gsrMode = kind === "refund" && isGsr41eTrain(trainData, activeCls);
    const flatCharges = state.surcharges?.cancellation?.confirmed_ticket?.flat_charge || {};

    grid.innerHTML = classes
      .map((code) => {
        const isActive = code === activeCls;
        const label = CLASS_LABELS[code] || code;
        const subRight =
          kind === "refund"
            ? isGsr41eTrain(trainData, code)
              ? `<span class="class-tile-tag">25%</span>`
              : `<span class="class-tile-tag">${flatCharges[code] != null ? `₹${flatCharges[code]}` : "Flat"}</span>`
            : isActive
            ? `<span class="class-tile-dot"></span>`
            : "";
        return `<button type="button" class="class-tile${isActive ? " is-active" : ""}" data-calc-cls="${esc(code)}" data-calc-kind="${kind}" aria-pressed="${isActive ? "true" : "false"}">
          <div class="class-tile-top">
            <span class="class-tile-code">${esc(code)}</span>
            ${subRight}
          </div>
          <span class="class-tile-name">${esc(label)}</span>
          ${kind === "fare" ? `<span class="class-tile-price" data-cls-price="${esc(code)}">—</span>` : `<span class="class-tile-price">${gsrMode && isGsr41eTrain(trainData, code) ? "G.S.R. 41(E)" : "Standard slab"}</span>`}
        </button>`;
      })
      .join("");

    grid.querySelectorAll("[data-calc-cls]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const picked = btn.dataset.calcCls;
        select.value = picked;
        syncCalcBadges(kind);
        grid.querySelectorAll("[data-calc-cls]").forEach((el) => {
          const on = el.dataset.calcCls === picked;
          el.classList.toggle("is-active", on);
          el.setAttribute("aria-pressed", on ? "true" : "false");
        });
        scheduleAutoCalc(kind, 20);
      });
    });

    if (kind === "fare" && fromCode && toCode) {
      const token = ++calcUi.classTileToken.fare;
      const tNum = extractTrainNumber($("fare-train")?.value || "");
      const dateVal = $("fare-date")?.value || "";
      const pmode = $("fare-pmode")?.value || 2;
      const pay = $("fare-payment")?.value || "upi";
      const gw = $("fare-gateway")?.value || "irctc_ipay";
      const prices = await Promise.all(
        classes.map(async (code) => {
          try {
            const res = await STATIC.calculateFare({
              train: tNum,
              from: fromCode,
              to: toCode,
              class: code,
              quota,
              payment_method: pay,
              pmode,
              gateway: gw,
              date: dateVal,
              adults: 1,
              children: 0
            });
            if (res && !res.error) {
              const val = Number(res.ticket_subtotal ?? res.total ?? 0);
              return [code, inrFmt(val)];
            }
          } catch (_) {}
          return [code, "—"];
        })
      );
      if (token !== calcUi.classTileToken.fare) return;
      prices.forEach(([code, text]) => {
        const span = grid.querySelector(`[data-cls-price="${code}"]`);
        if (span) span.textContent = text;
      });
    }
  }

  async function swapCalcRoute(kind) {
    const fromEl = $(`${kind}-from`);
    const toEl = $(`${kind}-to`);
    const clsEl = $(`${kind}-class`);
    const route = state[kind === "fare" ? "fareRoute" : "refundRoute"] || [];
    const icon = $(`${kind}-swap-icon`);
    calcUi.swapRot[kind] += 180;
    if (icon) icon.style.transform = `rotate(${calcUi.swapRot[kind]}deg)`;
    if (!fromEl?.value || !toEl?.value || !route.length) return;

    const oldFrom = fromEl.value;
    const oldTo = toEl.value;
    const oldCls = clsEl?.value || "";
    const fromIdx = route.findIndex((s) => s.code === oldFrom);
    const toIdx = route.findIndex((s) => s.code === oldTo);
    if (toIdx < fromIdx) {
      fromEl.value = oldTo;
      populateTo(kind, oldTo);
      toEl.value = oldFrom;
      syncCalcBadges(kind);
      renderCalcClassTiles(kind);
      scheduleAutoCalc(kind, 20);
      return;
    }

    const trainData = calcUi.loadedTrainData[kind];
    const retNo = String(trainData?.return_train || "").trim();
    if (/^\d{5}$/.test(retNo)) {
      try {
        const retData = await STATIC.loadTrain(retNo);
        if (retData) {
          $(`${kind}-train`).value = retNo;
          const loaded = await loadTrainRoute(kind, { force: true });
          if (loaded) {
            const retRoute = state[kind === "fare" ? "fareRoute" : "refundRoute"] || [];
            const rFromIdx = retRoute.findIndex((s) => s.code === oldTo);
            const rToIdx = retRoute.findIndex((s) => s.code === oldFrom);
            if (rFromIdx >= 0 && rToIdx > rFromIdx) {
              $(`${kind}-from`).value = oldTo;
              populateTo(kind, oldTo);
              $(`${kind}-to`).value = oldFrom;
            }
            if (oldCls && [...($(`${kind}-class`)?.options || [])].some((o) => o.value === oldCls)) {
              $(`${kind}-class`).value = oldCls;
            }
            syncCalcBadges(kind);
            renderCalcClassTiles(kind);
            scheduleAutoCalc(kind, 20);
            toast(`Switched to return train ${retNo} (${$(`${kind}-from`).value} → ${$(`${kind}-to`).value})`);
            return;
          }
        }
      } catch (_) {}
      toast(`Return train ${retNo} isn't in the offline timetable yet.`);
      return;
    }

    const trainNo = state.loadedTrain[kind] || "This train";
    toast(`${trainNo} runs ${oldFrom} → ${oldTo} one-way. Search the return train to reverse.`);
  }

  function buildFareCliSummary(ctx) {
    const { data, train, adults, children, paymentLabel } = ctx;
    const pad = (l, v) => `${l.padEnd(26, " ")} ${String(v).padStart(12, " ")}`;
    const baseTotal = Number(data.base_total ?? data.base_fare ?? 0);
    const tatkalTotal = Number(data.tatkal_total ?? data.tatkal_charge ?? 0);
    const sfTotal = Number(data.superfast_total ?? data.superfast_surcharge ?? 0);
    const resvTotal = Number(data.reservation_total ?? data.reservation_fee ?? 0);
    const gstTotal = Number(data.gst_on_fare_total ?? data.gst_on_fare ?? 0);
    const rounding = Number(data.rounding_adjustment || 0);
    const subtotal = Number(data.ticket_subtotal ?? baseTotal + tatkalTotal + sfTotal + resvTotal + gstTotal + rounding);
    const cfee = Number(data.convenience_fee || 0);
    const cfeeGst = Number(data.convenience_fee_gst || 0);
    const pgFee = Number(data.payment_gateway_charge || 0);
    const pgGst = Number(data.payment_gateway_gst || 0);
    const grand = Number(data.total ?? subtotal + cfee + cfeeGst + pgFee + pgGst);
    const lines = [
      `┌────────────────────────────────────────┐`,
      `│ RAILCLI // FARE BREAKDOWN              │`,
      `├────────────────────────────────────────┤`,
      `  Train : ${data.train_number || train} ${data.train_name || ""}`.trimEnd(),
      `  Route : ${data.from_station} -> ${data.to_station}${data.distance_km ? ` (${data.distance_km} km)` : ""}`,
      `  Class : ${data.class} | Quota: ${formatQuota(data.quota)}`,
      `  Pax   : ${formatPaxLabel(adults, children)}`,
      `  Pay   : ${paymentLabel}${GWL[data.gateway] ? ` via ${GWL[data.gateway]}` : ""}`,
      `├────────────────────────────────────────┤`,
      `  ${pad("Base fare", inrFmt(baseTotal))}`
    ];
    if (tatkalTotal > 0) lines.push(`  ${pad(["PREMIUM_TATKAL", "PT"].includes(data.quota) ? "Premium Tatkal (starts at)" : "Tatkal charge", inrFmt(tatkalTotal))}`);
    if (sfTotal > 0) lines.push(`  ${pad("Superfast surcharge", inrFmt(sfTotal))}`);
    if (resvTotal > 0) lines.push(`  ${pad("Reservation fee", inrFmt(resvTotal))}`);
    if (gstTotal > 0) lines.push(`  ${pad("GST on fare (5%)", inrFmt(gstTotal))}`);
    if (rounding !== 0) lines.push(`  ${pad("Rounding (to ₹5)", inrFmt(rounding))}`);
    lines.push(`  ${pad("Ticket subtotal", inrFmt(subtotal))}`);
    lines.push(`  ${pad("Convenience fee + GST", inrFmt(cfee + cfeeGst, true))}`);
    if (pgFee + pgGst > 0) lines.push(`  ${pad("Gateway charge + GST", inrFmt(pgFee + pgGst, true))}`);
    lines.push(`├────────────────────────────────────────┤`);
    lines.push(`  ${pad("GRAND TOTAL", inrFmt(grand, true))}`);
    lines.push(`└────────────────────────────────────────┘`);
    lines.push(`CLI: python main.py fare ${data.train_number || train} ${data.from_station} ${data.to_station} ${data.class} ${data.quota} ${$("fare-payment")?.value || "upi"} ${data.gateway || "irctc_ipay"} "" "${$("fare-date")?.value || ""}" ${$("fare-pmode")?.value || 2} ${adults} ${children}`);
    return lines.join("\n");
  }

  function buildRefundCliSummary(ctx) {
    const { data, train, hrs, pax } = ctx;
    const pad = (l, v) => `${l.padEnd(26, " ")} ${String(v).padStart(12, " ")}`;
    const count = Math.max(1, Number(data.num_passengers || pax || 1));
    const totalPaid = Number(data.total_paid || 0);
    const cancelTotal = Number(data.cancellation_charge_per_pax || 0) * count;
    const cancelGst = Number(data.cancellation_gst_per_pax || 0) * count;
    const nonRefund = Number(data.non_refundable_fees || 0);
    const totalDed = Number(data.total_deducted ?? cancelTotal + cancelGst + nonRefund);
    const net = Number(data.net_refund_total ?? 0);
    const rate = totalPaid > 0 ? Math.round((net / totalPaid) * 100) : 0;
    const lines = [
      `┌────────────────────────────────────────┐`,
      `│ RAILCLI // REFUND STATEMENT            │`,
      `├────────────────────────────────────────┤`,
      `  Train  : ${data.train_number || train} ${data.train_name || ""}`.trimEnd(),
      `  Route  : ${data.from_station} -> ${data.to_station}`,
      `  Ticket : ${data.class} | ${formatQuota(data.quota)} | ${formatStatusShort(data.status)} | ${count} pax`,
      `  Timing : Cancelled ${hrs}h before departure`,
      `├────────────────────────────────────────┤`,
      `  ${pad("Total paid", inrFmt(totalPaid, true))}`,
      `  ${pad("Cancellation charge", cancelTotal ? `-${inrFmt(cancelTotal)}` : "—")}`
    ];
    if (cancelGst > 0) lines.push(`  ${pad("GST on cancel (5%)", `-${inrFmt(cancelGst)}`)}`);
    lines.push(`  ${pad("Non-refundable fees", nonRefund ? `-${inrFmt(nonRefund, true)}` : "—")}`);
    lines.push(`  ${pad("Total deducted", `-${inrFmt(totalDed, true)}`)}`);
    lines.push(`├────────────────────────────────────────┤`);
    lines.push(`  ${pad("NET REFUND", inrFmt(net))}`);
    lines.push(`  ${pad("RECOVERY RATE", `${rate}%`)}`);
    lines.push(`└────────────────────────────────────────┘`);
    lines.push(`CLI: python main.py refund ${data.train_number || train} ${data.from_station} ${data.to_station} ${data.class} ${data.quota} ${$("refund-payment")?.value || "upi"} ${data.gateway || "irctc_ipay"} "" "" ${hrs} ${data.status || "confirmed"} ${count} ${$("refund-pmode")?.value || 2}`);
    return lines.join("\n");
  }

  async function copySummaryText(text, msg = "Copied CLI summary to clipboard") {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        toast(msg);
        return;
      }
    } catch (_) {}
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      toast(msg);
    } catch (_) {
      toast("Unable to copy summary.");
    }
    ta.remove();
  }

  function closeCompareModal() {
    const modal = $("calc-compare-modal");
    if (!modal) return;
    modal.hidden = true;
    calcUi.modalTrigger?.focus?.();
    calcUi.modalTrigger = null;
  }

  async function openCompareModal(kind, triggerEl = null) {
    const modal = $("calc-compare-modal");
    const title = $("calc-compare-title");
    const sub = $("calc-compare-sub");
    const thead = $("calc-compare-thead");
    const tbody = $("calc-compare-tbody");
    const hint = $("calc-compare-hint");
    if (!modal || !thead || !tbody) return;

    calcUi.modalTrigger = triggerEl;
    modal.hidden = false;

    if (kind === "fare") {
      const ctx = calcUi.lastFareCtx;
      if (!ctx) return closeCompareModal();
      const { data, train, adults, children } = ctx;
      const classes = [...($("fare-class")?.options || [])].map((o) => o.value).filter(Boolean);
      title.textContent = "Compare All Classes";
      sub.textContent = `${data.train_number || train} ${data.train_name || ""} • ${formatQuota(data.quota)} • ${formatPaxLabel(adults, children)}`;
      hint.textContent = "Click any class row to switch immediately";
      thead.innerHTML = `<tr>
        <th>Class</th>
        <th>Base</th>
        <th class="calc-col-hide-sm">Charges + GST</th>
        <th class="calc-col-hide-sm">Online Fees</th>
        <th>Grand Total</th>
      </tr>`;
      tbody.innerHTML = `<tr><td colspan="5" style="text-align:center;color:var(--muted);">Calculating all classes…</td></tr>`;

      const rows = await Promise.all(
        classes.map(async (cls) => {
          const res = await STATIC.calculateFare({
            train: data.train_number || train,
            from: data.from_station,
            to: data.to_station,
            class: cls,
            quota: data.quota,
            payment_method: $("fare-payment").value,
            pmode: $("fare-pmode").value,
            gateway: $("fare-gateway").value,
            date: $("fare-date").value,
            adults,
            children
          });
          return { cls, res };
        })
      );

      tbody.innerHTML = rows
        .map(({ cls, res }) => {
          if (!res || res.error) return "";
          const active = cls === data.class;
          const base = Number(res.base_total ?? res.base_fare ?? 0);
          const extra =
            Number(res.tatkal_total ?? res.tatkal_charge ?? 0) +
            Number(res.superfast_total ?? res.superfast_surcharge ?? 0) +
            Number(res.reservation_total ?? res.reservation_fee ?? 0) +
            Number(res.gst_on_fare_total ?? res.gst_on_fare ?? 0) +
            Number(res.rounding_adjustment || 0);
          const online =
            Number(res.convenience_fee || 0) +
            Number(res.convenience_fee_gst || 0) +
            Number(res.payment_gateway_charge || 0) +
            Number(res.payment_gateway_gst || 0);
          return `<tr data-pick-fare-cls="${esc(cls)}" class="${active ? "is-current" : ""}">
            <td><strong>${esc(cls)}</strong> <span style="color:var(--muted);font-size:12px;">${esc(CLASS_LABELS[cls] || cls)}</span>${active ? ` <span class="bp-chip" style="margin-left:6px;color:var(--accent-bright);border-color:var(--accent-border);">Active</span>` : ""}</td>
            <td>${inrFmt(base)}</td>
            <td class="calc-col-hide-sm">${inrFmt(extra)}</td>
            <td class="calc-col-hide-sm">${inrFmt(online, true)}</td>
            <td style="font-weight:700;color:var(--accent-bright);">${inrFmt(Number(res.total || 0), true)}</td>
          </tr>`;
        })
        .join("");

      tbody.querySelectorAll("[data-pick-fare-cls]").forEach((row) => {
        row.addEventListener("click", () => {
          const picked = row.dataset.pickFareCls;
          $("fare-class").value = picked;
          syncCalcBadges("fare");
          renderCalcClassTiles("fare");
          closeCompareModal();
          calculateFare(null, { silentEmpty: true });
        });
      });
    } else {
      const ctx = calcUi.lastRefundCtx;
      if (!ctx) return closeCompareModal();
      const { data, train, pax } = ctx;
      const gsr = isGsr41eTrain(calcUi.loadedTrainData.refund, data.class);
      const scenarios = gsr
        ? [
            { label: "Confirmed — 72h+ before (25% base, G.S.R. 41(E))", status: "confirmed", hours: 96 },
            { label: "Confirmed — 8h to 72h before (50% base)", status: "confirmed", hours: 36 },
            { label: "Confirmed — Under 8h (No refund)", status: "confirmed", hours: 4 },
            { label: "RAC Ticket (Before departure, ₹60 clerkage)", status: "rac", hours: 24 },
            { label: "Waitlist Ticket (Before departure, ₹60 clerkage)", status: "waiting", hours: 24 }
          ]
        : [
            { label: "Confirmed — 72h+ before (Flat fee)", status: "confirmed", hours: 96 },
            { label: "Confirmed — 24h to 72h before (25% slab)", status: "confirmed", hours: 48 },
            { label: "Confirmed — 8h to 24h before (50% slab)", status: "confirmed", hours: 16 },
            { label: "Confirmed — Under 8h (Cutoff)", status: "confirmed", hours: 4 },
            { label: "RAC Ticket (Before departure, ₹60 clerkage)", status: "rac", hours: 24 },
            { label: "Waitlist Ticket (Before departure, ₹60 clerkage)", status: "waiting", hours: 24 }
          ];

      title.textContent = "Compare Cancellation Slabs";
      sub.textContent = `${data.train_number || train} ${data.train_name || ""} • ${data.class} • ${formatQuota(data.quota)} • ${pax} pax`;
      hint.textContent = "Click any scenario to apply it to the estimator";
      thead.innerHTML = `<tr>
        <th>Scenario</th>
        <th class="calc-col-hide-sm">Deducted</th>
        <th>Back %</th>
        <th>Net Refund</th>
      </tr>`;
      tbody.innerHTML = `<tr><td colspan="4" style="text-align:center;color:var(--muted);">Calculating scenarios…</td></tr>`;

      const rows = await Promise.all(
        scenarios.map(async (sc) => {
          const res = await STATIC.calculateRefund({
            train: data.train_number || train,
            from: data.from_station,
            to: data.to_station,
            class: data.class,
            quota: data.quota,
            status: sc.status,
            hours: sc.hours,
            pax,
            payment_method: $("refund-payment").value,
            pmode: $("refund-pmode").value,
            gateway: $("refund-gateway").value
          });
          return { sc, res };
        })
      );

      tbody.innerHTML = rows
        .map(({ sc, res }) => {
          if (!res || res.error) return "";
          const paid = Number(res.total_paid || 0);
          const net = Number(res.net_refund_total || 0);
          const ded = Number(res.total_deducted ?? paid - net);
          const pct = paid > 0 ? Math.round((net / paid) * 100) : 0;
          return `<tr data-sc-status="${esc(sc.status)}" data-sc-hours="${sc.hours}">
            <td style="font-weight:600;color:var(--ink);">${esc(sc.label)}</td>
            <td class="calc-col-hide-sm" style="color:var(--red);">−${inrFmt(ded, true)}</td>
            <td>${pct}%</td>
            <td style="font-weight:700;color:${net > 0 ? "var(--green)" : "var(--red)"};">${inrFmt(net)}</td>
          </tr>`;
        })
        .join("");

      tbody.querySelectorAll("[data-sc-status]").forEach((row) => {
        row.addEventListener("click", () => {
          $("refund-status").value = row.dataset.scStatus;
          syncRefundHours(row.dataset.scHours);
          syncCalcBadges("refund");
          closeCompareModal();
          calculateRefund(null, { silentEmpty: true });
        });
      });
    }
  }

  async function updateRefundDecayUI(currentData) {
    const grid = $("refund-decay-grid");
    const slider = $("refund-hours-range");
    const scale = $("refund-slider-scale");
    const jumpRow = $("refund-jump-row");
    const alertEl = $("refund-cliff-alert");
    if (!grid || !slider || !alertEl) return;

    const trainData = calcUi.loadedTrainData.refund;
    const cls = $("refund-class")?.value || "";
    const quota = $("refund-quota")?.value || "GN";
    const status = $("refund-status")?.value || "confirmed";
    const hrs = Math.max(0, Number($("refund-hours")?.value) || 0);
    const gsr = isGsr41eTrain(trainData, cls);

    slider.classList.toggle("is-gsr41e", gsr);
    grid.classList.toggle("is-gsr41e", gsr);

    const fromCode = $("refund-from")?.value || "";
    const toCode = $("refund-to")?.value || "";
    const trainNum = extractTrainNumber($("refund-train")?.value || "");
    if (!trainNum || !fromCode || !toCode || !cls) {
      calcUi.decayCacheKey = "";
      calcUi.decayCacheSims = null;
      grid.innerHTML = "";
      alertEl.className = "calc-cliff-alert";
      alertEl.textContent = "Select a train, route, and class to preview exact rupee refunds across cancellation cliffs.";
      return;
    }

    const pay = $("refund-payment")?.value || "upi";
    const pmode = $("refund-pmode")?.value || 2;
    const gw = $("refund-gateway")?.value || "irctc_ipay";
    const pax = Math.max(1, parseInt($("refund-pax")?.value, 10) || 1);
    const cacheKey = [trainNum, fromCode, toCode, cls, quota, status, pax, pay, pmode, gw, gsr ? 1 : 0].join("|");
    const isSameKey = calcUi.decayCacheKey === cacheKey && Array.isArray(calcUi.decayCacheSims);

    if (!isSameKey) {
      if (scale) {
        scale.innerHTML = gsr
          ? `<span>0h · No Refund</span><span>8h · 50% base</span><span>72h+ · 25% base</span><span>120h</span>`
          : `<span>0h · No Refund</span><span>8h · 50%</span><span>24h · 25%</span><span>72h+ · Flat</span><span>120h</span>`;
      }

      if (jumpRow) {
        const chips = gsr
          ? [
              [96, "96h · 25%"],
              [36, "36h · 50%"],
              [4, "4h · Cutoff"]
            ]
          : [
              [96, "96h · Safe"],
              [48, "48h · 25% Slab"],
              [16, "16h · 50% Slab"],
              [4, "4h · Cutoff"]
            ];
        jumpRow.innerHTML = chips
          .map(([hVal, text]) => `<button type="button" class="jump-chip cliff-preset" data-hours="${hVal}">${text}</button>`)
          .join("");
        jumpRow.querySelectorAll(".cliff-preset").forEach((btn) => {
          btn.addEventListener("click", () => {
            syncRefundHours(btn.dataset.hours);
            scheduleAutoCalc("refund", 20);
          });
        });
      }

      const windows = gsr
        ? [
            { label: "72h+", sub: "25% base fee", snap: 96, color: "#F59E0B" },
            { label: "8–72h", sub: "50% base fee", snap: 36, color: "#F97316" },
            { label: "<8h", sub: "No refund", snap: 4, color: "#EF4444" }
          ]
        : [
            { label: "72h+", sub: "Flat fee", snap: 96, color: "#10B981" },
            { label: "24–72h", sub: "25% fare", snap: 48, color: "#F59E0B" },
            { label: "8–24h", sub: "50% fare", snap: 16, color: "#F97316" },
            { label: "<8h", sub: "No refund", snap: 4, color: "#EF4444" }
          ];

      const token = ++calcUi.decayToken;
      const sims = await Promise.all(
        windows.map(async (w) => {
          const res = await STATIC.calculateRefund({
            train: trainNum,
            from: fromCode,
            to: toCode,
            class: cls,
            quota,
            status,
            hours: w.snap,
            pax,
            payment_method: pay,
            pmode,
            gateway: gw
          });
          return { w, res };
        })
      );
      if (token !== calcUi.decayToken) return;
      calcUi.decayCacheKey = cacheKey;
      calcUi.decayCacheSims = sims;

      grid.innerHTML = sims
        .map(({ w, res }) => {
          const net = Number(res?.net_refund_total || 0);
          const paid = Number(res?.total_paid || 0);
          const pct = paid > 0 ? Math.round((net / paid) * 100) : 0;
          return `<button type="button" class="decay-card" data-snap-hrs="${w.snap}" style="--decay-color:${w.color}">
            <div class="decay-card-top">
              <span class="decay-card-window">${w.label}</span>
              <span class="decay-dot"></span>
            </div>
            <span class="decay-card-sub">${w.sub}</span>
            <span class="decay-card-amt${net <= 0 ? " is-zero" : ""}">${inrFmt(net)}</span>
            <span class="decay-card-pct">${pct}% back</span>
          </button>`;
        })
        .join("");

      grid.querySelectorAll("[data-snap-hrs]").forEach((btn) => {
        btn.addEventListener("click", () => {
          syncRefundHours(btn.dataset.snapHrs);
          scheduleAutoCalc("refund", 20);
        });
      });
    }

    const sims = calcUi.decayCacheSims || [];
    const activeSnap = gsr
      ? hrs >= 72 ? 96 : hrs >= 8 ? 36 : 4
      : hrs >= 72 ? 96 : hrs >= 24 ? 48 : hrs >= 8 ? 16 : 4;

    if (jumpRow) {
      jumpRow.querySelectorAll(".cliff-preset").forEach((btn) => {
        btn.classList.toggle("is-active", Number(btn.dataset.hours) === activeSnap);
      });
    }
    grid.querySelectorAll(".decay-card").forEach((card) => {
      const on = status === "confirmed" && quota === "GN" && Number(card.dataset.snapHrs) === activeSnap;
      card.classList.toggle("is-active", on);
    });

    const curNet = Number(currentData?.net_refund_total ?? 0);
    if (status !== "confirmed") {
      alertEl.className = "calc-cliff-alert is-safe";
      alertEl.textContent = `${formatStatusShort(status)} ticket: ₹60 clerkage per pax applies until departure. Cancel before 0h to recover ${inrFmt(curNet)}.`;
    } else if (quota === "TATKAL" || quota === "PREMIUM_TATKAL") {
      alertEl.className = "calc-cliff-alert is-urgent";
      alertEl.textContent = `Confirmed ${formatQuota(quota)} tickets carry ₹0 refund regardless of cancellation timing.`;
    } else if (gsr) {
      if (hrs >= 72) {
        const nextNet = Number(sims[1]?.res?.net_refund_total || 0);
        const loss = Math.max(0, Math.round(curNet - nextNet));
        alertEl.className = "calc-cliff-alert";
        alertEl.textContent = `G.S.R. 41(E): Cancel within ${(hrs - 72).toFixed(hrs % 1 ? 1 : 0)}h before the 72h cliff to avoid losing an extra ${inrFmt(loss)}.`;
      } else if (hrs >= 8) {
        alertEl.className = "calc-cliff-alert is-urgent";
        alertEl.textContent = `G.S.R. 41(E): Cancel within ${(hrs - 8).toFixed(hrs % 1 ? 1 : 0)}h before the 8h cutoff or lose the remaining ${inrFmt(curNet)}.`;
      } else {
        alertEl.className = "calc-cliff-alert is-urgent";
        alertEl.textContent = `Past the 8h cutoff — no refund is available on confirmed tickets under G.S.R. 41(E).`;
      }
    } else if (hrs >= 72) {
      const nextNet = Number(sims[1]?.res?.net_refund_total || 0);
      const loss = Math.max(0, Math.round(curNet - nextNet));
      alertEl.className = "calc-cliff-alert is-safe";
      alertEl.textContent = loss > 0
        ? `Safest 72h+ flat-fee window. Cancel within ${(hrs - 72).toFixed(hrs % 1 ? 1 : 0)}h to avoid losing an extra ${inrFmt(loss)}.`
        : `You are in the safest 72h+ flat-fee cancellation window.`;
    } else if (hrs >= 24) {
      const nextNet = Number(sims[2]?.res?.net_refund_total || 0);
      const loss = Math.max(0, Math.round(curNet - nextNet));
      alertEl.className = "calc-cliff-alert";
      alertEl.textContent = `Cancel within ${(hrs - 24).toFixed(hrs % 1 ? 1 : 0)}h before the 24h cliff to avoid losing an extra ${inrFmt(loss)}.`;
    } else if (hrs >= 8) {
      alertEl.className = "calc-cliff-alert is-urgent";
      alertEl.textContent = `Urgent: Cancel within ${(hrs - 8).toFixed(hrs % 1 ? 1 : 0)}h before the 8h cutoff or lose the remaining ${inrFmt(curNet)}.`;
    } else {
      alertEl.className = "calc-cliff-alert is-urgent";
      alertEl.textContent = `Past the 8h cancellation cutoff — no refund is available for confirmed tickets.`;
    }
  }

  function bpRow(label, perVal, totalVal, opts = {}) {
    const cls = ["bp-row", opts.extraClass || ""].filter(Boolean).join(" ");
    const dataGrp = opts.group ? ` data-group="${opts.group}"` : "";
    return `<div class="${cls}"${dataGrp}>
      <div>
        <div>${esc(label)}</div>
        ${opts.hint ? `<div class="bp-row-hint">${esc(opts.hint)}</div>` : ""}
      </div>
      <div class="bp-ledger-cols">
        ${opts.showPer ? `<span class="bp-col-per bp-row-num">${perVal === null ? "—" : esc(perVal)}</span>` : ""}
        <span class="bp-col-tot bp-row-num">${totalVal === null ? "—" : esc(totalVal)}</span>
      </div>
    </div>`;
  }

  function renderFareStatement(container, data, train, adults, children, paymentLabel) {
    calcUi.lastFareCtx = { data, train, adults, children, paymentLabel };

    const totalPax = Math.max(1, adults + children);
    const basePer = Number(data.base_fare || 0);
    const baseTotal = data.base_total != null ? Number(data.base_total) : basePer * totalPax;
    const tatkalPer = Number(data.tatkal_charge || 0);
    const tatkalTotal = data.tatkal_total != null ? Number(data.tatkal_total) : tatkalPer * totalPax;
    const sfPer = Number(data.superfast_surcharge ?? data.surcharge ?? 0);
    const sfTotal = data.superfast_total != null ? Number(data.superfast_total) : sfPer * totalPax;
    const reservationPer = Number(data.reservation_fee || 0);
    const reservationTotal = data.reservation_total != null ? Number(data.reservation_total) : reservationPer * totalPax;
    const gstPer = Number(data.gst_on_fare || 0);
    const gstTotal = data.gst_on_fare_total != null ? Number(data.gst_on_fare_total) : gstPer * totalPax;
    const rounding = Number(data.rounding_adjustment || 0);

    const subtotalPer = basePer + tatkalPer + sfPer + reservationPer + gstPer;
    const subtotalTotal =
      data.ticket_subtotal != null
        ? Number(data.ticket_subtotal)
        : baseTotal + tatkalTotal + sfTotal + reservationTotal + gstTotal + rounding;

    const cfee = Number(data.convenience_fee || 0);
    const cfeeGst = Number(data.convenience_fee_gst || 0);
    const pgFee = Number(data.payment_gateway_charge || 0);
    const pgGst = Number(data.payment_gateway_gst || 0);
    const onlineTotal = cfee + cfeeGst + pgFee + pgGst;
    const grandTotal = Number(data.total ?? subtotalTotal + onlineTotal);
    const grandPer = data.total_per_pax != null ? Number(data.total_per_pax) : grandTotal / totalPax;

    const showPer = totalPax > 1;
    const paxLabel = formatPaxLabel(adults, children);
    const perColHeader = children > 0 ? "Per pax" : "Per adult";
    const fromC = data.from_station || $("fare-from").value;
    const toC = data.to_station || $("fare-to").value;
    const fromName = getRouteStop("fare", fromC)?.name || fromC;
    const toName = getRouteStop("fare", toC)?.name || toC;
    const gwName = GWL[data.gateway] || "";

    // Update Season Window badge in left card
    const seasonBox = $("fare-season-badge");
    let seasonPillHtml = `<span class="bp-status-pill is-good">Regular fare</span>`;
    if (data.peak_season === true) {
      seasonPillHtml = `<span class="bp-status-pill is-peak">Peak season</span>`;
      if (seasonBox) seasonBox.innerHTML = `<span class="calc-season-dot is-peak"></span> Peak season`;
    } else if (data.peak_season === false) {
      seasonPillHtml = `<span class="bp-status-pill is-good">Lean season</span>`;
      if (seasonBox) seasonBox.innerHTML = `<span class="calc-season-dot is-lean"></span> Lean season`;
    } else if (data.has_peak_lean && data.lean_base_fare != null && data.lean_base_fare < basePer) {
      seasonPillHtml = `<span class="bp-status-pill is-good">Lean ${inrFmt(data.lean_base_fare)}</span>`;
      if (seasonBox) seasonBox.innerHTML = `<span class="calc-season-dot is-regular"></span> Peak/Lean varies`;
    } else if (seasonBox) {
      seasonBox.innerHTML = `<span class="calc-season-dot is-regular"></span> Standard tariff`;
    }

    const mixGt = grandTotal || 1;
    const segs = [
      { key: "base", label: "Base", val: baseTotal, cls: "is-base", color: "#F59E0B" },
      { key: "charges", label: "Charges", val: tatkalTotal + sfTotal + reservationTotal, cls: "is-charges", color: "#FB923C" },
      { key: "gst", label: "GST", val: gstTotal + Math.max(0, rounding), cls: "is-gst", color: "#38BDF8" },
      { key: "fees", label: "Online", val: onlineTotal, cls: "is-fees", color: "#64748B" }
    ];

    const ledgerItems = [
      { label: "Base fare", per: inrFmt(basePer), total: inrFmt(baseTotal), val: baseTotal, group: "base" },
      { label: ["PREMIUM_TATKAL", "PT"].includes(data.quota) ? "Premium Tatkal charge (starts at)" : "Tatkal charge", per: tatkalPer ? inrFmt(tatkalPer) : null, total: tatkalTotal ? inrFmt(tatkalTotal) : null, val: tatkalTotal, group: "charges" },
      { label: "Superfast surcharge", per: sfPer ? inrFmt(sfPer) : null, total: sfTotal ? inrFmt(sfTotal) : null, val: sfTotal, group: "charges" },
      { label: "Reservation fee", per: reservationPer ? inrFmt(reservationPer) : null, total: reservationTotal ? inrFmt(reservationTotal) : null, val: reservationTotal, group: "charges" },
      { label: "GST on fare (5%)", per: gstPer ? inrFmt(gstPer) : null, total: gstTotal ? inrFmt(gstTotal) : null, val: gstTotal, group: "gst" },
      { label: "Rounding (to ₹5)", per: null, total: rounding ? inrFmt(rounding) : null, val: rounding, group: "gst" },
      { label: "Ticket subtotal", per: inrFmt(subtotalPer), total: inrFmt(subtotalTotal), val: subtotalTotal, extraClass: "is-subtotal", fixed: true },
      { label: "Convenience fee", per: null, total: cfee ? inrFmt(cfee) : null, val: cfee, extraClass: "is-muted", group: "fees" },
      { label: "GST on convenience fee (18%)", per: null, total: cfeeGst ? inrFmt(cfeeGst, true) : null, val: cfeeGst, extraClass: "is-muted", group: "fees" },
      { label: "Gateway charge", per: null, total: pgFee ? inrFmt(pgFee, true) : null, val: pgFee, extraClass: "is-muted", group: "fees" },
      { label: "GST on gateway charge (18%)", per: null, total: pgGst ? inrFmt(pgGst, true) : null, val: pgGst, extraClass: "is-muted", group: "fees" },
      { label: "Grand total", per: inrFmt(grandPer, true), total: inrFmt(grandTotal, true), val: grandTotal, extraClass: "is-grand", fixed: true }
    ];

    let unusedCount = 0;
    const rowsHtml = ledgerItems
      .map((item) => {
        const isZero = !item.fixed && (!item.val || Math.abs(item.val) < 0.004);
        if (isZero) unusedCount++;
        if (isZero && !calcUi.fareShowUnused) return "";
        return bpRow(item.label, item.per, item.total, {
          showPer,
          group: item.group,
          extraClass: isZero ? "is-zero" : item.extraClass || ""
        });
      })
      .join("");

    container.innerHTML = `<article class="bp-card fare-bp">
      <div class="bp-accent-bar"></div>
      <div class="bp-section">
        <div class="bp-head">
          <div class="bp-train-meta">
            <span class="bp-train-num">${esc(data.train_number || train)}</span>
            <span class="bp-train-name">${esc(data.train_name || "")}</span>
          </div>
          ${seasonPillHtml}
        </div>

        <div class="bp-route">
          <div class="bp-station">
            <div class="bp-st-code">${esc(fromC)}</div>
            <div class="bp-st-name">${esc(fromName)}</div>
          </div>
          <div class="bp-track">
            <span class="bp-track-dot is-left"></span>
            <span class="bp-dist-tag">${data.distance_km ? `${esc(data.distance_km)} km` : "—"}</span>
            <span class="bp-track-dot is-right"></span>
          </div>
          <div class="bp-station is-end">
            <div class="bp-st-code">${esc(toC)}</div>
            <div class="bp-st-name">${esc(toName)}</div>
          </div>
        </div>

        <div class="bp-chips">
          <span class="bp-chip">${esc(data.class || $("fare-class").value || "—")}</span>
          <span class="bp-chip">${esc(formatQuota(data.quota || $("fare-quota").value))}</span>
          <span class="bp-chip">${esc(paxLabel)}</span>
          <span class="bp-chip">${esc(paymentLabel)}${gwName ? ` via ${esc(gwName)}` : ""}</span>
        </div>

        <div class="bp-hero-fare">
          <div class="bp-hero-top">
            <div>
              <div class="bp-hero-label">Grand Total</div>
              <div class="bp-hero-value">${inrFmt(grandTotal, true)}</div>
            </div>
            <div class="bp-hero-sub">${inrFmt(grandPer, true)} / ${children > 0 ? "pax avg" : "adult"}</div>
          </div>
          <div class="bp-bar-track" role="img" aria-label="Fare composition">
            ${segs
              .filter((s) => s.val > 0)
              .map((s) => `<span class="bp-bar-seg ${s.cls}" data-hl="${s.key}" style="width:${((s.val / mixGt) * 100).toFixed(2)}%" title="${esc(s.label)}: ${inrFmt(s.val, true)}"></span>`)
              .join("")}
          </div>
          <div class="bp-bar-legend">
            ${segs
              .map((s) => `<span class="bp-leg-item"><span class="bp-leg-dot" style="background:${s.color}"></span>${s.label} ${((s.val / mixGt) * 100).toFixed(1)}%</span>`)
              .join("")}
          </div>
        </div>
      </div>

      <div class="bp-divider" aria-hidden="true"><span class="bp-divider-line"></span></div>

      <div class="bp-section" style="padding-top:10px;">
        <div class="bp-ledger-head">
          <span>Component</span>
          <div class="bp-ledger-cols">
            ${showPer ? `<span class="bp-col-per">${esc(perColHeader)}</span>` : ""}
            <span class="bp-col-tot">Total</span>
          </div>
        </div>
        <div class="bp-ledger-list">${rowsHtml}</div>
        ${
          unusedCount > 0
            ? `<button type="button" class="bp-unused-toggle" id="fare-unused-toggle">${
                calcUi.fareShowUnused ? `Hide unused components (${unusedCount})` : `Show all components (${unusedCount} unused)`
              }</button>`
            : ""
        }
        <div class="bp-disclaimer">Convenience and payment gateway fees are non-refundable upon cancellation. Published tariff estimate from static fare data (verified Dec 2026), not a live IRCTC quote.</div>
      </div>

      <div class="bp-actions">
        <button type="button" class="bp-btn" id="fare-copy-cli">Copy CLI Summary</button>
        <button type="button" class="bp-btn" id="fare-ics-btn">Add Alert (.ics)</button>
        <button type="button" class="bp-btn is-primary" id="fare-compare-btn">Compare All Classes</button>
      </div>
    </article>`;

    container.querySelectorAll(".bp-bar-seg").forEach((bar) => {
      bar.addEventListener("mouseenter", () => {
        container.querySelectorAll(`.bp-row[data-group="${bar.dataset.hl}"]`).forEach((r) => r.classList.add("is-highlighted"));
      });
      bar.addEventListener("mouseleave", () => {
        container.querySelectorAll(".bp-row.is-highlighted").forEach((r) => r.classList.remove("is-highlighted"));
      });
    });

    $("fare-unused-toggle")?.addEventListener("click", () => {
      calcUi.fareShowUnused = !calcUi.fareShowUnused;
      renderFareStatement(container, data, train, adults, children, paymentLabel);
    });
    $("fare-copy-cli")?.addEventListener("click", () => {
      copySummaryText(buildFareCliSummary(calcUi.lastFareCtx), "Copied fare CLI summary!");
    });
    $("fare-ics-btn")?.addEventListener("click", (e) => openIcsAlertModal("fare", e.currentTarget));
    $("fare-compare-btn")?.addEventListener("click", (e) => openCompareModal("fare", e.currentTarget));
  }

  function renderRefundStatement(container, data, train, hrs, pax) {
    calcUi.lastRefundCtx = { data, train, hrs, pax };

    const breakdown = data.breakdown || {};
    const count = Math.max(1, Number(data.num_passengers || pax || 1));
    const showPer = count > 1;
    const bf = Number(breakdown.base_fare ?? data.base_fare ?? 0);
    const tatkal = Number(breakdown.tatkal_charge || 0);
    const superfast = Number(breakdown.superfast_surcharge || 0);
    const reservation = Number(breakdown.reservation_fee || 0);
    const gst = Number(breakdown.gst_on_fare || 0);
    const rounding = Number(breakdown.rounding_adjustment || 0);

    const extrasPer = tatkal + superfast + reservation;
    const extrasTotal = extrasPer * count;
    const gstTotal = gst * count + rounding;
    const nonRefund = Number(data.non_refundable_fees || 0);
    const totalPaid = Number(data.total_paid ?? bf * count + extrasTotal + gstTotal + nonRefund);
    const totalPaidPer = Number(data.total_paid_per_pax ?? totalPaid / count);

    const cancelPer = Number(data.cancellation_charge_per_pax || 0);
    const cancelGstPer = Number(data.cancellation_gst_per_pax || 0);
    const forfeited = data.forfeited_components || {};
    const forfeitedPer = Object.values(forfeited).reduce((sum, value) => sum + Number(value || 0), 0);

    const cancelTotal = cancelPer * count;
    const cancelGstTotal = cancelGstPer * count;
    const forfeitedTotal = forfeitedPer * count;
    const totalDeducted =
      data.total_deducted != null
        ? Number(data.total_deducted)
        : cancelTotal + cancelGstTotal + nonRefund + forfeitedTotal;
    const totalDeductedPer = totalDeducted / count;

    const netPer = Number(data.net_refund_per_pax || 0);
    const netTotal = Number(data.net_refund_total ?? netPer * count);
    const refundPct = totalPaid > 0 ? Math.max(0, Math.min(100, (netTotal / totalPaid) * 100)) : 0;
    const ticketDed = Math.max(0, cancelTotal + cancelGstTotal + forfeitedTotal);
    const barTotal = totalPaid || 1;
    const pRefund = (netTotal / barTotal) * 100;
    const pCancel = (ticketDed / barTotal) * 100;
    const pOnline = (nonRefund / barTotal) * 100;

    const circ = 163.36;
    const ringOffset = circ - (refundPct / 100) * circ;
    const ringColor = refundPct >= 50 ? "#10B981" : refundPct > 0 ? "#F59E0B" : "#EF4444";

    const hrsDisplay = `${hrs}h`;
    const rFrom = data.from_station || $("refund-from").value;
    const rTo = data.to_station || $("refund-to").value;
    const rFromName = getRouteStop("refund", rFrom)?.name || rFrom;
    const rToName = getRouteStop("refund", rTo)?.name || rTo;
    const dist = getRouteDistance("refund", rFrom, rTo);
    const bCf = Number(breakdown.convenience_fee || 0),
      bCfGst = Number(breakdown.convenience_fee_gst || 0);
    const bPg = Number(breakdown.payment_gateway_charge || 0),
      bPgGst = Number(breakdown.payment_gateway_gst || 0);
    const stShort = formatStatusShort(data.status || $("refund-status").value);
    const feePill = $("refund-fee-pill");
    if (feePill) feePill.textContent = `${inrFmt(nonRefund, true)} non-refundable`;

    const origRowsHtml = calcUi.refundOriginalExpanded
      ? `${bpRow("Base fare", inrFmt(bf), inrFmt(bf * count), { showPer })}
         ${bpRow("Reservation / SF / Tatkal", extrasPer ? inrFmt(extrasPer) : null, extrasTotal ? inrFmt(extrasTotal) : null, { showPer })}
         ${bpRow("GST + rounding", gst ? inrFmt(gst) : null, gstTotal ? inrFmt(gstTotal) : null, { showPer })}
         <div class="bp-row is-muted">
           <button type="button" class="bp-sub-toggle" id="refund-online-sub-toggle">
             <span>Online fees (conv + gateway)</span>
             <strong style="color:var(--accent-bright);font-family:var(--mono);">${calcUi.refundOnlineExpanded ? "−" : "+"}</strong>
           </button>
           <div class="bp-ledger-cols">
             ${showPer ? `<span class="bp-col-per bp-row-num">—</span>` : ""}
             <span class="bp-col-tot bp-row-num">${inrFmt(nonRefund, true)}</span>
           </div>
         </div>
         ${
           calcUi.refundOnlineExpanded
             ? `<div class="bp-sub-details">
                 <div><span>Convenience fee</span><span class="bp-row-num">${inrFmt(bCf)}</span></div>
                 <div><span>GST on convenience (18%)</span><span class="bp-row-num">${inrFmt(bCfGst, true)}</span></div>
                 ${bPg > 0 ? `<div><span>Gateway charge</span><span class="bp-row-num">${inrFmt(bPg, true)}</span></div>` : ""}
                 ${bPgGst > 0 ? `<div><span>GST on gateway (18%)</span><span class="bp-row-num">${inrFmt(bPgGst, true)}</span></div>` : ""}
               </div>`
             : ""
         }
         ${bpRow("Total paid", inrFmt(totalPaidPer, true), inrFmt(totalPaid, true), { showPer, extraClass: "is-subtotal" })}`
      : "";

    container.innerHTML = `<article class="bp-card refund-bp">
      <div class="bp-accent-bar is-refund"></div>
      ${data.no_refund ? `<div class="bp-no-refund-stamp">NO REFUND</div>` : ""}
      <div class="bp-section">
        <div class="bp-head">
          <div class="bp-train-meta">
            <span class="bp-train-num">${esc(data.train_number || train)}</span>
            <span class="bp-train-name">${esc(data.train_name || "")}</span>
          </div>
          <span class="bp-status-pill ${/WL|RAC/.test(stShort) ? "is-peak" : data.no_refund ? "is-hot" : "is-good"}">${esc(stShort)}</span>
        </div>

        <div class="bp-route">
          <div class="bp-station">
            <div class="bp-st-code">${esc(rFrom)}</div>
            <div class="bp-st-name">${esc(rFromName)}</div>
          </div>
          <div class="bp-track">
            <span class="bp-track-dot is-left"></span>
            <span class="bp-dist-tag">${dist ? `${dist} km` : "—"}</span>
            <span class="bp-track-dot is-right"></span>
          </div>
          <div class="bp-station is-end">
            <div class="bp-st-code">${esc(rTo)}</div>
            <div class="bp-st-name">${esc(rToName)}</div>
          </div>
        </div>

        <div class="bp-chips">
          <span class="bp-chip">${esc(data.class || $("refund-class").value || "—")}</span>
          <span class="bp-chip">${esc(formatQuota(data.quota || $("refund-quota").value))}</span>
          <span class="bp-chip">${count} pax</span>
          <span class="bp-chip">${esc(hrsDisplay)} prior</span>
          ${/G\.S\.R\. 41\(E\)/.test(data.cancellation_note || "") ? `<span class="bp-chip" style="border-color:var(--accent-border);color:var(--accent-bright);">G.S.R. 41(E)</span>` : ""}
        </div>

        <div class="bp-hero-refund">
          <div class="bp-refund-hero-main">
            <div>
              <div class="bp-refund-hero-label">Net Refund</div>
              <div class="bp-refund-hero-value${netTotal <= 0 ? " is-zero" : ""}">${inrFmt(netTotal)}</div>
              <div class="bp-refund-hero-sub">${inrFmt(netPer)} per passenger</div>
            </div>
            <div class="bp-ring-wrap" role="img" aria-label="${Math.round(refundPct)}% refunded">
              <svg class="bp-ring-svg" viewBox="0 0 64 64">
                <circle class="bp-ring-track" cx="32" cy="32" r="26"></circle>
                <circle class="bp-ring-arc" cx="32" cy="32" r="26" stroke-dasharray="${circ}" stroke-dashoffset="${ringOffset.toFixed(2)}" style="stroke:${ringColor};"></circle>
              </svg>
              <div class="bp-ring-label">
                <strong>${Math.round(refundPct)}%</strong>
                <span>back</span>
              </div>
            </div>
          </div>

          <div class="bp-refund-stats">
            <div class="bp-stat-mini"><span>Total Paid</span><strong>${inrFmt(totalPaid, true)}</strong></div>
            <div class="bp-stat-mini"><span>Total Deducted</span><strong class="is-deduct">−${inrFmt(totalDeducted, true)}</strong></div>
          </div>

          <div class="bp-bar-track" aria-hidden="true">
            <span class="bp-bar-seg is-refund" style="width:${pRefund.toFixed(2)}%"></span>
            <span class="bp-bar-seg is-cancel" style="width:${pCancel.toFixed(2)}%"></span>
            <span class="bp-bar-seg is-online" style="width:${pOnline.toFixed(2)}%"></span>
          </div>
          <div class="bp-bar-legend">
            <span class="bp-leg-item"><span class="bp-leg-dot" style="background:#10B981"></span>Refund ${Math.round(pRefund)}%</span>
            <span class="bp-leg-item"><span class="bp-leg-dot" style="background:#EF4444"></span>Cancel ${Math.round(pCancel)}%</span>
            <span class="bp-leg-item"><span class="bp-leg-dot" style="background:#94A3B8"></span>Online ${Math.round(pOnline)}%</span>
          </div>
        </div>
      </div>

      <div class="bp-divider" aria-hidden="true"><span class="bp-divider-line"></span></div>

      <div class="bp-section" style="padding-top:8px;">
        <button type="button" class="bp-collapse-btn" id="refund-orig-toggle" aria-expanded="${calcUi.refundOriginalExpanded ? "true" : "false"}">
          <span class="bp-collapse-left">
            <span class="bp-collapse-chevron${calcUi.refundOriginalExpanded ? "" : " is-closed"}">▾</span>
            <span>Original Payment</span>
          </span>
          <span class="bp-row-num" style="color:var(--ink-2);">${inrFmt(totalPaid, true)}</span>
        </button>
        ${origRowsHtml}

        <div class="bp-section-label">Deductions at ${esc(hrsDisplay)} Before Departure</div>
        ${bpRow("Cancellation charge", cancelPer ? `-${inrFmt(cancelPer)}` : null, cancelTotal ? `-${inrFmt(cancelTotal)}` : null, { showPer, extraClass: "is-deduct", hint: data.cancellation_note ? "" : `Applied slab at ${hrsDisplay}` })}
        ${cancelGstTotal > 0 ? bpRow("GST on cancellation (5%)", `-${inrFmt(cancelGstPer)}`, `-${inrFmt(cancelGstTotal)}`, { showPer, extraClass: "is-deduct" }) : ""}
        ${bpRow("Non-refundable fees", null, nonRefund ? `-${inrFmt(nonRefund, true)}` : null, { showPer, extraClass: "is-deduct" })}
        ${forfeitedTotal > 0 ? bpRow("Forfeited Tatkal charges", `-${inrFmt(forfeitedPer)}`, `-${inrFmt(forfeitedTotal)}`, { showPer, extraClass: "is-deduct" }) : ""}
        ${bpRow("Total deducted", `-${inrFmt(totalDeductedPer, true)}`, `-${inrFmt(totalDeducted, true)}`, { showPer, extraClass: "is-deduct-total" })}
        ${bpRow("Net refund", inrFmt(netPer), inrFmt(netTotal), { showPer, extraClass: `is-net-refund${netTotal <= 0 ? " is-zero" : ""}` })}

        ${data.cancellation_note ? `<div class="bp-note-gsr">${esc(data.cancellation_note)}</div>` : ""}
        <div class="bp-disclaimer">Estimate only. Final refund is computed by IRCTC at the moment of cancellation.</div>
      </div>

      <div class="bp-actions">
        <button type="button" class="bp-btn" id="refund-copy-cli">Copy CLI Summary</button>
        <button type="button" class="bp-btn" id="refund-ics-btn">Add Alert (.ics)</button>
        <button type="button" class="bp-btn is-primary" id="refund-compare-btn">Compare Slabs</button>
      </div>
    </article>`;

    $("refund-orig-toggle")?.addEventListener("click", () => {
      calcUi.refundOriginalExpanded = !calcUi.refundOriginalExpanded;
      renderRefundStatement(container, data, train, hrs, pax);
    });
    $("refund-online-sub-toggle")?.addEventListener("click", () => {
      calcUi.refundOnlineExpanded = !calcUi.refundOnlineExpanded;
      renderRefundStatement(container, data, train, hrs, pax);
    });
    $("refund-copy-cli")?.addEventListener("click", () => {
      copySummaryText(buildRefundCliSummary(calcUi.lastRefundCtx), "Copied refund CLI summary!");
    });
    $("refund-ics-btn")?.addEventListener("click", (e) => openIcsAlertModal("refund", e.currentTarget));
    $("refund-compare-btn")?.addEventListener("click", (e) => openCompareModal("refund", e.currentTarget));
    updateRefundDecayUI(data);
  }

  /* ---------- PAYMENT CONFIGURATION ---------- */
  const PAY_TYPES = [
    ["upi", "BHIM / UPI"],
    ["upi_cc", "UPI via RuPay credit card"],
    ["upi_cl", "UPI credit line"],
    ["credit", "Credit card"],
    ["debit", "Debit card"],
    ["rupay", "RuPay debit card"],
    ["net_banking", "Net banking"],
    ["wallet", "Mobile wallet"],
    ["autopay", "IRCTC iPay AutoPay"],
    ["international", "International card"],
    ["irctc_ewallet", "IRCTC eWallet"]
  ];
  const TIER_METHODS = {
    2: ["upi", "upi_cc", "upi_cl"],
    1: ["credit", "debit", "rupay", "net_banking", "wallet", "autopay", "international", "irctc_ewallet"]
  };
  const CHARGE_KEY = {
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
    irctc_ewallet: "irctc_ewallet"
  };
  const MODE_GW = {
    1: ["irctc_ipay", "plural", "payu", "phonepe", "paytm", "razorpay", "hdfc", "kotak", "ntt_data", "amex", "amazon_pay", "mobikwik", "irctc_ewallet"],
    2: ["irctc_ipay", "razorpay", "payu", "phonepe", "paytm"]
  };
  const GWL = {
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
    irctc_ewallet: "IRCTC eWallet"
  };
  const rateLabel = (v) =>
    v && typeof v === "object" && v.type === "flat"
      ? `₹${v.amount} flat + GST`
      : typeof v === "number"
      ? v === 0
        ? "No charge"
        : `${v}% + GST`
      : "";
  const gatewaysData = () => state.surcharges?.payment_gateway_charges?._gateways || {};

  function syncPay(kind) {
    const mode = Number($(`${kind}-pmode`).value || 2);
    const typeSel = $(`${kind}-payment`);
    const gwSel = $(`${kind}-gateway`);
    const data = gatewaysData();
    const known = Object.keys(data).length > 0;
    const modeGws = MODE_GW[mode] || MODE_GW[1];
    const types = PAY_TYPES.filter(
      ([code]) => TIER_METHODS[mode].includes(code) && (!known || modeGws.some((g) => CHARGE_KEY[code] in (data[g] || {})))
    );
    const cur = typeSel.value;
    typeSel.innerHTML = types.map(([c, l]) => `<option value="${c}">${l}</option>`).join("");
    typeSel.value = types.some(([c]) => c === cur) ? cur : (types[0] || ["upi"])[0];

    const method = typeSel.value;
    const prevGw = gwSel.value;
    if (method === "irctc_ewallet") {
      gwSel.innerHTML = `<option value="irctc_ewallet" data-sub="${rateLabel(data.irctc_ewallet?.irctc_ewallet) || "₹10 flat + GST"}">IRCTC eWallet</option>`;
      gwSel.value = "irctc_ewallet";
      return;
    }
    const key = CHARGE_KEY[method] || "upi";
    let gws = known ? modeGws.filter((g) => key in (data[g] || {})) : [];
    if (!gws.length) gws = ["irctc_ipay"];
    gwSel.innerHTML = gws.map((g) => `<option value="${g}" data-sub="${rateLabel(data[g]?.[key])}">${GWL[g] || g}</option>`).join("");
    gwSel.value = gws.includes(prevGw) ? prevGw : gws[0];
  }

  function syncRefundHours(rawHours, source = "") {
    const rangeEl = $("refund-hours-range");
    const inputEl = $("refund-hours");
    const badgeEl = $("refund-hours-badge");
    const text = String(rawHours ?? "").trim();
    const num = Math.max(0, Number(text) || 0);
    if (rangeEl && source !== "range") rangeEl.value = String(Math.min(120, num));
    if (inputEl && source !== "input") inputEl.value = String(num);
    if (badgeEl) badgeEl.textContent = `${num}h`;
    const gsr = isGsr41eTrain(calcUi.loadedTrainData.refund, $("refund-class")?.value || "");
    const activeSnap = gsr
      ? num >= 72 ? 96 : num >= 8 ? 36 : 4
      : num >= 72 ? 96 : num >= 24 ? 48 : num >= 8 ? 16 : 4;
    document.querySelectorAll(".cliff-preset").forEach((btn) => {
      btn.classList.toggle("is-active", Number(btn.dataset.hours) === activeSnap);
    });
    const status = $("refund-status")?.value || "confirmed";
    const quota = $("refund-quota")?.value || "GN";
    document.querySelectorAll(".decay-card").forEach((card) => {
      card.classList.toggle("is-active", status === "confirmed" && quota === "GN" && Number(card.dataset.snapHrs) === activeSnap);
    });
  }

  function resetTool(kind) {
    routeReqToken[kind]++;
    calcReqToken[kind]++;
    clearTimeout(calcUi.autoTimer[kind]);
    $(`${kind}-form`)
      .querySelectorAll("input")
      .forEach((el) => {
        el.value = el.defaultValue;
      });
    ["quota", "status", "pmode"].forEach((name) => {
      const el = $(`${kind}-${name}`);
      if (el) el.value = el.options[0].value;
    });
    state[kind === "fare" ? "fareRoute" : "refundRoute"] = null;
    state.loadedTrain[kind] = "";
    calcUi.loadedTrainData[kind] = null;
    if (kind === "fare") {
      calcUi.lastFareCtx = null;
      calcUi.fareShowUnused = false;
      const sb = $("fare-season-badge");
      if (sb) sb.innerHTML = `<span class="calc-season-dot"></span> Standard tariff`;
    } else {
      calcUi.lastRefundCtx = null;
      calcUi.refundOriginalExpanded = false;
      calcUi.refundOnlineExpanded = false;
      calcUi.decayCacheKey = "";
      calcUi.decayCacheSims = null;
      syncRefundHours($("refund-hours")?.value ?? 24);
      const feePill = $("refund-fee-pill");
      if (feePill) feePill.textContent = "— non-refundable";
      updateRefundDecayUI(null);
    }
    setOptions($(`${kind}-from`), [], "Select train first");
    setOptions($(`${kind}-to`), [], "Select from first");
    $(`${kind}-class`).innerHTML = `<option value="">Select class</option>`;
    $(`${kind}-payment`).innerHTML = "";
    $(`${kind}-gateway`).innerHTML = "";
    syncPay(kind);
    syncCalcBadges(kind);
    renderCalcClassTiles(kind);
    renderEmptyState(kind);
  }

  async function calculateFare(event, opts = {}) {
    event?.preventDefault?.();
    const train = extractTrainNumber($("fare-train").value);
    const result = $("fare-result");
    if (!train || !$("fare-from").value || !$("fare-to").value || !$("fare-class").value) {
      calcReqToken.fare++;
      if (!opts.silentEmpty) {
        result.innerHTML = `<div class="result-card error">Choose a train, from station, to station, and travel class.</div>`;
      }
      return;
    }

    const adults = Math.max(1, parseInt($("fare-adults").value, 10) || 1);
    const children = Math.max(0, parseInt($("fare-children").value, 10) || 0);
    const paymentSelect = $("fare-payment");
    const paymentLabel = selectedOptionLabel(paymentSelect);
    const token = ++calcReqToken.fare;

    if (!calcUi.lastFareCtx) {
      result.innerHTML = `<article class="bp-card"><div class="bp-accent-bar"></div><div class="bp-section" style="text-align:center;color:var(--muted);padding:40px 20px;">Calculating published tariff estimate…</div></article>`;
    }
    try {
      const data = await STATIC.calculateFare({
        train,
        from: $("fare-from").value,
        to: $("fare-to").value,
        class: $("fare-class").value,
        quota: $("fare-quota").value,
        payment_method: paymentSelect.value,
        pmode: $("fare-pmode").value,
        gateway: $("fare-gateway").value,
        date: $("fare-date").value,
        adults,
        children
      });
      if (token !== calcReqToken.fare) return;
      if (data.error) throw new Error(data.error);
      renderFareStatement(result, data, train, adults, children, paymentLabel);
    } catch (error) {
      if (token !== calcReqToken.fare) return;
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  async function calculateRefund(event, opts = {}) {
    event?.preventDefault?.();
    const train = extractTrainNumber($("refund-train").value);
    const result = $("refund-result");
    if (!train || !$("refund-from").value || !$("refund-to").value || !$("refund-class").value) {
      calcReqToken.refund++;
      if (!opts.silentEmpty) {
        result.innerHTML = `<div class="result-card error">Choose a train, route, and travel class.</div>`;
      }
      return;
    }

    const hrs = Math.max(0, parseFloat($("refund-hours").value) || 0);
    const pax = Math.max(1, parseInt($("refund-pax").value, 10) || 1);
    const paymentMethod = $("refund-payment")?.value || "upi";
    const token = ++calcReqToken.refund;

    if (!calcUi.lastRefundCtx) {
      result.innerHTML = `<article class="bp-card"><div class="bp-accent-bar is-refund"></div><div class="bp-section" style="text-align:center;color:var(--muted);padding:40px 20px;">Calculating refund deductions…</div></article>`;
    }
    try {
      const data = await STATIC.calculateRefund({
        train,
        from: $("refund-from").value,
        to: $("refund-to").value,
        class: $("refund-class").value,
        quota: $("refund-quota").value,
        status: $("refund-status").value,
        hours: hrs,
        pax,
        payment_method: paymentMethod,
        pmode: $("refund-pmode").value,
        gateway: $("refund-gateway").value
      });
      if (token !== calcReqToken.refund) return;
      if (data.error) throw new Error(data.error);
      renderRefundStatement(result, data, train, hrs, pax);
    } catch (error) {
      if (token !== calcReqToken.refund) return;
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  /* ---------- PNR SLOTS & CONFIRMTKT ---------- */
  function getPnrSlots() {
    return [...document.querySelectorAll(".pnr-slot")];
  }

  function getPnrValue() {
    return getPnrSlots()
      .map((slot) => slot.value.trim())
      .join("");
  }

  function setPnrValue(pnr) {
    const digits = String(pnr || "")
      .replace(/\D/g, "")
      .slice(0, 10);
    getPnrSlots().forEach((slot, index) => {
      slot.value = digits[index] || "";
      slot.classList.toggle("filled", Boolean(slot.value));
    });
    refreshPnrNext();
  }

  function refreshPnrNext() {
    const slots = getPnrSlots();
    const firstEmpty = slots.findIndex((s) => !s.value);
    slots.forEach((s, i) => s.classList.toggle("is-next", i === firstEmpty));
  }

  function initPnrSlots() {
    const slots = getPnrSlots();
    slots.forEach((slot, index) => {
      slot.addEventListener("focus", () => slot.select());
      slot.addEventListener("input", () => {
        const digits = slot.value.replace(/\D/g, "");
        if (!digits) {
          slot.value = "";
          slot.classList.remove("filled");
          refreshPnrNext();
          return;
        }
        if (digits.length > 1) {
          for (let offset = 0; offset < digits.length && index + offset < slots.length; offset++) {
            slots[index + offset].value = digits[offset];
            slots[index + offset].classList.add("filled");
          }
          refreshPnrNext();
          slots[Math.min(slots.length - 1, index + digits.length)].focus();
          return;
        }
        slot.value = digits;
        slot.classList.add("filled");
        refreshPnrNext();
        if (index < slots.length - 1) slots[index + 1].focus();
      });
      slot.addEventListener("keydown", (event) => {
        if (event.key === "Backspace") {
          if (slot.value) {
            slot.value = "";
            slot.classList.remove("filled");
          } else if (index > 0) {
            slots[index - 1].value = "";
            slots[index - 1].classList.remove("filled");
            slots[index - 1].focus();
          }
          refreshPnrNext();
          event.preventDefault();
        } else if (event.key === "ArrowLeft" && index > 0) {
          slots[index - 1].focus();
          event.preventDefault();
        } else if (event.key === "ArrowRight" && index < slots.length - 1) {
          slots[index + 1].focus();
          event.preventDefault();
        }
      });
      slot.addEventListener("paste", (event) => {
        const digits = (event.clipboardData || window.clipboardData)?.getData("text").replace(/\D/g, "") || "";
        if (!digits) return;
        event.preventDefault();
        const start = digits.length === 10 ? 0 : index;
        for (let offset = 0; offset < digits.length && start + offset < slots.length; offset++) {
          slots[start + offset].value = digits[offset];
          slots[start + offset].classList.add("filled");
        }
        refreshPnrNext();
        slots[Math.min(slots.length - 1, start + digits.length - 1)].focus();
      });
    });

    refreshPnrNext();
    $("pnr-clear").addEventListener("click", () => {
      pnrReqToken++;
      setPnrValue("");
      renderEmptyState("pnr");
      slots[0]?.focus();
    });
    renderRecentPnrChips();
  }

  const RECENT_MAX = 5;
  const RECENT_KEYS = {
    pnr: "railtools_recent_pnrs",
    station: "railtools_recent_stations",
    train: "railtools_recent_trains",
    route: "railtools_recent_routes"
  };

  function readRecentList(key) {
    try {
      const parsed = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(parsed) ? parsed.slice(0, RECENT_MAX) : [];
    } catch {
      return [];
    }
  }

  function writeRecentList(key, list) {
    try {
      if (list.length) localStorage.setItem(key, JSON.stringify(list.slice(0, RECENT_MAX)));
      else localStorage.removeItem(key);
    } catch {
      // Ignore storage errors
    }
  }

  function pushRecentItem(key, item, getId) {
    const id = getId(item);
    if (!id) return;
    const next = [item, ...readRecentList(key).filter((entry) => getId(entry) !== id)].slice(0, RECENT_MAX);
    writeRecentList(key, next);
  }

  function removeRecentItem(key, id, getId) {
    const next = readRecentList(key).filter((entry) => getId(entry) !== id);
    writeRecentList(key, next);
  }

  function clearRecentList(key) {
    writeRecentList(key, []);
  }

  function renderRecentRow(containerId, { label, items, getId, formatLabel, formatTitle, onSelect, onRemove, onClear }) {
    const wrap = $(containerId);
    if (!wrap) return;
    if (!items.length) {
      wrap.innerHTML = "";
      return;
    }
    wrap.innerHTML =
      `<span class="chip-label">${esc(label)}</span>` +
      items
        .map((item) => {
          const id = getId(item);
          const text = formatLabel(item);
          const title = formatTitle ? formatTitle(item) : text;
          return `<span class="recent-chip">
            <button type="button" class="recent-chip-main" data-recent-id="${esc(id)}" title="${esc(title)}">${esc(text)}</button>
            <button type="button" class="recent-chip-del" data-recent-del="${esc(id)}" aria-label="Remove ${esc(text)}" title="Remove">×</button>
          </span>`;
        })
        .join("") +
      `<button type="button" class="recent-clear" data-recent-clear>Clear</button>`;

    wrap.querySelectorAll("[data-recent-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const match = items.find((item) => getId(item) === btn.dataset.recentId);
        if (match) onSelect(match);
      });
    });
    wrap.querySelectorAll("[data-recent-del]").forEach((btn) => {
      btn.addEventListener("click", () => onRemove(btn.dataset.recentDel));
    });
    wrap.querySelector("[data-recent-clear]")?.addEventListener("click", onClear);
  }

  const pnrRecentId = (pnr) => String(pnr || "");
  const stationRecentId = (item) => String(item?.code || "").trim().toUpperCase();
  const trainRecentId = (item) => String(item?.number || "").trim();
  const routeRecentId = (item) =>
    item?.from && item?.to ? `${String(item.from).trim().toUpperCase()}-${String(item.to).trim().toUpperCase()}` : "";

  function saveRecentPnr(pnr) {
    if (!/^\d{10}$/.test(pnr)) return;
    pushRecentItem(RECENT_KEYS.pnr, pnr, pnrRecentId);
    renderRecentPnrChips();
  }

  function renderRecentPnrChips() {
    const items = readRecentList(RECENT_KEYS.pnr).filter((p) => typeof p === "string" && /^\d{10}$/.test(p));
    renderRecentRow("recentPnrChips", {
      label: "Recent PNRs:",
      items,
      getId: pnrRecentId,
      formatLabel: (pnr) => `${pnr.slice(0, 3)}-${pnr.slice(3)}`,
      onSelect: (pnr) => {
        setPnrValue(pnr);
        $("pnr-form").requestSubmit();
      },
      onRemove: (id) => {
        removeRecentItem(RECENT_KEYS.pnr, id, pnrRecentId);
        renderRecentPnrChips();
      },
      onClear: () => {
        clearRecentList(RECENT_KEYS.pnr);
        renderRecentPnrChips();
      }
    });
  }

  function saveRecentStation(station) {
    const code = String(station?.code || "").trim().toUpperCase();
    if (!code) return;
    const name = String(station?.name || "").trim();
    pushRecentItem(RECENT_KEYS.station, { code, name }, stationRecentId);
    renderRecentStationChips();
  }

  function renderRecentStationChips() {
    const items = readRecentList(RECENT_KEYS.station).filter((item) => Boolean(stationRecentId(item)));
    const common = {
      label: "Recent stations:",
      items,
      getId: stationRecentId,
      formatLabel: (item) => (item.name ? `${item.code} · ${item.name}` : item.code),
      onRemove: (id) => {
        removeRecentItem(RECENT_KEYS.station, id, stationRecentId);
        renderRecentStationChips();
      },
      onClear: () => {
        clearRecentList(RECENT_KEYS.station);
        renderRecentStationChips();
      }
    };
    renderRecentRow("recentStationChips", {
      ...common,
      onSelect: (item) => {
        $("station-code").value = item.name ? `${item.code} - ${item.name}` : item.code;
        $("station-form").requestSubmit();
      }
    });
    renderRecentRow("recentStationInfoChips", {
      ...common,
      onSelect: (item) => openStationProfile(item.code)
    });
  }

  function saveRecentTrain(number, name = "") {
    const num = extractTrainNumber(number);
    if (!/^\d{5}$/.test(num)) return;
    let trainName = String(name || "").trim();
    if (!trainName) {
      const found = state.trains.find((t) => t.number === num);
      if (found?.name) trainName = found.name;
    }
    pushRecentItem(RECENT_KEYS.train, { number: num, name: trainName }, trainRecentId);
    renderRecentTrainChips();
  }

  function renderRecentTrainChips() {
    const items = readRecentList(RECENT_KEYS.train).filter((item) => /^\d{5}$/.test(trainRecentId(item)));
    const common = {
      label: "Recent trains:",
      items,
      getId: trainRecentId,
      formatLabel: (item) => (item.name ? `${item.number} · ${item.name}` : item.number),
      onRemove: (id) => {
        removeRecentItem(RECENT_KEYS.train, id, trainRecentId);
        renderRecentTrainChips();
      },
      onClear: () => {
        clearRecentList(RECENT_KEYS.train);
        renderRecentTrainChips();
      }
    };
    renderRecentRow("recentLiveChips", {
      ...common,
      onSelect: (item) => {
        $("live-train").value = item.name ? `${item.number} - ${item.name}` : item.number;
        $("live-form").requestSubmit();
      }
    });
    renderRecentRow("recentTrainInfoChips", {
      ...common,
      onSelect: (item) => openTrainInfo(item.number)
    });
  }

  function saveRecentRoute(fromCode, toCode, fromName = "", toName = "") {
    const from = String(fromCode || "").trim().toUpperCase();
    const to = String(toCode || "").trim().toUpperCase();
    if (!from || !to || from === to) return;
    const fromSt = stationIndex?.find((s) => s.code === from);
    const toSt = stationIndex?.find((s) => s.code === to);
    pushRecentItem(
      RECENT_KEYS.route,
      {
        from,
        fromName: String(fromName || fromSt?.name || "").trim(),
        to,
        toName: String(toName || toSt?.name || "").trim()
      },
      routeRecentId
    );
    renderRecentRouteChips();
  }

  function renderRecentRouteChips() {
    const items = readRecentList(RECENT_KEYS.route).filter((item) => Boolean(routeRecentId(item)));
    renderRecentRow("recentTrainsChips", {
      label: "Recent routes:",
      items,
      getId: routeRecentId,
      formatLabel: (item) => `${item.from} → ${item.to}`,
      formatTitle: (item) =>
        item.fromName && item.toName
          ? `${item.from} (${item.fromName}) → ${item.to} (${item.toName})`
          : `${item.from} → ${item.to}`,
      onSelect: (item) => {
        $("trains-from").value = item.fromName ? `${item.from} - ${item.fromName}` : item.from;
        $("trains-to").value = item.toName ? `${item.to} - ${item.toName}` : item.to;
        $("trains-form").requestSubmit();
      },
      onRemove: (id) => {
        removeRecentItem(RECENT_KEYS.route, id, routeRecentId);
        renderRecentRouteChips();
      },
      onClear: () => {
        clearRecentList(RECENT_KEYS.route);
        renderRecentRouteChips();
      }
    });
  }

  function pnrStatusBadge(status) {
    const text = String(status || "-").toUpperCase();
    if (/\b(WL|WAIT|CAN|CANCEL)/.test(text)) return "badge-wl";
    if (/\bRAC\b/.test(text)) return "badge-rac";
    if (/\b(CNF|CONF)/.test(text)) return "badge-cnf";
    return "badge-info";
  }

  function parsePnrStation(value) {
    const text = String(value || "").trim();
    if (!text) return { code: "—", name: "" };
    const pipeIdx = text.indexOf("|");
    if (pipeIdx > 0) {
      return {
        code: text.slice(0, pipeIdx).trim().toUpperCase(),
        name: text.slice(pipeIdx + 1).trim()
      };
    }
    const dashIdx = text.indexOf(" - ");
    if (dashIdx > 0) {
      return {
        code: text.slice(0, dashIdx).trim().toUpperCase(),
        name: text.slice(dashIdx + 3).trim()
      };
    }
    const match = text.toUpperCase().match(/^([A-Z]{2,6})\b/);
    return { code: match ? match[1] : text.toUpperCase(), name: "" };
  }

  /* ---------- PNR DIGITAL TICKET HELPERS ---------- */
  const PNR_CLASS_LABELS = {
    "1A": "AC First Class", "2A": "AC 2-Tier", "3A": "AC 3-Tier",
    "3E": "AC 3 Economy", "CC": "Chair Car", "EC": "Executive",
    "EV": "AC Vistadome", "EA": "Executive Anubhuti",
    "SL": "Sleeper", "2S": "Second Sitting", "FC": "First Class",
    "GS": "General", "VS": "Vistadome", "UG": "General"
  };

  const PNR_BERTH_LABELS = {
    "LB": "Lower Berth", "MB": "Middle Berth", "UB": "Upper Berth",
    "SL": "Side Lower", "SU": "Side Upper", "WS": "Window Seat"
  };

  function pnrBerthTypeLabel(code) {
    const key = String(code || "").trim().toUpperCase();
    return PNR_BERTH_LABELS[key] || null;
  }

  function pnrClassLabel(code) {
    const key = String(code || "").trim().toUpperCase();
    if (!key) return "";
    return PNR_CLASS_LABELS[key] ? `${key} (${PNR_CLASS_LABELS[key]})` : key;
  }

  function pnrQuotaLabel(code) {
    const key = String(code || "").trim().toUpperCase();
    if (!key) return "";
    const extra = {
      "LD": "Ladies", "SS": "Lower Berth / Sr. Citizen", "PH": "Divyangjan",
      "DP": "Duty Pass", "FT": "Foreign Tourist", "YU": "Yuva", "RS": "Railway Staff"
    };
    const base = extra[key] || formatQuota(key);
    return /quota$/i.test(base) ? base : `${base} Quota`;
  }

  function pnrOverallStatus(passengers) {
    const list = passengers || [];
    const kindOf = (p) => String(p?.kind || "").toUpperCase() || ctKind(p?.current_status || p?.booking_status || "");
    const counts = { CNF: 0, RAC: 0, WL: 0, CAN: 0, UNKNOWN: 0 };
    list.forEach((p) => {
      const k = kindOf(p);
      counts[k] = (counts[k] || 0) + 1;
    });
    if (counts.CAN) return { kind: "CAN", label: "CANCELLED" };
    if (list.length && counts.CNF === list.length) return { kind: "CNF", label: "CNF • CONFIRMED" };
    if (counts.CNF) {
      const parts = [
        counts.CNF ? `${counts.CNF} CNF` : null,
        counts.RAC ? `${counts.RAC} RAC` : null,
        counts.WL ? `${counts.WL} WL` : null
      ].filter(Boolean).join(" / ");
      return { kind: "MIXED", label: `PARTIAL CNF • ${parts}` };
    }
    if (counts.WL) {
      const first = list.find((p) => kindOf(p) === "WL");
      return { kind: "WL", label: `${first?.current_status || "WL"} • WAITLISTED` };
    }
    if (counts.RAC) {
      const first = list.find((p) => kindOf(p) === "RAC");
      return { kind: "RAC", label: `${first?.current_status || "RAC"} • PARTIALLY CONFIRMED` };
    }
    return { kind: "UNKNOWN", label: "STATUS UNKNOWN" };
  }

  function formatPnrDate(raw) {
    const iso = toIsoDate(raw);
    if (!iso) return String(raw || "").trim();
    const [year, month, day] = iso.split("-");
    const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    return `${Number(day)} ${months[Number(month) - 1]} ${year}`;
  }

  function addDaysIsoDate(iso, days) {
    if (!iso || !Number.isFinite(days)) return "";
    const [year, month, day] = iso.split("-").map(Number);
    if (!year || !month || !day) return "";
    const date = new Date(Date.UTC(year, month - 1, day));
    date.setUTCDate(date.getUTCDate() + days);
    const y = date.getUTCFullYear();
    const m = String(date.getUTCMonth() + 1).padStart(2, "0");
    const d = String(date.getUTCDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  async function pnrRouteTimes(data, srcCode, dstCode) {
    const clockOf = (value) => {
      const match = String(value || "").match(/\b(\d{1,2}):(\d{2})\b/);
      return match ? `${match[1].padStart(2, "0")}:${match[2]}` : "";
    };
    let departureTime = clockOf(data.departure_time);
    let arrivalTime = clockOf(data.arrival_time);
    let departureIso = toIsoDate(data.source_date || data.journey_date);
    let arrivalIso = toIsoDate(data.arrival_date) || departureIso;
    const trainNumber = extractTrainNumber(data.train_number || "");

    if ((!departureTime || !arrivalTime || !data.arrival_date) && /^\d{5}$/.test(trainNumber) && departureIso) {
      try {
        const trainData = await STATIC.loadTrain(trainNumber);
        const route = trainData ? routeStations(trainData) : [];
        const srcStop = route.find((stop) => stop.code === srcCode);
        const dstStop = route.find((stop) => stop.code === dstCode);
        if (srcStop && dstStop) {
          if (!departureTime) departureTime = clockOf(srcStop.departure);
          if (!arrivalTime) arrivalTime = clockOf(dstStop.arrival || dstStop.departure);
          if (!data.arrival_date) {
            const dayOf = (stop, raw) => {
              const match = String(raw || "").match(/Day\s*(\d+)/i);
              if (match) return Number(match[1]);
              const day = Number(stop.day);
              return Number.isFinite(day) && day > 0 ? day : null;
            };
            const srcDay = dayOf(srcStop, srcStop.departure);
            const dstDay = dayOf(dstStop, dstStop.arrival || dstStop.departure);
            if (srcDay !== null && dstDay !== null) {
              arrivalIso = addDaysIsoDate(departureIso, dstDay - srcDay) || arrivalIso;
            }
          }
        }
      } catch {
        // The static timetable is only a fallback for times the PNR payload omits.
      }
    }

    const clockMins = (value) => {
      const match = String(value || "").match(/^(\d{1,2}):(\d{2})$/);
      return match ? Number(match[1]) * 60 + Number(match[2]) : null;
    };
    const toAbsMins = (iso, clock) => {
      const mins = clockMins(clock);
      if (!iso || mins === null) return null;
      const [y, mo, d] = iso.split("-").map(Number);
      if (!y || !mo || !d) return null;
      return Date.UTC(y, mo - 1, d) / 60000 + mins;
    };
    const depAbs = toAbsMins(departureIso, departureTime);
    const arrAbs = toAbsMins(arrivalIso, arrivalTime);
    let duration = "";
    if (depAbs !== null && arrAbs !== null && arrAbs >= depAbs) {
      const totalMins = Math.round(arrAbs - depAbs);
      duration = `${Math.floor(totalMins / 60)}h ${String(totalMins % 60).padStart(2, "0")}m`;
    }

    return {
      departureTime,
      arrivalTime,
      departureDate: formatPnrDate(departureIso) || formatPnrDate(data.journey_date),
      arrivalDate: formatPnrDate(arrivalIso) || formatPnrDate(data.journey_date),
      departureIso,
      arrivalIso,
      duration
    };
  }

  const CT_NOT_FOUND = /FLUSHED PNR|PNR NOT YET GENERATED|PNR NOT FOUND|INVALID PNR|NO PNR|NOT GENERATED/i;
  const CT_WL = ["WL", "GNWL", "CKWL", "PQWL", "RLWL", "RSWL", "RLGN", "GNRS", "RQWL", "TQWL", "DPWL", "PANEL"];
  const ctIsObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const ctHas = (v) => (Array.isArray(v) ? v.length > 0 : Boolean(v));

  function ctGet(obj, ...keys) {
    if (!ctIsObj(obj)) return undefined;
    for (const k of keys) if (obj[k] != null) return obj[k];
    const lower = {};
    for (const [k, v] of Object.entries(obj)) lower[k.toLowerCase()] = v;
    for (const k of keys) if (lower[k.toLowerCase()] != null) return lower[k.toLowerCase()];
    return undefined;
  }

  function ctClean(v) {
    if (v == null) return null;
    const s = String(v).replace(/\s+/g, " ").trim();
    return !s || ["NULL", "NONE", "N/A", "NA", "-"].includes(s.toUpperCase()) ? null : s;
  }

  function ctKind(text) {
    if (!text) return "UNKNOWN";
    const t = String(text).toUpperCase().trim();
    if (t.includes("CNF") || t.includes("CONFIRMED")) return "CNF";
    if (/\bRAC\b/.test(t) || t.startsWith("RAC")) return "RAC";
    if (t.includes("CANCEL") || /\bCAN\b/.test(t) || t.includes("REGRET")) return "CAN";
    if (/\bWL\b/.test(t) || CT_WL.some((k) => t.includes(k)) || t.includes("WAITLIST") || t.includes("WAIT LIST")) return "WL";
    return "UNKNOWN";
  }

  function ctStatus(text) {
    const raw = String(text ?? "").replace(/\s+/g, " ").trim();
    if (!raw) return "";
    const kind = ctKind(raw);
    const m = raw.match(/\d+/);
    if (kind === "CNF") return "CNF";
    if (kind === "RAC") {
      const rac = raw.match(/^RAC\s*\/?\s*(\d+)$/i);
      return rac ? `RAC ${rac[1]}` : "RAC";
    }
    if (kind === "WL") {
      const slash = raw.match(/\/\s*WL\s*\/?\s*(\d+)/i);
      const wl = raw.match(/\bWL\s*\/?\s*(\d+)/i);
      const num = slash ? slash[1] : wl ? wl[1] : m ? m[0] : null;
      return num ? `WL ${num}` : "WL";
    }
    if (kind === "CAN") return "CAN";
    return raw;
  }

  function ctStation(code, name) {
    const c = ctClean(code);
    const n = ctClean(name);
    if (c && n) return `${c.toUpperCase()} | ${n}`;
    return c ? c.toUpperCase() : n;
  }

  function ctNode(payload) {
    const data = ctGet(payload, "data");
    if (ctIsObj(data)) {
      const inner = ctGet(data, "pnrResponse", "pnrData", "pnrStatus");
      if (ctIsObj(inner)) return inner;
      if (ctHas(ctGet(data, "passengerStatus", "PassengerStatus", "trainNo", "trainNumber"))) return data;
    }
    const direct = ctGet(payload, "pnrResponse", "pnrData", "pnrStatus");
    if (ctIsObj(direct)) return direct;
    if (ctHas(ctGet(payload, "passengerStatus", "PassengerStatus", "trainNo", "trainNumber"))) return payload;
    return null;
  }

  function ctParse(node, pnr) {
    const chartRaw = ctGet(node, "chartPrepared", "ChartPrepared", "isChartPrepared");
    const chart = typeof chartRaw === "boolean" ? chartRaw : null;
    const rawPax = ctGet(node, "passengerStatus", "PassengerStatus", "passengers");
    const passengers = [];
    const statuses = [];
    (Array.isArray(rawPax) ? rawPax : []).forEach((item, i) => {
      if (!ctIsObj(item)) return;
      const n = Number.parseInt(ctGet(item, "passengerSerialNumber", "number", "paxNo", "srNo"), 10);
      const bookingRaw = ctClean(ctGet(item, "bookingStatus", "BookingStatus", "bookingStatusNew", "booking_status")) || "";
      const currentRaw =
        ctClean(ctGet(item, "currentStatus", "CurrentStatus", "currentStatusNew", "status", "current_status")) || bookingRaw;
      const booking = bookingRaw ? ctStatus(bookingRaw) : null;
      const current = currentRaw ? ctStatus(currentRaw) : null;
      const kind = ctKind(currentRaw || bookingRaw);
      let coach = ctClean(ctGet(item, "coach", "Coach", "coachId", "currentCoachId", "bookingCoachId"));
      let berth = ctClean(ctGet(item, "berth", "Berth", "berthNo", "seatNo", "currentBerthNo", "bookingBerthNo"));
      const berthType = ctClean(ctGet(item, "currentBerthCode", "bookingBerthCode", "berthCode", "berthType"));
      if (kind === "WL") {
        coach = null;
        berth = null;
      } else if (kind === "RAC" && /^RAC\s*\/?\s*\d+$/i.test(currentRaw)) {
        berth = null;
      }
      if (booking) statuses.push(booking);
      if (current) statuses.push(current);
      passengers.push({
        number: Number.isNaN(n) ? i + 1 : n,
        booking_status: booking,
        current_status: current,
        kind,
        coach,
        berth,
        berth_type: berthType,
        age: ctClean(ctGet(item, "age", "Age", "passengerAge")) || null,
        gender: ctClean(ctGet(item, "gender", "Gender", "sex")) || null
      });
    });
    return {
      found: true,
      pnr,
      train_number: ctClean(ctGet(node, "trainNo", "trainNumber", "TrainNo")),
      train_name: ctClean(ctGet(node, "trainName", "TrainName")),
      journey_date: ctClean(ctGet(node, "doj", "journeyDate", "dateOfJourney")),
      source_station: ctStation(ctGet(node, "boardingPoint", "from"), ctGet(node, "boardingStationName", "fromStnName")),
      destination_station: ctStation(ctGet(node, "reservationUpto", "to"), ctGet(node, "reservationUptoName", "toStnName")),
      travel_class: ctClean(ctGet(node, "class", "Class", "travelClass")),
      quota: ctClean(ctGet(node, "quota", "Quota")),
      source_date: ctClean(ctGet(node, "sourceDoj", "boardingDate", "doj", "journeyDate")) || null,
      arrival_date: ctClean(ctGet(node, "destinationDoj", "destDoj", "arrivalDate")) || null,
      departure_time: ctClean(ctGet(node, "departureTime", "depTime", "scheduledDeparture", "departure")) || null,
      arrival_time: ctClean(ctGet(node, "arrivalTime", "arrTime", "scheduledArrival", "arrival")) || null,
      platform: ctClean(ctGet(node, "expectedPlatformNo", "platform", "platformNo", "platformNumber")) || null,
      fare: ctClean(ctGet(node, "ticketFare", "bookingFare", "fare", "totalFare", "fareAmount")) || null,
      convenience_fee: ctClean(ctGet(node, "convenienceFee", "convenience_fee")) || null,
      chart_prepared: chart,
      passengers,
      statuses
    };
  }

  async function fetchPnr(pnr) {
    const url =
      `https://cttrainsapi.confirmtkt.com/api/v2/ctpro/mweb/${pnr}?` +
      new URLSearchParams({ querysource: "ct-mweb", locale: "en", getHighChanceText: "true", livePnr: "true" });
    let response;
    try {
      response = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ proPlanName: "CP7", emailId: "", tempToken: "" })
      });
    } catch {
      throw new Error("Could not reach the PNR service. Check your internet and try again.");
    }
    if (!response.ok) throw new Error(`PNR service returned HTTP ${response.status}. Try again later.`);
    let payload;
    try {
      payload = await response.json();
    } catch {
      throw new Error("PNR service sent an unreadable reply.");
    }

    const node = ctNode(payload);
    const msg = ctClean(ctGet(node || payload, "errorMessage", "error", "message"));
    if (!node || (!ctHas(ctGet(node, "passengerStatus", "PassengerStatus", "passengers")) && !ctGet(node, "trainNo", "trainNumber"))) {
      throw new Error(msg || "PNR not found or flushed.");
    }
    if (msg && CT_NOT_FOUND.test(msg)) throw new Error(msg);
    return ctParse(node, pnr);
  }

  async function checkPnr(event) {
    event.preventDefault();
    const pnr = getPnrValue();
    const result = $("pnr-result");
    if (!/^\d{10}$/.test(pnr)) {
      pnrReqToken++;
      const firstEmpty = getPnrSlots().find((slot) => !/^\d$/.test(slot.value));
      firstEmpty?.focus();
      result.innerHTML = `<div class="result-card error">Enter all 10 digits of the PNR number.</div>`;
      return;
    }

    const token = ++pnrReqToken;
    result.innerHTML = `<div class="result-card loading">Fetching live PNR status…</div>`;
    try {
      const data = await fetchPnr(pnr);
      if (token !== pnrReqToken) return;
      saveRecentPnr(pnr);

      const passengers = data.passengers || [];
      const src = parsePnrStation(data.source_station);
      const dst = parsePnrStation(data.destination_station);
      const routeTimes = await pnrRouteTimes(data, src.code, dst.code);
      if (token !== pnrReqToken) return;

      const fetchedLabel = new Date().toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
      const overall = pnrOverallStatus(passengers);
      const overallClass =
        overall.kind === "CNF" ? "is-cnf" : overall.kind === "CAN" ? "is-can" : overall.kind === "UNKNOWN" ? "is-unknown" : "is-wait";
      const trainSvg = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="4" y="3" width="16" height="13" rx="3"/><path d="M4 10h16M8 20l2.5-4M16 20l-2.5-4"/></svg>`;
      const checkSvg = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5"/></svg>`;
      const copySvg = `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`;
      const seatSvg = `<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 9V6a2 2 0 0 0-2-2H7a2 2 0 0 0-2 2v3"/><path d="M3 16a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-5a2 2 0 0 0-4 0v2H7v-2a2 2 0 0 0-4 0Z"/><path d="M5 18v2"/><path d="M19 18v2"/></svg>`;
      const routeTrainSvg = `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><rect x="4" y="3" width="16" height="13" rx="3"/><path d="M4 10h16M8 20l2.5-4M16 20l-2.5-4"/></svg>`;
      const clockSvg = `<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3.5 2"/></svg>`;
      const fareText = (value) => {
        const num = Number(String(value || "").replace(/[^0-9.]/g, ""));
        return Number.isFinite(num) && num > 0 ? inr(num) : `₹${value}`;
      };
      const whenLine = (time, label) => [time, label].filter(Boolean).join(" • ");

      const paxKindOf = (passenger) => String(passenger?.kind || "").toUpperCase() || ctKind(passenger?.current_status || passenger?.booking_status || "");
      const paxSubParts = (passenger, pi) => {
        const berthLabel = pnrBerthTypeLabel(passenger.berth_type);
        const berthText = berthLabel && paxKindOf(passenger) === "RAC" && berthLabel === "Side Lower" ? "Side Lower (Shared)" : berthLabel;
        const parts = [berthText, pnrClassLabel(data.travel_class), pnrQuotaLabel(data.quota)].filter(Boolean);
        if (pi === 0 && data.platform) parts.push(`Platform ${data.platform}`);
        if (passenger.age) parts.push(`Age ${passenger.age}`);
        if (passenger.gender) parts.push(passenger.gender);
        return parts;
      };
      const paxHeadline = (passenger) => passenger.coach && passenger.berth
        ? `COACH ${passenger.coach} • BERTH ${passenger.berth}`
        : paxKindOf(passenger) === "CNF" && passenger.coach
          ? `COACH ${passenger.coach}`
          : passenger.current_status || passenger.kind || "-";

      const passengerBlocks = passengers.length ? passengers.map((passenger, pi) => {
        const subParts = paxSubParts(passenger, pi);
        const headline = paxHeadline(passenger);
        const bookedNote = passenger.booking_status && passenger.booking_status !== passenger.current_status
          ? `<span class="pnr-pass-booked">Booked: ${esc(passenger.booking_status)}</span>`
          : "";
        return `
        <div class="pnr-pass-pax">
          <div class="pnr-pass-pax-main">
            <span class="pnr-pass-label">PASSENGER ${esc(passenger.number)}</span>
            <strong class="pnr-pass-headline">${esc(headline)}</strong>
            ${subParts.length ? `<span class="pnr-pass-sub">${esc(subParts.join(" • "))}</span>` : ""}
            ${bookedNote}
          </div>
          <div class="pnr-pass-icon" aria-hidden="true">${passenger.coach || passenger.berth ? seatSvg : clockSvg}</div>
        </div>`;
      }).join("")
        : `<div class="pnr-pass-pax"><div class="pnr-pass-pax-main"><span class="pnr-pass-label">PASSENGER</span><strong class="pnr-pass-headline">${esc((data.statuses || []).join(", ") || "—")}</strong></div></div>`;

      const passengerSection = passengers.length > 1
        ? `<div class="pnr-pass-paxlist">${passengers.map((passenger, pi) => {
            const k = paxKindOf(passenger);
            const chipCls = k === "CNF" ? "is-cnf" : k === "CAN" ? "is-can" : k === "UNKNOWN" ? "is-unknown" : "is-wait";
            const parts = paxSubParts(passenger, pi);
            return `<div class="pnr-pass-pax is-row">
              <div class="pnr-pass-pax-main">
                <span class="pnr-pass-label">PASSENGER ${esc(passenger.number)}</span>
                <strong class="pnr-pass-headline">${esc(paxHeadline(passenger))}</strong>
                ${parts.length ? `<span class="pnr-pass-sub">${esc(parts.join(" • "))}</span>` : ""}
              </div>
              <span class="pnr-pax-chip ${chipCls}">${esc(passenger.current_status || passenger.kind || "-")}</span>
            </div>`;
          }).join("")}</div>`
        : passengerBlocks;

      const chartSubText = data.chart_prepared
        ? "Coach and berth are allotted as shown above."
        : (() => {
            const depIso = routeTimes.departureIso;
            const depClock = String(routeTimes.departureTime || "").match(/^(\d{1,2}):(\d{2})$/);
            if (!depIso || !depClock) return "Typically prepared 4 hours before departure.";
            const [yy, mm, dd] = depIso.split("-").map(Number);
            const chartDate = new Date(Date.UTC(yy, mm - 1, dd, Number(depClock[1]), Number(depClock[2])) - 4 * 3600000);
            const hh = String(chartDate.getUTCHours()).padStart(2, "0");
            const mi = String(chartDate.getUTCMinutes()).padStart(2, "0");
            const chartIso = `${chartDate.getUTCFullYear()}-${String(chartDate.getUTCMonth() + 1).padStart(2, "0")}-${String(chartDate.getUTCDate()).padStart(2, "0")}`;
            const todayIso = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
            return chartIso === todayIso ? `Expected by ${hh}:${mi} IST today.` : `Expected by ${formatPnrDate(chartIso)} ${hh}:${mi} IST.`;
          })();
      const chartBlock = data.chart_prepared === true || data.chart_prepared === false ? `
        <div class="pnr-pass-section is-chart">
          <div class="pnr-pass-section-main">
            <span class="pnr-pass-label">CHART STATUS:</span>
            <strong class="pnr-pass-section-value">${data.chart_prepared ? "Chart Prepared" : "Chart Not Prepared"}</strong>
            <span class="pnr-pass-note">${esc(chartSubText)}</span>
          </div>
          <div class="pnr-pass-icon" aria-hidden="true">${clockSvg}</div>
        </div>` : "";

      const fareSubText = passengers.length > 1
        ? `${passengers.length} passengers${data.travel_class ? ` • ${data.travel_class}` : ""}`
        : paxKindOf(passengers[0] || {}) === "WL"
          ? "Auto-refund if unconfirmed"
          : "Total breakdown";
      const fareBlock = data.fare ? `
        <div class="pnr-pass-section pnr-pass-fare is-fare">
          <div class="pnr-pass-section-main">
            <span class="pnr-pass-label">FARE DETAILS:</span>
            <span class="pnr-pass-note">${esc(fareSubText)}${data.convenience_fee && fareSubText === "Total breakdown" ? ` • Incl. convenience fee ${esc(fareText(data.convenience_fee))}` : ""}</span>
          </div>
          <strong class="pnr-pass-fare-amount">${esc(fareText(data.fare))}</strong>
        </div>` : "";

      const trainTitle = [data.train_number, String(data.train_name || "").toUpperCase()].filter(Boolean).join(" • ");

      const badgeIcon = overallClass === "is-cnf" ? checkSvg : clockSvg;
      result.innerHTML = `
      <div class="pnr-pass">
        <div class="pnr-pass-main">
          <section class="pnr-pass-stub">
            <span class="pnr-status-pill ${overallClass}">${badgeIcon}<span>${esc(overall.label)}</span></span>
            <div class="pnr-pass-train">${trainSvg}<strong>${esc(trainTitle || "Train")}</strong></div>
            <div class="pnr-pass-route">
              <div class="pnr-pass-end">
                <span class="pnr-pass-code">${esc(src.code)}</span>
                <span class="pnr-pass-city">${esc(src.name || src.code)}</span>
                <span class="pnr-pass-when">${esc(whenLine(routeTimes.departureTime, routeTimes.departureDate))}</span>
              </div>
              <div class="pnr-pass-linewrap">
                ${routeTimes.duration ? `<span class="pnr-pass-duration">${esc(routeTimes.duration)}</span>` : ""}
                <div class="pnr-pass-line" aria-hidden="true"><span class="pnr-pass-dot is-src"></span><span class="pnr-pass-track">${routeTrainSvg}</span><span class="pnr-pass-dot is-dst"></span></div>
              </div>
              <div class="pnr-pass-end pnr-pass-end-r">
                <span class="pnr-pass-code">${esc(dst.code)}</span>
                <span class="pnr-pass-city">${esc(dst.name || dst.code)}</span>
                <span class="pnr-pass-when">${esc(whenLine(routeTimes.arrivalTime, routeTimes.arrivalDate))}</span>
              </div>
            </div>
            <div class="pnr-pass-strip">
              <span class="pnr-pass-number"><span class="pnr-pass-number-label">PNR</span>${esc(data.pnr)}</span>
              <button type="button" class="pnr-copy-btn" id="pnr-copy-number" aria-label="Copy PNR number" title="Copy PNR number">${copySvg}<span class="pnr-copy-label">Copy</span></button>
            </div>
          </section>
          <div class="pnr-pass-seam" aria-hidden="true"><span class="pnr-pass-seam-line"></span><span class="pnr-pass-notch is-top"></span><span class="pnr-pass-notch is-bottom"></span></div>
          <section class="pnr-pass-detail">
            ${passengerSection}
            <div class="pnr-pass-cards">
              ${chartBlock}
              ${fareBlock}
            </div>
          </section>
        </div>
        <div class="pnr-pass-footer">
          <div class="pnr-pass-actions">
            <button type="button" class="pnr-pass-btn is-primary" id="pnr-act-running">Live Train Status</button>
            <button type="button" class="pnr-pass-btn" id="pnr-act-coach">Coach Position</button>
            <button type="button" class="pnr-pass-btn" id="pnr-act-schedule">Train Schedule</button>
            <button type="button" class="pnr-pass-btn" id="pnr-act-share">Share Ticket</button>
          </div>
          <div class="pnr-pass-utils">
            <button type="button" class="pnr-pass-util" id="pnr-jump-fare">Calculate Exact Fare</button>
            <button type="button" class="pnr-pass-util" id="pnr-jump-refund">Estimate Refund</button>
            <button type="button" class="pnr-pass-util" id="pnr-copy">Copy Summary</button>
            <button type="button" class="pnr-pass-util is-recheck" id="pnr-act-refresh">Re-check PNR</button>
          </div>
        </div>
      </div>
      <p class="pnr-note pnr-pass-note-outside">Last refreshed: ${esc(fetchedLabel)} · Your ticket shows the latest berth allotted at enquiry time; coach and berth can change after chart preparation. Confirm your coach position on the platform display board on travel day and re-check PNR status close to departure.</p>`;

      $("pnr-act-schedule")?.addEventListener("click", () => {
        const train = extractTrainNumber(data.train_number || "");
        if (!train) return;
        setTab("train");
        const input = $("train-info-input");
        if (input) input.value = train;
        $("train-info-form")?.requestSubmit();
      });
      $("pnr-act-running")?.addEventListener("click", () => {
        const train = extractTrainNumber(data.train_number || "");
        if (!train) return;
        setTab("live");
        const input = $("live-train");
        if (input) input.value = train;
        $("live-form")?.requestSubmit();
      });
      $("pnr-act-refresh")?.addEventListener("click", () => {
        $("pnr-form")?.requestSubmit();
      });
      $("pnr-jump-fare")?.addEventListener("click", async () => {
        const train = extractTrainNumber(data.train_number || "");
        $("fare-train").value = train;
        setTab("fare");
        const loaded = await loadTrainRoute("fare", { force: true });
        if (!loaded) return;
        $("fare-from").value = src.code;
        populateTo("fare", src.code);
        $("fare-to").value = dst.code;
        const isoDate = toIsoDate(data.journey_date);
        if (isoDate) $("fare-date").value = isoDate;
        $("fare-class").value = String(data.travel_class || "").trim().toUpperCase();
        $("fare-quota").value = normalizeQuotaValue(data.quota);
        $("fare-adults").value = String(Math.max(1, passengers.length));
        $("fare-children").value = "0";
        syncCalcBadges("fare");
        renderCalcClassTiles("fare");
        if ($("fare-from").value && $("fare-to").value && $("fare-class").value) {
          $("fare-form").requestSubmit();
        }
      });

      $("pnr-jump-refund")?.addEventListener("click", async () => {
        const train = extractTrainNumber(data.train_number || "");
        $("refund-train").value = train;
        setTab("refund");
        const loaded = await loadTrainRoute("refund", { force: true });
        if (!loaded) return;
        $("refund-from").value = src.code;
        populateTo("refund", src.code);
        $("refund-to").value = dst.code;
        $("refund-class").value = String(data.travel_class || "").trim().toUpperCase();
        $("refund-quota").value = normalizeQuotaValue(data.quota);
        $("refund-pax").value = String(Math.max(1, passengers.length));
        syncCalcBadges("refund");
        renderCalcClassTiles("refund");
        if ($("refund-from").value && $("refund-to").value && $("refund-class").value) {
          $("refund-form").requestSubmit();
        }
      });

      const copyText = async (text) => {
        try {
          await navigator.clipboard.writeText(text);
          return true;
        } catch {
          const area = document.createElement("textarea");
          area.value = text;
          area.style.position = "fixed";
          area.style.opacity = "0";
          document.body.appendChild(area);
          area.select();
          let copied = false;
          try {
            copied = document.execCommand("copy");
          } catch {
            copied = false;
          }
          area.remove();
          return copied;
        }
      };

      const summaryText = `PNR ${data.pnr} | ${data.train_number || "-"} ${data.train_name || ""} | ${src.code} → ${dst.code} | ${routeTimes.departureDate} | ${passengers
        .map(
          (passenger) =>
            `Pax ${passenger.number}: ${passenger.current_status || "-"}${passenger.coach ? ` ${passenger.coach}` : ""}${
              passenger.berth ? "/" + passenger.berth : ""
            }`
        )
        .join("; ")}${data.fare ? ` | Fare ${fareText(data.fare)}` : ""}`;

      $("pnr-copy-number")?.addEventListener("click", async () => {
        const btn = $("pnr-copy-number");
        if (await copyText(String(data.pnr))) {
          toast("PNR number copied");
          if (btn) {
            const original = btn.innerHTML;
            btn.innerHTML = `${checkSvg}<span class="pnr-copy-label">Copied</span>`;
            setTimeout(() => { btn.innerHTML = original; }, 1600);
          }
        } else {
          toast("Could not copy PNR number");
        }
      });

      $("pnr-act-coach")?.addEventListener("click", () => {
        const train = extractTrainNumber(data.train_number || "");
        if (!train) {
          toast("Train number unavailable for coach position");
          return;
        }
        pendingCoachHighlight = (passengers.find((p) => p.coach)?.coach || null);
        setTab("live");
        const input = $("live-train");
        if (input) input.value = train;
        $("live-form")?.requestSubmit();
        toast(pendingCoachHighlight ? `Highlighting coach ${pendingCoachHighlight} on ${train}` : `Coach position for ${train} loads with the live status`);
      });

      $("pnr-act-share")?.addEventListener("click", async () => {
        if (navigator.share) {
          try {
            await navigator.share({ title: `PNR ${data.pnr}`, text: summaryText });
            return;
          } catch (error) {
            if (error?.name === "AbortError") return;
          }
        }
        toast((await copyText(summaryText)) ? "Ticket summary copied" : "Could not share ticket");
      });

      $("pnr-copy")?.addEventListener("click", async () => {
        toast((await copyText(summaryText)) ? "PNR summary copied" : "Could not copy summary");
      });
    } catch (error) {
      if (token !== pnrReqToken) return;
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  /* ---------- STATION AUTOCOMPLETE & FIDS BOARD ---------- */
  const DATA_BASE = new URL(document.querySelector('meta[name="rail-data-base"]')?.content || "data/", document.baseURI);
  let stationIndex = null;
  let stationIndexPromise = null;
  let stationReqToken = 0;

  async function loadStaticJson(path) {
    const response = await fetch(new URL(path, DATA_BASE), { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`Could not load station data (${response.status}).`);
    return response.json();
  }

  function loadStationIndex() {
    if (!stationIndexPromise) {
      stationIndexPromise = loadStaticJson("station-index.json")
        .then((data) => {
          stationIndex = (data.stations || []).map(([code, name, district, state, count, lat, lng, stationType]) => ({
            code,
            name,
            district,
            state,
            count,
            lat: lat === null || lat === undefined || lat === "" ? null : Number(lat),
            lng: lng === null || lng === undefined || lng === "" ? null : Number(lng),
            station_type: String(stationType || ""),
            nameLower: String(name).toLowerCase(),
            search: `${code} ${name}`.toLowerCase()
          }));
          return stationIndex;
        })
        .catch((error) => {
          stationIndexPromise = null;
          throw error;
        });
    }
    return stationIndexPromise;
  }

  function searchStations(rawQuery, limit = 20) {
    const q = String(rawQuery || "")
      .replace(/[-–—]+/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
    if (!q || !stationIndex) return [];
    const code = q.toUpperCase();
    const tokens = q.split(" ");
    const exact = [];
    const prefix = [];
    const contains = [];
    for (const station of stationIndex) {
      if (station.code === code) exact.push(station);
      else if (station.code.startsWith(code) || station.nameLower.startsWith(q)) prefix.push(station);
      else if (tokens.every((token) => station.search.includes(token))) contains.push(station);
    }
    const busiestFirst = (list) => list.sort((x, y) => y.count - x.count);
    return [...exact, ...busiestFirst(prefix), ...busiestFirst(contains)].slice(0, limit);
  }

  function resolveStation(value) {
    const text = String(value || "").trim();
    if (!text || !stationIndex) return null;
    const firstWord = text.toUpperCase().match(/^[A-Z0-9]+/)?.[0];
    return stationIndex.find((station) => station.code === firstWord) || searchStations(text, 1)[0] || null;
  }

  async function openStationByCode(rawCode) {
    const code = String(rawCode || "").trim().toUpperCase();
    if (!code) return;
    try {
      await loadStationIndex();
    } catch {
      // Proceed with minimal code record if index is unavailable
    }
    const match = stationIndex?.find((s) => s.code === code) || { code, name: code };
    await openStationProfile(match);
  }

  let stationInfoReqToken = 0;

  function stationScheduleHtml(station, stationTrains = []) {
    const name = station.name || station.code;
    const trainMeta = new Map((state.trains || []).map((train) => [String(train.number), train]));
    const scheduleRows = (stationTrains || []).map((entry) => {
      const [number, arrival, departure, from, to] = entry;
      const train = trainMeta.get(String(number)) || {};
      return {
        number: String(number),
        name: train.name || "",
        category: train.category || "",
        arrival: clockText(arrival),
        departure: clockText(departure),
        from: String(from || ""),
        to: String(to || "")
      };
    }).sort((a, b) =>
      (clockMinutes(a.departure) ?? clockMinutes(a.arrival) ?? 99999) -
      (clockMinutes(b.departure) ?? clockMinutes(b.arrival) ?? 99999)
    );

    return scheduleRows.length ? `<section class="station-profile-section">
      <div class="station-profile-section-head">
        <div><span class="kicker">Local Timetable</span><h2>Trains at ${esc(name)}</h2></div>
        <span class="station-section-count">${scheduleRows.length} indexed services</span>
      </div>
      <div class="table-scroll">
        <table class="data-table station-schedule-table">
          <thead><tr><th>Train</th><th>From → To</th><th>Arrival</th><th>Departure</th><th>Type</th></tr></thead>
          <tbody>${scheduleRows.map(row => `<tr>
            <td><button type="button" class="train-no-pill" data-sp-train="${esc(row.number)}">${esc(row.number)}</button><strong class="station-schedule-name">${esc(row.name || "Train name unavailable")}</strong></td>
            <td>${esc(row.from)} → ${esc(row.to)}</td>
            <td class="ri-mono">${esc(row.arrival)}</td>
            <td class="ri-mono">${esc(row.departure)}</td>
            <td>${esc(row.category || "—")}</td>
          </tr>`).join("")}</tbody>
        </table>
      </div>
    </section>` : `<section class="station-profile-section"><h2>Trains at ${esc(name)}</h2><p class="station-nearby-empty">No train route records are currently indexed for this station.</p></section>`;
  }

  async function openStationProfile(rawStation) {
    const result = $("station-info-result");
    if (!result) return;

    const token = ++stationInfoReqToken;
    const rawCode = typeof rawStation === "object" ? rawStation?.code : rawStation;
    const code = String(rawCode || "").trim().toUpperCase();
    if (!code) {
      result.innerHTML = `<div class="result-card error">Enter a station name or code, for example NDLS or Secunderabad.</div>`;
      return;
    }

    result.innerHTML = `<div class="result-card loading">Loading station profile for ${esc(code)}…</div>`;
    try {
      await loadStationIndex();
      if (token !== stationInfoReqToken) return;
      const station = stationIndex?.find((item) => item.code === code) || resolveStation(code);
      if (!station) throw new Error(`No station found for “${code}”.`);

      $("station-info-code").value = `${station.code} - ${station.name}`;
      $("station-info-menu")?.classList.remove("open");
      setTab("station-info");

      if (!window.RailInsights?.loadStationInfo || !window.RailInsights?.renderStationInfo) {
        throw new Error("Station insights module is not available.");
      }
      const [info, stationTrains] = await Promise.all([
        window.RailInsights.loadStationInfo(station.code),
        STATIC.loadStationTrains(station.code).catch(() => [])
      ]);
      if (token !== stationInfoReqToken) return;
      if (!info) throw new Error(`No local station profile is available for ${station.code}.`);
      saveRecentStation(station);

      result.innerHTML = `<div id="station-info-insights"></div>${stationScheduleHtml(station, stationTrains)}`;
      const mount = $("station-info-insights");
      window.RailInsights.renderStationInfo(mount, {
        station,
        info,
        onSelectStation: (nextCode) => openStationProfile(nextCode),
        onSelectTrain: (number) => openTrainInfo(number)
      });
      result.querySelectorAll("[data-sp-station]").forEach((button) => {
        button.addEventListener("click", () => openStationProfile(button.dataset.spStation));
      });
      result.querySelectorAll("[data-sp-train]").forEach((button) => {
        button.addEventListener("click", () => openTrainInfo(button.dataset.spTrain));
      });
    } catch (error) {
      if (token !== stationInfoReqToken) return;
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  function bindStationAutocomplete(input, menu, onPick) {
    if (!input || !menu) return;

    let matches = [];
    let activeIndex = -1;

    function close() {
      menu.classList.remove("open");
      input.setAttribute("aria-expanded", "false");
      activeIndex = -1;
    }

    function pick(station) {
      input.value = `${station.code} - ${station.name}`;
      close();
      if (onPick) onPick(station);
    }

    function highlight(index) {
      const items = [...menu.querySelectorAll(".combo-item")];
      if (!items.length) return;
      activeIndex = (index + items.length) % items.length;
      items.forEach((el, i) => el.classList.toggle("active", i === activeIndex));
      items[activeIndex].scrollIntoView({ block: "nearest" });
    }

    async function render() {
      menu.classList.add("open");
      input.setAttribute("aria-expanded", "true");
      if (!stationIndex) {
        menu.innerHTML = `<div class="combo-empty">Loading stations…</div>`;
        try {
          await loadStationIndex();
        } catch (error) {
          menu.innerHTML = `<div class="combo-empty">${esc(error.message)}</div>`;
          return;
        }
      }
      matches = searchStations(input.value, 20);
      activeIndex = -1;
      menu.innerHTML = !input.value.trim()
        ? `<div class="combo-empty">Type a station name or code</div>`
        : matches.length
        ? matches
            .map(
              (station, idx) => `<button type="button" class="combo-item" role="option" data-idx="${idx}">
                <span class="combo-num">${esc(station.code)}</span>
                <span class="combo-name">${esc(station.name)}${station.state ? ` · ${esc(station.state)}` : ""}</span>
              </button>`
            )
            .join("")
        : `<div class="combo-empty">No matching stations found</div>`;
    }

    input.addEventListener("focus", render);
    input.addEventListener("input", render);
    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        if (!menu.classList.contains("open")) render();
        highlight(activeIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        highlight(activeIndex - 1);
      } else if (event.key === "Enter" && menu.classList.contains("open") && activeIndex >= 0 && matches[activeIndex]) {
        event.preventDefault();
        pick(matches[activeIndex]);
      } else if (event.key === "Escape") {
        close();
      }
    });
    menu.addEventListener("mousedown", (event) => {
      const btn = event.target.closest(".combo-item");
      if (!btn) return;
      event.preventDefault();
      const station = matches[Number(btn.dataset.idx)];
      if (station) pick(station);
    });
    document.addEventListener("click", (event) => {
      if (!input.contains(event.target) && !menu.contains(event.target)) close();
    });
  }

  function initStationAutocomplete() {
    bindStationAutocomplete($("station-code"), $("station-menu"), (station) => showStation(station));
    bindStationAutocomplete($("station-info-code"), $("station-info-menu"), (station) => openStationProfile(station));
    bindStationAutocomplete($("trains-from"), $("trains-from-menu"), () => {});
    bindStationAutocomplete($("trains-to"), $("trains-to-menu"), () => {});
  }

  const clockMatch = (text) => String(text || "").match(/\b(\d{1,2}):(\d{2})\b/);
  const clockText = (text) => {
    const m = clockMatch(text);
    return m ? `${m[1].padStart(2, "0")}:${m[2]}` : "—";
  };
  const clockMinutes = (text) => {
    const m = clockMatch(text);
    return m ? Number(m[1]) * 60 + Number(m[2]) : null;
  };

  let currentStation = null;

  async function staticBoardHtml(station) {
    const entries = await STATIC.loadStationTrains(station.code);
    const names = new Map(state.trains.map((train) => [train.number, train.name]));
    const cats = new Map(state.trains.map((train) => [train.number, train.category]));
    const rows = (entries || [])
      .map(([number, arrival, departure, from, to]) => ({
        number,
        name: names.get(number) || "",
        category: cats.get(number) || "",
        arrival,
        departure,
        from,
        to,
        sort: clockMinutes(arrival) ?? clockMinutes(departure) ?? 99999
      }))
      .sort((x, y) => x.sort - y.sort || Number(x.number) - Number(y.number));

    const place = [station.district, station.state].filter(Boolean).join(", ");
    let expressCount = 0;

    const body = rows
      .map((row) => {
        const haystack = `${row.category} ${row.name}`;
        const isExpress = /RAJDHANI|SHATABDI|VANDE|GARIB|HUMSAFAR|DURONTO|TEJAS|SUPERFAST|EXPRESS/i.test(haystack);
        const isLocal = /MEMU|LOCAL|PASSENGER|SUBURBAN|EMU/i.test(haystack);
        const barClass = isExpress && !isLocal ? "st-express" : isLocal ? "st-local" : "st-other";
        if (isExpress) expressCount++;

        return `<div class="st-row ${barClass}" data-delayed="0" data-express="${isExpress ? "1" : "0"}" data-search="${esc(`${row.number} ${row.name} ${row.from} ${row.to}`.toLowerCase())}">
          <div class="st-main"><button type="button" class="train-no-pill" data-open-live="${esc(row.number)}" title="Track live status">${esc(row.number)}</button><div><strong>${esc(row.name)}</strong><br><small>${esc(row.from)} → ${esc(row.to)}</small></div></div>
          <div class="st-route">${esc(row.from)} → ${esc(row.to)}</div>
          <div class="st-pf is-empty">—</div>
          <div class="st-times">
            <span><small>Arr</small> <strong>${esc(clockText(row.arrival))}</strong></span>
            <span><small>Dep</small> <strong>${esc(clockText(row.departure))}</strong></span>
          </div>
          <div class="st-status"><span class="status-badge badge-info">Scheduled</span></div>
        </div>`;
      })
      .join("");

    return `<div class="boarding-card">
      <div class="boarding-head">
        <div>
          <div class="boarding-title">
            <span class="train-no-pill">${esc(station.code)}</span>
            <span>${esc(station.name)}</span>
          </div>
          <div class="meta-badges">
            ${place ? `<span class="meta-pill">${esc(place)}</span>` : ""}
            <span class="meta-pill">${rows.length} scheduled train${rows.length === 1 ? "" : "s"}</span>
            <span class="meta-pill">Offline Timetable</span>
          </div>
        </div>
      </div>
      <div class="st-toolbar">
        <div class="st-filters" role="group" aria-label="Filter trains">
          <button type="button" class="chip-btn is-active" data-st-filter="all">All (${rows.length})</button>
          <button type="button" class="chip-btn" data-st-filter="express">Express (${expressCount})</button>
        </div>
        <input type="search" class="st-search-input" data-st-search placeholder="Filter train or destination…" aria-label="Filter board">
      </div>
      <div class="st-rows">
        ${rows.length ? body : `<div class="bento-tile"><span class="bento-tile-label">Trains</span><strong>No trains found for this station.</strong></div>`}
      </div>
    </div>`;
  }

  const RR_DAYS = { mon: 0, tue: 1, wed: 2, thu: 3, fri: 4, sat: 5, sun: 6 };
  const rrClock = (iso) => (iso && String(iso).includes("T") ? String(iso).split("T")[1].slice(0, 5) : "");

  function rrRunDays(raw) {
    if (!Array.isArray(raw)) return { days: [], freq: "" };
    const seen = [];
    for (const d of raw) {
      const key = String(d).trim().toLowerCase().slice(0, 3);
      if (key in RR_DAYS && !seen.includes(key)) seen.push(key);
    }
    seen.sort((x, y) => RR_DAYS[x] - RR_DAYS[y]);
    const n = seen.length;
    const freq = n === 7 ? "Daily" : n === 1 ? "Weekly" : n === 2 ? "Bi-Weekly" : n === 3 ? "Tri-Weekly" : n ? `${n} Days/Wk` : "";
    return { days: seen.map((d) => d[0].toUpperCase() + d.slice(1)), freq };
  }

  function rrShape(board, code) {
    const station = board.station || {};
    const nameOf = (v) => (v && typeof v === "object" ? v.name || v.code || "" : String(v || ""));
    const codeOf = (v) => String((v && typeof v === "object" ? v.code : v) || "").toUpperCase();
    const trains = [];
    for (const entry of board.trains || []) {
      const tr = entry.train || {};
      const st = entry.stop || {};
      const lv = entry.live || {};
      const number = String(tr.number || "").trim();
      if (!number) continue;

      const pf = String(st.platform || "").trim();
      const arrRaw = String(st.arrival || "").trim();
      const depRaw = String(st.departure || "").trim();
      const arr = !arrRaw || arrRaw === "-" || codeOf(tr.source) === code ? "SRC" : arrRaw;
      const dep = !depRaw || depRaw === "-" || codeOf(tr.destination) === code ? "DSTN" : depRaw;
      const delay = parseInt(lv.delayMinutes, 10) || 0;
      const liveType = String(lv.type || "").toLowerCase();
      const status =
        /cancel/.test(liveType) ? "cancelled" :
        delay > 0 ? "late" :
        delay < 0 ? "early" :
        arr === "SRC" ? "departed" :
        dep === "DSTN" ? "arrived" : "on_time";
      const { days, freq } = rrRunDays(tr.runDays);
      trains.push({
        train_number: number,
        train_name: tr.name || "",
        category: tr.type || "",
        origin: nameOf(tr.source),
        destination: nameOf(tr.destination),
        platform: pf && !["-", "–", "—"].includes(pf) ? `PF ${pf}` : "",
        scheduled_arrival: arr,
        scheduled_departure: dep,
        actual_arrival: arr !== "SRC" ? rrClock(lv.expectedArrivalTime) : "SRC",
        actual_departure: dep !== "DSTN" ? rrClock(lv.expectedDepartureTime) : "DSTN",
        delay_min: delay,
        live_type: liveType,
        run_days: days,
        frequency: freq,
        status
      });
    }
    return {
      found: true,
      fetched_at: new Date().toISOString(),
      station_code: code,
      station_name: station.name || station.city || "",
      window: board.window || {},
      trains
    };
  }

  async function fetchLiveProxy(code, hours) {
    const url = new URL(`${LIVE_API}/api/station`);
    url.searchParams.set("code", code);
    url.searchParams.set("hours", hours);
    let response;
    try {
      response = await fetch(url, { headers: { Accept: "application/json" } });
    } catch {
      throw new Error("Could not reach the live service.");
    }
    let data = null;
    try {
      data = await response.json();
    } catch {
      // ignore
    }
    if (!data) throw new Error(`Live service returned HTTP ${response.status} with no data.`);
    if (!response.ok || data.error) throw new Error(data.error || `Live request failed (${response.status}).`);
    return data;
  }

  async function fetchLive(code, hours) {
    let status = 0;
    let board = null;
    let blocked = false;
    try {
      const response = await fetch(
        `https://railradar.in/app/v1/stations/${encodeURIComponent(code)}/live?hours=${hours}&includeIntermediate=false`
      );
      status = response.status;
      const json = await response.json().catch(() => null);
      if (response.ok && json?.success && json.data) board = json.data;
    } catch {
      blocked = true;
    }
    if (board) return rrShape(board, code);
    if (status === 404) throw new Error(`Station code '${code}' not found.`);
    if (LIVE_API) return fetchLiveProxy(code, hours);
    throw new Error(
      blocked
        ? "Browser blocked direct request to RailRadar (CORS)."
        : `RailRadar answered with HTTP ${status} and no live board.`
    );
  }

  function liveStatus(train) {
    const n = Math.abs(train.delay_min || 0);
    const labels = { "at-station": "At station", upcoming: "On the way", "not-started": "Not started" };
    const sub = labels[train.live_type] || "";
    switch (train.status) {
      case "late":
        return { cls: "badge-wl", text: `Late ${n}m`, sub };
      case "early":
        return { cls: "badge-cnf", text: `Early ${n}m`, sub };
      case "cancelled":
        return { cls: "badge-wl", text: "Cancelled", sub: "" };
      case "on_time":
        return { cls: "badge-cnf", text: "On time", sub };
      case "departed":
        return { cls: "badge-info", text: "Origin", sub };
      case "arrived":
        return { cls: "badge-info", text: "Terminus", sub };
      default:
        return { cls: "badge-info", text: "-", sub };
    }
  }

  function liveTime(scheduled, expected) {
    if (!scheduled || ["-", "SRC", "DSTN"].includes(scheduled)) return "—";
    const moved = expected && !["SRC", "DSTN"].includes(expected) && expected !== scheduled;
    return `<strong>${esc(scheduled)}</strong>${moved ? `<br><small>exp ${esc(expected)}</small>` : ""}`;
  }

  function liveBoardHtml(station, data) {
    const trains = data.trains || [];
    const from = String(data.window?.from || "").match(/(\d\d:\d\d)/)?.[1];
    const to = String(data.window?.to || "").match(/(\d\d:\d\d)/)?.[1];
    const updated = data.fetched_at ? new Date(data.fetched_at) : null;
    const updatedText =
      updated && !Number.isNaN(updated.getTime())
        ? updated.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
        : "";
    const place = [station.district, station.state].filter(Boolean).join(", ");

    let delayedCount = 0;
    let expressCount = 0;

    const body = trains
      .map((train) => {
        const status = liveStatus(train);
        const runs = train.frequency === "Daily" ? "Daily" : (train.run_days || []).join(" ") || "—";
        const categoryText = String(train.category || "").replace(/_/g, " ");
        const haystack = `${categoryText} ${train.train_name || ""}`;
        const isExpress = /RAJDHANI|SHATABDI|VANDE|GARIB|HUMSAFAR|DURONTO|TEJAS|SUPERFAST|EXPRESS/i.test(haystack);
        const isLocal = /MEMU|LOCAL|PASSENGER|SUBURBAN|EMU/i.test(haystack);
        const barClass = isExpress && !isLocal ? "st-express" : isLocal ? "st-local" : "st-other";
        const delayed = Number(train.delay_min || 0) > 0;
        if (delayed) delayedCount++;
        if (isExpress) expressCount++;

        const searchStr = `${train.train_number} ${train.train_name} ${train.origin} ${train.destination}`.toLowerCase();
        return `<div class="st-row ${barClass}${delayed ? " is-delayed" : ""}" data-delayed="${delayed ? "1" : "0"}" data-express="${isExpress ? "1" : "0"}" data-search="${esc(searchStr)}">
          <div class="st-main"><button type="button" class="train-no-pill" data-open-live="${esc(train.train_number)}" title="Track live status">${esc(train.train_number)}</button><div><strong>${esc(train.train_name)}</strong><br><small>${esc(categoryText)} · ${esc(runs)}</small></div></div>
          <div class="st-route">${esc(train.origin || "?")} → ${esc(train.destination || "?")}</div>
          <div class="st-pf${train.platform ? "" : " is-empty"}">${esc(train.platform || "—")}</div>
          <div class="st-times">
            <span><small>Arr</small> ${liveTime(train.scheduled_arrival, train.actual_arrival)}</span>
            <span><small>Dep</small> ${liveTime(train.scheduled_departure, train.actual_departure)}</span>
          </div>
          <div class="st-status"><span class="status-badge ${status.cls}">${esc(status.text)}</span>${status.sub ? `<small>${esc(status.sub)}</small>` : ""}</div>
        </div>`;
      })
      .join("");

    return `<div class="boarding-card">
      <div class="boarding-head">
        <div>
          <div class="boarding-title">
            <span class="train-no-pill">${esc(station.code)}</span>
            <span>${esc(data.station_name || station.name)}</span>
            <span class="status-badge badge-wl">● LIVE</span>
          </div>
          <div class="meta-badges">
            ${place ? `<span class="meta-pill">${esc(place)}</span>` : ""}
            <span class="meta-pill">${trains.length} train${trains.length === 1 ? "" : "s"}</span>
            ${from && to ? `<span class="meta-pill">${esc(from)} – ${esc(to)}</span>` : ""}
            ${updatedText ? `<span class="meta-pill">Updated ${esc(updatedText)}</span>` : ""}
          </div>
        </div>
      </div>
      <div class="st-toolbar">
        <div class="st-filters" role="group" aria-label="Filter trains">
          <button type="button" class="chip-btn is-active" data-st-filter="all">All (${trains.length})</button>
          <button type="button" class="chip-btn" data-st-filter="delayed">Delayed (${delayedCount})</button>
          <button type="button" class="chip-btn" data-st-filter="express">Express (${expressCount})</button>
        </div>
        <input type="search" class="st-search-input" data-st-search placeholder="Filter train or destination…" aria-label="Filter board">
      </div>
      <div class="st-rows">
        ${trains.length ? body : `<div class="bento-tile"><span class="bento-tile-label">Trains</span><strong>No trains in this time window.</strong></div>`}
      </div>
    </div>`;
  }

  function bindStationFilters(scope) {
    let activeFilter = "all";
    let query = "";

    const applyFilters = () => {
      scope.querySelectorAll(".st-row").forEach((row) => {
        const matchesTab =
          activeFilter === "all" ||
          (activeFilter === "delayed" && row.dataset.delayed === "1") ||
          (activeFilter === "express" && row.dataset.express === "1");
        const matchesQuery = !query || (row.dataset.search || "").includes(query);
        row.style.display = matchesTab && matchesQuery ? "" : "none";
      });
    };

    scope.querySelectorAll("[data-st-filter]").forEach((chip) => {
      chip.addEventListener("click", () => {
        scope.querySelectorAll("[data-st-filter]").forEach((other) => other.classList.toggle("is-active", other === chip));
        activeFilter = chip.dataset.stFilter;
        applyFilters();
      });
    });

    scope.querySelector("[data-st-search]")?.addEventListener("input", (e) => {
      query = e.target.value.trim().toLowerCase();
      applyFilters();
    });

    scope.querySelectorAll("[data-open-live]").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("live-train").value = btn.dataset.openLive;
        setTab("live");
        $("live-form").requestSubmit();
      });
    });
  }

  async function showStation(station) {
    currentStation = station;
    const token = ++stationReqToken;
    const result = $("station-result");
    const mode = $("station-mode").value;
    const notice = (text) => `<div class="result-card error" style="margin-bottom:14px">${esc(text)}</div>`;
    result.innerHTML = `<div class="result-card loading">Loading board for ${esc(station.code)}…</div>`;

    let prefix = "";
    if (mode !== "timetable") {
      try {
        const liveData = await fetchLive(station.code, mode);
        if (token !== stationReqToken) return;
        saveRecentStation({ code: station.code, name: liveData.station_name || station.name });
        result.innerHTML = liveBoardHtml(station, liveData);
        bindStationFilters(result);
        return;
      } catch (error) {
        if (token !== stationReqToken) return;
        prefix = notice(`${error.message} Showing offline scheduled timetable instead.`);
      }
    }
    try {
      const staticHtml = await staticBoardHtml(station);
      if (token !== stationReqToken) return;
      saveRecentStation(station);
      result.innerHTML = prefix + staticHtml;
      bindStationFilters(result);
    } catch (error) {
      if (token !== stationReqToken) return;
      result.innerHTML = prefix + `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  async function checkStation(event) {
    event.preventDefault();
    const result = $("station-result");
    const text = $("station-code").value.trim();
    if (!text) {
      stationReqToken++;
      result.innerHTML = `<div class="result-card error">Enter a station name or code, for example NDLS or Secunderabad.</div>`;
      return;
    }
    try {
      await loadStationIndex();
    } catch (error) {
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
      return;
    }
    const station = resolveStation(text);
    if (!station) {
      result.innerHTML = `<div class="result-card error">No station found for “${esc(text)}”.</div>`;
      return;
    }
    $("station-menu").classList.remove("open");
    await showStation(station);
  }

  function resetStation() {
    stationReqToken++;
    currentStation = null;
    $("station-mode").value = "4";
    $("station-code").value = "";
    $("station-menu").classList.remove("open");
    renderEmptyState("station");
  }

  /* ---------- TRAIN INFO HUB ---------- */
  /* ---------- TRAIN ROUTE / NETWORK MAP ---------- */
  let mapDataPromise = null;
  let embedMapView = null;
  let overlayMapView = null;
  let lastMapRoute = null; // {number, codes}
  let lastMapLive = null; // {prev, next, frac, label}

  function ensureMapData() {
    if (!mapDataPromise && window.RailMapView) mapDataPromise = window.RailMapView.loadData();
    return mapDataPromise;
  }

  function wireMapControls(host, view, fitCodes) {
    host.querySelectorAll("[data-map-zoom]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.dataset.mapZoom === "in") view.zoomBy(1.3);
        else if (btn.dataset.mapZoom === "out") view.zoomBy(0.77);
        else view.fit(fitCodes?.length ? fitCodes : null);
      });
    });
  }

  async function mountTrainMap(result, train, token) {
    if (!window.RailMapView) return;
    const host = document.createElement("div");
    host.className = "train-map-card";
    host.innerHTML = `<div class="train-map-head"><div><strong>Route Map</strong><span class="train-map-sub">${esc(train.train_number || "")} · ${esc(train.train_name || "")}</span></div><button type="button" class="train-map-expand">Expand map</button></div><div class="train-map-canvas-wrap"><canvas class="train-map-canvas" aria-label="Route map for ${esc(train.train_number || "")}"></canvas><div class="map-zoom-controls"><button type="button" data-map-zoom="in" aria-label="Zoom in">+</button><button type="button" data-map-zoom="out" aria-label="Zoom out">−</button><button type="button" data-map-zoom="fit" aria-label="Fit route">⌂</button></div></div><div class="train-map-status">Loading map…</div>`;
    result.prepend(host);
    const status = host.querySelector(".train-map-status");
    try {
      const data = await ensureMapData();
      if (token !== trainInfoReqToken || !result.contains(host)) return;
      const codes = (train.route || []).map((s) => s.station_code).filter(Boolean);
      lastMapRoute = { number: train.train_number, codes };
      lastMapLive = null;
      if (embedMapView) embedMapView.destroy?.();
      embedMapView = new window.RailMapView.MapView(host.querySelector("canvas"), {
        onStationClick: (code) => openStationByCode(code)
      });
      embedMapView.setData(data.nodes, data.edges, data.edgeGeom);
      if (data.boundaries?.length) embedMapView.setBoundaries(data.boundaries);
      embedMapView.highlightRoute(codes);
      embedMapView.fit(codes);
      wireMapControls(host, embedMapView, codes);
      status.textContent = "";
      host.querySelector(".train-map-expand").addEventListener("click", () => openMapOverlay());
      try {
        const live = await LIVE.getLiveStatus(train.train_number);
        if (token !== trainInfoReqToken || !result.contains(host) || !embedMapView) return;
        lastMapLive = liveMarkerFromPayload(live, train.train_number);
        if (lastMapLive) embedMapView.setLive(lastMapLive);
      } catch { /* train not running today: route-only map */ }
    } catch (error) {
      if (status) status.textContent = `Map unavailable: ${error.message}`;
    }
  }

  function buildZoneLegend() {
    const legend = $("map-zone-legend");
    if (!legend || !window.RailMapView) return;
    const { ZONE_ORDER, ZONE_LABELS } = window.RailMapView._test;
    legend.innerHTML = ZONE_ORDER.map((z) =>
      `<span><i style="--zone-color:${window.RailMapView._test.zoneColor(z)}"></i>${esc(ZONE_LABELS[z] || z)} (${esc(z)})</span>`
    ).join("");
  }

  async function openMapOverlay() {
    const overlay = $("map-overlay");
    if (!overlay || !window.RailMapView) return;
    overlay.hidden = false;
    const status = $("map-overlay-status");
    try {
      const data = await ensureMapData();
      if (!overlayMapView) {
        overlayMapView = new window.RailMapView.MapView($("map-overlay-canvas"), {
          onStationClick: (code) => { closeMapOverlay(); openStationByCode(code); }
        });
        overlayMapView.setData(data.nodes, data.edges, data.edgeGeom);
        if (data.boundaries?.length) overlayMapView.setBoundaries(data.boundaries);
        const dl = $("map-search-list");
        if (dl) dl.innerHTML = data.nodes.map((n) => `<option value="${esc(n.code)}">${esc(n.name)}</option>`).join("");
        buildZoneLegend();
        const legend0 = $("map-zone-legend");
        if (legend0) legend0.hidden = !$("map-zone-toggle")?.checked;
        $("map-zone-toggle")?.addEventListener("change", (e) => {
          overlayMapView.setZoneMode(e.target.checked);
          const legend = $("map-zone-legend");
          if (legend) legend.hidden = !e.target.checked;
        });
        $("map-state-toggle")?.addEventListener("change", (e) => {
          overlayMapView.setStateBorders(e.target.checked);
        });
        $("map-zoom-in")?.addEventListener("click", () => overlayMapView.zoomBy(1.3));
        $("map-zoom-out")?.addEventListener("click", () => overlayMapView.zoomBy(0.77));
        $("map-reset")?.addEventListener("click", () => overlayMapView.fit(null));
        $("map-close")?.addEventListener("click", closeMapOverlay);
        $("map-search-go")?.addEventListener("click", () => findMapStation(data));
        $("map-search")?.addEventListener("keydown", (e) => { if (e.key === "Enter") findMapStation(data); });
      }
      if (lastMapRoute?.codes?.length) {
        overlayMapView.highlightRoute(lastMapRoute.codes);
        overlayMapView.fit(lastMapRoute.codes);
      } else {
        overlayMapView.fit(null);
      }
      if (lastMapLive) overlayMapView.setLive(lastMapLive);
      if (status) status.textContent = `${data.nodes.length.toLocaleString()} stations · ${data.edges.length.toLocaleString()} route segments · schematic, from local timetable data${data.boundaries?.length ? " · State boundaries: Survey of India via NWIC" : ""}`;
    } catch (error) {
      if (status) status.textContent = `Map unavailable: ${error.message}`;
    }
  }

  function findMapStation(data) {
    const q = String($("map-search")?.value || "").trim();
    if (!q || !overlayMapView) return;
    const byCode = data.nodes.find((n) => n.code === q.toUpperCase());
    const node = byCode || data.nodes.find((n) => n.name.toLowerCase().includes(q.toLowerCase()));
    const status = $("map-overlay-status");
    if (!node) {
      if (status) status.textContent = `No station matches “${q}”.`;
      return;
    }
    overlayMapView.fit([node.code]);
    overlayMapView.selectStation(node.code);
    if (status) status.textContent = `${node.code} - ${node.name} · ${window.RailMapView._test.ZONE_LABELS[node.zone] || node.zone} zone`;
  }

  function closeMapOverlay() {
    const overlay = $("map-overlay");
    if (overlay) overlay.hidden = true;
  }

  async function openTrainInfo(rawInput) {
    const result = $("train-info-result");
    if (!result) return;
    const raw = String(rawInput || "").trim();
    if (!raw) {
      result.innerHTML = `<div class="result-card error">Enter a 5-digit train number or name.</div>`;
      return;
    }

    let number = extractTrainNumber(raw);
    if (!/^\d{5}$/.test(number)) {
      const match = searchTrains(raw, 1)[0];
      if (match) number = match.number;
    }

    const input = $("train-info-input");
    if (input) input.value = number;
    setTab("train");

    if (!window.RailInsights?.loadTrainInfo || !window.RailInsights?.renderTrainInfo) {
      result.innerHTML = `<div class="result-card error">Train insights module (insights.js) is not loaded.</div>`;
      return;
    }

    const token = ++trainInfoReqToken;
    result.innerHTML = `<div class="result-card loading">Loading route telemetry for ${esc(number)}…</div>`;
    try {
      const [train, info] = await Promise.all([
        STATIC.loadTrain(number),
        window.RailInsights.loadTrainInfo(number)
      ]);
      if (token !== trainInfoReqToken) return;
      if (!train || !info) {
        result.innerHTML = `<div class="result-card error">No offline info found for train ${esc(number)}.</div>`;
        return;
      }
      saveRecentTrain(train.train_number || number, train.train_name || "");
      if (input && train.train_name) {
        input.value = `${train.train_number} - ${train.train_name}`;
      }
      window.RailInsights.renderTrainInfo(result, {
        train,
        info,
        onSelectStation: (stCode) => openStationByCode(stCode),
        onSelectTrain: (nextNum) => openTrainInfo(nextNum),
        onOpenLive: (liveNum) => {
          $("live-train").value = liveNum;
          setTab("live");
          $("live-form").requestSubmit();
        },
        onOpenFare: async (fareNum, from, to) => {
          $("fare-train").value = fareNum;
          setTab("fare");
          const loaded = await loadTrainRoute("fare", { force: true });
          if (!loaded) return;
          if (from) {
            $("fare-from").value = from;
            populateTo("fare", from);
          }
          if (to) $("fare-to").value = to;
        }
      });
      mountTrainMap(result, train, token);
    } catch {
      if (token !== trainInfoReqToken) return;
      result.innerHTML = `<div class="result-card error">Could not load train ${esc(number)}.</div>`;
    }
  }

  /* ---------- TRAINS BETWEEN STATIONS + SEAT AVAILABILITY ---------- */
  let lastTrainsSearch = null;
  let currentTrainsSort = "default";

  function populateTrainsCategories() {
    const select = $("trains-category");
    if (!select || select.options.length > 1) return;
    const categories = [...new Set(state.trains.map((train) => train.category).filter(Boolean))].sort();
    select.innerHTML =
      `<option value="">All categories</option>` +
      categories.map((category) => `<option value="${esc(category)}">${esc(category)}</option>`).join("");
  }

  function tomorrowDateValue() {
    if (window.RailToolsLiveTrain?.istDateString) {
      return window.RailToolsLiveTrain.istDateString(1);
    }
    const date = new Date();
    date.setDate(date.getDate() + 1);
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  async function resolveTrainsStation(inputId) {
    await loadStationIndex();
    const input = $(inputId);
    const station = resolveStation(input.value || "");
    if (!station) return null;
    input.value = `${station.code} - ${station.name}`;
    return station.code;
  }

  function trainCardTime(text) {
    return !text || text === "-" ? "—" : String(text);
  }

  function parseDurationMinsStr(dur) {
    const h = String(dur || "").match(/(\d+)h/);
    const m = String(dur || "").match(/(\d+)m/);
    return (h ? Number(h[1]) * 60 : 0) + (m ? Number(m[1]) : 0) || 99999;
  }

  /* ---------- RUNNING DAYS (Trains + Seats) ---------- */
  const RUN_DAYS_ORDER = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"];
  const RUN_DAY_LETTER = ["M", "T", "W", "T", "F", "S", "S"];

  function runsInfo(trainLike) {
    if (!trainLike) return null;
    let active = null;
    const dict = trainLike.run_days;
    if (Array.isArray(dict)) {
      active = RUN_DAYS_ORDER.map((d) => dict.some((x) => String(x).trim().toLowerCase().slice(0, 3) === d.toLowerCase()));
    } else if (dict && typeof dict === "object") {
      active = RUN_DAYS_ORDER.map((d) => Boolean(dict[d] || dict[d[0] + d.slice(1).toLowerCase()]));
    }
    if (!active || !active.some(Boolean)) {
      const raw = String(trainLike.running_days || "");
      if (/^[01]{7}$/.test(raw)) active = [...raw].map((c) => c === "1");
    }
    if (!active || !active.some(Boolean)) return null;
    const dayNames = RUN_DAYS_ORDER.filter((_, i) => active[i]).map((d) => d[0] + d.slice(1).toLowerCase());
    const { days, freq } = rrRunDays(dayNames);
    return { active, days, freq };
  }

  function runsHtml(trainLike, selectedWeekday = -1) {
    const info = runsInfo(trainLike);
    if (!info) return "";
    const letters = RUN_DAY_LETTER.map((letter, i) => {
      const cls = [info.active[i] ? "is-on" : "", i === selectedWeekday ? "is-selected" : ""].filter(Boolean).join(" ");
      return `<i${cls ? ` class="${cls}"` : ""}>${letter}</i>`;
    }).join("");
    const title = `Runs on ${info.days.join(", ")}`;
    return `<span class="runs-pill" title="${esc(title)}" aria-label="${esc(title)}">${esc(info.freq)}</span><span class="runs-strip" aria-hidden="true">${letters}</span>`;
  }

  function weekdayMonFirst(isoDate) {
    const match = String(isoDate || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!match) return -1;
    const day = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])).getDay();
    return (day + 6) % 7;
  }

  /* ---------- ALTERNATE SEATS (Trains + Seats) ---------- */
  function getAltFinder() {
    return window.RailToolsAlternates.createAlternateSeatFinder({
      availabilityClient: AVAIL,
      staticApi: STATIC,
      fareCalc: STATIC,
      stationIndex: new window.RailToolsAlternates.StationIndex(stationIndex || []),
    });
  }

  function renderAlternatesHtml(scan) {
    if (!scan) return `<div class="avail-box">No alternate scan results available.</div>`;
    if (scan.error) return `<div class="avail-box"><div class="result-card error">${esc(scan.error)}</div></div>`;
    const opts = scan.alternates || [];
    const filters = [["all", "All"], ["cross_quota", "Tatkal"], ["upstream", "Upstream"], ["mid_split", "Mid-split"], ["extended_dest", "Ext-dest"], ["nearby_origin", "Near origin"], ["nearby_dest", "Nearby dest"]];
    const head = `<div class="alt-head"><strong>Alternate seats</strong><span class="chip-label">${opts.length} option(s) · ${scan.probesRun} probes${scan.probesFailed ? ` · ${scan.probesFailed} failed` : ""}</span></div>`
      + `<div class="alt-filters">${filters.map(([k, l]) => `<button type="button" class="chip-btn${k === "all" ? " is-active" : ""}" data-alt-filter="${k}">${l}</button>`).join("")}</div>`;
    if (!opts.length) {
      return `${head}<div class="avail-box">No meaningful better-quota alternates found. Press a filter to switch or scan all WL trains.</div>`;
    }
    const badgeLabels = { cross_quota: "TATKAL", upstream: "UPSTREAM", mid_split: "MID-SPLIT", extended_dest: "EXT-DEST", nearby_origin: "NEAR-ORIGIN", nearby_dest: "NEAR-HUB" };
    const items = opts.map((o, idx) => {
      const delta = o.fareDelta > 0 ? `+${inr(o.fareDelta)}` : o.fareDelta < 0 ? `\u2212${inr(-o.fareDelta)}` : "";
      return `<div class="alt-option" data-strategy="${esc(o.strategy)}">
        <span class="alt-badge is-${esc(o.strategy)}">${badgeLabels[o.strategy] || esc(String(o.strategy).toUpperCase())}</span>
        <span class="train-no-pill">${esc(o.trainNumber)}</span>
        <strong>${esc(o.trainName || "")}</strong>
        <span class="alt-route">${esc(o.bookFrom)} \u2192 ${esc(o.bookTo)}</span>
        <span class="chip-btn" aria-hidden="true">${esc(o.clsCode)}${o.quota && o.quota !== scan.quota ? ` · ${esc(o.quota)}` : ""}</span>
        <span class="status-badge ${availabilityBadge(o.status)}">${esc(o.status)}</span>
        <span class="alt-fare">${o.altFare ? inr(o.altFare) : "\u2014"}${delta ? ` (${delta})` : ""}</span>
        <button type="button" class="chip-btn" data-alt-check="${idx}">Check</button>
        <div class="alt-note">${esc(o.note || "")}${o.boardingEligible === false ? " \u00b7 <strong>Boarding change not eligible at this pool</strong>" : ""}</div>
        <div class="alt-leg-mount"></div>
      </div>`;
    }).join("");
    return `${head}<div class="alt-list">${items}</div>`;
  }

  function bindAlternatesMount(mount, quotaVal) {
    mount.querySelectorAll("[data-alt-filter]").forEach((btn) => btn.addEventListener("click", () => {
      mount.querySelectorAll("[data-alt-filter]").forEach((b) => b.classList.toggle("is-active", b === btn));
      const f = btn.dataset.altFilter;
      mount.querySelectorAll(".alt-option").forEach((el) => { el.hidden = f !== "all" && el.dataset.strategy !== f; });
    }));
    mount.querySelectorAll("[data-alt-check]").forEach((btn) => btn.addEventListener("click", () => {
      const opt = (lastAltScan?.alternates || [])[Number(btn.dataset.altCheck)];
      const item = btn.closest(".alt-option");
      const legMount = item?.querySelector(".alt-leg-mount");
      if (!opt || !legMount) return;
      const checkQuota = opt.quota || quotaVal;
      if (opt.strategy === "mid_split") {
        legMount.innerHTML = `<div class="alt-leg" data-leg="1"></div><div class="alt-leg" data-leg="2"></div>`;
        fetchInlineAvailability(opt.trainNumber, opt.bookFrom, opt.splitHub, opt.probeDate, opt.clsCode, checkQuota, legMount.querySelector('[data-leg="1"]'));
        fetchInlineAvailability(opt.trainNumber, opt.splitHub, opt.bookTo, opt.leg2Date, opt.clsCode, checkQuota, legMount.querySelector('[data-leg="2"]'));
      } else {
        fetchInlineAvailability(opt.trainNumber, opt.bookFrom, opt.bookTo, opt.probeDate, opt.clsCode, checkQuota, legMount);
      }
    }));
  }

  async function runAlternatesScan({ trainFilter = null, mountEl = null } = {}) {
    const mount = mountEl || document.getElementById("alternates-mount");
    if (!mount || !window.RailToolsAlternates) return;
    const token = ++altReqToken;
    const search = lastTrainsSearch || {};
    const dateVal = $("trains-date")?.value || search.date || tomorrowDateValue();
    const quotaVal = $("trains-quota")?.value || search.quota || "GN";
    mount.innerHTML = `<div class="avail-box alt-progress">Probing alternate boarding points\u2026</div>`;
    try {
      await loadStationIndex();
      if (token !== altReqToken) return;
      const direct = await AVAIL.searchRoute(search.from, search.to, dateVal, quotaVal);
      if (token !== altReqToken) return;
      const scan = await getAltFinder().scan(search.from, search.to, dateVal, {
        quota: quotaVal, trainFilter, directResult: direct,
        progressCb: (done, total, label) => {
          if (token !== altReqToken) return;
          const el = mount.querySelector(".alt-progress");
          if (el) el.textContent = `Probing ${label} \u2014 ${done}/${total}`;
        },
      });
      if (token !== altReqToken) return;
      lastAltScan = scan;
      mount.innerHTML = renderAlternatesHtml(scan);
      bindAlternatesMount(mount, quotaVal);
    } catch (error) {
      if (token === altReqToken) {
        mount.innerHTML = `<div class="avail-box"><div class="result-card error">${esc(error.message || error)}</div></div>`;
      }
    }
  }

  function renderTrainsResults(search) {
    const result = $("trains-result");
    const rawList = [...(search.trains || [])];

    if (!rawList.length) {
      result.innerHTML = `<div class="boarding-card"><div class="boarding-head"><div class="boarding-title"><span>No direct trains found for ${esc(search.from)} → ${esc(search.to)}</span></div></div></div>`;
      return;
    }

    if (currentTrainsSort === "fastest") {
      rawList.sort((a, b) => parseDurationMinsStr(a.duration) - parseDurationMinsStr(b.duration));
    } else if (currentTrainsSort === "shortest") {
      rawList.sort((a, b) => Number(a.distance_km || 99999) - Number(b.distance_km || 99999));
    } else if (currentTrainsSort === "earliest") {
      rawList.sort((a, b) => (clockMinutes(a.from_departure) ?? 9999) - (clockMinutes(b.from_departure) ?? 9999));
    }

    const activeDate = () => $("trains-date")?.value || search.date || tomorrowDateValue();
    const activeQuota = () => $("trains-quota")?.value || search.quota || "GN";
    const selectedWeekday = weekdayMonFirst(activeDate());

    result.innerHTML = `<div class="boarding-card">
      <div class="boarding-head">
        <div>
          <div class="boarding-title"><span>${esc(search.from)} → ${esc(search.to)}</span></div>
          <div class="meta-badges">
            <span class="meta-pill">${rawList.length} direct train${rawList.length === 1 ? "" : "s"}${esc(search.dateFilterNote || "")}</span>
            <span class="meta-pill" id="trains-meta-date">Date: ${esc(activeDate())}</span>
            <span class="meta-pill" id="trains-meta-quota">Quota: ${esc(activeQuota())}</span>
          </div>
        </div>
        <div class="st-filters" role="group" aria-label="Sort trains">
          <button type="button" class="chip-btn${currentTrainsSort === "default" ? " is-active" : ""}" data-train-sort="default">Recommended</button>
          <button type="button" class="chip-btn${currentTrainsSort === "fastest" ? " is-active" : ""}" data-train-sort="fastest">Fastest</button>
          <button type="button" class="chip-btn${currentTrainsSort === "earliest" ? " is-active" : ""}" data-train-sort="earliest">Earliest</button>
          <button type="button" class="chip-btn${currentTrainsSort === "shortest" ? " is-active" : ""}" data-train-sort="shortest">Shortest</button>
        </div>
      </div>
      <div class="trains-list">
        ${rawList
          .map((train) => {
            const classes = train.classes || [];
            return `<div class="train-item" data-train-row="${esc(train.train_number)}">
              <div class="train-flight-grid">
                <div>
                  <div class="boarding-title" style="font-size:16px">
                    <button type="button" class="train-no-pill" data-open-train-info="${esc(train.train_number)}" title="View train schedule">${esc(train.train_number)}</button>
                    <strong>${esc(train.train_name)}</strong>
                    ${train.category ? `<span class="status-badge badge-info">${esc(train.category)}</span>` : ""}
                    ${runsHtml(train, selectedWeekday)}
                  </div>
                </div>

                <div class="train-route-visual">
                  <div class="train-endpoint">
                    <strong>${esc(trainCardTime(train.from_departure || train.from_arrival))}</strong>
                    <span>${esc(train.from_station)}</span>
                  </div>
                  <div class="train-span">
                    <div class="train-span-meta">${esc(train.duration || "?")} · ${esc(train.distance_km)} km</div>
                    <div class="train-span-line"></div>
                  </div>
                  <div class="train-endpoint" style="text-align:right">
                    <strong>${esc(trainCardTime(train.to_arrival || train.to_departure))}</strong>
                    <span>${esc(train.to_station)}</span>
                  </div>
                </div>

                <div style="display:flex;gap:8px;justify-content:flex-end;flex-wrap:wrap">
                  <button type="button" class="chip-btn" data-row-fare="${esc(train.train_number)}">Exact Fare</button>
                  <button type="button" class="chip-btn" data-row-all="${esc(train.train_number)}">All Classes</button>
                  <button type="button" class="chip-btn" data-alt-train="${esc(train.train_number)}">Alternates</button>
                </div>
              </div>

              <div class="chip-row" style="margin-top:12px">
                <span class="chip-label">6-day seat availability:</span>
                ${classes.length
                  ? classes.map((cls) => `<button type="button" class="chip-btn" data-check-cls="${esc(cls)}" data-train="${esc(train.train_number)}">${esc(cls)}</button>`).join("")
                  : `<span class="chip-label">Classes not listed — use All Classes</span>`}
              </div>
              <div class="avail-mount" id="avail-${esc(train.train_number)}"></div>
              <div class="alt-mount"></div>
            </div>`;
          })
          .join("")}
      </div>
      <div class="alt-global-bar">
        <button type="button" class="chip-btn" id="trains-alt-scan">Find alternates for all WL/RAC trains</button>
      </div>
      <div id="alternates-mount" class="alt-mount"></div>
    </div>`;

    result.querySelectorAll("[data-train-sort]").forEach((btn) => {
      btn.addEventListener("click", () => {
        currentTrainsSort = btn.dataset.trainSort;
        renderTrainsResults(search);
      });
    });

    const jumpToFare = async (train) => {
      const dateVal = activeDate();
      const quotaVal = activeQuota();
      $("fare-train").value = train.train_number;
      setTab("fare");
      const loaded = await loadTrainRoute("fare", { force: true });
      if (!loaded) return;
      $("fare-from").value = search.from;
      populateTo("fare", search.from);
      $("fare-to").value = search.to;
      if (dateVal) $("fare-date").value = dateVal;
      $("fare-quota").value = normalizeQuotaValue(quotaVal);
      $("fare-class").value = (train.classes || [])[0] || "";
      syncCalcBadges("fare");
      renderCalcClassTiles("fare");
      if ($("fare-from").value && $("fare-to").value && $("fare-class").value) {
        $("fare-form").requestSubmit();
      }
    };

    result.querySelectorAll("[data-open-train-info]").forEach((button) => {
      button.addEventListener("click", () => {
        openTrainInfo(button.dataset.openTrainInfo);
      });
    });
    result.querySelectorAll("[data-row-fare]").forEach((button) => {
      button.addEventListener("click", () => {
        const train = rawList.find((item) => item.train_number === button.dataset.rowFare);
        if (train) jumpToFare(train);
      });
    });
    const markActiveChip = (button) => {
      const card = button.closest(".train-item");
      card?.querySelectorAll(".chip-btn.is-active").forEach((other) => other.classList.remove("is-active"));
      button.classList.add("is-active");
    };
    result.querySelectorAll("[data-check-cls]").forEach((button) => {
      button.addEventListener("click", () => {
        markActiveChip(button);
        fetchInlineAvailability(button.dataset.train, search.from, search.to, activeDate(), button.dataset.checkCls, activeQuota());
      });
    });
    result.querySelectorAll("[data-row-all]").forEach((button) => {
      button.addEventListener("click", () => {
        markActiveChip(button);
        fetchInlineAvailability(button.dataset.rowAll, search.from, search.to, activeDate(), "ALL", activeQuota());
      });
    });
    result.querySelectorAll("[data-alt-train]").forEach((button) => {
      button.addEventListener("click", () => {
        markActiveChip(button);
        const mountEl = button.closest(".train-item")?.querySelector(".alt-mount");
        runAlternatesScan({ trainFilter: button.dataset.altTrain, mountEl });
      });
    });
    result.querySelector("#trains-alt-scan")?.addEventListener("click", () => {
      runAlternatesScan({ trainFilter: null, mountEl: result.querySelector("#alternates-mount") });
    });
  }

  async function searchTrainsBetween(event) {
    event.preventDefault();
    const result = $("trains-result");
    const token = ++trainsReqToken;
    let fromCode = null;
    let toCode = null;
    try {
      fromCode = await resolveTrainsStation("trains-from");
      if (token !== trainsReqToken) return;
      toCode = await resolveTrainsStation("trains-to");
      if (token !== trainsReqToken) return;
    } catch (error) {
      if (token !== trainsReqToken) return;
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
      return;
    }
    if (!fromCode || !toCode) {
      result.innerHTML = `<div class="result-card error">Choose both a From and To station, for example NDLS → MMCT.</div>`;
      return;
    }
    if (fromCode === toCode) {
      result.innerHTML = `<div class="result-card error">Origin and destination stations must be different.</div>`;
      return;
    }

    result.innerHTML = `<div class="result-card loading">Searching direct trains…</div>`;
    try {
      const category = $("trains-category").value || null;
      const trains = await STATIC.findTrainsBetween(fromCode, toCode, category);
      if (token !== trainsReqToken) return;
      currentTrainsSort = "default";
      const searchDate = $("trains-date").value || tomorrowDateValue();
      const searchQuota = $("trains-quota").value || "GN";
      let trainsToShow = trains;
      let dateFilterNote = "";
      try {
        const route = await AVAIL.searchRoute(fromCode, toCode, searchDate, searchQuota);
        if (token !== trainsReqToken) return;
        const byTrain = route.by_train || {};
        if (!route.error && Object.keys(byTrain).length) {
          trainsToShow = trains
            .filter((t) => byTrain[t.train_number])
            .map((t) => {
              const live = byTrain[t.train_number];
              const liveDays = live.run_days && Object.values(live.run_days).some(Boolean) ? live.run_days : t.run_days;
              return { ...t, run_days: liveDays, running_days: live.running_days };
            });
        } else {
          dateFilterNote = " — showing all trains (date filter unavailable)";
        }
      } catch (e) { /* keep the unfiltered static list */ }
      lastTrainsSearch = {
        from: fromCode,
        to: toCode,
        date: searchDate,
        quota: searchQuota,
        trains: trainsToShow,
        dateFilterNote
      };
      if (trains.length) saveRecentRoute(fromCode, toCode);
      renderTrainsResults(lastTrainsSearch);
      (async () => {
        const mount = document.createElement("div");
        mount.id = "trains-connections";
        mount.innerHTML = `<div class="avail-box">Finding 1-connection options…</div>`;
        result.appendChild(mount);
        try {
          const conns = await STATIC.findConnectionsBetween(fromCode, toCode, category, { date: searchDate });
          if (token !== trainsReqToken) return;
          if (!conns.length) { mount.remove(); return; }
          mount.innerHTML = renderConnections(conns, searchDate);
          (async () => {
            const slots = [...mount.querySelectorAll("[data-runs-slot]")];
            if (!slots.length) return;
            const groups = new Map();
            slots.forEach((slot) => {
              const key = `${slot.dataset.from}|${slot.dataset.to}|${slot.dataset.date}`;
              if (!groups.has(key)) groups.set(key, []);
              groups.get(key).push(slot);
            });
            await Promise.all([...groups.entries()].map(async ([key, groupSlots]) => {
              const [from, to, date] = key.split("|");
              try {
                const route = await AVAIL.searchRoute(from, to, date, searchQuota);
                if (token !== trainsReqToken || route.error) return;
                const byTrain = route.by_train || {};
                groupSlots.forEach((slot) => {
                  const live = byTrain[slot.dataset.train];
                  if (live) slot.innerHTML = runsHtml(live, weekdayMonFirst(date));
                });
              } catch { /* keep the slot empty */ }
            }));
          })();
          mount.querySelectorAll("[data-open-train-info]").forEach((button) => {
            button.addEventListener("click", () => {
              openTrainInfo(button.dataset.openTrainInfo);
            });
          });
          mount.querySelectorAll("[data-conn-cls]").forEach((button) => {
            button.addEventListener("click", () => {
              const card = button.closest(".train-item");
              card?.querySelectorAll(".chip-btn.is-active").forEach((o) => o.classList.remove("is-active"));
              button.classList.add("is-active");
              const legMount = button.closest(".connection-leg")?.querySelector(".avail-mount");
              fetchInlineAvailability(button.dataset.train, button.dataset.from, button.dataset.to, button.dataset.date, button.dataset.connCls, searchQuota, legMount);
            });
          });
        } catch (e) { mount.remove(); }
      })();
    } catch (error) {
      if (token !== trainsReqToken) return;
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  function fmtMins(m) {
    if (m < 0) return "—";
    const h = Math.floor(m / 60), mm = m % 60;
    return h ? `${h}h ${String(mm).padStart(2, "0")}m` : `${mm}m`;
  }

  function renderConnections(conns, baseDateStr) {
    const baseParts = String(baseDateStr || "").split("-").map(Number);
    const base = baseParts.length === 3 ? new Date(baseParts[0], baseParts[1] - 1, baseParts[2]) : new Date();
    const dateAfter = (days) => {
      const d = new Date(base);
      d.setDate(d.getDate() + days);
      const pad = (n) => String(n).padStart(2, "0");
      return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
    };
    const legHtml = (leg, legDate) => `
      <div class="connection-leg">
        <div class="boarding-title" style="font-size:15px">
          <button type="button" class="train-no-pill" data-open-train-info="${esc(leg.train_number)}" title="View train schedule">${esc(leg.train_number)}</button>
          <strong>${esc(leg.train_name)}</strong>
          ${leg.category ? `<span class="status-badge badge-info">${esc(leg.category)}</span>` : ""}
          <span class="runs-slot" data-runs-slot data-train="${esc(leg.train_number)}" data-from="${esc(leg.from_station)}" data-to="${esc(leg.to_station)}" data-date="${legDate}"></span>
          <span style="margin-left:8px">${esc(leg.from_departure || leg.from_arrival)} ${esc(leg.from_station)} → ${esc(leg.to_arrival || leg.to_departure)} ${esc(leg.to_station)}</span>
        </div>
        <div class="chip-row" style="margin-top:8px">
          <span class="chip-label">Availability:</span>
          ${(leg.classes || []).map((cls) => `<button type="button" class="chip-btn" data-conn-cls="${esc(cls)}" data-train="${esc(leg.train_number)}" data-from="${esc(leg.from_station)}" data-to="${esc(leg.to_station)}" data-date="${legDate}">${esc(cls)}</button>`).join("") || `<span class="chip-label">Classes not listed</span>`}
        </div>
        <div class="avail-mount"></div>
      </div>`;
    return `<div class="boarding-card" style="margin-top:14px">
      <div class="boarding-head"><div class="boarding-title"><span>1 connection</span></div></div>
      ${conns.map((c) => {
        const off2 = Math.max(0, Math.floor((c.leg2_dep_abs - c.dep_abs) / 1440));
        const isMetro = c.transfer_type === "metro" && c.hub_to && c.hub_to !== c.hub;
        const changeLabel = isMetro
          ? `⇄ Transfer across city: <strong>${esc(c.hub_name)} (${esc(c.hub)})</strong> → <strong>${esc(c.hub_to_name || c.hub_to)} (${esc(c.hub_to)})</strong> · wait ${fmtMins(c.layover_mins)}`
          : `⇄ Change at <strong>${esc(c.hub_name)} (${esc(c.hub)})</strong> · wait ${fmtMins(c.layover_mins)}`;
        const commonCls = Array.isArray(c.common_classes) && c.common_classes.length
          ? ` · Common: ${esc(c.common_classes.join(", "))}`
          : "";
        return `<div class="train-item connection-item">
          ${legHtml(c.leg1, baseDateStr)}
          <div class="connection-change">${changeLabel}</div>
          ${legHtml(c.leg2, dateAfter(off2))}
          <div class="meta-pill" style="margin-top:8px;display:inline-block">Total ${fmtMins(c.duration_mins)} · ${c.distance_km} km${commonCls}</div>
        </div>`;
      }).join("")}
      <p style="color:var(--muted);font-size:12.5px;margin:8px 2px 0">Connections from static timetables — check each leg's availability for its travel date.</p>
    </div>`;
  }

  function availabilityBadge(status) {
    const text = String(status || "—").toUpperCase();
    if (text.startsWith("AVBL") || text.startsWith("CURR") || text.startsWith("CNF")) return "badge-cnf";
    if (text.startsWith("WL") || text.startsWith("RAC")) return "badge-rac";
    if (text.startsWith("REGRET") || text.startsWith("CANCELLED") || text === "ERR") return "badge-wl";
    return "badge-info";
  }

  function availabilityTileClass(status) {
    const text = String(status || "—").toUpperCase();
    if (text.startsWith("AVBL") || text.startsWith("CURR") || text.startsWith("CNF")) return "is-avbl";
    if (text.startsWith("WL") || text.startsWith("RAC")) return "is-wl";
    if (text.startsWith("REGRET") || text.startsWith("CANCELLED") || text === "ERR") return "is-regret";
    return "";
  }

  function renderAvailabilityClass(clsCode, info) {
    if (!info || info.error) {
      return `<div class="avail-class"><strong>${esc(clsCode)}:</strong> <span>${esc((info && info.error) || "Unavailable")}</span></div>`;
    }
    const route = [info.from_stn_name, info.to_stn_name].filter(Boolean).join(" → ");
    const tiles = (info.dates || [])
      .map((dt) => {
        const pct = dt.cp_percentage !== null && dt.cp_percentage !== undefined ? Number(dt.cp_percentage) : null;
        const prob = pct !== null ? `${pct}% odds` : dt.cp_perc || dt.cp_prob || "";
        return `<div class="avail-tile ${availabilityTileClass(dt.status)}">
          <div class="avail-tile-date">${esc(dt.date_label || dt.date || "")}</div>
          <div class="avail-tile-status"><span class="status-badge ${availabilityBadge(dt.status)}">${esc(dt.status && dt.status !== "—" ? dt.status : dt.raw_status || "—")}</span></div>
          <div class="avail-tile-meta">
            <span>${dt.total_fare ? inr(dt.total_fare) : "Fare N/A"}</span>
            ${prob ? `<span style="font-size:11px;color:var(--muted)">${esc(prob)}</span>` : ""}
          </div>
          ${pct !== null ? `<div class="odds-bar"><i style="width:${Math.max(0, Math.min(100, pct))}%"></i></div>` : ""}
        </div>`;
      })
      .join("");

    return `<div class="avail-class">
      <div class="avail-class-head">
        <strong>Class ${esc(clsCode)}${info.quota ? ` · ${esc(info.quota)}` : ""}</strong>
        ${route ? `<span>${esc(route)}</span>` : ""}
      </div>
      <div class="avail-grid">${tiles}</div>
    </div>`;
  }

  function formatAvailMeta(info, isLiveRefresh) {
    const rawTime = String(info?.cache_time || "").trim();
    const label = isLiveRefresh ? "Live" : info?.from_cache === false ? "Live" : "Cached";
    return rawTime ? `${label} · ${rawTime}` : label;
  }

  async function fetchInlineAvailability(trainNo, fromCode, toCode, dateStr, clsCode, quota, mountEl = null, opts = {}) {
    const mount = mountEl || document.getElementById(`avail-${trainNo}`);
    if (!mount) return;
    const forceRefresh = Boolean(opts.forceRefresh);
    const reqId = String((Number(mount.dataset.reqId) || 0) + 1);
    mount.dataset.reqId = reqId;
    mount.innerHTML = `<div class="avail-box">${forceRefresh ? "Refreshing" : "Checking"} ${clsCode === "ALL" ? "all classes" : esc(clsCode)} for ${esc(trainNo)}…</div>`;
    const renderHead = (metaText) => `<div class="avail-box-head">
      <span class="avail-box-meta">${esc(metaText)}</span>
      <button type="button" class="avail-refresh-btn" data-avail-refresh aria-label="Refresh seat availability for ${esc(trainNo)}">⟳ Refresh</button>
    </div>`;
    const wireRefresh = () => {
      const btn = mount.querySelector("[data-avail-refresh]");
      btn?.addEventListener("click", () => {
        btn.disabled = true;
        btn.textContent = "⟳ Refreshing…";
        fetchInlineAvailability(trainNo, fromCode, toCode, dateStr, clsCode, quota, mount, { forceRefresh: true });
      });
    };
    try {
      if (clsCode === "ALL") {
        const train = (lastTrainsSearch?.trains || []).find((item) => item.train_number === trainNo);
        let classes = train && train.classes && train.classes.length ? train.classes : [];
        if (!classes.length) {
          const route = await AVAIL.searchRoute(fromCode, toCode, dateStr, quota, { forceRefresh });
          if (mount.dataset.reqId !== reqId) return;
          classes = (route.by_train || {})[trainNo]?.classes || [];
        }
        if (!classes.length) {
          mount.innerHTML = `<div class="avail-box">Classes not listed for this train</div>`;
          return;
        }
        const byClass = await AVAIL.getAllClasses(trainNo, fromCode, toCode, dateStr, classes, quota, { forceRefresh });
        if (mount.dataset.reqId !== reqId) return;
        const sampleInfo = Object.values(byClass).find((item) => item && !item.error);
        const meta = formatAvailMeta(sampleInfo, forceRefresh || String(quota).toUpperCase() === "TQ");
        mount.innerHTML = `<div class="avail-box">${renderHead(meta)}${Object.entries(byClass)
          .map(([cls, info]) => renderAvailabilityClass(cls, info))
          .join("")}</div>`;
        wireRefresh();
      } else {
        const data = await AVAIL.getAvailability(trainNo, fromCode, toCode, dateStr, clsCode, quota, { forceRefresh });
        if (mount.dataset.reqId !== reqId) return;
        const meta = formatAvailMeta(data, forceRefresh || String(quota).toUpperCase() === "TQ");
        mount.innerHTML = data.error
          ? `<div class="avail-box">${renderHead("Error")}<div class="result-card error">${esc(data.error)}</div></div>`
          : `<div class="avail-box">${renderHead(meta)}${renderAvailabilityClass(clsCode, data)}</div>`;
        wireRefresh();
      }
    } catch (error) {
      if (mount.dataset.reqId !== reqId) return;
      mount.innerHTML = `<div class="avail-box">${renderHead("Error")}<div class="result-card error">${esc(error.message)}</div></div>`;
      wireRefresh();
    }
  }

  function resetTrains() {
    trainsReqToken++;
    $("trains-from").value = "";
    $("trains-to").value = "";
    $("trains-date").value = tomorrowDateValue();
    $("trains-quota").value = "GN";
    syncTrainsQuotaHint();
    $("trains-category").selectedIndex = 0;
    lastTrainsSearch = null;
    currentTrainsSort = "default";
    AVAIL.clearCache();
    renderEmptyState("trains");
  }

  /* ---------- LIVE TRAIN TELEMETRY ---------- */
  let liveTimer = null;
  let liveCountdown = 60;
  let lastLiveSearch = null;

  function pauseLiveTimer() {
    if (liveTimer) {
      clearInterval(liveTimer);
      liveTimer = null;
    }
    const lbl = $("live-refresh-label");
    if (lbl) lbl.textContent = "Auto-refresh 60s";
  }

  function stopLiveAutoRefresh() {
    pauseLiveTimer();
    const cb = $("live-auto-refresh");
    if (cb) cb.checked = false;
  }

  function startLiveTimer() {
    pauseLiveTimer();
    liveCountdown = 60;
    const lbl = $("live-refresh-label");
    if (lbl) lbl.textContent = `Refreshing in ${liveCountdown}s`;
    liveTimer = setInterval(() => {
      if (document.hidden || !lastLiveSearch) return;
      liveCountdown -= 1;
      if (liveCountdown <= 0) {
        liveCountdown = 60;
        runLiveFetch(lastLiveSearch.trainNumber, lastLiveSearch.startDay, { isRefresh: true });
      }
      if (lbl) lbl.textContent = `Refreshing in ${liveCountdown}s`;
    }, 1000);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && $("live-auto-refresh")?.checked && lastLiveSearch && $("live-tool")?.classList.contains("active")) {
      liveCountdown = 60;
    }
  });

  function liveDelayText(minutes) {
    if (minutes === null || minutes === undefined || minutes === "") return null;
    const value = Number(minutes);
    if (!Number.isFinite(value)) return null;
    if (value > 0) return `Late ${value}m`;
    if (value < 0) return `Early ${Math.abs(value)}m`;
    return "On time";
  }

  function liveDelayBadge(minutes) {
    if (minutes === null || minutes === undefined || minutes === "") {
      return `<span class="status-badge badge-info">—</span>`;
    }
    const value = Number(minutes);
    if (!Number.isFinite(value)) return `<span class="status-badge badge-info">—</span>`;
    if (value > 0) return `<span class="status-badge badge-wl">+${value}m delay</span>`;
    if (value < 0) return `<span class="status-badge badge-cnf">Early ${Math.abs(value)}m</span>`;
    return `<span class="status-badge badge-cnf">On Time</span>`;
  }

  function liveStatusBadge(status, exceptions) {
    const raw = String(status || "").toLowerCase();
    const exceptionText = (exceptions || []).map((item) => JSON.stringify(item).toLowerCase()).join(" ");
    if (raw === "cancelled" || exceptionText.includes("cancel")) {
      return `<span class="status-badge badge-wl">Cancelled</span>`;
    }
    if (raw === "running") return `<span class="status-badge badge-cnf">● Running</span>`;
    if (raw === "completed" || raw === "reached_destination") {
      return `<span class="status-badge badge-cnf">Completed</span>`;
    }
    if (raw.includes("terminat") || raw.includes("divert")) {
      return `<span class="status-badge badge-rac">${esc(status)}</span>`;
    }
    if (raw === "yet_to_start" || raw === "not-started" || raw === "not_started" || raw === "scheduled") {
      return `<span class="status-badge badge-info">Yet to Start</span>`;
    }
    return `<span class="status-badge badge-info">${esc(status || "Live")}</span>`;
  }

  function format12h(text) {
    const match = String(text || "").match(/^(\d{1,2}):(\d{2})$/);
    if (!match) return "—";
    let hours = Number(match[1]) % 12;
    if (hours === 0) hours = 12;
    return `${hours}:${match[2]}${Number(match[1]) >= 12 ? "PM" : "AM"}`;
  }

  function formatKm(value) {
    const num = Number(value);
    return Number.isFinite(num) ? String(Math.round(num * 10) / 10) : "";
  }

  function estimateTrainSpeed(data, stations) {
    const loc = data.current_location;
    if (loc && loc.speed_kmh != null && Number.isFinite(Number(loc.speed_kmh)) && Number(loc.speed_kmh) > 0) {
      return { label: "Current Speed", value: `${Math.round(Number(loc.speed_kmh))} km/h` };
    }
    if (data.avg_speed_kmh && Number.isFinite(Number(data.avg_speed_kmh))) {
      return { label: "Avg Speed", value: `${Math.round(Number(data.avg_speed_kmh))} km/h` };
    }
    const totalKm = Number(data.total_distance_km ?? stations.at(-1)?.distance_km ?? 0);
    const durMins = Number(data.duration_minutes || 0);
    if (totalKm > 0 && durMins > 0) {
      return { label: "Avg Speed", value: `${Math.round(totalKm / (durMins / 60))} km/h` };
    }
    return { label: "Current Speed", value: "—" };
  }

  function liveStatsStrip(data) {
    const stations = data.stations || [];
    const location = data.current_location;
    const completed = String(data.train_status || "").toLowerCase() === "completed";
    const totalDist = data.total_distance_km ?? (stations.length ? stations[stations.length - 1].distance_km : null);

    // 1. Live Status
    const delayMin = Number(data.delay_minutes);
    let statusText = liveDelayText(data.delay_minutes) || "Scheduled";
    let statusCls = "";
    if (String(data.train_status || "").toLowerCase() === "cancelled") {
      statusText = "Cancelled";
      statusCls = "is-severe";
    } else if (completed) {
      statusText = "Completed";
      statusCls = "is-ontime";
    } else if (Number.isFinite(delayMin) && delayMin > 0) {
      statusCls = delayMin >= 30 ? "is-severe" : "is-late";
    } else if (Number.isFinite(delayMin) && delayMin <= 0 && data.is_live) {
      statusCls = "is-ontime";
    }

    // 2. Current Location
    let locText = "—";
    if (location && location.station_code) {
      locText = location.station_name
        ? `${location.station_name} (${location.station_code})`
        : location.station_code;
    } else if (completed && stations.length) {
      const last = stations[stations.length - 1];
      locText = `${last.station_name || last.station_code} (${last.station_code})`;
    } else if (stations.length) {
      const first = stations[0];
      locText = `${first.station_name || first.station_code} (${first.station_code})`;
    }

    // 3. Next Halt + ETA
    let nextText = completed ? "Destination Reached" : "—";
    if (!completed) {
      const nextSt = data.next_halt
        ? stations.find(
            (s) =>
              (data.next_halt.sequence != null && s.sequence != null && Number(s.sequence) === Number(data.next_halt.sequence)) ||
              s.station_code === data.next_halt.station_code
          )
        : stations.find((s) => s.status === "upcoming") || stations[1];
      const code = data.next_halt?.station_code || nextSt?.station_code || "";
      const etaRaw =
        nextSt?.expected_arrival ||
        nextSt?.scheduled_arrival ||
        nextSt?.expected_departure ||
        nextSt?.scheduled_departure ||
        data.next_halt?.expected_arrival ||
        "";
      const eta = clockText(etaRaw);
      if (code) nextText = `${code}${eta !== "—" ? ` · ${eta}` : ""}`;
    }

    // 4. Distance Covered
    const currentKm =
      location && location.distance_from_origin_km != null
        ? Number(location.distance_from_origin_km)
        : completed && totalDist != null
        ? Number(totalDist)
        : null;
    const distText =
      totalDist != null && formatKm(totalDist)
        ? `${currentKm !== null && Number.isFinite(currentKm) ? formatKm(currentKm) : "0"} / ${formatKm(totalDist)} km`
        : "—";

    // 5. Current / Avg Speed
    const speed = estimateTrainSpeed(data, stations);

    const tiles = [
      { label: "Live Status", value: statusText, cls: statusCls },
      { label: "Current Location", value: locText, cls: "" },
      { label: "Next Halt + ETA", value: nextText, cls: "" },
      { label: "Distance Covered", value: distText, cls: "" },
      { label: speed.label, value: speed.value, cls: "" }
    ];

    return `<div class="rr-stats">${tiles
      .map(
        (t) =>
          `<div class="rr-stat"><span class="rr-stat-label">${esc(t.label)}</span><span class="rr-stat-value ${t.cls}">${esc(t.value)}</span></div>`
      )
      .join("")}</div>`;
  }

  function liveTimeline(data) {
    const stations = data.stations || [];
    const location = data.current_location;
    let html = "";
    let lastDay = null;

    let activeIdx = -1;
    stations.forEach((st, idx) => {
      if (
        (location && st.station_code && st.station_code === location.station_code) ||
        st.status === "departed" ||
        st.status === "at-station"
      ) {
        activeIdx = idx;
      }
    });

    stations.forEach((station, idx) => {
      const day = station.arrival_day ?? station.departure_day ?? station.day ?? "";
      if (day !== "" && String(day) !== String(lastDay)) {
        const sepUpcoming = activeIdx < 0 || idx > activeIdx;
        html += `<div class="rr-day-sep${sepUpcoming ? " is-upcoming" : ""}">
          <div></div>
          <div class="rr-day-sep-rail" aria-hidden="true"></div>
          <div class="rr-day-sep-label">DAY ${esc(day)}</div>
        </div>`;
      }
      if (day !== "") lastDay = day;

      const isCurrent = Boolean(location && station.station_code && station.station_code === location.station_code);
      const isNext = Boolean(
        data.next_halt &&
          station.sequence !== null &&
          station.sequence !== undefined &&
          Number(station.sequence) === Number(data.next_halt.sequence)
      );
      const isPassed = !isCurrent && (station.status === "departed" || (activeIdx >= 0 && idx < activeIdx));
      const rowClass = isCurrent ? "rr-row is-current" : isNext ? "rr-row is-next" : isPassed ? "rr-row is-passed" : "rr-row";

      const topSolid = isPassed || isCurrent;
      const bottomSolid = isPassed;

      const schedClock = clockText(station.scheduled_arrival || station.scheduled_departure);
      const liveClock = clockText(
        station.actual_arrival ||
          station.expected_arrival ||
          station.actual_departure ||
          station.expected_departure ||
          station.scheduled_arrival ||
          station.scheduled_departure
      );
      const delay = station.delay_departure ?? station.delay_arrival;
      const isDelayed = Number(delay) > 0 && schedClock !== "—" && liveClock !== "—" && schedClock !== liveClock;
      const isExpected = !station.actual_arrival && !station.actual_departure && Boolean(station.expected_arrival || station.expected_departure);

      const subline = [
        station.distance_km !== "" && station.distance_km !== null && station.distance_km !== undefined
          ? `${formatKm(station.distance_km)} km`
          : "",
        station.platform ? `Platform ${station.platform}` : ""
      ]
        .filter(Boolean)
        .join(" · ");

      html += `<div class="${rowClass}"${isCurrent ? ' id="rr-current-row"' : ""}>
        <div class="rr-times">
          ${isDelayed ? `<s>${esc(schedClock)}</s>` : ""}
          <span class="${isDelayed ? "is-delayed-time" : ""}${isExpected ? " is-exp" : ""}">${esc(liveClock)}</span>
        </div>
        <div class="rr-rail-node" aria-hidden="true">
          <span class="rr-rail-top ${topSolid ? "is-solid" : "is-dashed"}"></span>
          <span class="rr-rail-dot"></span>
          <span class="rr-rail-bottom ${bottomSolid ? "is-solid" : "is-dashed"}"></span>
        </div>
        <div class="rr-station">
          <div class="rr-station-name">
            <button type="button" class="rr-code-pill" data-live-station="${esc(station.station_code)}" title="Open station board">${esc(station.station_code || "—")}</button>
            <span>${esc(station.station_name || "")}</span>
          </div>
          ${subline ? `<div class="rr-station-sub">${esc(subline)}</div>` : ""}
        </div>
        <div class="rr-row-right">
          ${liveDelayBadge(delay)}
        </div>
      </div>`;
    });

    return html || `<div class="result-card">No stations returned.</div>`;
  }

  let liveMapView = null;

  function liveMarkerFromPayload(live, trainNumber) {
    const loc = live?.current_location;
    if (loc?.previous_halt?.station_code && loc?.next_halt?.station_code) {
      return {
        prev: loc.previous_halt.station_code,
        next: loc.next_halt.station_code,
        frac: loc.segment_progress ?? 0.5,
        label: `${trainNumber} · ${loc.station_code || ""}`
      };
    }
    if (loc?.station_code) {
      return { prev: loc.station_code, next: loc.station_code, frac: 0, label: `${trainNumber} · ${loc.station_code}` };
    }
    return null;
  }

  async function mountLiveMap(result, data) {
    if (!window.RailMapView) return;
    const host = document.getElementById("rr-live-map-host");
    if (!host) return;
    const status = host.querySelector(".train-map-status");
    try {
      const mapData = await ensureMapData();
      if (!result.contains(host)) return;
      const codes = (data.stations || []).map((s) => s.station_code).filter(Boolean);
      lastMapRoute = { number: data.train_number, codes };
      const marker = liveMarkerFromPayload(data, data.train_number);
      lastMapLive = marker;
      if (liveMapView) liveMapView.destroy?.();
      liveMapView = new window.RailMapView.MapView(host.querySelector("canvas"), {
        onStationClick: (code) => openStationByCode(code)
      });
      liveMapView.setData(mapData.nodes, mapData.edges, mapData.edgeGeom);
      if (mapData.boundaries?.length) liveMapView.setBoundaries(mapData.boundaries);
      liveMapView.highlightRoute(codes);
      liveMapView.fit(codes);
      wireMapControls(host, liveMapView, codes);
      if (marker) liveMapView.setLive(marker);
      host.querySelector(".train-map-expand")?.addEventListener("click", () => openMapOverlay());
      if (!status) return;
      if (marker && data.next_halt?.station_code) {
        status.textContent = `Next halt: ${data.next_halt.station_code}${data.next_halt.station_name ? ` · ${data.next_halt.station_name}` : ""}`;
      } else if (!data.is_live) {
        status.textContent = "Scheduled route schematic";
      } else {
        status.textContent = "";
      }
    } catch (error) {
      if (status) status.textContent = `Map unavailable: ${error.message}`;
    }
  }

  function renderLiveResult(data, noticeHtml = "") {
    const result = $("live-result");
    const updated = data.last_updated_at ? clockText(data.last_updated_at) : "";
    const exceptions = data.exceptions || [];
    const exceptionHtml = exceptions.length
      ? `<div class="result-card error" style="margin-bottom:14px">${exceptions
          .map((item) => {
            const text =
              item.message ||
              item.description ||
              item.type ||
              item.status ||
              [item.stationCode, item.stationName].filter(Boolean).join(" ") ||
              JSON.stringify(item);
            return esc(String(text));
          })
          .join("<br>")}</div>`
      : "";

    const haltCount = esc(String(data.total_halts ?? (data.stations || []).length));
    const liveMapPill = data.is_live
      ? `<span class="rr-live-pill">● LIVE</span>`
      : updated && updated !== "—"
      ? `<span class="rr-live-pill is-dim">Updated ${esc(updated)}</span>`
      : "";

    result.innerHTML = `${noticeHtml}${exceptionHtml}<div class="rr-live">
      <div class="boarding-card">
        <div class="boarding-head">
          <div>
            <div class="boarding-title">
              <span class="train-no-pill">${esc(data.train_number || "")}</span>
              <span>${esc(data.train_name || data.train_type || "")}</span>
              ${liveStatusBadge(data.train_status, exceptions)}
            </div>
            <div class="meta-badges">
              ${data.route ? `<span class="meta-pill">${esc(data.route)}</span>` : ""}
              ${data.date ? `<span class="meta-pill">Start: ${esc(data.date)}</span>` : ""}
              ${updated && updated !== "—" ? `<span class="meta-pill">Updated ${esc(updated)}</span>` : ""}
            </div>
          </div>
        </div>
      </div>
      ${liveStatsStrip(data)}
      <div id="rr-coach-host"></div>
      <div class="rr-live-grid">
        <div class="boarding-card rr-timeline-card">
          <div class="rr-card-head">
            <span>Connected Halt Timeline</span>
            <span class="meta-pill">${haltCount} halts</span>
          </div>
          <div class="rr-timeline">${liveTimeline(data)}</div>
          ${data.current_location ? `<button type="button" class="rr-float-jump" id="rr-jump-current" title="Jump to current station" aria-label="Jump to current station">↓</button>` : ""}
        </div>
        <div class="boarding-card rr-map-card" id="rr-live-map-host">
          <div class="rr-map-head"><span>Route Map</span><span class="rr-map-head-right">${liveMapPill}<button type="button" class="train-map-expand">Expand</button></span></div>
          <div class="train-map-canvas-wrap"><canvas class="train-map-canvas rr-live-map-canvas" aria-label="Route map for ${esc(data.train_number || "")}"></canvas><div class="map-zoom-controls"><button type="button" data-map-zoom="in" aria-label="Zoom in">+</button><button type="button" data-map-zoom="out" aria-label="Zoom out">−</button><button type="button" data-map-zoom="fit" aria-label="Fit route">⌂</button></div></div>
          <div class="train-map-status">Loading map…</div>
        </div>
      </div>
    </div>`;

    $("rr-jump-current")?.addEventListener("click", () => {
      scrollToLiveCurrent();
    });

    if (window.RailCoachPosition) {
      window.RailCoachPosition.mount(document.getElementById("rr-coach-host"), data, pendingCoachHighlight ? { highlightCoach: pendingCoachHighlight } : undefined);
      pendingCoachHighlight = null;
    }
    mountLiveMap(result, data);

    result.querySelectorAll("[data-live-station]").forEach((button) => {
      button.addEventListener("click", () => {
        openStationByCode(button.dataset.liveStation);
      });
    });
  }

  function renderStaticLiveFallback(trainData, noticeHtml) {
    const stations = (trainData.route || []).map((stop) => ({
      station_code: stop.station_code || "",
      station_name: stop.station_name || "",
      day: stop.day || "",
      arrival_day: stop.day ? Number(stop.day) || stop.day : null,
      departure_day: stop.day ? Number(stop.day) || stop.day : null,
      distance_km: stop.distance_km ?? "",
      platform: "",
      scheduled_arrival: clockText(stop.arrival),
      scheduled_departure: clockText(stop.departure),
      actual_arrival: "",
      actual_departure: "",
      expected_arrival: "",
      expected_departure: "",
      delay_arrival: null,
      delay_departure: null,
      status: "",
      is_halt: true,
      sequence: null
    }));
    const origin = stations[0]?.station_code || "";
    const destination = stations[stations.length - 1]?.station_code || "";
    renderLiveResult(
      {
        train_number: trainData.train_number || extractTrainNumber($("live-train").value),
        train_name: trainData.train_name || "",
        train_type: trainData.category || "",
        route: origin && destination ? `${origin} → ${destination}` : "",
        train_status: "scheduled",
        stations
      },
      noticeHtml
    );
  }

  async function runLiveFetch(trainNumber, startDay, { isRefresh = false } = {}) {
    const result = $("live-result");
    const token = ++liveReqToken;
    try {
      const data = await LIVE.getLiveStatus(trainNumber, { startDay });
      if (token !== liveReqToken) return false;
      if (!isRefresh) saveRecentTrain(data.train_number || trainNumber, data.train_name || "");
      lastLiveSearch = { trainNumber, startDay };
      renderLiveResult(data);
      return true;
    } catch (error) {
      if (token !== liveReqToken) return false;
      if (isRefresh) {
        stopLiveAutoRefresh();
        toast(`Live refresh stopped: ${error.message}`);
        return false;
      }
      const notice = `<div class="result-card error" style="margin-bottom:14px">${esc(error.message)} Showing scheduled timetable instead.</div>`;
      result.innerHTML = `<div class="result-card loading">Loading scheduled timetable…</div>`;
      try {
        const trainData = await STATIC.loadTrain(trainNumber);
        if (token !== liveReqToken) return false;
        if (!trainData) throw new Error(`Train ${trainNumber} not found in static timetable.`);
        saveRecentTrain(trainData.train_number || trainNumber, trainData.train_name || "");
        renderStaticLiveFallback(trainData, notice);
      } catch (fallbackError) {
        if (token !== liveReqToken) return false;
        result.innerHTML = `<div class="result-card error">${esc(error.message)}<br>${esc(fallbackError.message)}</div>`;
      }
      return false;
    }
  }

  async function trackLive(event) {
    event.preventDefault();
    pauseLiveTimer();
    const trainNumber = extractTrainNumber($("live-train").value);
    const result = $("live-result");
    if (!/^\d{5}$/.test(trainNumber)) {
      liveReqToken++;
      result.innerHTML = `<div class="result-card error">Enter a 5-digit train number.</div>`;
      return;
    }
    result.innerHTML = `<div class="result-card loading">Acquiring live telemetry for ${esc(trainNumber)}…</div>`;
    const ok = await runLiveFetch(trainNumber, Number($("live-start-day").value || 0));
    if (ok && $("live-auto-refresh").checked) {
      startLiveTimer();
    }
  }

  function resetLive() {
    liveReqToken++;
    stopLiveAutoRefresh();
    $("live-train").value = "";
    $("live-start-day").selectedIndex = 0;
    lastLiveSearch = null;
    renderEmptyState("live");
  }

  /* ---------- WIRE EVENTS & INITIALIZE ---------- */
  document.querySelectorAll(".tab").forEach((button) => {
    button.addEventListener("click", () => setTab(button.dataset.tab));
  });
  initMobileChrome();
  window.addEventListener("hashchange", () => setTab(location.hash.slice(1) || "fare", false));

  document.querySelectorAll(".step-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = $(btn.dataset.target);
      if (!input) return;
      const min = Number(input.min || 0);
      const max = Number(input.max || 99);
      const next = Math.max(min, Math.min(max, (Number(input.value) || 0) + Number(btn.dataset.step)));
      input.value = String(next);
      if (btn.dataset.target?.startsWith("fare-")) {
        syncCalcBadges("fare");
        scheduleAutoCalc("fare", 40);
      } else if (btn.dataset.target?.startsWith("refund-")) {
        syncCalcBadges("refund");
        scheduleAutoCalc("refund", 40);
      }
    });
  });

  if ($("refund-hours-range") && $("refund-hours")) {
    $("refund-hours-range").addEventListener("input", () => {
      syncRefundHours($("refund-hours-range").value, "range");
      scheduleAutoCalc("refund", 50);
    });
    $("refund-hours").addEventListener("input", () => {
      syncRefundHours($("refund-hours").value, "input");
      scheduleAutoCalc("refund", 100);
    });
    document.querySelectorAll(".cliff-preset").forEach((btn) => {
      btn.addEventListener("click", () => {
        syncRefundHours(btn.dataset.hours);
        scheduleAutoCalc("refund", 20);
      });
    });
    syncRefundHours($("refund-hours").value);
  }

  $("fare-train").addEventListener("change", () => loadTrainRoute("fare"));
  $("refund-train").addEventListener("change", () => loadTrainRoute("refund"));
  $("fare-from").addEventListener("change", (event) => {
    populateTo("fare", event.target.value);
    renderCalcClassTiles("fare");
    scheduleAutoCalc("fare", 40);
  });
  $("refund-from").addEventListener("change", (event) => {
    populateTo("refund", event.target.value);
    renderCalcClassTiles("refund");
    scheduleAutoCalc("refund", 40);
  });
  $("fare-to").addEventListener("change", () => {
    syncCalcBadges("fare");
    renderCalcClassTiles("fare");
    scheduleAutoCalc("fare", 40);
  });
  $("refund-to").addEventListener("change", () => {
    syncCalcBadges("refund");
    renderCalcClassTiles("refund");
    scheduleAutoCalc("refund", 40);
  });
  $("fare-date")?.addEventListener("change", () => {
    renderCalcClassTiles("fare");
    scheduleAutoCalc("fare", 40);
  });
  $("fare-adults")?.addEventListener("input", () => {
    syncCalcBadges("fare");
    scheduleAutoCalc("fare", 120);
  });
  $("fare-children")?.addEventListener("input", () => {
    syncCalcBadges("fare");
    scheduleAutoCalc("fare", 120);
  });
  $("refund-pax")?.addEventListener("input", () => {
    syncCalcBadges("refund");
    scheduleAutoCalc("refund", 120);
  });

  $("fare-swap")?.addEventListener("click", () => swapCalcRoute("fare"));
  $("refund-swap")?.addEventListener("click", () => swapCalcRoute("refund"));

  document.querySelectorAll("[data-fare-quota]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("fare-quota").value = btn.dataset.fareQuota;
      syncCalcBadges("fare");
      renderCalcClassTiles("fare");
      scheduleAutoCalc("fare", 20);
    });
  });
  document.querySelectorAll("[data-refund-quota]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("refund-quota").value = btn.dataset.refundQuota;
      syncCalcBadges("refund");
      scheduleAutoCalc("refund", 20);
    });
  });
  document.querySelectorAll("[data-refund-status]").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("refund-status").value = btn.dataset.refundStatus;
      syncCalcBadges("refund");
      scheduleAutoCalc("refund", 20);
    });
  });

  ["fare", "refund"].forEach((k) => {
    $(`${k}-pmode`).addEventListener("change", () => {
      syncPay(k);
      scheduleAutoCalc(k, 40);
    });
    $(`${k}-payment`).addEventListener("change", () => {
      syncPay(k);
      scheduleAutoCalc(k, 40);
    });
    $(`${k}-gateway`).addEventListener("change", () => scheduleAutoCalc(k, 40));
    syncPay(k);
    syncCalcBadges(k);
  });

  $("calc-compare-close")?.addEventListener("click", closeCompareModal);
  $("calc-compare-done")?.addEventListener("click", closeCompareModal);
  $("calc-compare-modal")?.addEventListener("click", (e) => {
    if (e.target === $("calc-compare-modal")) closeCompareModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("calc-compare-modal") && !$("calc-compare-modal").hidden) {
      closeCompareModal();
    }
  });

  $("fare-form").addEventListener("submit", calculateFare);
  $("refund-form").addEventListener("submit", calculateRefund);
  $("pnr-form").addEventListener("submit", checkPnr);
  $("fare-reset").addEventListener("click", () => resetTool("fare"));
  $("refund-reset").addEventListener("click", () => resetTool("refund"));
  $("station-form").addEventListener("submit", checkStation);
  $("station-reset").addEventListener("click", resetStation);
  $("station-info-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    openStationProfile($("station-info-code")?.value || "");
  });
  $("station-info-reset")?.addEventListener("click", () => {
    stationInfoReqToken++;
    if ($("station-info-code")) $("station-info-code").value = "";
    $("station-info-menu")?.classList.remove("open");
    if ($("station-info-result")) {
      renderEmptyState("station-info");
    }
  });
  $("station-mode").addEventListener("change", () => {
    if (currentStation) showStation(currentStation);
  });
  $("live-form").addEventListener("submit", trackLive);
  $("live-reset").addEventListener("click", resetLive);
  $("live-auto-refresh").addEventListener("change", (event) => {
    if (!event.target.checked) {
      pauseLiveTimer();
    } else if (lastLiveSearch && !liveTimer) {
      startLiveTimer();
    }
  });
  $("trains-form").addEventListener("submit", searchTrainsBetween);
  $("trains-reset").addEventListener("click", resetTrains);
  $("trains-swap").addEventListener("click", () => {
    const fromInput = $("trains-from");
    const toInput = $("trains-to");
    [fromInput.value, toInput.value] = [toInput.value, fromInput.value];
  });
  const ICS_FLAT_CHARGES = {
    "1A": 240, EC: 240, EA: 240, EV: 240, "2A": 200, FC: 200,
    "3A": 180, CC: 180, "3E": 180, SL: 120, "2S": 60
  };
  let activeIcsMode = "fare";
  let activeIcsEvents = [];
  let activeIcsReturnFocus = null;

  function parseStopDayOffset(stop) {
    if (!stop) return 0;
    const rawDay = parseInt(String(stop.day || "").trim(), 10);
    if (Number.isFinite(rawDay) && rawDay >= 1) return rawDay - 1;
    const m = String(stop.departure || stop.arrival || "").match(/\(Day\s*(\d+)\)/i);
    if (m) return Math.max(0, (parseInt(m[1], 10) || 1) - 1);
    return 0;
  }

  function computeIcsModalState(mode, journeyDateIso) {
    const cal = window.RailToolsCalendarAlerts;
    if (!cal) return { title: "Calendar Alerts (.ics)", sub: "", originNote: "", events: [] };
    const nowMs = window.RailToolsClock?.getAdjustedNowMs?.() ?? Date.now();

    if (mode === "trains") {
      const fromCode = ($("trains-from")?.value || "").trim().toUpperCase().split(/\s+/)[0] || "";
      const toCode = ($("trains-to")?.value || "").trim().toUpperCase().split(/\s+/)[0] || "";
      const acEv = cal.buildTatkalEvent({ fromCode, toCode, cls: "3A", journeyDateIso, originDayOffset: 0, nowMs });
      const slEv = cal.buildTatkalEvent({ fromCode, toCode, cls: "SL", journeyDateIso, originDayOffset: 0, nowMs });
      return {
        title: "Tatkal Calendar Alerts (.ics)",
        sub: [fromCode, toCode].filter(Boolean).length ? `${fromCode} → ${toCode}` : "D-1 from origin station (IST)",
        originNote: "Times converted to UTC for calendar apps",
        events: [acEv, slEv].filter(Boolean)
      };
    }

    if (mode === "refund" && calcUi.lastRefundCtx) {
      const { data, train, pax } = calcUi.lastRefundCtx;
      const fromCode = String(data.from_station || $("refund-from")?.value || "").toUpperCase();
      const toCode = String(data.to_station || $("refund-to")?.value || "").toUpperCase();
      const cls = String(data.class || $("refund-class")?.value || "3A").toUpperCase();
      const quota = String(data.quota || $("refund-quota")?.value || "GN").toUpperCase();
      const status = String(data.ticket_status || $("refund-status")?.value || "confirmed").toLowerCase();
      const fromStop = getRouteStop("refund", fromCode);
      const depTime = fromStop?.departure || fromStop?.arrival || "00:00";
      const isGsr41e = isGsr41eTrain(train, cls);
      const baseFarePerPax = Number(data.breakdown?.base_fare ?? data.base_fare ?? 0);
      const flatChargePerPax = ICS_FLAT_CHARGES[cls] ?? 60;
      const events = cal.buildRefundCliffEvents({
        trainNo: train?.train_number || data.train_number || "",
        trainName: train?.train_name || data.train_name || "",
        fromCode,
        toCode,
        cls,
        journeyDateIso,
        depTime,
        isGsr41e,
        baseFarePerPax,
        flatChargePerPax,
        pax: Number(data.num_passengers || pax || 1),
        status,
        quota,
        nowMs
      });
      return {
        title: "Refund Cutoff Alerts (.ics)",
        sub: `${train?.train_number || ""} ${fromCode} → ${toCode} · ${cls} · ${isGsr41e ? "G.S.R. 41(E)" : "Standard rules"}`.trim(),
        originNote: fromStop?.departure ? `Boarding dep: ${String(fromStop.departure).replace(/\s*\(Day.*\)$/i, "")} IST` : "Set departure if needed",
        events
      };
    }

    const fareCtx = calcUi.lastFareCtx;
    const train = fareCtx?.train || calcUi.loadedTrainData.fare;
    const data = fareCtx?.data || {};
    const fromCode = String(data.from_station || $("fare-from")?.value || "").toUpperCase();
    const toCode = String(data.to_station || $("fare-to")?.value || "").toUpperCase();
    const cls = String(data.class || $("fare-class")?.value || "3A").toUpperCase();
    const fromStop = getRouteStop("fare", fromCode);
    const originDayOffset = parseStopDayOffset(fromStop);
    const arpEv = cal.buildArpEvent({
      trainNo: train?.train_number || data.train_number || "",
      trainName: train?.train_name || data.train_name || "",
      fromCode,
      toCode,
      cls,
      journeyDateIso,
      originDayOffset,
      nowMs
    });
    const tqEv = cal.buildTatkalEvent({
      trainNo: train?.train_number || data.train_number || "",
      trainName: train?.train_name || data.train_name || "",
      fromCode,
      toCode,
      cls,
      journeyDateIso,
      originDayOffset,
      nowMs
    });
    return {
      title: "Booking Calendar Alerts (.ics)",
      sub: `${train?.train_number || ""} ${fromCode} → ${toCode} · ${cls}`.trim(),
      originNote: originDayOffset > 0
        ? `Day ${originDayOffset + 1} boarding — adjusted to origin departure`
        : "Origin departs on journey date",
      events: [arpEv, tqEv].filter(Boolean)
    };
  }

  function renderIcsAlertModal() {
    const dateInput = $("ics-journey-date");
    const listEl = $("ics-event-list");
    const downloadAllBtn = $("ics-download-all");
    if (!dateInput || !listEl) return;

    const info = computeIcsModalState(activeIcsMode, dateInput.value || tomorrowDateValue());
    activeIcsEvents = info.events;
    if ($("ics-alert-title")) $("ics-alert-title").textContent = info.title;
    if ($("ics-alert-sub")) $("ics-alert-sub").textContent = info.sub;
    if ($("ics-origin-note")) $("ics-origin-note").textContent = info.originNote;

    const futureEvents = info.events.filter((ev) => !ev.isPast);
    if (downloadAllBtn) {
      downloadAllBtn.disabled = futureEvents.length === 0;
      downloadAllBtn.textContent = futureEvents.length > 1
        ? `Download All (${futureEvents.length})`
        : "Download (.ics)";
    }

    if (!info.events.length) {
      listEl.innerHTML = `<div class="ics-event-empty">No time-based cutoff alerts apply to this quota/status (e.g. Tatkal/Premium Tatkal confirmed tickets are non-refundable; RAC/WL use flat ₹60 clerkage until charting).</div>`;
      return;
    }

    listEl.innerHTML = info.events.map((ev, idx) => `
      <div class="ics-event-card${ev.isPast ? " is-past" : ""}">
        <div class="ics-event-meta">
          <div class="ics-event-title">${esc(ev.label)}${ev.isPast ? " · Already passed" : ""}</div>
          <div class="ics-event-time">${esc(ev.istDisplay)}</div>
          <div class="ics-event-sub">${esc(ev.description.split("\n")[1] || ev.description.split("\n")[0] || "")}</div>
        </div>
        <button type="button" class="bp-btn" data-ics-idx="${idx}" style="min-height:36px;padding:0 12px;"${ev.isPast ? " disabled" : ""}>
          ${ev.isPast ? "Passed" : "Save .ics"}
        </button>
      </div>
    `).join("");

    listEl.querySelectorAll("[data-ics-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ev = activeIcsEvents[Number(btn.dataset.icsIdx)];
        if (!ev || !window.RailToolsCalendarAlerts) return;
        window.RailToolsCalendarAlerts.downloadIcs(`RailTools_${ev.id}.ics`, [ev]);
        toast(`Saved ${ev.label} alert (.ics)`);
      });
    });
  }

  function openIcsAlertModal(mode, triggerEl = null) {
    const modal = $("ics-alert-modal");
    const dateInput = $("ics-journey-date");
    if (!modal || !dateInput || !window.RailToolsCalendarAlerts) {
      toast("Calendar alert module unavailable.");
      return;
    }
    activeIcsMode = mode;
    activeIcsReturnFocus = triggerEl || document.activeElement;
    if (mode === "trains" && $("trains-date")?.value) {
      dateInput.value = $("trains-date").value;
    } else if (!dateInput.value) {
      dateInput.value = tomorrowDateValue();
    }
    renderIcsAlertModal();
    modal.hidden = false;
    $("ics-alert-close")?.focus();
  }

  function closeIcsAlertModal() {
    const modal = $("ics-alert-modal");
    if (!modal) return;
    modal.hidden = true;
    if (activeIcsReturnFocus && typeof activeIcsReturnFocus.focus === "function") {
      activeIcsReturnFocus.focus();
    }
    activeIcsReturnFocus = null;
  }

  $("ics-journey-date")?.addEventListener("change", renderIcsAlertModal);
  $("ics-alert-close")?.addEventListener("click", closeIcsAlertModal);
  $("ics-alert-done")?.addEventListener("click", closeIcsAlertModal);
  $("ics-alert-modal")?.addEventListener("click", (e) => {
    if (e.target === $("ics-alert-modal")) closeIcsAlertModal();
  });
  $("ics-download-all")?.addEventListener("click", () => {
    const future = activeIcsEvents.filter((ev) => !ev.isPast);
    if (!future.length || !window.RailToolsCalendarAlerts) return;
    window.RailToolsCalendarAlerts.downloadIcs(`RailTools_${activeIcsMode}_alerts.ics`, future);
    toast(`Saved ${future.length} calendar alert${future.length === 1 ? "" : "s"} (.ics)`);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("ics-alert-modal") && !$("ics-alert-modal").hidden) {
      closeIcsAlertModal();
    }
  });

  function syncTrainsQuotaHint() {
    const hint = $("trains-quota-hint");
    if (!hint) return;
    const quota = String($("trains-quota")?.value || "GN").toUpperCase();
    if (quota === "SS") {
      hint.textContent = "Lower Berth / Sr. Citizen (SS): Men 60+ · Women 45+ · Pregnant women (PRS counter) · max 2 eligible passengers per PNR · full fare (no concession).";
      hint.hidden = false;
      return;
    }
    if (quota === "TQ") {
      hint.innerHTML =
        `<div class="quota-hint-row">` +
        `<span>Tatkal (TQ): Opens D-1 from origin station — 10:00 AM IST (AC) / 11:00 AM IST (non-AC). Online booking requires Aadhaar-verified IRCTC account + OTP.</span>` +
        `<button type="button" id="trains-tatkal-ics-btn" class="quota-hint-btn">Set Tatkal .ics</button>` +
        `</div>`;
      hint.hidden = false;
      $("trains-tatkal-ics-btn")?.addEventListener("click", (e) => openIcsAlertModal("trains", e.currentTarget));
      return;
    }
    hint.textContent = "";
    hint.hidden = true;
  }

  // Option-B Tatkal strip events dispatched by flip-clock.js
  window.addEventListener("railtools:open-tatkal", (event) => {
    const targetDate = event?.detail?.targetDate || tomorrowDateValue();
    setTab("trains");
    const dateInput = $("trains-date");
    const quotaSelect = $("trains-quota");
    if (dateInput && dateInput.value !== targetDate) {
      dateInput.value = targetDate;
      dateInput.dispatchEvent(new Event("change", { bubbles: true }));
    }
    if (quotaSelect && quotaSelect.value !== "TQ") {
      quotaSelect.value = "TQ";
      quotaSelect.dispatchEvent(new Event("change", { bubbles: true }));
    } else {
      syncTrainsQuotaHint();
    }
    const fromInput = $("trains-from");
    if (fromInput && !fromInput.value.trim()) {
      fromInput.focus();
    }
    toast(`Tatkal (TQ) ready for ${targetDate} (IST)`);
  });

  window.addEventListener("railtools:tatkal-phase", (event) => {
    const st = event?.detail;
    if (!st || st.phase === "idle") return;
    if (st.phase === "open") {
      toast(`${st.quotaClass} Tatkal booking is now OPEN (${st.targetDate} origin departures)`);
    } else if (st.urgent) {
      toast(`${st.quotaClass} Tatkal opens in under 2 minutes`);
    }
  });

  // Offline indicator + Service Worker registration (HTTPS or localhost only)
  function syncOnlineStatus(notify) {
    const pill = $("offline-pill");
    const isOffline = navigator.onLine === false;
    if (pill) pill.hidden = !isOffline;
    if (notify) {
      toast(isOffline ? "You're offline — calculators & cached routes still work." : "Back online.");
    }
  }
  window.addEventListener("online", () => syncOnlineStatus(true));
  window.addEventListener("offline", () => syncOnlineStatus(true));
  syncOnlineStatus(false);

  function registerServiceWorker() {
    if (!("serviceWorker" in navigator)) return;
    const isLocalhost = ["localhost", "127.0.0.1"].includes(location.hostname);
    if (location.protocol !== "https:" && !isLocalhost) return;
    const hadController = Boolean(navigator.serviceWorker.controller);
    navigator.serviceWorker.register("sw.js").catch(() => {});
    let reloadedOnce = false;
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (!hadController || reloadedOnce) return;
      reloadedOnce = true;
      toast("RailTools updated — refresh anytime to use the latest version.");
    });
  }

  ["trains-date", "trains-quota"].forEach((id) => {
    $(id)?.addEventListener("change", () => {
      if (id === "trains-quota") syncTrainsQuotaHint();
      if (!lastTrainsSearch) return;
      lastTrainsSearch.date = $("trains-date").value || tomorrowDateValue();
      lastTrainsSearch.quota = $("trains-quota").value || "GN";
      const datePill = $("trains-meta-date");
      const quotaPill = $("trains-meta-quota");
      if (datePill) datePill.textContent = `Date: ${lastTrainsSearch.date}`;
      if (quotaPill) quotaPill.textContent = `Quota: ${lastTrainsSearch.quota}`;
      $("trains-result")?.querySelectorAll(".avail-mount").forEach((el) => {
        el.dataset.reqId = String((Number(el.dataset.reqId) || 0) + 1);
        el.innerHTML = "";
      });
      $("trains-result")?.querySelectorAll("[data-check-cls].is-active, [data-row-all].is-active").forEach((btn) => {
        btn.classList.remove("is-active");
      });
    });
  });
  syncTrainsQuotaHint();
  $("trains-date").value = tomorrowDateValue();

  $("train-info-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    openTrainInfo($("train-info-input")?.value);
  });
  $("train-info-reset")?.addEventListener("click", () => {
    trainInfoReqToken++;
    if ($("train-info-input")) $("train-info-input").value = "";
    renderEmptyState("train");
  });
  document.querySelectorAll("[data-ti-sample]").forEach((btn) => {
    btn.addEventListener("click", () => openTrainInfo(btn.dataset.tiSample));
  });

  initTrainAutocomplete("fare");
  initTrainAutocomplete("refund");
  initTrainAutocomplete("live", () => {});
  initTrainAutocomplete("train", (train) => openTrainInfo(train.number), "train-info-input", "train-info-menu");
  initStationAutocomplete();
  loadCatalog();
  ["fare", "refund", "pnr", "station", "station-info", "live", "trains", "train"].forEach(renderEmptyState);
  setTab(location.hash.slice(1) || "fare", false);
  initPnrSlots();
  renderRecentStationChips();
  renderRecentTrainChips();
  renderRecentRouteChips();
  registerServiceWorker();
})();
