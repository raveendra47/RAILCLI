/**
 * flip-clock.js
 * Flip clock (HH:MM:SS) + date for RailTools.
 * Uses Indian Standard Time (Asia/Kolkata), matching the old #ist-clock pill.
 * Updates every second; only changed digits animate.
 */

(function () {
  "use strict";

  const DAYS   = ["Sun","Mon","Tue","Wed","Thu","Fri","Sat"];
  const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const pad = (n) => String(n).padStart(2, "0");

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
    return {
      year: Number(map.year),
      month: Number(map.month) - 1,      // 0-based
      day: Number(map.day),
      weekday: map.weekday || "Sun",
      hh: pad(map.hour === "24" ? "00" : map.hour),
      mm: pad(map.minute),
      ss: pad(map.second)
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
    const root = document.createElement("div");
    root.className = "flip-clock" + (compact ? " flip-clock--compact" : "");
    root.id = "flip-clock";
    root.setAttribute("role", "timer");
    root.setAttribute("aria-label", "Indian Standard Time");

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
    root.appendChild(meta);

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
    root.appendChild(timeEl);
    return root;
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

  function update() {
    const { hh, mm, ss, day, month, year, weekday } = istParts(new Date());

    setDigit(document.getElementById("fc-h1"), hh[0]);
    setDigit(document.getElementById("fc-h2"), hh[1]);
    setDigit(document.getElementById("fc-m1"), mm[0]);
    setDigit(document.getElementById("fc-m2"), mm[1]);
    setDigit(document.getElementById("fc-s1"), ss[0]);
    setDigit(document.getElementById("fc-s2"), ss[1]);

    const dateEl = document.getElementById("flip-clock-date");
    if (dateEl) {
      dateEl.textContent =
        `${weekday.toUpperCase()}, ${pad(day)} ${MONTHS[month]}`;
    }
  }

  function init() {
    const host = document.getElementById("flip-clock-host");
    if (!host) {
      console.warn("[flip-clock] #flip-clock-host not found in the page.");
      return;
    }
    const compact = host.dataset.compact !== "false" &&
      (host.closest(".topbar, .topbar-right, header, .ist-pill") !== null);

    const existing = document.getElementById("flip-clock");
    if (existing) existing.remove();

    host.appendChild(buildClock(compact));
    update();
    const msToNextSecond = 1000 - (Date.now() % 1000);
    setTimeout(() => {
      update();
      setInterval(update, 1000);
    }, msToNextSecond);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();