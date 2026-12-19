(() => {
  "use strict";

  // Coach composition from RailRadar's web app backend (the same keyless
  // backend its own site uses, and the one live-train-api.js already reads).
  // It returns a structured rake plus per-station formations, so reversal
  // stations can show the formation as marshalled from that station onward.
  const RAILRADAR_BASE = "https://railradar.in/app/v1/trains";

  const cache = new Map(); // train number -> Promise<raw payload data>
  const esc = (v) => String(v ?? "").replace(/[&<>'"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"}[c]));

  const KIND_LABELS = {
    ac1: "1st AC", ac2: "2nd AC", ac3: "3rd AC", chair: "Chair Car",
    sleeper: "Sleeper", general: "General", pantry: "Pantry", luggage: "Luggage"
  };
  const CATEGORY_KIND = {
    loco: "loco", slrd: "luggage", eog: "luggage", lpr: "luggage", vp: "luggage", vph: "luggage",
    gen: "general", gs: "general", ug: "general",
    "1a": "ac1", "2a": "ac2", "3a": "ac3", "3e": "ac3",
    sl: "sleeper", pc: "pantry", cc: "chair", ec: "chair", fc: "chair", "2s": "chair", ea: "chair", ev: "chair"
  };

  function kindFor(coach) {
    const category = String(coach?.category || "").trim().toLowerCase();
    if (CATEGORY_KIND[category]) return CATEGORY_KIND[category];
    const c = String(coach?.code || "").toUpperCase();
    const t = String(coach?.className || coach?.type || "").toLowerCase();
    if (c === "ENG" || /loco|engine/.test(t)) return "loco";
    if (/^(H|HA)/.test(c) || /1st|first ac/.test(t)) return "ac1";
    if (/^A/.test(c) || /2nd|second ac/.test(t)) return "ac2";
    if (/^B|^M/.test(c) || /3rd|third ac|economy/.test(t)) return "ac3";
    if (/^C|^E/.test(c) || /chair|executive/.test(t)) return "chair";
    if (/^S\d/.test(c) || /sleeper/.test(t)) return "sleeper";
    if (/^(PC|PANTRY)/.test(c) || /pantry/.test(t)) return "pantry";
    if (/LPR|EOG|SLR|VP|GUARD|BRAKE/.test(c) || /luggage|generator|guard|brake/.test(t)) return "luggage";
    return "general";
  }

  // Formation for the traveller's current station when RailRadar provides
  // one (it flips after reversal stations), else the first leg, else rake.
  function selectFormation(data, stationCode = "") {
    const code = String(stationCode || "").trim().toUpperCase();
    const stops = data?.stationVariations?.stops || {};
    if (code && stops[code]?.coaches?.length) return stops[code].coaches;
    if (Array.isArray(data?.legs) && data.legs.length && data.legs[0]?.coaches?.length) return data.legs[0].coaches;
    if (Array.isArray(data?.rake) && data.rake.length) return data.rake;
    if (data?.coachPosition) return String(data.coachPosition).split("-").filter(Boolean).map((c) => ({ code: c }));
    return [];
  }

  function normalizeRailRadar(payload, number, stationCode = "") {
    const data = (payload && payload.data && typeof payload.data === "object") ? payload.data : (payload || {});
    const formation = selectFormation(data, stationCode);
    const coaches = [];
    let hasLoco = false;
    formation.forEach((entry) => {
      const code = String(entry?.code || "").trim().toUpperCase();
      if (!code) return;
      const kind = kindFor(entry);
      if (kind === "loco" || code === "ENG") { hasLoco = true; return; }
      const label = String(entry?.className || KIND_LABELS[kind] || "");
      const berths = Number(entry?.totalBerths || 0);
      const chip = kind === "luggage"
        ? (/^(LPR|EOG|VP|VPH)/.test(code) ? "Generator" : "Luggage")
        : (KIND_LABELS[kind] || label);
      coaches.push({
        code,
        label: label || KIND_LABELS[kind],
        chip,
        kind,
        classType: String(entry?.classType || "").trim().toUpperCase(),
        position: coaches.length + 1, // passenger-coach index (loco excluded)
        detail: berths > 0 ? `${berths} berths` : ""
      });
    });
    if (!coaches.length) throw new Error("Coach sequence was not present in the RailRadar response.");
    const classes = [...new Set(coaches.map((c) => c.classType).filter((c) => c && !["LOCO", "EOG", "SLRD", "VP"].includes(c)))];
    return {
      train_number: String(data.trainNumber || number || ""),
      train_name: String(data.trainName || ""),
      coaches,
      coach_count: coaches.length,
      classes,
      locomotive: hasLoco ? { model: "", number: "" } : null,
      source: "RailRadar",
      source_url: `https://railradar.in/train-status/${String(data.trainNumber || number || "")}#screen=coach`,
      formation_station: String(stationCode || "").trim().toUpperCase()
    };
  }

  async function fetchRailRadarCoaches(number, fetchImpl = globalThis.fetch) {
    let res;
    try {
      res = await fetchImpl(`${RAILRADAR_BASE}/${encodeURIComponent(number)}/coaches`, { headers: { Accept: "application/json" } });
    } catch {
      throw new Error("Could not reach the RailRadar coach service. Check your internet and try again.");
    }
    let payload = null;
    try { payload = await res.json(); } catch { /* handled below */ }
    if (res.status === 404) throw new Error(`RailRadar has no coach composition for train ${number}.`);
    if (!res.ok || !payload) throw new Error(`Coach service returned HTTP ${res.status}.`);
    if (payload.success === false) throw new Error(payload?.error?.message || "Coach composition unavailable from RailRadar.");
    return payload;
  }

  async function load(number, stationCode = "", fetchImpl) {
    const n = String(number || "").replace(/\D/g, "");
    if (!/^\d{5}$/.test(n)) throw new Error("Enter a valid 5-digit train number.");
    if (!cache.has(n)) {
      const req = fetchRailRadarCoaches(n, fetchImpl);
      cache.set(n, req);
      req.catch(() => cache.delete(n));
    }
    const payload = await cache.get(n);
    return normalizeRailRadar(payload, n, stationCode);
  }

  function render(host, data) {
    const old = host.querySelector(".coach-strip");
    if (old) old.remove();
    const card = document.createElement("section");
    card.className = "coach-strip coach-position-card";
    card.setAttribute("aria-label", `Coach position for ${data.train_number}`);

    const legend = Object.entries(KIND_LABELS)
      .filter(([k]) => ["ac1", "ac2", "ac3", "chair", "sleeper", "general", "pantry"].includes(k))
      .map(([k, label]) => `<span><i style="--legend:${({ ac1: "#3b82f6", ac2: "#10b981", ac3: "#6366f1", chair: "#a855f7", sleeper: "#f59e0b", general: "#94a3b8", pantry: "#ef4444" })[k]}"></i>${label}</span>`)
      .join("");

    card.innerHTML = `
      <div class="coach-strip-top">
        <span class="coach-dir front"><i class="coach-dot"></i>🚂 FRONT / ENGINE</span>
        <span class="coach-lamps" aria-hidden="true"><i></i><i></i><i></i></span>
        <span class="coach-dir rear">REAR / GUARD 🚃<i class="coach-dot rear"></i></span>
      </div>
      <div class="coach-strip-scroll">
        <div class="coach-strip-train"></div>
      </div>
      <div class="coach-strip-detail" aria-live="polite"><strong>Select a coach</strong><span>Tap any coach to see its position and class.${data.formation_station ? ` Formation as marshalled from ${esc(data.formation_station)}.` : ""}</span></div>
      <div class="coach-strip-foot">
        <div class="coach-position-legend">${legend}</div>
        <div class="coach-strip-hint">← Scroll horizontally to view all ${data.coaches.length} coaches →</div>
      </div>`;

    const train = card.querySelector(".coach-strip-train");
    const detail = card.querySelector(".coach-strip-detail");
    let selectedPos = null;

    const units = [];
    if (data.locomotive) {
      units.push(`<div class="coach-unit loco" aria-label="Locomotive">
        <span class="coach-pantograph" aria-hidden="true"><svg viewBox="0 0 24 12"><path d="M12 11 L4 3 L9 3 L12 7 L15 3 L20 3 L12 11" fill="none" stroke="currentColor" stroke-width="1.6"/></svg></span>
        <span class="coach-windows"><i></i></span>
        <strong>LOCO</strong><small>Locomotive</small>
        <span class="coach-headlights" aria-hidden="true"><i></i><i></i></span>
      </div>`);
    }
    data.coaches.forEach((c, i) => {
      const isGuard = i === data.coaches.length - 1 && ["SLRD", "SLR", "VP", "GUARD"].includes(c.code);
      units.push(`<button type="button" class="coach-unit${isGuard ? " guard" : ""}${selectedPos === c.position ? " is-selected" : ""}" data-kind="${esc(c.kind)}" data-pos="${c.position}" aria-label="Coach ${esc(c.code)}, position ${c.position}, ${esc(c.label)}">
        <span class="coach-windows"><i></i><i></i></span>
        <span class="coach-index">#${c.position}</span>
        <strong>${esc(c.code)}</strong><small>${esc(c.chip || c.label)}</small>
      </button>`);
    });
    train.innerHTML = units.join("");

    train.querySelectorAll(".coach-unit[data-pos]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedPos = Number(btn.dataset.pos);
        train.querySelectorAll(".coach-unit").forEach((el) => el.classList.toggle("is-selected", Number(el.dataset.pos) === selectedPos));
        const c = data.coaches.find((x) => x.position === selectedPos);
        if (!c) return;
        detail.innerHTML = `<strong>${esc(c.code)} · Coach ${c.position} of ${data.coaches.length}</strong><span>${esc(c.label)}${c.detail ? ` · ${esc(c.detail)}` : ""}</span>`;
      });
    });

    host.append(card);
  }

  function mount(host, data) {
    const number = String(data?.train_number || "").replace(/\D/g, "");
    if (!host || !/^\d{5}$/.test(number) || host.querySelector(".coach-strip")) return;
    const stationCode = String(data?.current_station_code || data?.current_location?.station_code || "");
    const shell = document.createElement("section");
    shell.className = "coach-strip coach-position-card";
    shell.innerHTML = '<div class="coach-strip-empty">Loading coach sequence…</div>';
    host.append(shell);
    load(number, stationCode)
      .then((result) => { shell.remove(); render(host, result); })
      .catch((error) => {
        shell.innerHTML = `<div class="coach-strip-empty"><strong>Coach position unavailable</strong><br>${esc(error.message)}<br><br>Coach data has not been guessed or substituted.</div>`;
      });
  }

  const api = { load, mount, _test: { normalizeRailRadar, selectFormation, kindFor, RAILRADAR_BASE } };
  const root = typeof window !== "undefined" ? window : globalThis;
  root.RailCoachPosition = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();
