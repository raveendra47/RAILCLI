(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.RailToolsAvailability = api;
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";

  // JS port of src/services/seat_availability.py (ConfirmTkt route search).
  // The search endpoint allows cross-origin reads (access-control-allow-origin: *),
  // so no proxy is needed; a plain fetch with no custom headers is used.
  const SEARCH_URL = "https://cttrainsapi.confirmtkt.com/api/v1/trains/search";

  const STATUS_SHORT = {
    "NOT AVAILABLE": "REGRET",
    "TRAIN CANCELLED": "CANCELLED",
    "TRAIN DEPARTED": "DEPARTED",
    CURR_AVBL: "CURR AVBL",
    "CHART PREPARED": "CHARTED"
  };
  const WL_PREFIX = "(?:GNWL|CKWL|PQWL|RLWL|RLGN|GNRS|RSWL|RQWL|TQWL|DPWL|PANEL)";
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const RETRYABLE = new Set([429, 500, 502, 503, 504]);

  function parseIntSafe(value, fallback = 0) {
    if (value === null || value === undefined || value === "") return fallback;
    const n = Number(String(value).replace(/,/g, "").trim());
    return Number.isFinite(n) ? Math.trunc(n) : fallback;
  }

  function formatDuration(raw) {
    if (raw === null || raw === undefined || raw === "") return "";
    if (typeof raw === "number") {
      const mins = Math.trunc(raw);
      if (mins <= 0) return "";
      const h = Math.floor(mins / 60);
      const m = mins % 60;
      return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
    }
    const text = String(raw).trim();
    if (/^\d+$/.test(text)) return formatDuration(Number(text));
    const m = text.match(/^(\d{1,2}):(\d{2})$/);
    if (m) {
      const h = Number(m[1]);
      return h ? `${h}h ${m[2]}m` : `${Number(m[2])}m`;
    }
    return text;
  }

  function shortformStatus(rawStatus) {
    if (!rawStatus) return "—";
    const raw = String(rawStatus).replace(/\s+/g, " ").trim();
    const upper = raw.toUpperCase();
    if (upper in STATUS_SHORT) return STATUS_SHORT[upper];
    if (upper.includes("REGRET") || upper.includes("NOT AVAILABLE")) return "REGRET";
    if (upper.includes("CANCEL")) return "CANCELLED";
    if (upper.includes("DEPART")) return "DEPARTED";
    if (upper.includes("CHART")) return "CHARTED";
    if (upper.includes("NOT RUN")) return "—";

    let m = upper.match(/CURR(?:ENT)?[_\s-]*AVB?L[-\s]*(\d+)/);
    if (m) return `CURR ${parseInt(m[1], 10)}`;
    if (upper.includes("CURR") && upper.includes("AV")) return "CURR AVBL";

    m = upper.match(/^(?:AVAILABLE|AVBL|AVL)[-\s]*(\d+)/);
    if (m) return `AVBL ${parseInt(m[1], 10)}`;

    m = upper.match(/^RAC\s*\/?\s*\d+\s*\/\s*RAC\s*\/?\s*(\d+)/);
    if (m) return `RAC ${parseInt(m[1], 10)}`;
    m = upper.match(/^RAC\s*\/?\s*(\d+)/);
    if (m) return `RAC ${parseInt(m[1], 10)}`;

    m = upper.match(new RegExp(`^${WL_PREFIX}\\s*/?\\s*\\d+\\s*/\\s*WL\\s*/?\\s*(\\d+)`));
    if (m) return `WL ${parseInt(m[1], 10)}`;
    m = upper.match(/^WL\s*\/?\s*(\d+)/);
    if (m) return `WL ${parseInt(m[1], 10)}`;
    m = upper.match(new RegExp(`^${WL_PREFIX}\\s*/?\\s*(\\d+)`));
    if (m) return `WL ${parseInt(m[1], 10)}`;

    return raw.slice(0, 10);
  }

  function normalizeCachePool(rawPool) {
    const out = {};
    if (rawPool && typeof rawPool === "object" && !Array.isArray(rawPool)) {
      for (const [cls, entry] of Object.entries(rawPool)) {
        if (entry && typeof entry === "object") out[String(cls).trim().toUpperCase()] = entry;
      }
    } else if (Array.isArray(rawPool)) {
      for (const entry of rawPool) {
        if (!entry || typeof entry !== "object") continue;
        const cls = String(entry.travelClass || entry.class || "").trim().toUpperCase();
        if (cls) out[cls] = entry;
      }
    }
    return out;
  }

  function extractClassCache(trainRaw, quota) {
    const q = String(quota || "GN").toUpperCase();
    const gnPool = normalizeCachePool(trainRaw.availabilityCache);
    const tqPool = normalizeCachePool(trainRaw.availabilityCacheTatkal);
    const qPool = normalizeCachePool(trainRaw.availabilityCacheForQuota);
    const pools = q === "TQ" ? [tqPool, qPool, gnPool] : q === "GN" ? [gnPool, qPool] : [qPool, gnPool];

    const merged = {};
    for (const pool of pools) {
      for (const [cls, entry] of Object.entries(pool)) {
        if (cls in merged) continue;
        const entryQuota = String(entry.quota || "").trim().toUpperCase();
        if (entryQuota && entryQuota !== q) continue;
        merged[cls] = entry;
      }
    }
    return merged;
  }

  function parseDateInput(value) {
    if (value instanceof Date && !Number.isNaN(value.getTime())) {
      return new Date(value.getFullYear(), value.getMonth(), value.getDate());
    }
    const text = String(value || "").split("T")[0].trim();
    let m = text.match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (m) return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    m = text.match(/^(\d{2})-(\d{2})-(\d{4})$/);
    if (m) return new Date(Number(m[3]), Number(m[2]) - 1, Number(m[1]));
    m = text.match(/^(\d{1,2})-([A-Za-z]{3})-(\d{4})$/);
    if (m) {
      const month = MONTHS.findIndex((name) => name.toLowerCase() === m[2].toLowerCase());
      if (month >= 0) return new Date(Number(m[3]), month, Number(m[1]));
    }
    return null;
  }

  function addDays(date, days) {
    const next = new Date(date);
    next.setDate(next.getDate() + days);
    return next;
  }

  function apiDate(date) {
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(date.getDate())}-${pad(date.getMonth() + 1)}-${date.getFullYear()}`;
  }

  function dateLabel(date) {
    return `${String(date.getDate()).padStart(2, "0")} ${MONTHS[date.getMonth()]}`;
  }

  function plainDate(date) {
    return `${date.getDate()}-${date.getMonth() + 1}-${date.getFullYear()}`;
  }

  function emptyTile(date, rawStatus, status = "—") {
    return {
      date: plainDate(date),
      date_label: dateLabel(date),
      status,
      raw_status: rawStatus,
      seat_count: null,
      cp_percentage: null,
      cp_perc: "",
      cp_prob: "",
      confirm_status: "",
      cache_time: "",
      ticket_fare: 0,
      catering_charge: 0,
      total_fare: 0
    };
  }

  function parseAvailEntry(entry, targetDate) {
    const rawStatus = String(entry.availability || entry.availabilityDisplayName || "").trim();
    const displayStatus = String(entry.availabilityDisplayName || rawStatus).trim();
    const short = shortformStatus(displayStatus || rawStatus);
    const fare = parseIntSafe(entry.fare, 0);
    const predPct = entry.predictionPercentage ?? null;
    let seatCount = null;
    const countMatch = short.match(/(\d+)/);
    if ((short.startsWith("AVBL") || short.startsWith("CURR")) && countMatch) {
      seatCount = parseInt(countMatch[1], 10);
    }
    return {
      date: plainDate(targetDate),
      date_label: dateLabel(targetDate),
      status: short,
      raw_status: rawStatus || displayStatus,
      seat_count: seatCount,
      cp_percentage: predPct,
      cp_perc: predPct !== null ? `${predPct}%` : "",
      cp_prob: String(entry.predictionDisplayName || entry.prediction || ""),
      confirm_status: String(entry.confirmTktStatus || ""),
      cache_time: String(entry.cacheTime || ""),
      ticket_fare: fare,
      catering_charge: 0,
      total_fare: fare
    };
  }

  function runningDaysDict(rawDays) {
    const days = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"];
    const text = String(rawDays || "").trim();
    if (text.length !== 7) return {};
    const out = {};
    days.forEach((day, i) => { out[day] = text[i] === "1"; });
    return out;
  }

  function normalizeTrainItem(trainRaw, targetDate, quota, today) {
    const q = String(quota || "GN").toUpperCase();
    let classes = (trainRaw.avlClasses || [])
      .map((c) => String(c).trim().toUpperCase())
      .filter(Boolean);
    const allowedQuotas = (trainRaw.allowedQuotas || [])
      .map((item) => String(item).trim().toUpperCase())
      .filter(Boolean);
    const clsEntries = extractClassCache(trainRaw, q);
    if (!classes.length) classes = Object.keys(clsEntries);

    const daysAhead = Math.round((targetDate - today) / 86400000);
    const availability = {};
    for (const cls of classes) {
      const entry = clsEntries[cls];
      if (entry) {
        availability[cls] = parseAvailEntry(entry, targetDate);
      } else if (allowedQuotas.length && !allowedQuotas.includes(q)) {
        availability[cls] = emptyTile(targetDate, "QUOTA NOT OFFERED");
      } else if (q === "TQ" && daysAhead > 1) {
        availability[cls] = emptyTile(targetDate, "OUTSIDE TATKAL ARP", "ARP");
      } else {
        availability[cls] = emptyTile(targetDate, "");
      }
    }

    return {
      train_number: String(trainRaw.trainNumber || "").trim(),
      train_name: String(trainRaw.trainName || "").trim(),
      category: "",
      classes,
      allowed_quotas: allowedQuotas,
      origin: String(trainRaw.trainOriginStationCode || "").trim().toUpperCase(),
      destination: String(trainRaw.trainDestinationStationCode || "").trim().toUpperCase(),
      from_station: String(trainRaw.fromStnCode || "").trim().toUpperCase(),
      to_station: String(trainRaw.toStnCode || "").trim().toUpperCase(),
      from_stn_name: String(trainRaw.fromStnName || "").trim(),
      to_stn_name: String(trainRaw.toStnName || "").trim(),
      from_arrival: "-",
      from_departure: String(trainRaw.departureTime || "-"),
      to_arrival: String(trainRaw.arrivalTime || "-"),
      to_departure: "-",
      distance_km: parseIntSafe(trainRaw.distance, 0),
      duration: formatDuration(trainRaw.duration),
      running_days: String(trainRaw.runningDays || ""),
      run_days: runningDaysDict(trainRaw.runningDays),
      has_pantry: Boolean(trainRaw.hasPantry),
      train_rating: trainRaw.trainRating ?? null,
      has_departed: Boolean(trainRaw.hasDeparted),
      availability
    };
  }

  function createAvailabilityClient({
    fetchImpl = globalThis.fetch,
    now = () => new Date(),
    cacheTtlMs = 120000,
    retries = 1,
    retryDelayMs = 800,
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
  } = {}) {
    const cache = new Map();

    function today() {
      const value = now();
      return new Date(value.getFullYear(), value.getMonth(), value.getDate());
    }

    // --- CHANGED: accepts forceRefresh to bypass upstream cache ---
    async function fetchSearchRoute(frm, to, targetDate, quota, forceRefresh = false) {
      const params = new URLSearchParams({
        sourceStationCode: frm,
        destinationStationCode: to,
        dateOfJourney: apiDate(targetDate),
        // forceRefresh -> false so ConfirmTkt performs a fresh enquiry
        addAvailabilityCache: forceRefresh ? "false" : "true",
        excludeMultiTicketAlternates: "true",
        excludeBoostAlternates: "true",
        sortBy: "DEFAULT",
        enableNearby: "false",
        quota
      });
      // Cache-buster: makes the URL unique so browser / CDN can't reuse
      if (forceRefresh) params.set("_", String(Date.now()));

      const url = `${SEARCH_URL}?${params}`;
      let lastError = "";
      let payload = null;

      for (let attempt = 0; attempt <= retries; attempt++) {
        try {
          const response = await fetchImpl(url, {
            headers: { Accept: "application/json" },
            // forceRefresh -> tell the browser not to serve a cached response
            cache: forceRefresh ? "no-store" : "default"
          });
          if (response.status === 200) {
            try {
              payload = await response.json();
            } catch {
              lastError = "Invalid JSON response";
              payload = null;
            }
            if (payload && typeof payload === "object" && !Array.isArray(payload)) break;
            if (!payload) lastError = "Unexpected ConfirmTkt JSON format";
            payload = null;
          } else {
            lastError = `ConfirmTkt HTTP ${response.status}`;
            if (!RETRYABLE.has(response.status)) break;
          }
        } catch (error) {
          lastError = `Request failed: ${error && error.message ? error.message : error}`;
        }
        if (attempt < retries) await sleep(retryDelayMs);
      }

      if (!payload) return { error: lastError || "ConfirmTkt request failed", trains: [], by_train: {} };

      const dataNode = payload.data && typeof payload.data === "object" ? payload.data : payload;
      if (!dataNode || typeof dataNode !== "object") {
        return { error: "Invalid ConfirmTkt response", trains: [], by_train: {} };
      }

      let rawList = dataNode.trainList;
      if (!Array.isArray(rawList)) {
        const errMsg = String(dataNode.errorMessage || payload.errorMessage || payload.message || "").trim();
        if (errMsg) return { error: errMsg, trains: [], by_train: {} };
        rawList = [];
      }

      const todayDate = today();
      const trains = [];
      const byTrain = {};
      for (const item of rawList) {
        if (!item || typeof item !== "object") continue;
        const norm = normalizeTrainItem(item, targetDate, quota, todayDate);
        if (!norm.train_number) continue;
        trains.push(norm);
        byTrain[norm.train_number] = norm;
      }
      return {
        error: null,
        date: plainDate(targetDate),
        date_api: apiDate(targetDate),
        quota,
        trains,
        by_train: byTrain,
        error_message: String(dataNode.errorMessage || "").trim()
      };
    }

    function searchRoute(fromStn, toStn, dateValue, quota = "GN", { forceRefresh = false } = {}) {
      const frm = String(fromStn || "").trim().toUpperCase();
      const to = String(toStn || "").trim().toUpperCase();
      const q = String(quota || "GN").trim().toUpperCase();
      const targetDate = parseDateInput(dateValue);
      if (!targetDate) {
        return Promise.resolve({ error: `Invalid date: ${dateValue}`, trains: [], by_train: {} });
      }

      const key = `${frm}|${to}|${apiDate(targetDate)}|${q}`;
      const cached = cache.get(key);
      if (!forceRefresh && cached && Date.now() < cached.expiresAt) return cached.promise;
      if (forceRefresh) cache.delete(key);

      // --- CHANGED: pass forceRefresh down to fetchSearchRoute ---
      const promise = fetchSearchRoute(frm, to, targetDate, q, forceRefresh).then((result) => {
        if (result.error) cache.delete(key);
        return result;
      }).catch((error) => {
        cache.delete(key);
        return { error: String(error && error.message ? error.message : error), trains: [], by_train: {} };
      });
      cache.set(key, { promise, expiresAt: Date.now() + cacheTtlMs });
      return promise;
    }

    // --- CHANGED: accept forceRefresh option, pass through to searchRoute ---
    async function getAvailability(trainNo, fromStn, toStn, dateValue, classCode, quota = "GN", { days = 6, forceRefresh = false } = {}) {
      const tnum = String(trainNo || "").trim();
      const cls = String(classCode || "").trim().toUpperCase();
      const q = String(quota || "GN").trim().toUpperCase();
      const startDate = parseDateInput(dateValue);
      if (!startDate) return { error: `Invalid date: ${dateValue}`, class: cls, quota: q };

      const dayList = Array.from({ length: Math.max(1, days) }, (_, i) => addDays(startDate, i));
      const dayResults = await Promise.all(
        dayList.map((day) => searchRoute(fromStn, toStn, day, q, { forceRefresh }))
      );

      let firstError = null;
      let anyOk = false;
      let trainMeta = null;
      const dates = dayResults.map((res, i) => {
        const day = dayList[i];
        if (res.error) {
          if (firstError === null) firstError = res.error;
          return { ...emptyTile(day, String(res.error)), status: "ERR" };
        }
        anyOk = true;
        const trainObj = (res.by_train || {})[tnum];
        if (!trainObj) return emptyTile(day, "TRAIN NOT RUNNING");
        if (!trainMeta) trainMeta = trainObj;
        const entry = (trainObj.availability || {})[cls];
        return entry ? { ...entry } : emptyTile(day, "CLASS NOT OFFERED");
      });

      if (!anyOk && firstError) return { error: firstError, class: cls, quota: q };
      return {
        train_number: tnum,
        train_name: trainMeta?.train_name || "",
        from_stn_name: trainMeta?.from_stn_name || "",
        to_stn_name: trainMeta?.to_stn_name || "",
        class: cls,
        quota: q,
        run_days: trainMeta?.run_days || {},
        dates
      };
    }

    // --- CHANGED: accept forceRefresh option, pass through ---
    async function getAllClasses(trainNo, fromStn, toStn, dateValue, classes, quota = "GN", { forceRefresh = false } = {}) {
      const entries = await Promise.all(
        (classes || []).map(async (cls) => [
          cls,
          await getAvailability(trainNo, fromStn, toStn, dateValue, cls, quota, { forceRefresh })
        ])
      );
      return Object.fromEntries(entries);
    }

    // --- NEW: convenience helper — one-shot fresh fetch for a route ---
    function refreshRoute(fromStn, toStn, dateValue, quota = "GN") {
      return searchRoute(fromStn, toStn, dateValue, quota, { forceRefresh: true });
    }

    return {
      searchRoute,
      getAvailability,
      getAllClasses,
      refreshRoute,
      clearCache: () => cache.clear()
    };
  }

  return { createAvailabilityClient, shortformStatus, normalizeTrainItem, parseAvailEntry, SEARCH_URL };
});