(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.RailToolsAvailability = api;
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";

  const SEARCH_URL = "https://cttrainsapi.confirmtkt.com/api/v1/trains/search";

  const FETCH_AVAILABILITY_HOSTS = [
    "https://cttrainsapi.confirmtkt.com",
    "https://securedapi.confirmtkt.com"
  ];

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

  const TATKAL_QUOTA_ALIASES = new Set(["TQ", "TATKAL", "CK"]);

  function extractClassCache(trainRaw, quota) {
    const q = String(quota || "GN").toUpperCase();
    const gnPool = normalizeCachePool(trainRaw.availabilityCache);
    const tqPool = normalizeCachePool(trainRaw.availabilityCacheTatkal);
    const qPool = normalizeCachePool(trainRaw.availabilityCacheForQuota);
    const pools = q === "TQ" ? [tqPool, qPool, gnPool] : q === "GN" ? [gnPool, qPool] : [qPool, gnPool];

    const merged = {};
    for (const pool of pools) {
      const isTqPool = q === "TQ" && pool === tqPool;
      for (const [cls, entry] of Object.entries(pool)) {
        if (cls in merged) continue;
        const entryQuota = String(entry.quota || "").trim().toUpperCase();
        if (entryQuota) {
          if (isTqPool ? !TATKAL_QUOTA_ALIASES.has(entryQuota) : entryQuota !== q) continue;
        }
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
      } else if (q === "TQ" && daysAhead > 1) {
        availability[cls] = emptyTile(targetDate, "OUTSIDE TATKAL ARP", "ARP");
      } else if (allowedQuotas.length && !allowedQuotas.includes(q)) {
        availability[cls] = emptyTile(targetDate, "QUOTA NOT OFFERED");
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
      try {
        const parts = new Intl.DateTimeFormat("en-CA", {
          timeZone: "Asia/Kolkata",
          year: "numeric",
          month: "2-digit",
          day: "2-digit"
        }).formatToParts(value);
        const y = Number(parts.find((p) => p.type === "year")?.value);
        const m = Number(parts.find((p) => p.type === "month")?.value);
        const d = Number(parts.find((p) => p.type === "day")?.value);
        if (y && m && d) return new Date(y, m - 1, d);
      } catch { /* fall back to local date */ }
      return new Date(value.getFullYear(), value.getMonth(), value.getDate());
    }

    async function fetchSearchRoute(frm, to, targetDate, quota, forceRefresh = false) {
      const params = new URLSearchParams({
        sourceStationCode: frm,
        destinationStationCode: to,
        dateOfJourney: apiDate(targetDate),
        addAvailabilityCache: forceRefresh ? "false" : "true",
        excludeMultiTicketAlternates: "true",
        excludeBoostAlternates: "true",
        sortBy: "DEFAULT",
        enableNearby: "false",
        quota
      });
      if (forceRefresh) params.set("_", String(Date.now()));
      const url = `${SEARCH_URL}?${params}`;

      let lastError = "";
      let payload = null;

      for (let attempt = 0; attempt <= retries; attempt++) {
        try {
          const response = await fetchImpl(url, {
            headers: { Accept: "application/json" },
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

      const promise = fetchSearchRoute(frm, to, targetDate, q, forceRefresh)
        .then((result) => {
          if (result.error) cache.delete(key);
          return result;
        })
        .catch((error) => {
          cache.delete(key);
          return { error: String(error && error.message ? error.message : error), trains: [], by_train: {} };
        });
      cache.set(key, { promise, expiresAt: Date.now() + cacheTtlMs });
      return promise;
    }

    // ============================================================
    // fetchAvailability (POST) — returns avlDayList for the 6-day grid
    // ============================================================
    function parseAvlDayListPayload(payload, startDate, days, cls) {
      if (!payload || typeof payload !== "object") {
        return { error: "Invalid fetchAvailability response" };
      }
      const dataNode = payload.data && typeof payload.data === "object" ? payload.data : payload;
      if (!dataNode || typeof dataNode !== "object") {
        return { error: "Invalid fetchAvailability data" };
      }
      const errMsg = String(dataNode.errorMessage || payload.errorMessage || payload.message || "").trim();
      const list = Array.isArray(dataNode.avlDayList) ? dataNode.avlDayList : null;
      if (!list || !list.length) {
        if (errMsg) return { error: errMsg };
        return { error: "No avlDayList in response" };
      }

      const timestamp = String(dataNode.timeStamp || "").trim();
      const fromCache = Number(dataNode.fromCache) === 1 || dataNode.fromCache === true;
      const fareInfo = dataNode.fareInfo && typeof dataNode.fareInfo === "object" ? dataNode.fareInfo : {};
      const defaultFare = parseIntSafe(
        fareInfo.totalFare ?? fareInfo.totalCollectibleAmount ?? fareInfo.baseFare,
        0
      );

      const byDate = {};
      for (const item of list) {
        if (!item || typeof item !== "object") continue;
        const rawDate = String(
          item.availablityDate || item.availabilityDate || item.dateOfJourney || ""
        ).trim();
        if (rawDate) byDate[rawDate] = item;
      }

      const dayList = Array.from({ length: Math.max(1, days) }, (_, i) => addDays(startDate, i));
      const dates = dayList.map((d) => {
        const key = plainDate(d);
        const item = byDate[key];
        if (!item) return emptyTile(d, "NO DATA");

        const rawStatus = String(
          item.availablityStatus || item.availabilityStatus || item.availabilityDisplayName || ""
        ).trim();
        const displayName = String(item.availabilityDisplayName || "").trim();
        const short = shortformStatus(rawStatus || displayName);

        const pctRaw = item.predictionPercentage;
        let pct = null;
        if (pctRaw !== undefined && pctRaw !== null && pctRaw !== "") {
          const n = Number(pctRaw);
          if (Number.isFinite(n)) pct = Math.trunc(n);
        }

        let seatCount = null;
        const cm = short.match(/(\d+)/);
        if ((short.startsWith("AVBL") || short.startsWith("CURR")) && cm) {
          seatCount = parseInt(cm[1], 10);
        }

        const fare = parseIntSafe(item.fare ?? defaultFare, defaultFare);

        return {
          date: key,
          date_label: dateLabel(d),
          status: short,
          raw_status: rawStatus || displayName,
          seat_count: seatCount,
          cp_percentage: pct,
          cp_perc: pct !== null ? `${pct}%` : "",
          cp_prob: String(item.predictionDisplayName || item.prediction || ""),
          confirm_status: String(item.confirmTktStatus || ""),
          cache_time: timestamp,
          from_cache: fromCache,
          ticket_fare: fare,
          catering_charge: 0,
          total_fare: fare
        };
      });

      return {
        dates,
        train_name: String(dataNode.trainName || "").trim(),
        from_stn_name: String(dataNode.fromStationName || "").trim(),
        to_stn_name: String(dataNode.toStationName || "").trim(),
        cache_time: timestamp,
        from_cache: fromCache,
        distance_km: parseIntSafe(dataNode.distance, 0),
        fare_info: fareInfo
      };
    }

    async function fetchAvailabilitySixDays(tnum, frm, to, startDate, cls, quota, days) {
      const params = new URLSearchParams({
        trainNo: tnum,
        travelClass: cls,
        quota,
        sourceStationCode: frm,
        destinationStationCode: to,
        dateOfJourney: apiDate(startDate),
        enableTG: "false",
        tGPlan: "",
        showTGPrediction: "false",
        tgColor: "DEFAULT",
        showPredictionGlobal: "true",
        showNewMealOptions: "true",
        showNewAlternates: "false",
        showNewAltText: "true",
        _: String(Date.now())
      });

      let lastError = "";
      for (const host of FETCH_AVAILABILITY_HOSTS) {
        const url = `${host}/api/v1/availability/fetchAvailability?${params}`;
        for (let attempt = 0; attempt <= retries; attempt++) {
          try {
            const response = await fetchImpl(url, {
              method: "POST",
              headers: { Accept: "application/json", "Content-Type": "application/json" },
              cache: "no-store"
            });
            if (response.status === 200) {
              let payload = null;
              try {
                payload = await response.json();
              } catch {
                lastError = "Invalid JSON response";
              }
              if (payload && typeof payload === "object") {
                const parsed = parseAvlDayListPayload(payload, startDate, days, cls);
                if (parsed.error) {
                  lastError = parsed.error;
                } else {
                  return parsed;
                }
              }
            } else {
              lastError = `ConfirmTkt fetchAvailability HTTP ${response.status}`;
              if (!RETRYABLE.has(response.status)) break;
            }
          } catch (e) {
            lastError = `Request failed: ${e && e.message ? e.message : e}`;
          }
          if (attempt < retries) await sleep(retryDelayMs);
        }
      }
      return { fallback: true, error: lastError || "fetchAvailability failed" };
    }

    async function getAvailability(trainNo, fromStn, toStn, dateValue, classCode, quota = "GN", { days = 6, forceRefresh = false } = {}) {
      const tnum = String(trainNo || "").trim();
      const c = String(classCode || "").trim().toUpperCase();
      const q = String(quota || "GN").trim().toUpperCase();
      const frm = String(fromStn || "").trim().toUpperCase();
      const to = String(toStn || "").trim().toUpperCase();
      const sd = parseDateInput(dateValue);
      if (!sd) return { error: `Invalid date: ${dateValue}`, class: c, quota: q };

      const dayList = Array.from({ length: Math.max(1, days) }, (_, i) => addDays(sd, i));

      if (forceRefresh || q === "TQ") {
        // Primary: single POST to fetchAvailability -> avlDayList (live Tatkal & explicit refresh)
        const direct = await fetchAvailabilitySixDays(tnum, frm, to, sd, c, q, days);
        if (direct && !direct.fallback && Array.isArray(direct.dates)) {
          return {
            train_number: tnum,
            train_name: direct.train_name || "",
            from_stn_name: direct.from_stn_name || "",
            to_stn_name: direct.to_stn_name || "",
            class: c,
            quota: q,
            run_days: {},
            from_cache: direct.from_cache,
            cache_time: direct.cache_time,
            dates: direct.dates
          };
        }

        // Fallback: searchRoute (force-refresh only when user explicitly refreshed)
        const dr = await Promise.all(
          dayList.map((d) => searchRoute(fromStn, toStn, d, q, { forceRefresh }))
        );
        let fe = null, aok = false, tm = null;
        const dates = dr.map((r, i) => {
          const d = dayList[i];
          if (r.error) {
            if (fe === null) fe = r.error;
            return { ...emptyTile(d, String(r.error)), status: "ERR" };
          }
          aok = true;
          const to2 = (r.by_train || {})[tnum];
          if (!to2) return emptyTile(d, "TRAIN NOT RUNNING");
          if (!tm) tm = to2;
          const e = (to2.availability || {})[c];
          return e ? { ...e } : emptyTile(d, "CLASS NOT OFFERED");
        });
        if (!aok && fe) return { error: fe, class: c, quota: q };
        return {
          train_number: tnum,
          train_name: tm?.train_name || "",
          from_stn_name: tm?.from_stn_name || "",
          to_stn_name: tm?.to_stn_name || "",
          class: c,
          quota: q,
          run_days: tm?.run_days || {},
          dates
        };
      }

      // Normal path: searchRoute (cached)
      const dr = await Promise.all(
        dayList.map((d) => searchRoute(fromStn, toStn, d, q, { forceRefresh: false }))
      );
      let fe = null, aok = false, tm = null;
      const dates = dr.map((r, i) => {
        const d = dayList[i];
        if (r.error) {
          if (fe === null) fe = r.error;
          return { ...emptyTile(d, String(r.error)), status: "ERR" };
        }
        aok = true;
        const to2 = (r.by_train || {})[tnum];
        if (!to2) return emptyTile(d, "TRAIN NOT RUNNING");
        if (!tm) tm = to2;
        const e = (to2.availability || {})[c];
        return e ? { ...e } : emptyTile(d, "CLASS NOT OFFERED");
      });

      if (!aok && fe) return { error: fe, class: c, quota: q };
      return {
        train_number: tnum,
        train_name: tm?.train_name || "",
        from_stn_name: tm?.from_stn_name || "",
        to_stn_name: tm?.to_stn_name || "",
        class: c,
        quota: q,
        run_days: tm?.run_days || {},
        dates
      };
    }

    async function getAllClasses(trainNo, fromStn, toStn, dateValue, classes, quota = "GN", { forceRefresh = false } = {}) {
      const entries = await Promise.all(
        (classes || []).map(async (cls) => [
          cls,
          await getAvailability(trainNo, fromStn, toStn, dateValue, cls, quota, { forceRefresh })
        ])
      );
      return Object.fromEntries(entries);
    }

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

  let _lastClient = null;

  function _trackedCreate(opts) {
    const client = createAvailabilityClient(opts);
    _lastClient = client;
    return client;
  }

  const factory = {
    createAvailabilityClient: _trackedCreate,
    shortformStatus,
    normalizeTrainItem,
    parseAvailEntry,
    SEARCH_URL,
    __getLastClient: () => _lastClient,
    __seatRefreshReady: true
  };

  ["searchRoute", "getAvailability", "getAllClasses", "refreshRoute", "clearCache"]
    .forEach((name) => {
      Object.defineProperty(factory, name, {
        configurable: true,
        enumerable: false,
        get() {
          const c = _lastClient;
          return c && typeof c[name] === "function" ? c[name].bind(c) : undefined;
        }
      });
    });

  return factory;
});