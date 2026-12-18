(() => {
  "use strict";

  const stationInfoCache = new Map();
  const trainInfoCache = new Map();

  const esc = (v) =>
    String(v ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");

  function cleanClock(raw) {
    const s = String(raw ?? "").trim();
    if (!s || s === "-") return "—";
    const m = s.match(/^(\d{1,2}):(\d{2})(?::\d{2})?(?:\s*\(\s*Day\s*\d+\s*\))?$/i);
    return m ? `${m[1].padStart(2, "0")}:${m[2]}` : s;
  }

  function fmtDur(mins) {
    if (mins == null || Number.isNaN(Number(mins))) return "—";
    const m = Math.max(0, Math.round(Number(mins)));
    const h = Math.floor(m / 60);
    const r = m % 60;
    if (h === 0) return `${r}m`;
    if (r === 0) return `${h}h`;
    return `${h}h ${r}m`;
  }

  function fmtKm(km) {
    if (km == null || Number.isNaN(Number(km))) return "—";
    const n = Number(km);
    return `${Number.isInteger(n) ? n : n.toFixed(1)} km`;
  }

  function fmtHour(h) {
    return `${String(h).padStart(2, "0")}:00`;
  }

  function pct(part, total) {
    if (!total || total <= 0) return 0;
    return Math.round((part / total) * 100);
  }

  function getPeakHours(arrH = [], depH = []) {
    let max = 0;
    const totals = [];
    for (let h = 0; h < 24; h++) {
      const t = (Number(arrH[h]) || 0) + (Number(depH[h]) || 0);
      totals.push(t);
      if (t > max) max = t;
    }
    if (!max) return { max: 0, totals, hours: [] };
    const hours = [];
    for (let h = 0; h < 24; h++) {
      if (totals[h] === max) hours.push(h);
    }
    return { max, totals, hours };
  }

  function fetchShard(cache, url) {
    if (!cache.has(url)) {
      const req = fetch(url)
        .then((res) => (res.ok ? res.json() : null))
        .catch(() => null);
      cache.set(url, req);
    }
    return cache.get(url);
  }

  async function loadStationInfo(code) {
    const clean = String(code || "").trim().toUpperCase();
    if (!clean) return null;
    if (window.STATIC && typeof window.STATIC.loadStationInfo === "function") {
      return window.STATIC.loadStationInfo(clean);
    }
    const shard = clean.length >= 2 ? clean.slice(0, 2) : clean;
    const data = await fetchShard(stationInfoCache, `data/station-info/${encodeURIComponent(shard)}.json`);
    return data ? data[clean] || null : null;
  }

  async function loadTrainInfo(number) {
    const clean = String(number || "").trim();
    if (!clean) return null;
    if (window.STATIC && typeof window.STATIC.loadTrainInfo === "function") {
      return window.STATIC.loadTrainInfo(clean);
    }
    const shard = clean.length >= 2 ? clean.slice(0, 2) : clean;
    const data = await fetchShard(trainInfoCache, `data/train-info/${encodeURIComponent(shard)}.json`);
    return data ? data[clean] || null : null;
  }

  function wireTabs(root) {
    const buttons = root.querySelectorAll("[data-ri-tab]");
    const panels = root.querySelectorAll("[data-ri-panel]");
    buttons.forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.riTab;
        buttons.forEach((b) => {
          const active = b.dataset.riTab === target;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-selected", active ? "true" : "false");
        });
        panels.forEach((p) => {
          const active = p.dataset.riPanel === target;
          p.hidden = !active;
        });
      });
    });
  }

  function renderExtraEntries(extra) {
    if (!extra || typeof extra !== "object") return "";
    const entries = Object.entries(extra).filter(([, v]) => v != null && v !== "" && !(Array.isArray(v) && !v.length));
    if (!entries.length) return "";
    const fmtVal = (v) => {
      if (typeof v === "boolean") return v ? "Yes" : "No";
      if (Array.isArray(v)) return v.map((x) => (typeof x === "object" ? JSON.stringify(x) : String(x))).join(", ");
      if (typeof v === "object") {
        return Object.entries(v)
          .filter(([, val]) => val != null && val !== "")
          .map(([k, val]) => `${k.replace(/_/g, " ")}: ${val}`)
          .join(" · ");
      }
      return String(v);
    };
    return `<div class="ri-extra-grid">
      ${entries
        .map(
          ([k, v]) => `<div class="ri-extra-item">
            <span class="ri-sub-label">${esc(k.replace(/_/g, " "))}</span>
            <strong>${esc(fmtVal(v))}</strong>
          </div>`
        )
        .join("")}
    </div>`;
  }

  function build24hChart(arrH = [], depH = [], peak) {
    const maxBar = Math.max(1, ...arrH.map((n) => Number(n) || 0), ...depH.map((n) => Number(n) || 0));
    const peakSet = new Set(peak.hours);
    const cols = [];
    for (let h = 0; h < 24; h++) {
      const a = Number(arrH[h]) || 0;
      const d = Number(depH[h]) || 0;
      const aPct = a ? Math.max(8, Math.round((a / maxBar) * 100)) : 0;
      const dPct = d ? Math.max(8, Math.round((d / maxBar) * 100)) : 0;
      const isPeak = peakSet.has(h) && peak.max > 0;
      const label = `${String(h).padStart(2, "0")}`;
      cols.push(`<div class="ri-hcol${isPeak ? " is-peak" : ""}" title="${esc(`${fmtHour(h)}–${label}:59 · ${a} arr, ${d} dep`)}">
        <div class="ri-hbars">
          <i class="ri-hbar is-arr" style="height:${aPct}%"></i>
          <i class="ri-hbar is-dep" style="height:${dPct}%"></i>
        </div>
        <span class="ri-hlabel">${h % 3 === 0 || h === 23 ? label : ""}</span>
      </div>`);
    }
    return `<div class="ri-chart-wrap">
      <div class="ri-chart-head">
        <span class="ri-sub-label">24-hour arrivals &amp; departures</span>
        <div class="ri-legend">
          <span class="ri-leg-arr">Arrivals</span>
          <span class="ri-leg-dep">Departures</span>
          ${peak.hours.length ? `<span class="ri-leg-peak">Peak: ${peak.hours.map(fmtHour).join(", ")} (${peak.max})</span>` : ""}
        </div>
      </div>
      <div class="ri-chart-scroll">
        <div class="ri-hchart" role="img" aria-label="24-hour station arrivals and departures chart">
          ${cols.join("")}
        </div>
      </div>
    </div>`;
  }

  /* ---------- STATION INFO HUB ---------- */
  function renderStationInfo(container, { station, info, initialTab = "insights", onSelectStation, onSelectTrain } = {}) {
    if (!container) return;
    if (!info) {
      container.innerHTML = "";
      return;
    }

    const code = String(station?.code || "").toUpperCase();
    const name = station?.name || code;
    const total = Number(info.total) || 0;
    const day = Number(info.day) || 0;
    const night = Number(info.night) || 0;
    const dnTotal = Math.max(1, day + night);
    const arrH = Array.isArray(info.arr_h) ? info.arr_h : [];
    const depH = Array.isArray(info.dep_h) ? info.dep_h : [];
    const peak = getPeakHours(arrH, depH);
    const catEntries = Object.entries(info.cat || {});
    const halts = info.halts || {};
    const longest = Array.isArray(halts.longest) ? halts.longest : [];
    const adj = Array.isArray(info.adj) ? info.adj : [];
    const topFrom = Array.isArray(info.top_from) ? info.top_from : [];
    const topTo = Array.isArray(info.top_to) ? info.top_to : [];
    const hasExtra = info.extra && Object.keys(info.extra).length > 0;

    const firstDep = Array.isArray(info.first_dep) ? info.first_dep : null;
    const lastDep = Array.isArray(info.last_dep) ? info.last_dep : null;

    const catBars = catEntries.length
      ? `<div class="ri-list-bars">
          ${catEntries
            .map(([cat, count], i) => {
              const share = pct(count, total);
              return `<div class="ri-bar-row">
                <span class="ri-bar-name">${esc(cat)}</span>
                <div class="ri-bar-track"><i class="ri-bar-fill ri-c${i % 4}" style="width:${Math.max(2, share)}%"></i></div>
                <span class="ri-bar-val">${esc(count)} <small>(${share}%)</small></span>
              </div>`;
            })
            .join("")}
        </div>`
      : `<p class="ri-empty">No category breakdown available.</p>`;

    const hubChips = (rows, emptyMsg) =>
      rows.length
        ? `<div class="ri-hub-list">
            ${rows
              .map(
                (r) => `<button type="button" class="ri-hub-row" data-ri-station="${esc(r.code)}">
                  <span class="ri-code-pill">${esc(r.code)}</span>
                  <span class="ri-hub-name">${esc(r.name)}</span>
                  <span class="ri-hub-meta">${r.km != null ? `${esc(fmtKm(r.km))} · ` : ""}${esc(r.trains)} train${r.trains === 1 ? "" : "s"}</span>
                </button>`
              )
              .join("")}
          </div>`
        : `<p class="ri-empty">${esc(emptyMsg)}</p>`;

    const haltRows = longest.length
      ? `<div class="table-scroll">
          <table class="data-table ri-table">
            <thead><tr><th>Train</th><th>Arr</th><th>Dep</th><th class="ri-num">Halt</th></tr></thead>
            <tbody>
              ${longest
                .map(
                  (row) => `<tr>
                    <td>
                      <button type="button" class="train-no-pill" data-ri-train="${esc(row.n)}">${esc(row.n)}</button>
                      <span class="ri-inline-name">${esc(row.name)}</span>
                    </td>
                    <td class="ri-mono">${esc(cleanClock(row.arr))}</td>
                    <td class="ri-mono">${esc(cleanClock(row.dep))}</td>
                    <td class="ri-num ri-mono"><strong>${esc(row.min)}m</strong></td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`
      : `<p class="ri-empty">No intermediate halt records available.</p>`;

    const faqItems = [
      {
        q: `How many scheduled trains serve ${name} (${code})?`,
        a: `${total} trains in the offline timetable (${info.originating || 0} originating, ${info.terminating || 0} terminating, ${info.through || 0} passing through).`,
      },
      firstDep || lastDep
        ? {
            q: `What are the first and last departures from ${code}?`,
            a: `${firstDep ? `First departure: ${firstDep[1]} (train ${firstDep[0]}).` : ""} ${lastDep ? `Last departure: ${lastDep[1]} (train ${lastDep[0]}).` : ""}`.trim(),
          }
        : null,
      peak.hours.length
        ? {
            q: `When is the busiest hour at ${code}?`,
            a: `${peak.hours.map(fmtHour).join(" and ")} (${peak.max} scheduled arrival/departure movement${peak.max === 1 ? "" : "s"} per hour).`,
          }
        : null,
      catEntries.length
        ? {
            q: `What types of trains stop at ${code}?`,
            a: catEntries.map(([c, n]) => `${c}: ${n}`).join(" · "),
          }
        : null,
      halts.avg_min != null
        ? {
            q: `How long do trains typically halt at ${code}?`,
            a: `Average halt is ${halts.avg_min} min (range ${halts.min_min ?? "—"}–${halts.max_min ?? "—"} min across ${halts.count || 0} halting trains).`,
          }
        : null,
    ].filter(Boolean);

    const tabs = [
      ["insights", "Insights"],
      ["network", "Track & Hubs"],
      ["halts", `Halts (${halts.count || 0})`],
      ["faq", "FAQ"],
    ];
    if (hasExtra) tabs.push(["extra", "Facilities"]);

    const active = tabs.some(([id]) => id === initialTab) ? initialTab : "insights";

    container.innerHTML = `<div class="ri-hub">
      <div class="bento-tiles ri-kpis">
        <div class="bento-tile">
          <span class="bento-tile-label">Station Type</span>
          <span class="bento-tile-value">${esc(info.type || "Regular")}</span>
          <span class="bento-tile-sub">${esc(info.originating || 0)} orig · ${esc(info.terminating || 0)} term · ${esc(info.through || 0)} thru</span>
        </div>
        <div class="bento-tile">
          <span class="bento-tile-label">Operating Window</span>
          <span class="bento-tile-value ri-mono">${firstDep ? esc(firstDep[1]) : "—"} – ${lastDep ? esc(lastDep[1]) : "—"}</span>
          <span class="bento-tile-sub">${day} day · ${night} night (22:00–06:00)</span>
        </div>
        <div class="bento-tile">
          <span class="bento-tile-label">Busiest Hour</span>
          <span class="bento-tile-value ri-mono">${peak.hours.length ? esc(peak.hours.map((h) => `${String(h).padStart(2, "0")}h`).join(", ")) : "—"}</span>
          <span class="bento-tile-sub">${peak.max ? `${peak.max} movements/hr` : "No timing data"}</span>
        </div>
        <div class="bento-tile">
          <span class="bento-tile-label">Typical Halt</span>
          <span class="bento-tile-value ri-mono">${halts.avg_min != null ? `${esc(halts.avg_min)}m` : "—"}</span>
          <span class="bento-tile-sub">${halts.max_min != null ? `Range ${esc(halts.min_min)}–${esc(halts.max_min)} min` : "No halts recorded"}</span>
        </div>
      </div>

      <div class="boarding-card ri-card">
        <div class="ri-tabbar" role="tablist" aria-label="Station insights">
          ${tabs
            .map(
              ([id, label]) => `<button type="button" role="tab" class="ri-tab${id === active ? " is-active" : ""}" data-ri-tab="${id}" aria-selected="${id === active ? "true" : "false"}">${esc(label)}</button>`
            )
            .join("")}
        </div>

        <div class="ri-panel" data-ri-panel="insights"${active === "insights" ? "" : " hidden"}>
          ${build24hChart(arrH, depH, peak)}
          <div class="ri-split-2">
            <div>
              <span class="ri-sub-label">Train category mix</span>
              ${catBars}
            </div>
            <div>
              <span class="ri-sub-label">Day vs night share</span>
              <div class="ri-ratio-bar" aria-label="Day versus night train share">
                <i class="is-day" style="width:${pct(day, dnTotal)}%"></i>
                <i class="is-night" style="width:${pct(night, dnTotal)}%"></i>
              </div>
              <div class="ri-ratio-meta">
                <span>Day (06:00–22:00): <strong>${day}</strong> (${pct(day, dnTotal)}%)</span>
                <span>Night (22:00–06:00): <strong>${night}</strong> (${pct(night, dnTotal)}%)</span>
              </div>
              ${firstDep || lastDep ? `<div class="ri-first-last">
                ${firstDep ? `<button type="button" class="ri-pill-btn" data-ri-train="${esc(firstDep[0])}">First: ${esc(firstDep[1])} · ${esc(firstDep[0])}</button>` : ""}
                ${lastDep ? `<button type="button" class="ri-pill-btn" data-ri-train="${esc(lastDep[0])}">Last: ${esc(lastDep[1])} · ${esc(lastDep[0])}</button>` : ""}
              </div>` : ""}
            </div>
          </div>
        </div>

        <div class="ri-panel" data-ri-panel="network"${active === "network" ? "" : " hidden"}>
          <div>
            <span class="ri-sub-label">Adjacent scheduled stops (by shortest track distance)</span>
            ${hubChips(adj, "No adjacent stops recorded.")}
          </div>
          <div class="ri-split-2 ri-mt">
            <div>
              <span class="ri-sub-label">Top originating hubs</span>
              ${hubChips(topFrom, "No originating hubs recorded.")}
            </div>
            <div>
              <span class="ri-sub-label">Top destination hubs</span>
              ${hubChips(topTo, "No destination hubs recorded.")}
            </div>
          </div>
        </div>

        <div class="ri-panel" data-ri-panel="halts"${active === "halts" ? "" : " hidden"}>
          <span class="ri-sub-label">Longest scheduled halts at ${esc(code)}</span>
          ${haltRows}
        </div>

        <div class="ri-panel" data-ri-panel="faq"${active === "faq" ? "" : " hidden"}>
          <div class="ri-faq">
            ${faqItems
              .map(
                (item, idx) => `<details${idx === 0 ? " open" : ""}>
                  <summary>${esc(item.q)}</summary>
                  <p>${esc(item.a)}</p>
                </details>`
              )
              .join("")}
          </div>
        </div>

        ${hasExtra ? `<div class="ri-panel" data-ri-panel="extra"${active === "extra" ? "" : " hidden"}>
          ${renderExtraEntries(info.extra)}
        </div>` : ""}
      </div>
    </div>`;

    const root = container.firstElementChild;
    wireTabs(root);
    root.addEventListener("click", (e) => {
      const stBtn = e.target.closest("[data-ri-station]");
      if (stBtn && typeof onSelectStation === "function") {
        onSelectStation(stBtn.dataset.riStation);
        return;
      }
      const trBtn = e.target.closest("[data-ri-train]");
      if (trBtn && typeof onSelectTrain === "function") {
        onSelectTrain(trBtn.dataset.riTrain);
      }
    });
  }

  /* ---------- TRAIN INFO HUB ---------- */
  function renderTrainInfo(
    container,
    { train, info, initialTab = "route", onSelectStation, onSelectTrain, onOpenLive, onOpenFare } = {}
  ) {
    if (!container) return;
    if (!train || !info) {
      container.innerHTML = "";
      return;
    }

    const s = info.summary || {};
    const route = Array.isArray(train.route) ? train.route : [];
    const days = Array.isArray(info.days) ? info.days : [];
    const halts = Array.isArray(info.halts) ? info.halts : [];
    const legs = Array.isArray(info.legs) ? info.legs : [];
    const alts = Array.isArray(info.alts) ? info.alts : [];
    const longestHalts = Array.isArray(info.longest_halts) ? info.longest_halts : [];
    const isCommuter = !train.classes?.length && /PASSENGER|LOCAL|MEMU|DEMU|EMU/i.test(`${train.category} ${train.train_name}`);
    const hasExtra = info.extra && Object.keys(info.extra).length > 0;
    const maxLegSpeed = Math.max(1, ...legs.map((l) => Number(l?.[2]) || 0));
    const runMin = Number(s.run_min) || 0;
    const haltMin = Number(s.halt_min) || 0;
    const rhTotal = Math.max(1, runMin + haltMin);
    const dnTotal = Math.max(1, (Number(s.day_stops) || 0) + (Number(s.night_stops) || 0));

    const routeRows = route
      .map((stop, idx) => {
        const day = days[idx] || 1;
        const prevDay = idx > 0 ? days[idx - 1] || 1 : day;
        const daySep =
          idx > 0 && day !== prevDay
            ? `<div class="ri-day-sep" data-ri-daysep>DAY ${esc(day)}</div>`
            : idx === 0 && (s.day_span || 1) > 1
              ? `<div class="ri-day-sep" data-ri-daysep>DAY ${esc(day)}</div>`
              : "";
        const leg = idx > 0 ? legs[idx - 1] : null;
        const legBar =
          leg && (leg[0] || leg[1] != null)
            ? `<div class="ri-leg-chip" data-ri-leg>
                <span>+${esc(fmtKm(leg[0]))}</span>
                <span>${esc(leg[1] != null ? fmtDur(leg[1]) : "—")}</span>
                ${leg[2] != null ? `<span class="ri-speed-badge">${esc(leg[2])} km/h</span>
                <span class="ri-speed-bar"><i style="width:${Math.max(5, Math.round((Number(leg[2]) / maxLegSpeed) * 100))}%"></i></span>` : ""}
              </div>`
            : "";
        const stopCode = String(stop.station_code || "").toUpperCase();
        const stopHalt = halts[idx];
        const searchText = `${stopCode} ${stop.station_name || ""}`.toLowerCase();

        return `${daySep}
        <div class="ri-stop-wrap" data-ri-stop="${esc(searchText)}">
          ${legBar}
          <div class="ri-stop-row${idx === 0 || idx === route.length - 1 ? " is-end" : ""}">
            <div class="ri-stop-times">
              <span><small>Arr</small> <strong>${esc(cleanClock(stop.arrival))}</strong></span>
              <span><small>Dep</small> <strong>${esc(cleanClock(stop.departure))}</strong></span>
            </div>
            <div class="ri-stop-main">
              <button type="button" class="ri-code-pill" data-ri-station="${esc(stopCode)}">${esc(stopCode)}</button>
              <span class="ri-stop-name">${esc(stop.station_name || stopCode)}</span>
            </div>
            <div class="ri-stop-meta">
              <span class="ri-mono">${esc(fmtKm(stop.distance_km))}</span>
              ${stopHalt != null ? `<span class="status-badge badge-info">${esc(stopHalt)}m halt</span>` : `<span class="status-badge ${idx === 0 ? "badge-cnf" : "badge-rac"}">${idx === 0 ? "Origin" : "Dest"}</span>`}
            </div>
          </div>
        </div>`;
      })
      .join("");

    const legChartRows = legs
      .map((leg, i) => {
        const from = route[i];
        const to = route[i + 1];
        if (!from || !to) return "";
        const speed = Number(leg?.[2]) || 0;
        const width = speed ? Math.max(4, Math.round((speed / maxLegSpeed) * 100)) : 0;
        return `<div class="ri-bar-row">
          <span class="ri-bar-name ri-mono">${esc(from.station_code)} → ${esc(to.station_code)}</span>
          <div class="ri-bar-track"><i class="ri-bar-fill ${info.fastest_leg && from.station_code === info.fastest_leg.from && to.station_code === info.fastest_leg.to ? "is-fast" : info.slowest_leg && from.station_code === info.slowest_leg.from && to.station_code === info.slowest_leg.to ? "is-slow" : "ri-c0"}" style="width:${width}%"></i></div>
          <span class="ri-bar-val">${speed ? `${esc(speed)} km/h` : "—"} <small>(${esc(fmtKm(leg?.[0]))}, ${esc(fmtDur(leg?.[1]))})</small></span>
        </div>`;
      })
      .join("");

    const altRows = alts.length
      ? `<div class="table-scroll">
          <table class="data-table ri-table">
            <thead><tr><th>Train</th><th>Schedule</th><th>Duration</th><th class="ri-num">vs ${esc(train.train_number)}</th></tr></thead>
            <tbody>
              ${alts
                .map(([num, nm, cat, dep, arr, dur]) => {
                  const diff = dur != null && s.dur_min != null ? dur - s.dur_min : null;
                  const diffHtml =
                    diff == null
                      ? "—"
                      : diff === 0
                        ? `<span class="status-badge badge-info">Same</span>`
                        : diff < 0
                          ? `<span class="status-badge badge-cnf">${esc(fmtDur(Math.abs(diff)))} faster</span>`
                          : `<span class="status-badge badge-rac">${esc(fmtDur(diff))} slower</span>`;
                  return `<tr>
                    <td>
                      <button type="button" class="train-no-pill" data-ri-train="${esc(num)}">${esc(num)}</button>
                      <span class="ri-inline-name">${esc(nm)}</span>
                      <small class="ri-cat-mini">${esc(cat)}</small>
                    </td>
                    <td class="ri-mono">${esc(cleanClock(dep))} → ${esc(cleanClock(arr))}</td>
                    <td class="ri-mono"><strong>${esc(fmtDur(dur))}</strong></td>
                    <td class="ri-num">${diffHtml}</td>
                  </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>`
      : `<p class="ri-empty">No other trains share this exact origin–destination pair in the offline dataset.</p>`;

    const faqItems = [
      {
        q: `When does ${train.train_number} ${train.train_name} depart and arrive?`,
        a: `Departs ${info.first} at ${cleanClock(info.dep)} and arrives ${info.last} at ${cleanClock(info.arr)}${(s.day_span || 1) > 1 ? ` (Day ${s.day_span})` : ""}.`,
      },
      {
        q: `What is the total distance, duration, and average speed?`,
        a: `${fmtKm(s.total_km)} in ${fmtDur(s.dur_min)} (${fmtDur(s.run_min)} moving, ${fmtDur(s.halt_min)} halting) at an average speed of ${s.avg_kmh != null ? `${s.avg_kmh} km/h` : "—"}.`,
      },
      info.fastest_leg && info.slowest_leg
        ? {
            q: `Which are the fastest and slowest stretches?`,
            a: `Fastest: ${info.fastest_leg.from} → ${info.fastest_leg.to} (${info.fastest_leg.kmh} km/h, ${fmtKm(info.fastest_leg.km)} in ${info.fastest_leg.min}m). Slowest: ${info.slowest_leg.from} → ${info.slowest_leg.to} (${info.slowest_leg.kmh} km/h, ${fmtKm(info.slowest_leg.km)} in ${info.slowest_leg.min}m).`,
          }
        : null,
      info.pair
        ? {
            q: `What is the return train number for ${train.train_number}?`,
            a: `Return/paired train detected on the reverse corridor: ${info.pair}.`,
          }
        : null,
      {
        q: `How many stops and halts does it make?`,
        a: `${s.stops || 0} total stations (${s.halts || 0} intermediate halts).`,
      },
    ].filter(Boolean);

    const tabs = [
      ["route", `Route & Legs (${s.stops || route.length})`],
      ["speed", "Speed & Halts"],
      ["alts", `Alternatives (${alts.length})`],
      ["faq", "FAQ"],
    ];
    if (hasExtra) tabs.push(["extra", "Services"]);
    const active = tabs.some(([id]) => id === initialTab) ? initialTab : "route";

    container.innerHTML = `<div class="ri-hub">
      <div class="boarding-card ri-hero">
        <div class="ri-hero-top">
          <div>
            <div class="boarding-title">
              <span class="train-no-pill">${esc(train.train_number)}</span>
              <span>${esc(train.train_name)}</span>
            </div>
            <div class="meta-badges">
              <span class="meta-pill">${esc(train.category || "Train")}</span>
              ${isCommuter ? `<span class="meta-pill">Unreserved / Commuter</span>` : (train.classes || []).map((c) => `<span class="meta-pill">${esc(c)}</span>`).join("")}
              ${(s.day_span || 1) > 1 ? `<span class="meta-pill">${esc(s.day_span)}-day run</span>` : `<span class="meta-pill">Same-day run</span>`}
            </div>
          </div>
          <div class="ri-hero-actions">
            ${info.pair ? `<button type="button" class="ghost-btn" data-ri-train="${esc(info.pair)}">⇄ Return ${esc(info.pair)}</button>` : ""}
            ${typeof onOpenLive === "function" ? `<button type="button" class="ghost-btn" data-ri-live>Live Status</button>` : ""}
            ${typeof onOpenFare === "function" && !isCommuter ? `<button type="button" class="ghost-btn" data-ri-fare>Check Fare</button>` : ""}
          </div>
        </div>
        <div class="pnr-route-hero ri-route-strip">
          <div>
            <button type="button" class="ri-hero-code" data-ri-station="${esc(info.first)}">${esc(info.first)}</button>
            <span class="pnr-route-name">Dep ${esc(cleanClock(info.dep))}</span>
          </div>
          <div class="pnr-route-line"></div>
          <div class="pnr-route-end">
            <button type="button" class="ri-hero-code" data-ri-station="${esc(info.last)}">${esc(info.last)}</button>
            <span class="pnr-route-name">Arr ${esc(cleanClock(info.arr))}${(s.day_span || 1) > 1 ? ` · Day ${esc(s.day_span)}` : ""}</span>
          </div>
        </div>
      </div>

      <div class="bento-tiles ri-kpis">
        <div class="bento-tile hero">
          <span class="bento-tile-label">Duration</span>
          <span class="bento-tile-value ri-mono">${esc(fmtDur(s.dur_min))}</span>
          <span class="bento-tile-sub">${esc(fmtDur(s.run_min))} run · ${esc(fmtDur(s.halt_min))} halt</span>
        </div>
        <div class="bento-tile">
          <span class="bento-tile-label">Distance</span>
          <span class="bento-tile-value ri-mono">${esc(fmtKm(s.total_km))}</span>
          <span class="bento-tile-sub">${esc(s.stops || 0)} stops · ${esc(s.halts || 0)} halts</span>
        </div>
        <div class="bento-tile">
          <span class="bento-tile-label">Avg Speed</span>
          <span class="bento-tile-value ri-mono">${s.avg_kmh != null ? `${esc(s.avg_kmh)} km/h` : "—"}</span>
          <span class="bento-tile-sub">${info.fastest_leg ? `Peak leg ${esc(info.fastest_leg.kmh)} km/h` : "No leg speed"}</span>
        </div>
        <div class="bento-tile">
          <span class="bento-tile-label">Day / Night Stops</span>
          <span class="bento-tile-value ri-mono">${esc(s.day_stops || 0)} / ${esc(s.night_stops || 0)}</span>
          <span class="bento-tile-sub">${pct(s.day_stops || 0, dnTotal)}% daytime stops</span>
        </div>
      </div>

      <div class="boarding-card ri-card">
        <div class="ri-tabbar" role="tablist" aria-label="Train insights">
          ${tabs
            .map(
              ([id, label]) => `<button type="button" role="tab" class="ri-tab${id === active ? " is-active" : ""}" data-ri-tab="${id}" aria-selected="${id === active ? "true" : "false"}">${esc(label)}</button>`
            )
            .join("")}
        </div>

        <div class="ri-panel" data-ri-panel="route"${active === "route" ? "" : " hidden"}>
          <div class="ri-filter-row">
            <input type="search" class="st-search-input" data-ri-stop-filter placeholder="Filter stop name or code…" aria-label="Filter route stops">
            <span class="ri-filter-count" data-ri-stop-count>${esc(route.length)} stops</span>
          </div>
          <div class="ri-timeline">${routeRows}</div>
        </div>

        <div class="ri-panel" data-ri-panel="speed"${active === "speed" ? "" : " hidden"}>
          <div class="ri-split-2">
            <div class="ri-highlight is-fast">
              <span class="ri-sub-label">Fastest leg</span>
              ${info.fastest_leg ? `<strong class="ri-mono">${esc(info.fastest_leg.from)} → ${esc(info.fastest_leg.to)} · ${esc(info.fastest_leg.kmh)} km/h</strong>
              <small>${esc(fmtKm(info.fastest_leg.km))} in ${esc(fmtDur(info.fastest_leg.min))}</small>` : `<small>Not enough timing data.</small>`}
            </div>
            <div class="ri-highlight is-slow">
              <span class="ri-sub-label">Slowest leg</span>
              ${info.slowest_leg ? `<strong class="ri-mono">${esc(info.slowest_leg.from)} → ${esc(info.slowest_leg.to)} · ${esc(info.slowest_leg.kmh)} km/h</strong>
              <small>${esc(fmtKm(info.slowest_leg.km))} in ${esc(fmtDur(info.slowest_leg.min))}</small>` : `<small>Not enough timing data.</small>`}
            </div>
          </div>

          <div class="ri-mt">
            <span class="ri-sub-label">Running vs halting time</span>
            <div class="ri-ratio-bar">
              <i class="is-day" style="width:${pct(runMin, rhTotal)}%"></i>
              <i class="is-night" style="width:${pct(haltMin, rhTotal)}%"></i>
            </div>
            <div class="ri-ratio-meta">
              <span>Running: <strong>${esc(fmtDur(runMin))}</strong> (${pct(runMin, rhTotal)}%)</span>
              <span>Halting: <strong>${esc(fmtDur(haltMin))}</strong> (${pct(haltMin, rhTotal)}%)</span>
            </div>
          </div>

          <div class="ri-mt">
            <span class="ri-sub-label">Leg-by-leg speed profile</span>
            <div class="ri-list-bars">${legChartRows || `<p class="ri-empty">No leg speeds available.</p>`}</div>
          </div>

          ${longestHalts.length ? `<div class="ri-mt">
            <span class="ri-sub-label">Longest intermediate halts</span>
            <div class="table-scroll">
              <table class="data-table ri-table">
                <thead><tr><th>Station</th><th>Arr</th><th>Dep</th><th class="ri-num">Halt</th></tr></thead>
                <tbody>
                  ${longestHalts
                    .map(
                      (h) => `<tr>
                        <td><button type="button" class="ri-code-pill" data-ri-station="${esc(h.code)}">${esc(h.code)}</button> <span class="ri-inline-name">${esc(h.name)}</span></td>
                        <td class="ri-mono">${esc(cleanClock(h.arr))}</td>
                        <td class="ri-mono">${esc(cleanClock(h.dep))}</td>
                        <td class="ri-num ri-mono"><strong>${esc(h.min)}m</strong></td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table>
            </div>
          </div>` : ""}
        </div>

        <div class="ri-panel" data-ri-panel="alts"${active === "alts" ? "" : " hidden"}>
          <span class="ri-sub-label">Other trains running ${esc(info.first)} → ${esc(info.last)}</span>
          ${altRows}
        </div>

        <div class="ri-panel" data-ri-panel="faq"${active === "faq" ? "" : " hidden"}>
          <div class="ri-faq">
            ${faqItems
              .map(
                (item, idx) => `<details${idx === 0 ? " open" : ""}>
                  <summary>${esc(item.q)}</summary>
                  <p>${esc(item.a)}</p>
                </details>`
              )
              .join("")}
          </div>
        </div>

        ${hasExtra ? `<div class="ri-panel" data-ri-panel="extra"${active === "extra" ? "" : " hidden"}>
          ${renderExtraEntries(info.extra)}
        </div>` : ""}
      </div>
    </div>`;

    const root = container.firstElementChild;
    wireTabs(root);

    const filterInput = root.querySelector("[data-ri-stop-filter]");
    const countEl = root.querySelector("[data-ri-stop-count]");
    if (filterInput) {
      filterInput.addEventListener("input", () => {
        const q = filterInput.value.trim().toLowerCase();
        let shown = 0;
        root.querySelectorAll("[data-ri-stop]").forEach((el) => {
          const hit = !q || el.dataset.riStop.includes(q);
          el.hidden = !hit;
          if (hit) shown++;
        });
        root.querySelectorAll("[data-ri-daysep]").forEach((sep) => {
          sep.hidden = Boolean(q);
        });
        root.querySelectorAll("[data-ri-leg]").forEach((leg) => {
          leg.hidden = Boolean(q);
        });
        if (countEl) {
          countEl.textContent = q ? `${shown} of ${route.length} stops` : `${route.length} stops`;
        }
      });
    }

    root.addEventListener("click", (e) => {
      const stBtn = e.target.closest("[data-ri-station]");
      if (stBtn && typeof onSelectStation === "function") {
        onSelectStation(stBtn.dataset.riStation);
        return;
      }
      const trBtn = e.target.closest("[data-ri-train]");
      if (trBtn && typeof onSelectTrain === "function") {
        onSelectTrain(trBtn.dataset.riTrain);
        return;
      }
      if (e.target.closest("[data-ri-live]") && typeof onOpenLive === "function") {
        onOpenLive(train.train_number);
        return;
      }
      if (e.target.closest("[data-ri-fare]") && typeof onOpenFare === "function") {
        onOpenFare(train.train_number, info.first, info.last);
      }
    });
  }

  window.RailInsights = {
    loadStationInfo,
    loadTrainInfo,
    renderStationInfo,
    renderTrainInfo,
    cleanClock,
    fmtDur,
    fmtKm,
  };
})();