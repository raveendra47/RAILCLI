(() => {
  "use strict";

  const DATA_BASE = new URL(
    document.querySelector('meta[name="rail-data-base"]')?.content || "data/",
    document.baseURI
  );
  const STATION_INFO_BASE = new URL(
    document.querySelector('meta[name="rail-station-info-base"]')?.content || "station-info/",
    DATA_BASE
  );
  const TRAIN_INFO_BASE = new URL(
    document.querySelector('meta[name="rail-train-info-base"]')?.content || "train-info/",
    DATA_BASE
  );

  const stationShardCache = new Map();
  const trainShardCache = new Map();
  let boardUidSeq = 0;

  const STATION_GRADES = [
    ["A+", "Greater than 200"],
    ["A",  "100–200 trains"],
    ["B",  "50–100 trains"],
    ["C",  "20–50 trains"],
    ["D",  "2–20 trains"],
    ["E",  "< 2 trains"],
    ["O",  "Zero trains"]
  ];

  // All 18 operational Indian Railways zones (incl. SCoR from 1 Jun 2026) + Konkan Railway
  const ZONE_NAMES = {
    CR:   "Central Railway",
    ER:   "Eastern Railway",
    ECR:  "East Central Railway",
    ECoR: "East Coast Railway",
    ECOR: "East Coast Railway",
    NR:   "Northern Railway",
    NCR:  "North Central Railway",
    NER:  "North Eastern Railway",
    NFR:  "Northeast Frontier Railway",
    NWR:  "North Western Railway",
    SR:   "Southern Railway",
    SCR:  "South Central Railway",
    SCoR: "South Coast Railway",
    SCOR: "South Coast Railway",
    SER:  "South Eastern Railway",
    SECR: "South East Central Railway",
    SWR:  "South Western Railway",
    WR:   "Western Railway",
    WCR:  "West Central Railway",
    MTP:  "Metro Railway, Kolkata",
    KMR:  "Metro Railway, Kolkata",
    KR:   "Konkan Railway",
    KRCL: "Konkan Railway"
  };

  // Primary state/UT language for Indian Railways nameboard top line
  // code: ISO 639-1/3 tag used to look up info.names[code]
  // label: human-readable language name
  // font: preferred web/system font stack for accurate script shaping
  // rtl: right-to-left rendering flag (Urdu / Kashmiri / etc.)
  const STATE_LANGUAGE_MAP = {
    "andhra pradesh":   { code: "te",  label: "Telugu",    font: "'Noto Sans Telugu', 'Nirmala UI', sans-serif" },
    "arunachal pradesh":{ code: "en",  label: "English",   font: "" },
    "assam":            { code: "as",  label: "Assamese",  font: "'Noto Sans Bengali', 'Nirmala UI', sans-serif" },
    "bihar":            { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "chhattisgarh":     { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "goa":              { code: "gom", label: "Konkani",   font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "gujarat":          { code: "gu",  label: "Gujarati",  font: "'Noto Sans Gujarati', 'Nirmala UI', sans-serif" },
    "haryana":          { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "himachal pradesh": { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "jharkhand":        { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "karnataka":        { code: "kn",  label: "Kannada",   font: "'Noto Sans Kannada', 'Nirmala UI', sans-serif" },
    "kerala":           { code: "ml",  label: "Malayalam", font: "'Noto Sans Malayalam', 'Nirmala UI', sans-serif" },
    "madhya pradesh":   { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "maharashtra":      { code: "mr",  label: "Marathi",   font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "manipur":          { code: "mni", label: "Manipuri",  font: "'Noto Sans Meetei Mayek', 'Nirmala UI', sans-serif" },
    "meghalaya":        { code: "en",  label: "English",   font: "" },
    "mizoram":          { code: "lus", label: "Mizo",      font: "'Instrument Sans', 'Inter', system-ui, sans-serif" },
    "nagaland":         { code: "en",  label: "English",   font: "" },
    "odisha":           { code: "or",  label: "Odia",      font: "'Noto Sans Oriya', 'Nirmala UI', sans-serif" },
    "orissa":           { code: "or",  label: "Odia",      font: "'Noto Sans Oriya', 'Nirmala UI', sans-serif" },
    "punjab":           { code: "pa",  label: "Punjabi",   font: "'Noto Sans Gurmukhi', 'Nirmala UI', sans-serif" },
    "rajasthan":        { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "sikkim":           { code: "ne",  label: "Nepali",    font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "tamil nadu":       { code: "ta",  label: "Tamil",     font: "'Noto Sans Tamil', 'Nirmala UI', sans-serif" },
    "telangana":        { code: "te",  label: "Telugu",    font: "'Noto Sans Telugu', 'Nirmala UI', sans-serif" },
    "tripura":          { code: "bn",  label: "Bengali",   font: "'Noto Sans Bengali', 'Nirmala UI', sans-serif" },
    "uttar pradesh":    { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "uttarakhand":      { code: "hi",  label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "west bengal":      { code: "bn",  label: "Bengali",   font: "'Noto Sans Bengali', 'Nirmala UI', sans-serif" },

    // Union Territories
    "andaman and nicobar islands":            { code: "hi", label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "chandigarh":                             { code: "en", label: "English",   font: "" },
    "dadra and nagar haveli and daman and diu": { code: "gu", label: "Gujarati", font: "'Noto Sans Gujarati', 'Nirmala UI', sans-serif" },
    "delhi":                                  { code: "hi", label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "nct of delhi":                           { code: "hi", label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "new delhi":                              { code: "hi", label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "jammu and kashmir":                      { code: "ur", label: "Urdu",      font: "'Noto Nastaliq Urdu', 'Nirmala UI', sans-serif", rtl: true },
    "ladakh":                                 { code: "hi", label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    "lakshadweep":                            { code: "ml", label: "Malayalam", font: "'Noto Sans Malayalam', 'Nirmala UI', sans-serif" },
    "puducherry":                             { code: "ta", label: "Tamil",     font: "'Noto Sans Tamil', 'Nirmala UI', sans-serif" },
    "pondicherry":                            { code: "ta", label: "Tamil",     font: "'Noto Sans Tamil', 'Nirmala UI', sans-serif" }
  };

  const LANG_META_BY_CODE = {
    hi:  { label: "Hindi",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    te:  { label: "Telugu",    font: "'Noto Sans Telugu', 'Nirmala UI', sans-serif" },
    ta:  { label: "Tamil",     font: "'Noto Sans Tamil', 'Nirmala UI', sans-serif" },
    kn:  { label: "Kannada",   font: "'Noto Sans Kannada', 'Nirmala UI', sans-serif" },
    ml:  { label: "Malayalam", font: "'Noto Sans Malayalam', 'Nirmala UI', sans-serif" },
    bn:  { label: "Bengali",   font: "'Noto Sans Bengali', 'Nirmala UI', sans-serif" },
    as:  { label: "Assamese",  font: "'Noto Sans Bengali', 'Nirmala UI', sans-serif" },
    or:  { label: "Odia",      font: "'Noto Sans Oriya', 'Nirmala UI', sans-serif" },
    gu:  { label: "Gujarati",  font: "'Noto Sans Gujarati', 'Nirmala UI', sans-serif" },
    pa:  { label: "Punjabi",   font: "'Noto Sans Gurmukhi', 'Nirmala UI', sans-serif" },
    mr:  { label: "Marathi",   font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    gom: { label: "Konkani",   font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    kok: { label: "Konkani",   font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    ne:  { label: "Nepali",    font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    mni: { label: "Manipuri",  font: "'Noto Sans Meetei Mayek', 'Nirmala UI', sans-serif" },
    lus: { label: "Mizo",      font: "'Instrument Sans', 'Inter', system-ui, sans-serif" },
    ur:  { label: "Urdu",      font: "'Noto Nastaliq Urdu', 'Nirmala UI', sans-serif", rtl: true },
    ks:  { label: "Kashmiri",  font: "'Noto Nastaliq Urdu', 'Nirmala UI', sans-serif", rtl: true },
    doi: { label: "Dogri",     font: "'Noto Sans Devanagari', 'Nirmala UI', sans-serif" },
    en:  { label: "English",   font: "'Instrument Sans', 'Inter', system-ui, sans-serif" }
  };

  function esc(value) {
    return String(value ?? "").replace(/[&<>'"]/g, (c) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      "'": "&#39;",
      '"': "&quot;"
    }[c]));
  }

  function normText(value) {
    return String(value ?? "")
      .normalize("NFC")
      .replace(/\s+/g, " ")
      .trim();
  }

  function normKey(value) {
    return normText(value).toLowerCase().replace(/&/g, "and").replace(/[.,()-]/g, " ").replace(/\s+/g, " ").trim();
  }

  function isRtlText(text) {
    return /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/.test(String(text || ""));
  }

  function formatZone(rawZone) {
    const raw = normText(rawZone);
    if (!raw) return "—";
    const upper = raw.toUpperCase();
    if (ZONE_NAMES[upper]) return `${ZONE_NAMES[upper]} (${upper})`;
    // Try matching known zone full names to append abbreviation once
    for (const [code, full] of Object.entries(ZONE_NAMES)) {
      if (code.length <= 4 && code !== "ECOR" && code !== "SCOR" && full.toLowerCase() === raw.toLowerCase()) {
        return `${full} (${code})`;
      }
    }
    return raw;
  }

  function resolveStateLanguage(stateName, districtName, overrideCode = "") {
    if (overrideCode) {
      const code = String(overrideCode).toLowerCase();
      const meta = LANG_META_BY_CODE[code];
      if (meta) return { code, ...meta };
    }
    const sKey = normKey(stateName);
    const dKey = normKey(districtName);

    // Puducherry enclaves use Telugu (Yanam) or Malayalam (Mahe)
    if (sKey === "puducherry" || sKey === "pondicherry") {
      if (dKey.includes("yanam")) return { code: "te", ...LANG_META_BY_CODE.te };
      if (dKey.includes("mahe") || dKey.includes("mahé")) return { code: "ml", ...LANG_META_BY_CODE.ml };
      return { code: "ta", ...LANG_META_BY_CODE.ta };
    }

    return STATE_LANGUAGE_MAP[sKey] || { code: "hi", ...LANG_META_BY_CODE.hi };
  }

  /**
   * Builds deduplicated nameboard lines following Indian Railways signage order:
   *  - Non-Hindi states: [Regional, Hindi, English]
   *  - Hindi states (or identical regional spelling): [Hindi, English]
   */
  function resolveBoardLines({ code, name, info, station }) {
    const englishLabel = `${name} (${code})`;
    const state = normText(info.state || station.state);
    const district = normText(info.district || station.district);
    const namesBag = info.names && typeof info.names === "object" ? info.names : {};

    const langSpec = resolveStateLanguage(state, district, info.local_lang || info.lang_code || "");
    const hindiText = normText(info.name_hi || namesBag.hi || station.name_hi);

    // Regional lookup: explicit field -> names[stateLangCode] -> station.name_local
    let regionalText = "";
    if (langSpec.code !== "hi" && langSpec.code !== "en") {
      regionalText = normText(
        info.name_local ||
        info.local_name ||
        namesBag[langSpec.code] ||
        (langSpec.code === "gom" ? namesBag.kok : "") ||
        station.name_local
      );
    }

    // Strict deduplication: drop regional if Hindi is the state language,
    // or if normalized regional text equals Hindi or English
    const seen = new Set([normKey(name), normKey(englishLabel)]);
    const lines = [];
    const expectedLangs = [];

    if (langSpec.code !== "hi" && langSpec.code !== "en") {
      expectedLangs.push(langSpec.label);
      const rKey = normKey(regionalText);
      if (regionalText && rKey && !seen.has(rKey) && rKey !== normKey(hindiText)) {
        seen.add(rKey);
        lines.push({
          role: "regional",
          text: regionalText,
          langLabel: langSpec.label,
          font: langSpec.font || "'Instrument Sans', 'Inter', system-ui, sans-serif",
          rtl: Boolean(langSpec.rtl || isRtlText(regionalText))
        });
      }
    }

    expectedLangs.push("Hindi");
    const hKey = normKey(hindiText);
    if (hindiText && hKey && !seen.has(hKey)) {
      seen.add(hKey);
      lines.push({
        role: "hindi",
        text: hindiText,
        langLabel: "Hindi",
        font: LANG_META_BY_CODE.hi.font,
        rtl: false
      });
    }

    expectedLangs.push("English");
    lines.push({
      role: "english",
      text: englishLabel,
      langLabel: "English",
      font: "'Instrument Sans', 'Inter', system-ui, sans-serif",
      rtl: false
    });

    return {
      lines,
      expectedLangs,
      missingScripts: expectedLangs.filter(
        (lang) => !lines.some((line) => line.langLabel === lang)
      ),
      stateLang: langSpec
    };
  }

  function fitFont(text, baseSize, maxChars, minSize = 14) {
    const len = String(text || "").length;
    if (len <= maxChars) return baseSize;
    return Math.max(minSize, Math.round((baseSize * maxChars) / len));
  }

  function stationBoardSvg({ code, name, lines, districtLine }) {
    const uid = `rsb-${String(code || "STN").replace(/[^A-Z0-9]/gi, "")}-${++boardUidSeq}`;
    const hasDistrict = Boolean(districtLine);
    const totalRows = lines.length;

    // Expand yellow board smoothly when 3 language lines + district are shown
    const boardTop = 34;
    const boardHeight = totalRows >= 3 ? (hasDistrict ? 214 : 186) : (hasDistrict ? 176 : 150);
    const boardBottom = boardTop + boardHeight;
    const viewHeight = Math.max(310, boardBottom + 94);
    const pillarHeight = viewHeight - 44;

    const stripes = [];
    for (let y = 66; y < pillarHeight; y += 60) {
      const h = Math.min(27, pillarHeight - y + 18);
      if (h < 10) break;
      stripes.push(
        `<rect x="26" y="${y}" width="32" height="${h}" fill="url(#${uid}-blk)"/>`,
        `<rect x="582" y="${y}" width="32" height="${h}" fill="url(#${uid}-blk)"/>`
      );
    }

    // Balanced vertical positioning inside yellow concrete face
    const contentTop = boardTop + 26;
    const contentBottom = hasDistrict ? boardBottom - 54 : boardBottom - 24;
    const span = Math.max(40, contentBottom - contentTop);

    const textEls = lines.map((line, idx) => {
      const y = totalRows === 1
        ? (contentTop + contentBottom) / 2 + 8
        : contentTop + (span * (idx + 0.5)) / totalRows + (line.role === "english" ? 8 : 6);
      const isEng = line.role === "english";
      const isHin = line.role === "hindi";
      const size = isEng
        ? fitFont(line.text, totalRows >= 3 ? 29 : 33, 23, 16)
        : isHin
        ? fitFont(line.text, 27, 22, 16)
        : fitFont(line.text, 27, 22, 15);
      const weight = isEng ? 700 : 600;
      const dirAttr = line.rtl ? ` direction="rtl" unicode-bidi="bidi-override"` : "";
      return `<text x="320" y="${y.toFixed(1)}" text-anchor="middle" font-family="${esc(line.font)}" font-weight="${weight}" font-size="${size}" fill="#101113"${dirAttr}>${esc(line.text)}</text>`;
    }).join("");

    const districtY = boardBottom - 26;
    const districtFont = fitFont(districtLine, 15.5, 42, 12);

    return `<svg class="rsb-svg" viewBox="0 0 640 ${viewHeight}" role="img" aria-label="${esc(name)} (${esc(code)}) railway station name board">
      <defs>
        <linearGradient id="${uid}-board" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#FFD426"/>
          <stop offset="55%" stop-color="#FBC000"/>
          <stop offset="100%" stop-color="#EAA900"/>
        </linearGradient>
        <linearGradient id="${uid}-pillar" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stop-color="#FFDA47"/>
          <stop offset="32%" stop-color="#F8BC00"/>
          <stop offset="80%" stop-color="#DF9E00"/>
          <stop offset="100%" stop-color="#BD8200"/>
        </linearGradient>
        <linearGradient id="${uid}-blk" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0%" stop-color="#35373B"/>
          <stop offset="40%" stop-color="#1D1F22"/>
          <stop offset="100%" stop-color="#111214"/>
        </linearGradient>
        <filter id="${uid}-shadow" x="-3%" y="-4%" width="106%" height="114%">
          <feDropShadow dx="0" dy="3" stdDeviation="3" flood-color="#000" flood-opacity="0.18"/>
        </filter>
      </defs>

      <g filter="url(#${uid}-shadow)">
        <polygon points="22,19 42,11 62,19" fill="#F2E6C2"/>
        <rect x="20" y="19" width="44" height="6" rx="1" fill="#E6A800"/>
        <rect x="23" y="25" width="38" height="5" fill="#C98F00"/>
        <rect x="26" y="30" width="32" height="${pillarHeight}" fill="url(#${uid}-pillar)"/>

        <polygon points="578,19 598,11 618,19" fill="#F2E6C2"/>
        <rect x="576" y="19" width="44" height="6" rx="1" fill="#E6A800"/>
        <rect x="579" y="25" width="38" height="5" fill="#C98F00"/>
        <rect x="582" y="30" width="32" height="${pillarHeight}" fill="url(#${uid}-pillar)"/>

        ${stripes.join("")}

        <rect x="58" y="${boardTop}" width="524" height="${boardHeight}" fill="url(#${uid}-board)"/>
        <rect x="58" y="${boardTop}" width="524" height="7" fill="#E5A200" opacity="0.72"/>
        <line x1="58" y1="${boardTop + 0.5}" x2="582" y2="${boardTop + 0.5}" stroke="#FFE678" stroke-width="1.5"/>
        <rect x="58" y="${boardBottom - 7}" width="524" height="7" fill="#BA8000" opacity="0.72"/>
        <rect x="64" y="${boardTop + 9}" width="512" height="${boardHeight - 18}" fill="none" stroke="#C98F00" stroke-opacity="0.3" stroke-width="1"/>
      </g>

      ${textEls}
      ${hasDistrict
        ? `<text x="320" y="${districtY}" text-anchor="middle" font-family="'Instrument Sans', 'Inter', system-ui, sans-serif" font-weight="500" font-size="${districtFont}" fill="#1A1B1E">${esc(districtLine)}</text>`
        : ""
      }
    </svg>`;
  }

  const MEDAL_SVG = `<svg class="rsb-medal" viewBox="0 0 36 42" fill="none" aria-hidden="true">
    <path d="M12 24L7 40l6.5-3.2L17 41l2-14" fill="#D93B3B"/>
    <path d="M24 24l5 16-6.5-3.2L19 41l-2-14" fill="#C42E2E"/>
    <circle cx="18" cy="15" r="12.5" fill="#1976D2" stroke="#64B5F6" stroke-width="2"/>
    <path d="M18 8l2.1 4.4 4.8.6-3.5 3.3.9 4.7-4.3-2.3-4.3 2.3.9-4.7-3.5-3.3 4.8-.6L18 8z" fill="#FFD54F"/>
  </svg>`;

  async function fetchJsonSafe(url) {
    try {
      const res = await fetch(url, { headers: { Accept: "application/json" } });
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  async function loadStationInfo(rawCode) {
    const code = String(rawCode || "").trim().toUpperCase();
    if (!code) return null;

    const fromShard = (d) => d?.[code] || d?.stations?.[code] || (d?.code === code ? d : null);

    // 1. Generated layout: 2-char shards (data/station-info/SC.json, ND.json, TN.json).
    //    A per-station file is only accepted when it actually describes this station;
    //    for 2-letter codes the shard file shares the code's name (SC.json).
    const shardName = code.slice(0, 2);
    if (!stationShardCache.has(shardName)) {
      stationShardCache.set(shardName, (async () => {
        const shard = await fetchJsonSafe(new URL(`${encodeURIComponent(shardName)}.json`, STATION_INFO_BASE));
        if (shard) return shard;
        const direct = await fetchJsonSafe(new URL(`${encodeURIComponent(code)}.json`, STATION_INFO_BASE));
        return direct?.code === code ? direct : {};
      })());
    }
    const hit = fromShard(await stationShardCache.get(shardName));
    if (hit) return hit;

    // 2. Legacy fallback: first-letter shard (data/station-info/k.json)
    const letter = code[0].toLowerCase().replace(/[^a-z0-9]/, "_");
    if (letter !== shardName) {
      if (!stationShardCache.has(letter)) {
        stationShardCache.set(
          letter,
          fetchJsonSafe(new URL(`${letter}.json`, STATION_INFO_BASE)).then((d) => d || {})
        );
      }
      return fromShard(await stationShardCache.get(letter));
    }
    return null;
  }

  async function loadTrainInfo(rawNumber) {
    const num = String(rawNumber || "").trim();
    if (!/^\d{5}$/.test(num)) return null;

    // 1. Load 2-digit prefix shard first (data/train-info/12.json -> shard[num])
    //    so standard builds don't emit a 404 for absent per-train files.
    const prefix = num.slice(0, 2);
    if (!trainShardCache.has(prefix)) {
      trainShardCache.set(
        prefix,
        fetchJsonSafe(new URL(`${prefix}.json`, TRAIN_INFO_BASE)).then((d) => d || {})
      );
    }
    const shard = await trainShardCache.get(prefix);
    const hit = shard?.[num] || shard?.trains?.[num];
    if (hit) return hit;

    // 2. Fallback to per-train file if a deployment publishes individual files.
    return fetchJsonSafe(new URL(`${num}.json`, TRAIN_INFO_BASE));
  }

  function renderNearbyByGrade(nearbyByGrade, onSelectStation) {
    if (!nearbyByGrade || typeof nearbyByGrade !== "object") return "";
    const grades = ["A+", "A", "B", "C", "D", "E"].filter(
      (g) => Array.isArray(nearbyByGrade[g]) && nearbyByGrade[g].length
    );
    if (!grades.length) return "";

    const panels = grades.map((g, gi) => {
      const items = nearbyByGrade[g].slice(0, 5);
      const cards = [];
      for (let i = 0; i < 5; i++) {
        const st = items[i];
        if (!st) {
          cards.push(`<div class="rsb-step-card is-empty"><span class="rsb-step-num">${i + 1}</span><span>—</span></div>`);
          continue;
        }
        const stCode = st.code || st[0] || "";
        const stName = st.name || st[1] || stCode;
        const stDist = st.dist_km ?? st.distance_km ?? st.km ?? st[4] ?? "";
        const place = [st.district || st[2], st.state || st[3]].filter(Boolean).join(" · ");
        cards.push(`<button type="button" class="rsb-step-card" data-rsb-station="${esc(stCode)}">
          <span class="rsb-step-num">${i + 1}</span>
          <strong>${esc(stName)} (${esc(stCode)})</strong>
          ${place ? `<small>${esc(place)}</small>` : ""}
          ${stDist !== "" ? `<span class="rsb-step-dist">${esc(stDist)} km</span>` : ""}
        </button>`);
      }
      return `<div class="rsb-nearby-panel${gi === 0 ? " is-active" : ""}" data-rsb-panel="${esc(g)}">${cards.join("")}</div>`;
    }).join("");

    const tabs = grades.map((g, gi) =>
      `<button type="button" class="chip-btn${gi === 0 ? " is-active" : ""}" data-rsb-grade-tab="${esc(g)}">Grade ${esc(g)}</button>`
    ).join("");

    return `<div class="rsb-subcard">
      <div class="rsb-subcard-head">
        <h4>Nearest Top 5 Stations by Grade</h4>
        <div class="rsb-grade-tabs" role="tablist">${tabs}</div>
      </div>
      ${panels}
    </div>`;
  }

  function renderDistrictTop(list, district) {
    if (!Array.isArray(list) || !list.length) return "";
    const rows = list.slice(0, 10).map((st, idx) => {
      const code = st.code || st[0] || "";
      const name = st.name || st[1] || code;
      const grade = String(st.grade || st[2] || "—").toUpperCase();
      const dist = st.dist_km ?? st.distance_km ?? st[3] ?? null;
      return `<tr>
        <td>${idx + 1}</td>
        <td><button type="button" class="rsb-link-btn" data-rsb-station="${esc(code)}">${esc(name)} <span>(${esc(code)})</span></button></td>
        <td><span class="rsb-grade-pill is-grade-${esc(grade.toLowerCase().replace("+", "plus"))}">${esc(grade)}</span></td>
        <td style="text-align:right">${dist !== null && dist !== "" ? `${esc(dist)} km` : "—"}</td>
      </tr>`;
    }).join("");

    return `<div class="rsb-subcard">
      <h4>Top 10 Stations in ${esc(district || "District")}</h4>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>#</th><th>Station</th><th>Grade</th><th style="text-align:right">Distance</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>`;
  }

  function renderHourlyBars(hourly) {
    if (!Array.isArray(hourly) || hourly.length !== 24) return "";
    const max = Math.max(1, ...hourly.map((n) => Number(n) || 0));
    const bars = hourly.map((val, hr) => {
      const count = Number(val) || 0;
      const pct = Math.round((count / max) * 100);
      return `<div class="rsb-hour-col" title="${String(hr).padStart(2, "0")}:00 — ${count} train${count === 1 ? "" : "s"}">
        <i style="height:${pct}%"></i>
        <span>${hr % 6 === 0 ? String(hr).padStart(2, "0") : ""}</span>
      </div>`;
    }).join("");

    return `<div class="rsb-subcard">
      <h4>24-Hour Halting Pulse</h4>
      <div class="rsb-hour-chart" role="img" aria-label="Hourly train halts">${bars}</div>
    </div>`;
  }

  function renderStationInfo(mount, { station = {}, info = {}, onSelectStation } = {}) {
    if (!mount) return;

    const code = normText(info.code || station.code).toUpperCase();
    const name = normText(info.name || station.name || code);
    const titleName = name.replace(/\s+station$/i, "");
    const district = normText(info.district || station.district);
    const state = normText(info.state || station.state);
    const zone = formatZone(info.zone || station.zone);
    const division = normText(info.division || station.division);
    const grade = normText(info.grade || "O").toUpperCase();
    const platforms = info.platforms ?? station.platforms ?? null;
    const weeklyTrains = info.weekly_unique_trains ?? info.weekly_ld_trains ?? null;

    const districtCore = district && state ? `${district} (${state})` : district || state || "";
    const districtLine = districtCore ? `District: ${districtCore}` : "";

    const { lines, expectedLangs, missingScripts } = resolveBoardLines({ code, name, info, station });
    const gradeClass = `is-grade-${grade.toLowerCase().replace("+", "plus")}`;
    const rubricId = `rsb-rubric-${code.replace(/[^A-Z0-9]/gi, "")}`;

    const gradeRows = STATION_GRADES.map(([g, label]) => {
      const active = g === grade;
      return `<li class="rsb-grade-row${active ? " is-active" : ""}">
        <span class="rsb-grade-code">${esc(g)}</span>
        <span class="rsb-grade-desc">${esc(label)}${active ? " <em>· Current</em>" : ""}</span>
      </li>`;
    }).join("");

    const nearbyHtml = renderNearbyByGrade(info.nearest_by_grade || info.nearby_by_grade || info.nearby, onSelectStation);
    const districtHtml = renderDistrictTop(info.district_top || info.top_in_district, district);
    const hourlyData = Array.isArray(info.hourly) ? info.hourly
      : (Array.isArray(info.arr_h) ? info.arr_h.map((v, i) => (Number(v) || 0) + (Number(info.dep_h?.[i]) || 0)) : null);
    const hourlyHtml = renderHourlyBars(hourlyData);

    mount.innerHTML = `<section class="rsb-wrap" aria-label="${esc(name)} station overview">
      <h2 class="rsb-heading">${esc(name)} (${esc(code)}) Railway Station</h2>

      <div class="rsb-grid">
        <div class="rsb-board-stage">
          ${stationBoardSvg({ code, name, lines, districtLine })}
          ${missingScripts.length
            ? `<p class="rsb-script-hint">Board languages for ${esc(state || "this station")}: ${esc(expectedLangs.join(" · "))} <span>(add ${esc(missingScripts.join(", "))} spelling in JSON to display on board)</span></p>`
            : ""
          }
        </div>

        <div class="rsb-side">
          <div class="rsb-card rsb-identity">
            <div class="rsb-identity-head">
              <div>
                <h3>${esc(titleName)} Station</h3>
                <p class="rsb-grade-line">
                  Station Grade :
                  <span class="rsb-grade-pill ${esc(gradeClass)}">${esc(grade)}</span>
                </p>
                ${Number(info.total || 0) === 0 ? `<p class="rsb-zero-note">No trains indexed in the local timetable for this station.</p>` : ""}
              </div>
              <button type="button" class="rsb-help-btn" aria-controls="${esc(rubricId)}" title="Highlight station grade rubric">?</button>
            </div>
            <dl class="rsb-kv">
              <dt>Station code</dt><dd>${esc(code)}</dd>
              <dt>Zone</dt><dd>${esc(zone)}</dd>
              ${division ? `<dt>Division</dt><dd>${esc(division)}</dd>` : ""}
              ${state ? `<dt>State</dt><dd>${esc(state)}</dd>` : ""}
              ${district ? `<dt>District</dt><dd>${esc(district)}</dd>` : ""}
              <dt>Board languages</dt><dd>${esc(expectedLangs.join(" · "))}</dd>
              ${platforms !== null ? `<dt>Platforms</dt><dd>${esc(platforms)}</dd>` : ""}
              ${weeklyTrains !== null ? `<dt>Weekly trains</dt><dd>${esc(weeklyTrains)}</dd>` : ""}
              ${info.total !== null && info.total !== undefined ? `<dt>Trains indexed</dt><dd>${esc(info.total)}</dd>` : ""}
            </dl>
          </div>

          <div class="rsb-card rsb-rubric" id="${esc(rubricId)}">
            <div class="rsb-rubric-head">
              ${MEDAL_SVG}
              <div>
                <h4>Grades of Stations</h4>
                <p>Based on unique long distance trains in a week</p>
              </div>
            </div>
            <ul class="rsb-grade-list">${gradeRows}</ul>
          </div>
        </div>
      </div>

      <div class="rsb-caption">
        <h3>${esc(titleName)} Station | ${esc(code)} | Grade ${esc(grade)} Station</h3>
        ${districtCore
          ? `<p>${esc(titleName)} station serves in District: <strong>${esc(districtCore)}</strong></p>`
          : ""
        }
      </div>

      ${nearbyHtml || districtHtml || hourlyHtml
        ? `<div class="rsb-insights-stack">${nearbyHtml}${districtHtml}${hourlyHtml}</div>`
        : ""
      }
    </section>`;

    const helpBtn = mount.querySelector(".rsb-help-btn");
    const rubric = mount.querySelector(".rsb-rubric");
    helpBtn?.addEventListener("click", () => {
      if (!rubric) return;
      rubric.classList.remove("is-pulse");
      void rubric.offsetWidth;
      rubric.classList.add("is-pulse");
      rubric.scrollIntoView({ behavior: "smooth", block: "nearest" });
    });

    mount.querySelectorAll("[data-rsb-grade-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const g = btn.dataset.rsbGradeTab;
        mount.querySelectorAll("[data-rsb-grade-tab]").forEach((b) => b.classList.toggle("is-active", b === btn));
        mount.querySelectorAll("[data-rsb-panel]").forEach((p) => p.classList.toggle("is-active", p.dataset.rsbPanel === g));
      });
    });

    mount.querySelectorAll("[data-rsb-station]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.dataset.rsbStation;
        if (target && typeof onSelectStation === "function") onSelectStation(target);
      });
    });
  }

  function renderTrainInfo(mount, { train = {}, info = {}, onSelectStation, onOpenLive, onOpenFare } = {}) {
    if (!mount) return;
    const num = normText(train.train_number || info.train_number || "");
    const name = normText(train.train_name || info.train_name || num);
    const route = Array.isArray(train.route) ? train.route : [];
    const origin = route[0]?.station_code || "";
    const dest = route.at(-1)?.station_code || "";
    const zone = info.zone ? formatZone(info.zone) : "";

    const normTime = (v) => String(v || "").replace(/\s+/g, " ").trim();
    const isHalt = (stop, idx) => {
      if (idx === 0 || idx === route.length - 1) return true;
      const arr = normTime(stop.arrival);
      const dep = normTime(stop.departure);
      if (!arr || !dep || arr === "-" || dep === "-") return false;
      return arr !== dep;
    };
    const halts = route.filter(isHalt);
    const hasPassThrough = halts.length >= 2 && halts.length < route.length;
    const passCount = route.length - halts.length;
    let showAllStops = !hasPassThrough;

    const rowsFor = (list) => list.map((stop) => `<tr>
      <td><button type="button" class="rsb-link-btn" data-ti-station="${esc(stop.station_code)}">${esc(stop.station_code)}</button></td>
      <td>${esc(stop.station_name || "")}</td>
      <td>${esc(stop.arrival || "—")}</td>
      <td>${esc(stop.departure || "—")}</td>
      <td style="text-align:right">${stop.distance_km != null ? `${esc(stop.distance_km)} km` : "—"}</td>
    </tr>`).join("");

    mount.innerHTML = `<section class="rsb-wrap">
      <div class="rsb-identity-head" style="margin-bottom:14px">
        <div>
          <h2 class="rsb-heading" style="text-align:left;margin-bottom:6px">${esc(num)} · ${esc(name)}</h2>
          <div class="meta-badges">
            ${origin && dest ? `<span class="meta-pill">${esc(origin)} → ${esc(dest)}</span>` : ""}
            ${zone ? `<span class="meta-pill">${esc(zone)}</span>` : ""}
            <span class="meta-pill">${hasPassThrough ? `${halts.length} halts · ${passCount} pass-through` : `${route.length} stops`}</span>
          </div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          ${hasPassThrough ? `<button type="button" class="chip-btn" id="ti-toggle-pass">Show pass-throughs (${passCount})</button>` : ""}
          ${onOpenLive ? `<button type="button" class="chip-btn" id="ti-open-live">Track Live</button>` : ""}
          ${onOpenFare ? `<button type="button" class="chip-btn" id="ti-open-fare">Exact Fare</button>` : ""}
        </div>
      </div>
      ${route.length
        ? `<div class="table-scroll"><table class="data-table"><thead><tr><th>Code</th><th>Station</th><th>Arr</th><th>Dep</th><th style="text-align:right">Dist</th></tr></thead><tbody id="ti-stops-body">${rowsFor(showAllStops ? route : halts)}</tbody></table></div>`
        : `<p class="rsb-grade-line">No route stops available.</p>`
      }
    </section>`;

    const bindStationButtons = () => {
      mount.querySelectorAll("[data-ti-station]").forEach((btn) => {
        btn.addEventListener("click", () => onSelectStation?.(btn.dataset.tiStation));
      });
    };
    bindStationButtons();
    const toggleBtn = mount.querySelector("#ti-toggle-pass");
    if (toggleBtn) {
      toggleBtn.addEventListener("click", () => {
        showAllStops = !showAllStops;
        const tbody = mount.querySelector("#ti-stops-body");
        if (tbody) tbody.innerHTML = rowsFor(showAllStops ? route : halts);
        toggleBtn.textContent = showAllStops ? "Halts only" : `Show pass-throughs (${passCount})`;
        bindStationButtons();
      });
    }
    mount.querySelector("#ti-open-live")?.addEventListener("click", () => onOpenLive?.(num));
    mount.querySelector("#ti-open-fare")?.addEventListener("click", () => onOpenFare?.(num, origin, dest));
  }

  window.RailInsights = {
    ZONE_NAMES,
    STATE_LANGUAGE_MAP,
    resolveStateLanguage,
    resolveBoardLines,
    loadStationInfo,
    renderStationInfo,
    loadTrainInfo,
    renderTrainInfo
  };
})();