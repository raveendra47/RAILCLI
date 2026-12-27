/**
 * flip-clock.js
 * Flip clock (HH:MM:SS) + date for RailTools, plus integrated Option-B
 * Tatkal booking countdown strip (AC 10:00 IST / SL 11:00 IST).
 * Uses Indian Standard Time (Asia/Kolkata) with optional same-origin
 * HTTP Date header drift sync.
 * Updates every second; only changed digits/states mutate the DOM.
 */

(function (root) {
  "use strict";

  const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const pad = (n) => String(Math.floor(Math.max(0, n))).padStart(2, "0");

  // Tatkal windows (seconds since IST midnight)
  const AC_PRE_START  = 9 * 3600 + 45 * 60;  // 09:45:00
  const AC_OPEN_AT    = 10 * 3600;           // 10:00:00
  const AC_OPEN_END   = 10 * 3600 + 5 * 60;  // 10:05:00
  const SL_PRE_START  = 10 * 3600 + 45 * 60; // 10:45:00
  const SL_OPEN_AT    = 11 * 3600;           // 11:00:00
  const SL_OPEN_END   = 11 * 3600 + 5 * 60;  // 11:05:00
  const URGENT_SECS   = 120;                 // final 2 minutes

  let serverOffsetMs = 0;

  function getAdjustedNowMs() {
    return Date.now() + serverOffsetMs;
  }

  // Get IST time components regardless of user's local timezone.
  function istParts(dateObj) {
    const fmt = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Kolkata",
      year: "numeric", month: "numeric", day: "numeric",
      weekday: "short",
      hour: "2-digit", minute: "2-digit", second: "2-digit",
      hour12: false
    });
    const parts = fmt.formatToParts(dateObj);
    const map = {};
    for (const p of parts) map[p.type] = p.value;
    const hourStr = map.hour === "24" ? "00" : map.hour;
    return {
      year: Number(map.year),
      month: Number(map.month) - 1,      // 0-based
      day: Number(map.day),
      weekday: map.weekday || "Sun",
      hh: pad(Number(hourStr)),
      mm: pad(Number(map.minute)),
      ss: pad(Number(map.second))
    };
  }

  function istDateIsoOffset(dateObj, daysOffset) {
    const p = istParts(dateObj);
    const utc = Date.UTC(p.year, p.month, p.day + (daysOffset || 0));
    const d = new Date(utc);
    return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
  }

  function formatMMSS(sec) {
    const s = Math.max(0, Math.floor(sec));
    return `${pad(Math.floor(s / 60))}:${pad(s % 60)}`;
  }

  /**
   * Pure state machine for the Tatkal countdown strip.
   * Returns { phase, urgent, quotaClass, secondsLeft, label, detail, targetDate }.
   */
  function getTatkalWindowState(dateObj) {
    const d = dateObj instanceof Date ? dateObj : new Date(dateObj);
    const p = istParts(d);
    const secOfDay = Number(p.hh) * 3600 + Number(p.mm) * 60 + Number(p.ss);
    const targetDate = istDateIsoOffset(d, 1);

    if (secOfDay >= AC_PRE_START && secOfDay < AC_OPEN_AT) {
      const left = AC_OPEN_AT - secOfDay;
      const urgent = left <= URGENT_SECS;
      return {
        phase: "countdown",
        urgent,
        quotaClass: "AC",
        secondsLeft: left,
        label: `AC TQ · ${formatMMSS(left)}`,
        detail: `AC Tatkal (1A/2A/3A/3E/CC/EC) opens at 10:00 IST in ${formatMMSS(left)} for ${targetDate} origin departures.`,
        targetDate
      };
    }
    if (secOfDay >= AC_OPEN_AT && secOfDay < AC_OPEN_END) {
      return {
        phase: "open",
        urgent: false,
        quotaClass: "AC",
        secondsLeft: AC_OPEN_END - secOfDay,
        label: "AC TQ OPEN",
        detail: `AC Tatkal booking is live now for ${targetDate} origin departures.`,
        targetDate
      };
    }
    if (secOfDay >= SL_PRE_START && secOfDay < SL_OPEN_AT) {
      const left = SL_OPEN_AT - secOfDay;
      const urgent = left <= URGENT_SECS;
      return {
        phase: "countdown",
        urgent,
        quotaClass: "SL",
        secondsLeft: left,
        label: `SL TQ · ${formatMMSS(left)}`,
        detail: `Non-AC Tatkal (SL/2S) opens at 11:00 IST in ${formatMMSS(left)} for ${targetDate} origin departures.`,
        targetDate
      };
    }
    if (secOfDay >= SL_OPEN_AT && secOfDay < SL_OPEN_END) {
      return {
        phase: "open",
        urgent: false,
        quotaClass: "SL",
        secondsLeft: SL_OPEN_END - secOfDay,
        label: "SL TQ OPEN",
        detail: `Non-AC Tatkal (SL/2S) booking is live now for ${targetDate} origin departures.`,
        targetDate
      };
    }

    const nextDetail = secOfDay < AC_OPEN_AT
      ? "Next Tatkal: AC 10:00 IST · SL 11:00 IST"
      : (secOfDay < SL_OPEN_AT
          ? "Next Tatkal: SL/2S 11:00 IST"
          : "Today's Tatkal windows closed · Next: Tomorrow 10:00 IST (AC)");
    return {
      phase: "idle",
      urgent: false,
      quotaClass: secOfDay < AC_OPEN_AT ? "AC" : "SL",
      secondsLeft: 0,
      label: "",
      detail: nextDetail,
      targetDate
    };
  }

  function buildDigit(id, init) {
    const el = document.createElement("div");
    el.className = "fc-digit";
    el.id = id;
    el.dataset.value = init;
    el.innerHTML = `
      <div class="fc-half fc-top"><span>${init}</span></div>
      <div class="fc-half fc-bottom"><span>${init}</span></div>
      <div class="fc-half fc-flip-top"><span>${init}</span></div>
      <div class="fc-half fc-flip-bottom"><span>${init}</span></div>
    `;
    return el;
  }

  function buildGroup(name) {
    const el = document.createElement("div");
    el.className = "fc-group";
    el.dataset.group = name;
    return el;
  }

  function buildClock(compact) {
    const clock = document.createElement("div");
    clock.className = "flip-clock" + (compact ? " flip-clock--compact" : "");
    clock.id = "flip-clock";
    clock.setAttribute("role", "timer");
    clock.setAttribute("aria-label", "Indian Standard Time");

    const meta = document.createElement("div");
    meta.className = "fc-meta";
    const dateEl = document.createElement("span");
    dateEl.className = "fc-date";
    dateEl.id = "flip-clock-date";
    const statusEl = document.createElement("span");
    statusEl.className = "fc-status";
    statusEl.setAttribute("aria-hidden", "true");
    statusEl.innerHTML = '<span class="fc-dot"></span><span class="fc-tz">IST</span>';
    meta.append(dateEl, statusEl);
    clock.appendChild(meta);

    const timeEl = document.createElement("div");
    timeEl.className = "fc-time";

    const hh = buildGroup("hh");
    hh.append(buildDigit("fc-h1", "0"), buildDigit("fc-h2", "0"));
    const sep1 = document.createElement("span");
    sep1.className = "fc-sep";
    sep1.textContent = ":";

    const mm = buildGroup("mm");
    mm.append(buildDigit("fc-m1", "0"), buildDigit("fc-m2", "0"));
    const sep2 = document.createElement("span");
    sep2.className = "fc-sep";
    sep2.textContent = ":";

    const ss = buildGroup("ss");
    ss.append(buildDigit("fc-s1", "0"), buildDigit("fc-s2", "0"));

    timeEl.append(hh, sep1, mm, sep2, ss);
    clock.appendChild(timeEl);

    // Option B integrated Tatkal countdown strip (hidden when idle)
    const strip = document.createElement("button");
    strip.type = "button";
    strip.id = "fc-tatkal-strip";
    strip.className = "fc-tatkal-strip";
    strip.hidden = true;
    strip.setAttribute("aria-live", "off");
    strip.innerHTML =
      '<span class="fc-tq-left"><span class="fc-tq-dot" aria-hidden="true"></span><span class="fc-tq-label"></span></span>' +
      '<span class="fc-tq-arrow" aria-hidden="true">→</span>';
    strip.addEventListener("click", () => {
      const st = getTatkalWindowState(new Date(getAdjustedNowMs()));
      root.dispatchEvent(new CustomEvent("railtools:open-tatkal", { detail: st }));
    });
    clock.appendChild(strip);

    return clock;
  }

  function setDigit(el, newVal) {
    if (!el) return;
    if (el.dataset.value === newVal) return;

    const oldVal = el.dataset.value || "0";
    el.dataset.value = newVal;

    const topStatic    = el.querySelector(".fc-top span");
    const bottomStatic = el.querySelector(".fc-bottom span");
    const topFlip      = el.querySelector(".fc-flip-top span");
    const bottomFlip   = el.querySelector(".fc-flip-bottom span");
    if (!topStatic || !bottomStatic || !topFlip || !bottomFlip) return;

    topStatic.textContent    = newVal;
    bottomStatic.textContent = oldVal;
    topFlip.textContent      = oldVal;
    bottomFlip.textContent   = newVal;

    el.classList.remove("flipping");
    void el.offsetWidth;
    el.classList.add("flipping");

    clearTimeout(el._flipTimer);
    el._flipTimer = setTimeout(() => {
      bottomStatic.textContent = newVal;
      el.classList.remove("flipping");
    }, 420);
  }

  let lastTqPhaseKey = "";
  let lastTqLabel = "";

  function updateTatkalStrip(nowDate) {
    const strip = document.getElementById("fc-tatkal-strip");
    const clock = document.getElementById("flip-clock");
    if (!strip || !clock) return;

    const st = getTatkalWindowState(nowDate);
    const phaseKey = st.phase === "idle"
      ? "idle"
      : `${st.quotaClass}:${st.phase}:${st.urgent ? "urgent" : "std"}`;

    if (phaseKey !== lastTqPhaseKey) {
      const prevKey = lastTqPhaseKey;
      lastTqPhaseKey = phaseKey;
      if (st.phase === "idle") {
        strip.hidden = true;
        delete strip.dataset.state;
        delete clock.dataset.tatkalState;
      } else {
        const visualState = st.phase === "open" ? "open" : (st.urgent ? "urgent" : "countdown");
        strip.hidden = false;
        strip.dataset.state = visualState;
        clock.dataset.tatkalState = visualState;
      }
      if (prevKey && prevKey !== phaseKey && st.phase !== "idle") {
        root.dispatchEvent(new CustomEvent("railtools:tatkal-phase", { detail: st }));
      }
    }

    if (st.phase !== "idle" && st.label !== lastTqLabel) {
      lastTqLabel = st.label;
      const labelEl = strip.querySelector(".fc-tq-label");
      if (labelEl) labelEl.textContent = st.label;
      strip.title = `${st.detail} Click to open Trains + Seats (TQ).`;
      strip.setAttribute("aria-label", `${st.label}. Open Trains and Seats with Tatkal quota.`);
    } else if (st.phase === "idle" && lastTqLabel !== "") {
      lastTqLabel = "";
    }
  }

  function update() {
    const now = new Date(getAdjustedNowMs());
    const { hh, mm, ss, day, month, weekday } = istParts(now);

    setDigit(document.getElementById("fc-h1"), hh[0]);
    setDigit(document.getElementById("fc-h2"), hh[1]);
    setDigit(document.getElementById("fc-m1"), mm[0]);
    setDigit(document.getElementById("fc-m2"), mm[1]);
    setDigit(document.getElementById("fc-s1"), ss[0]);
    setDigit(document.getElementById("fc-s2"), ss[1]);

    const dateEl = document.getElementById("flip-clock-date");
    if (dateEl) {
      dateEl.textContent = `${weekday.toUpperCase()}, ${pad(day)} ${MONTHS[month]}`;
    }

    updateTatkalStrip(now);
  }

  // Optional same-origin HTTP Date drift sync (silent no-op if offline or unavailable).
  function syncClockOffset() {
    if (typeof fetch !== "function" || typeof document === "undefined") return;
    const dataMeta = document.querySelector('meta[name="rail-data-base"]');
    const base = dataMeta?.getAttribute("content") || "data/";
    const targetUrl = `${base.replace(/\/?$/, "/")}config.json`;
    const sentAt = Date.now();
    fetch(targetUrl, { method: "HEAD", cache: "no-store" })
      .then((res) => {
        const hdr = res.headers?.get("date");
        if (!hdr) return;
        const serverMs = Date.parse(hdr);
        if (!Number.isFinite(serverMs)) return;
        const receivedAt = Date.now();
        const midpoint = (sentAt + receivedAt) / 2;
        const offset = Math.round(serverMs - midpoint);
        // Ignore implausible offsets (e.g. >10 minutes from a stale proxy cache).
        if (Math.abs(offset) <= 10 * 60 * 1000) {
          serverOffsetMs = offset;
          update();
        }
      })
      .catch(() => {});
  }

  function init() {
    if (typeof document === "undefined") return;
    const host = document.getElementById("flip-clock-host");
    if (!host) return;
    const compact = host.dataset.compact !== "false" &&
      (host.closest(".topbar, .topbar-right, header, .ist-pill") !== null);

    const existing = document.getElementById("flip-clock");
    if (existing) existing.remove();

    host.appendChild(buildClock(compact));
    lastTqPhaseKey = "";
    lastTqLabel = "";
    update();
    syncClockOffset();

    const msToNextSecond = 1000 - (getAdjustedNowMs() % 1000);
    setTimeout(() => {
      update();
      setInterval(update, 1000);
    }, msToNextSecond);
  }

  const api = {
    istParts,
    istDateIsoOffset,
    getTatkalWindowState,
    getAdjustedNowMs
  };
  root.RailToolsClock = api;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }
})(typeof window !== "undefined" ? window : globalThis);