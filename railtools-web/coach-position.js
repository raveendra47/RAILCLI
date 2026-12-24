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

  function detectRakeProfile(meta, { hasFrontLoco = false, hasRearLoco = false } = {}) {
    const text = [
      meta?.trainName,
      meta?.train_name,
      meta?.trainType,
      meta?.train_type,
      meta?.category,
      meta?.rakeType
    ]
      .filter(Boolean)
      .join(" ");
    const normType = String(meta?.trainType || meta?.train_type || meta?.category || "")
      .trim()
      .toUpperCase()
      .replace(/[\s-]+/g, "_");

    if (
      /\b(?:vande[\s_-]*bharat|namo[\s_-]*bharat|vande[\s_-]*metro|vb\s+exp)\b/i.test(text) ||
      ["VB", "VANDE_BHARAT", "NAMO_BHARAT", "VANDE_METRO"].includes(normType)
    ) {
      return "vande-bharat";
    }
    if (
      /\bamrit[h]?[\s_-]*bhar(?:at|a|t)\b/i.test(text) ||
      ["AB", "AMRIT_BHARAT"].includes(normType) ||
      (hasFrontLoco && hasRearLoco)
    ) {
      return "push-pull";
    }
    return "standard";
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

  function normalizeRailRadar(payload, number, stationCode = "", meta = null) {
    const data = (payload && payload.data && typeof payload.data === "object") ? payload.data : (payload || {});
    const formation = selectFormation(data, stationCode);
    const coaches = [];
    let hasFrontLoco = false;
    let hasRearLoco = false;
    formation.forEach((entry) => {
      const code = String(entry?.code || "").trim().toUpperCase();
      if (!code) return;
      const kind = kindFor(entry);
      if (kind === "loco" || code === "ENG") {
        if (coaches.length === 0) hasFrontLoco = true;
        else hasRearLoco = true;
        return;
      }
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

    const trainName = String(data.trainName || meta?.trainName || meta?.train_name || "");
    const trainType = String(data.trainType || data.type || data.category || meta?.trainType || meta?.train_type || "");
    const rakeProfile = detectRakeProfile(
      { trainName, trainType, rakeType: data.rakeType },
      { hasFrontLoco, hasRearLoco }
    );

    const aeroEnds = rakeProfile === "vande-bharat" && coaches.length >= 2;
    const frontLoco = aeroEnds ? false : (rakeProfile === "push-pull" ? true : hasFrontLoco);
    const rearLoco = aeroEnds ? false : (rakeProfile === "push-pull" ? true : hasRearLoco);

    const classes = [...new Set(coaches.map((c) => c.classType).filter((c) => c && !["LOCO", "EOG", "SLRD", "VP"].includes(c)))];
    return {
      train_number: String(data.trainNumber || number || ""),
      train_name: trainName,
      train_type: trainType,
      rake_profile: rakeProfile,
      coaches,
      coach_count: coaches.length,
      classes,
      front_loco: frontLoco,
      rear_loco: rearLoco,
      aero_ends: aeroEnds,
      locomotive: (frontLoco || rearLoco)
        ? { model: "", number: "", pushPull: frontLoco && rearLoco }
        : null,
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

  async function load(number, stationCode = "", fetchImpl, meta = null) {
    const n = String(number || "").replace(/\D/g, "");
    if (!/^\d{5}$/.test(n)) throw new Error("Enter a valid 5-digit train number.");
    if (!cache.has(n)) {
      const req = fetchRailRadarCoaches(n, fetchImpl);
      cache.set(n, req);
      req.catch(() => cache.delete(n));
    }
    const payload = await cache.get(n);
    return normalizeRailRadar(payload, n, stationCode, meta);
  }

  const PANTOGRAPH_SVG = '<span class="coach-pantograph" aria-hidden="true"><svg viewBox="0 0 24 12"><path d="M12 11 L4 3 L9 3 L12 7 L15 3 L20 3 L12 11" fill="none" stroke="currentColor" stroke-width="1.6"/></svg></span>';

  function locoUnitHtml(side, pushPull) {
    const isRear = side === "rear";
    const sub = pushPull ? (isRear ? "Push Loco" : "Lead Loco") : "Locomotive";
    const label = isRear ? "Rear Push Locomotive" : (pushPull ? "Lead Locomotive" : "Locomotive");
    const lamps = isRear
      ? '<span class="coach-taillights" aria-hidden="true"><i></i><i></i></span>'
      : '<span class="coach-headlights" aria-hidden="true"><i></i><i></i></span>';
    return `<div class="coach-unit loco${isRear ? " loco-rear" : " loco-front"}" aria-label="${esc(label)}">
      ${PANTOGRAPH_SVG}
      <span class="coach-windows"><i></i></span>
      <strong>LOCO</strong><small>${esc(sub)}</small>
      ${lamps}
    </div>`;
  }

  function render(host, data, highlightCoach = null) {
    const old = host.querySelector(".coach-strip");
    if (old) old.remove();
    const card = document.createElement("section");
    card.className = "coach-strip coach-position-card";
    if (data.rake_profile && data.rake_profile !== "standard") {
      card.dataset.rakeProfile = data.rake_profile;
    }
    card.setAttribute("aria-label", `Coach position for ${data.train_number}`);

    const legend = Object.entries(KIND_LABELS)
      .filter(([k]) => ["ac1", "ac2", "ac3", "chair", "sleeper", "general", "pantry"].includes(k))
      .map(([k, label]) => `<span><i style="--legend:${({ ac1: "#3b82f6", ac2: "#10b981", ac3: "#6366f1", chair: "#a855f7", sleeper: "#f59e0b", general: "#94a3b8", pantry: "#ef4444" })[k]}"></i>${label}</span>`)
      .join("");

    const isDualLoco = Boolean(data.front_loco && data.rear_loco);
    const isAero = Boolean(data.aero_ends);
    const frontLabel = isAero
      ? "🚄 FRONT / DRIVING CAB"
      : (isDualLoco ? "🚂 FRONT / LEAD LOCO" : "🚂 FRONT / ENGINE");
    const rearLabel = isAero
      ? "REAR / DRIVING CAB 🚄"
      : (data.rear_loco ? "REAR / PUSH LOCO 🚂" : "REAR / GUARD 🚃");
    const rearDotClass = (isAero || data.rear_loco) ? "coach-dot rear is-powered" : "coach-dot rear";
    const rakeHint = isAero
      ? " · Trainset cabs at both ends"
      : (isDualLoco ? " · Dual-loco push-pull" : "");

    card.innerHTML = `
      <div class="coach-strip-top">
        <span class="coach-dir front"><i class="coach-dot"></i>${frontLabel}</span>
        <span class="coach-lamps" aria-hidden="true"><i></i><i></i><i></i></span>
        <span class="coach-dir rear">${rearLabel}<i class="${rearDotClass}"></i></span>
      </div>
      <div class="coach-strip-scroll">
        <div class="coach-strip-train"></div>
      </div>
      <div class="coach-strip-detail" aria-live="polite"><strong>Select a coach</strong><span>Tap any coach to see its position and class.${data.formation_station ? ` Formation as marshalled from ${esc(data.formation_station)}.` : ""}</span></div>
      <div class="coach-strip-foot">
        <div class="coach-position-legend">${legend}</div>
        <div class="coach-strip-hint">← Scroll horizontally to view all ${data.coaches.length} coaches${rakeHint} →</div>
      </div>`;

    const train = card.querySelector(".coach-strip-train");
    const detail = card.querySelector(".coach-strip-detail");
    let selectedPos = null;

    const units = [];
    if (data.front_loco) {
      units.push(locoUnitHtml("front", isDualLoco));
    }
    data.coaches.forEach((c, i) => {
      const isAeroFront = isAero && i === 0;
      const isAeroRear = isAero && i === data.coaches.length - 1;
      const isGuard = !data.rear_loco && !isAero && i === data.coaches.length - 1 && ["SLRD", "SLR", "VP", "GUARD"].includes(c.code);
      const classes = ["coach-unit"];
      if (isGuard) classes.push("guard");
      if (isAeroFront) classes.push("aero-front");
      if (isAeroRear) classes.push("aero-rear");
      if (selectedPos === c.position) classes.push("is-selected");

      const aeroMarkup = isAeroFront
        ? '<span class="coach-aero-glass" aria-hidden="true"></span><span class="coach-headlights" aria-hidden="true"><i></i><i></i></span>'
        : isAeroRear
        ? '<span class="coach-aero-glass" aria-hidden="true"></span><span class="coach-taillights" aria-hidden="true"><i></i><i></i></span>'
        : "";
      const cabAria = isAeroFront ? ", Front Driving Cab" : isAeroRear ? ", Rear Driving Cab" : "";

      units.push(`<button type="button" class="${classes.join(" ")}" data-kind="${esc(c.kind)}" data-pos="${c.position}" aria-label="Coach ${esc(c.code)}, position ${c.position}, ${esc(c.label)}${cabAria}">
        ${aeroMarkup}
        <span class="coach-windows"><i></i><i></i></span>
        <span class="coach-index">#${c.position}</span>
        <strong>${esc(c.code)}</strong><small>${esc(c.chip || c.label)}</small>
      </button>`);
    });
    if (data.rear_loco) {
      units.push(locoUnitHtml("rear", isDualLoco));
    }
    train.innerHTML = units.join("");

    const selectCoach = (pos) => {
      selectedPos = Number(pos);
      train.querySelectorAll(".coach-unit").forEach((el) => el.classList.toggle("is-selected", Number(el.dataset.pos) === selectedPos));
      const c = data.coaches.find((x) => x.position === selectedPos);
      if (!c) return;
      const cabNote = isAero
        ? (c.position === 1 ? " · Front Driving Cab" : c.position === data.coaches.length ? " · Rear Driving Cab" : "")
        : "";
      detail.innerHTML = `<strong>${esc(c.code)} · Coach ${c.position} of ${data.coaches.length}</strong><span>${esc(c.label)}${cabNote}${c.detail ? ` · ${esc(c.detail)}` : ""}</span>`;
    };

    train.querySelectorAll(".coach-unit[data-pos]").forEach((btn) => {
      btn.addEventListener("click", () => selectCoach(btn.dataset.pos));
    });

    const highlighted = highlightCoach
      ? data.coaches.find((c) => c.code === String(highlightCoach).trim().toUpperCase())
      : null;
    if (highlighted) {
      selectCoach(highlighted.position);
      train.querySelector(`.coach-unit[data-pos="${highlighted.position}"]`)?.scrollIntoView({ inline: "center", block: "nearest" });
    }

    host.append(card);
  }

  function mount(host, data, options = {}) {
    const number = String(data?.train_number || "").replace(/\D/g, "");
    if (!host || !/^\d{5}$/.test(number) || host.querySelector(".coach-strip")) return;
    const stationCode = String(data?.current_station_code || data?.current_location?.station_code || "");
    const meta = {
      trainName: String(data?.train_name || ""),
      trainType: String(data?.train_type || "")
    };
    const shell = document.createElement("section");
    shell.className = "coach-strip coach-position-card";
    shell.innerHTML = '<div class="coach-strip-empty">Loading coach sequence…</div>';
    host.append(shell);
    load(number, stationCode, undefined, meta)
      .then((result) => { shell.remove(); render(host, result, options?.highlightCoach || null); })
      .catch((error) => {
        shell.innerHTML = `<div class="coach-strip-empty"><strong>Coach position unavailable</strong><br>${esc(error.message)}<br><br>Coach data has not been guessed or substituted.</div>`;
      });
  }

  const api = { load, mount, _test: { normalizeRailRadar, selectFormation, kindFor, detectRakeProfile, RAILRADAR_BASE } };
  const root = typeof window !== "undefined" ? window : globalThis;
  root.RailCoachPosition = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();