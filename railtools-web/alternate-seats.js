(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.RailToolsAlternates = api;
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";

  // Port of src/services/alternate_seats.py (AlternateSeatFinder) to the web
  // stack: same status ranking, probe priorities, strategies and scoring,
  // driven by the availability client + static timetable shards instead of
  // the Python services.

  const METRO_CLUSTERS = [
    ["SBC", "YPR", "KJM", "SMVB", "BNC", "BAND", "YNK", "WFD"],
    ["SC", "HYB", "KCG", "LPI", "CHZ", "BMT", "FM"],
    ["MAS", "MS", "TBM", "PER", "AVD", "MSB"],
    ["NDLS", "DLI", "NZM", "ANVT", "DEC", "DEE", "GZB"],
    ["CSMT", "CSTM", "DR", "LTT", "BDTS", "MMCT", "BCT", "KYN", "TNA", "PNVL", "ADH"],
    ["HWH", "SDAH", "KOAA", "SHM", "SRC"],
    ["PUNE", "SVJR", "CCH", "LNL"],
    ["BZA", "RGM", "GNT", "TEL"],
  ];
  const METRO_LOOKUP = {};
  for (const cluster of METRO_CLUSTERS) {
    const set = new Set(cluster);
    for (const code of cluster) METRO_LOOKUP[code] = set;
  }

  const DAY_ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const NUM_RE = /(\d+)/;
  const DAY_RE = /\(Day\s*(\d+)\)/i;

  function haversineKm(lat1, lon1, lat2, lon2) {
    const r = 6371.0;
    const p1 = (lat1 * Math.PI) / 180;
    const p2 = (lat2 * Math.PI) / 180;
    const dp = ((lat2 - lat1) * Math.PI) / 180;
    const dl = ((lon2 - lon1) * Math.PI) / 180;
    const a = Math.sin(dp / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin(dl / 2) ** 2;
    return 2 * r * Math.asin(Math.min(1.0, Math.sqrt(a)));
  }

  // Returns [tier, num, poolTag]; lower = better seat. Mirrors classify_status.
  function classifyStatus(status, rawStatus = "") {
    const short = String(status || "").trim().toUpperCase();
    const raw = String(rawStatus || "").trim().toUpperCase();
    const combined = `${raw} ${short}`.trim();
    if (!short || ["\u2014", "-", "ERR", "ARP", "REGRET", "CANCELLED", "DEPARTED", "CHARTED"].includes(short)) {
      return [5, 99999, short || "NONE"];
    }
    if (combined.includes("NOT AVAILABLE") || combined.includes("REGRET") || combined.includes("NOT RUNNING")) {
      return [5, 99999, "REGRET"];
    }
    const mNum = short.match(NUM_RE) || raw.match(NUM_RE);
    const num = mNum ? parseInt(mNum[1], 10) : 0;
    if (short.startsWith("AVBL") || short.startsWith("CURR") || raw.includes("AVAILABLE") || raw.includes("CURR")) {
      return [0, -num, "AVBL"];
    }
    if (short.startsWith("RAC") || raw.includes("RAC")) return [1, num, "RAC"];
    if (raw.includes("GNWL")) return [2, num, "GNWL"];
    if (raw.includes("RLWL") || raw.includes("RLGN")) return [3, num, "RLWL"];
    if (raw.includes("PQWL")) return [4, num, "PQWL"];
    if (raw.includes("TQWL") || raw.includes("CKWL")) return [4, num, "TQWL"];
    if (raw.includes("RSWL") || raw.includes("GNRS")) return [4, num, "RSWL"];
    if (short.startsWith("WL") || raw.includes("WL")) return [4, num, "WL"];
    return [5, 99999, short.slice(0, 10)];
  }

  function cmpRank(a, b) {
    if (a[0] !== b[0]) return a[0] - b[0];
    if (a[1] !== b[1]) return a[1] - b[1];
    return String(a[2]).localeCompare(String(b[2]));
  }

  function formatPoolStatus(status, rawStatus = "") {
    const short = String(status || "").trim();
    const [tier, num, pool] = classifyStatus(short, rawStatus);
    if (tier === 0) return short;
    if (tier === 1) return num ? `RAC ${num}` : short;
    if (tier >= 2 && tier <= 4 && num) return `${pool} ${num}`;
    return short || "\u2014";
  }

  function isNeedsAlternate(status, rawStatus = "") {
    return classifyStatus(status, rawStatus)[0] >= 1;
  }

  function isMeaningfulImprovement(baseRank, altRank) {
    if (altRank[0] >= 5) return false;
    if (altRank[0] < baseRank[0]) return true;
    if (altRank[0] > baseRank[0]) return false;
    if (altRank[0] <= 1) return altRank[1] < baseRank[1];
    const drop = baseRank[1] - altRank[1];
    return drop >= 5 && drop >= Math.max(1, Math.trunc(baseRank[1] * 0.2));
  }

  function parseTimeMinutes(text) {
    if (!text || ["-", "DSTN", "SRC"].includes(String(text).trim().toUpperCase())) return null;
    const m = String(text).match(/(\d+):(\d+)\s*\(Day\s*(\d+)\)/);
    if (!m) return null;
    return (Number(m[3]) - 1) * 1440 + Number(m[1]) * 60 + Number(m[2]);
  }

  function durationString(fromMins, toMins) {
    if (fromMins === null || toMins === null) return "";
    const diff = toMins - fromMins;
    if (diff < 0) return "";
    const h = Math.floor(diff / 60);
    const m = diff % 60;
    return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
  }

  function monotonicStopDays(route) {
    const days = [];
    let prevAbs = null;
    let prevDay = 1;
    for (const stop of route || []) {
      let absMin = null;
      let explicitDay = stop.day !== undefined && stop.day !== null && String(stop.day).trim() !== "" ? Number(stop.day) : null;
      if (explicitDay !== null && Number.isNaN(explicitDay)) explicitDay = null;
      for (const fld of ["departure", "arrival"]) {
        const raw = stop[fld];
        const t = parseTimeMinutes(raw);
        if (t !== null) {
          absMin = t;
          break;
        }
        if (raw && explicitDay === null) {
          const md = String(raw).match(DAY_RE);
          if (md) explicitDay = Number(md[1]);
        }
      }
      if (absMin !== null) {
        if (prevAbs !== null && absMin < prevAbs) {
          absMin += 1440 * Math.ceil((prevAbs - absMin) / 1440);
        }
        const dayNum = Math.floor(absMin / 1440) + 1;
        prevAbs = absMin;
        prevDay = dayNum;
        days.push(dayNum);
      } else if (explicitDay !== null) {
        const d = Math.max(prevDay, explicitDay);
        prevDay = d;
        days.push(d);
      } else {
        days.push(prevDay);
      }
    }
    return days;
  }

  function isHaltingStop(route, idx) {
    if (!Array.isArray(route) || idx < 0 || idx >= route.length) return false;
    if (idx === 0 || idx === route.length - 1) return true;
    const stop = route[idx] || {};
    const arr = parseTimeMinutes(stop.arrival);
    const dep = parseTimeMinutes(stop.departure);
    if (arr === null && dep === null) return false;
    if (arr !== null && dep !== null) return dep !== arr;
    return true;
  }

  function addDays(dateStr, days) {
    const [y, m, d] = String(dateStr).split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d));
    dt.setUTCDate(dt.getUTCDate() + days);
    const yy = dt.getUTCFullYear();
    const mm = String(dt.getUTCMonth() + 1).padStart(2, "0");
    const dd = String(dt.getUTCDate()).padStart(2, "0");
    return `${yy}-${mm}-${dd}`;
  }

  function isValidDateStr(s) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(s || ""))) return false;
    const [y, m, d] = String(s).split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d));
    return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
  }

  class StationIndex {
    constructor(entries = []) {
      this._byCode = new Map();
      for (const e of entries || []) {
        const code = String(e.code || "").trim().toUpperCase();
        if (!code) continue;
        const lat = e.lat !== null && e.lat !== undefined && e.lat !== "" ? Number(e.lat) : null;
        const lon = e.lng !== null && e.lng !== undefined && e.lng !== "" ? Number(e.lng)
          : e.lon !== null && e.lon !== undefined && e.lon !== "" ? Number(e.lon) : null;
        this._byCode.set(code, {
          code,
          name: String(e.name || code).trim(),
          state: String(e.state || "").trim(),
          district: String(e.district || "").trim(),
          zone: String(e.zone || "").trim(),
          trainsPassing: Number(e.count ?? e.trains_passing ?? 0) || 0,
          lat: lat !== null && Number.isFinite(lat) ? lat : null,
          lon: lon !== null && Number.isFinite(lon) ? lon : null,
          stationType: String(e.station_type || e.stationType || "passenger").trim().toLowerCase(),
        });
      }
    }

    get(code) {
      return this._byCode.get(String(code || "").trim().toUpperCase()) || null;
    }

    traffic(code) {
      const m = this.get(code);
      return m ? m.trainsPassing : 0;
    }

    isPassenger(code) {
      const m = this.get(code);
      return !m || m.stationType === "passenger";
    }

    distanceKm(a, b) {
      const ma = this.get(a);
      const mb = this.get(b);
      if (!ma || !mb || ma.lat === null || mb.lat === null) return null;
      return haversineKm(ma.lat, ma.lon, mb.lat, mb.lon);
    }

    nearbySameStateHubs(destCode, { radiusKm = 100.0, minTraffic = 15, limit = 3 } = {}) {
      const dest = this.get(destCode);
      if (!dest) return [];
      const cluster = METRO_LOOKUP[dest.code] || new Set();
      const candidates = [];
      for (const meta of this._byCode.values()) {
        if (meta.code === dest.code || meta.stationType !== "passenger") continue;
        const inCluster = cluster.has(meta.code);
        const sameState = Boolean(dest.state && meta.state && dest.state.toLowerCase() === meta.state.toLowerCase());
        if (!inCluster && !sameState) continue;
        let dist = this.distanceKm(dest.code, meta.code);
        if (dist === null) {
          if (!inCluster) continue;
          dist = 15.0;
        }
        if (!inCluster && (dist > radiusKm || meta.trainsPassing < minTraffic)) continue;
        candidates.push([inCluster ? 0 : 1, Math.round(dist * 10) / 10, -meta.trainsPassing, meta.code]);
      }
      candidates.sort((x, y) => x[0] - y[0] || x[1] - y[1] || x[2] - y[2] || String(x[3]).localeCompare(String(y[3])));
      return candidates.slice(0, limit).map((c) => [c[3], c[1]]);
    }
  }

  function createAlternateSeatFinder({ availabilityClient, staticApi, fareCalc = null, stationIndex = null, maxWorkers = 3, probeDelay = 0 } = {}) {
    if (!availabilityClient || !staticApi) {
      throw new Error("createAlternateSeatFinder requires availabilityClient and staticApi");
    }
    const stations = stationIndex || new StationIndex([]);
    const fareEngine = fareCalc || staticApi;
    const workers = Math.max(1, Number(maxWorkers) || 3);
    const delay = Math.max(0, Number(probeDelay) || 0);

    async function estimateFare(trainNo, frm, to, clsCode, quota, journeyDateStr, liveFare = 0) {
      if (liveFare && liveFare > 0) return Math.trunc(liveFare);
      try {
        const qNorm = String(quota || "GN").toUpperCase();
        const fareQuota = qNorm === "TQ" ? "TATKAL" : qNorm === "PT" ? "PREMIUM_TATKAL" : "GN";
        const res = await fareEngine.calculateFare({
          train: trainNo, from: frm, to: to, class: clsCode,
          quota: fareQuota, date: journeyDateStr,
        });
        if (res && !res.error) return Math.round(Number(res.total) || 0);
      } catch { /* fall through */ }
      return 0;
    }

    async function selectRouteCandidates(trainNo, frm, to, journeyDateStr, { nearbyRadiusKm = 100.0 } = {}) {
      const out = { upstream: [], mid_split: [], extended_dest: [], nearby_dest: [] };
      let trainData = null;
      try {
        trainData = await staticApi.loadTrain(trainNo);
      } catch {
        return out;
      }
      if (!trainData) return out;
      const route = trainData.route || [];
      if (!route.length) return out;
      const codes = route.map((s) => String(s.station_code || "").trim().toUpperCase());
      const fIdx = codes.indexOf(frm);
      const tIdx = codes.indexOf(to);
      if (fIdx < 0 || tIdx < 0 || fIdx >= tIdx) return out;

      const days = monotonicStopDays(route);
      const fromDay = days[fIdx];
      const fromKm = Number(route[fIdx].distance_km) || 0;
      const toKm = Number(route[tIdx].distance_km) || 0;
      const baseKm = Math.max(0, toKm - fromKm);

      if (fIdx > 0) {
        const pool = [];
        for (let idx = 1; idx < fIdx; idx++) {
          const c = codes[idx];
          if (!c || c === frm || !stations.isPassenger(c) || !isHaltingStop(route, idx)) continue;
          pool.push([stations.traffic(c), idx, c]);
        }
        pool.sort((a, b) => b[0] - a[0] || b[1] - a[1]);
        const picked = [];
        for (const [, idx] of pool.slice(0, Math.max(0, 2 - 1))) picked.push(idx);
        if (!picked.includes(0) && codes[0] !== frm) picked.push(0);
        for (const [, idx] of pool) {
          if (picked.length >= 2) break;
          if (!picked.includes(idx)) picked.push(idx);
        }
        for (const idx of picked.slice(0, 2)) {
          const dayShift = fromDay - days[idx];
          out.upstream.push({
            code: codes[idx],
            probeDate: addDays(journeyDateStr, -dayShift),
            dayShift,
            extraKm: Math.max(0, fromKm - (Number(route[idx].distance_km) || 0)),
            isOrigin: idx === 0,
          });
        }
      }

      if (tIdx - fIdx >= 2) {
        const midPool = [];
        for (let idx = fIdx + 1; idx < tIdx; idx++) {
          const c = codes[idx];
          if (!c || !stations.isPassenger(c) || !isHaltingStop(route, idx)) continue;
          midPool.push([stations.traffic(c), idx, c]);
        }
        midPool.sort((a, b) => b[0] - a[0]);
        for (const [, idx, c] of midPool.slice(0, 1)) {
          out.mid_split.push({
            code: c,
            leg1Date: journeyDateStr,
            leg2Date: addDays(journeyDateStr, days[idx] - fromDay),
            extraKm: 0,
          });
        }
      }

      if (tIdx < codes.length - 1) {
        const extPool = [];
        for (let idx = tIdx + 1; idx < codes.length; idx++) {
          const c = codes[idx];
          if (!c || c === to || !stations.isPassenger(c) || !isHaltingStop(route, idx)) continue;
          const score = stations.traffic(c) + (idx === codes.length - 1 ? 500 : 0);
          extPool.push([score, idx, c]);
        }
        extPool.sort((a, b) => b[0] - a[0]);
        for (const [, idx, c] of extPool.slice(0, 1)) {
          out.extended_dest.push({
            code: c,
            probeDate: journeyDateStr,
            extraKm: Math.max(0, (Number(route[idx].distance_km) || 0) - toKm),
            isTerminus: idx === codes.length - 1,
          });
        }
      }

      const destMeta = stations.get(to);
      const destCluster = METRO_LOOKUP[to] || new Set();
      if (destMeta) {
        const near = [];
        for (let idx = fIdx + 1; idx < codes.length; idx++) {
          const c = codes[idx];
          if (c === to || !stations.isPassenger(c) || !isHaltingStop(route, idx)) continue;
          const meta = stations.get(c);
          if (!meta) continue;
          const inCluster = destCluster.has(c);
          const sameState = Boolean(destMeta.state && meta.state && destMeta.state.toLowerCase() === meta.state.toLowerCase());
          if (!inCluster && !sameState) continue;
          let dist = stations.distanceKm(to, c);
          if (dist === null) {
            if (!inCluster) continue;
            dist = 12.0;
          }
          if (inCluster || dist <= nearbyRadiusKm) near.push([Math.round(dist * 10) / 10, idx, c]);
        }
        near.sort((a, b) => a[0] - b[0]);
        for (const [distKm, idx, c] of near.slice(0, 2)) {
          const segKm = Math.max(0, (Number(route[idx].distance_km) || 0) - fromKm);
          out.nearby_dest.push({
            code: c,
            probeDate: journeyDateStr,
            extraKm: segKm - baseKm,
            distFromDestKm: distKm,
          });
        }
      }
      return out;
    }

    async function scan(fromStn, toStn, dateStr, { quota = "GN", clsCode = null, trainFilter = null, maxProbes = 10, nearbyRadiusKm = 100.0, includeDestStateHubs = true, includeOriginStateHubs = true, includeCrossQuota = true, directResult = null, progressCb = null } = {}) {
      const frm = String(fromStn || "").trim().toUpperCase();
      const to = String(toStn || "").trim().toUpperCase();
      const q = String(quota || "GN").trim().toUpperCase();
      const clsU = clsCode ? String(clsCode).trim().toUpperCase() : null;
      const tFilter = trainFilter ? String(trainFilter).trim() : null;
      const dateStrNorm = String(dateStr || "").trim();
      if (!isValidDateStr(dateStrNorm)) {
        return { fromStation: frm, toStation: to, journeyDate: dateStrNorm, quota: q, clsFilter: clsU, directTrains: [], alternates: [], probesRun: 0, probesFailed: 0, probeLog: [], error: `Invalid date: ${dateStr}` };
      }

      let direct = directResult;
      if (!direct) {
        direct = await availabilityClient.searchRoute(frm, to, dateStrNorm, q);
      }
      if (direct && direct.error) {
        return { fromStation: frm, toStation: to, journeyDate: dateStrNorm, quota: q, clsFilter: clsU, directTrains: [], alternates: [], probesRun: 0, probesFailed: 0, probeLog: [], error: String(direct.error) };
      }
      const directTrains = listOrEmpty(direct && direct.trains);
      const targetTrains = directTrains.filter((t) => !tFilter || String(t.train_number) === tFilter);

      const needAlt = [];
      for (const t of targetTrains) {
        const availMap = t.availability || {};
        const classesToCheck = clsU ? [clsU] : (t.classes || []).filter((c) => c !== "GS");
        for (const c of classesToCheck) {
          const entry = availMap[c];
          if (entry && isNeedsAlternate(entry.status || "", entry.raw_status || "")) {
            needAlt.push([t, c, entry]);
          }
        }
      }

      const probePriority = new Map();
      const registerProbe = (src, dst, pDate, weight = 1, pQuota = q) => {
        if (src === frm && dst === to && pDate === dateStrNorm && pQuota === q) return;
        const key = `${src}|${dst}|${pDate}|${pQuota}`;
        probePriority.set(key, (probePriority.get(key) || 0) + weight);
      };

      const crossQuotaWanted = includeCrossQuota && q === "GN" && needAlt.length > 0;
      if (crossQuotaWanted) {
        registerProbe(frm, to, dateStrNorm, 4, "TQ");
      }

      const trainCandidates = {};
      const seenTnums = new Set();
      for (const [t] of needAlt) {
        const tnum = String(t.train_number || "");
        if (!tnum || seenTnums.has(tnum)) continue;
        seenTnums.add(tnum);
        const cands = await selectRouteCandidates(tnum, frm, to, dateStrNorm, { nearbyRadiusKm });
        trainCandidates[tnum] = cands;
        for (const u of cands.upstream) registerProbe(u.code, to, u.probeDate, 3);
        for (const nd of cands.nearby_dest) registerProbe(frm, nd.code, nd.probeDate, 2);
        for (const ext of cands.extended_dest) registerProbe(frm, ext.code, ext.probeDate, 2);
        for (const sp of cands.mid_split) {
          registerProbe(frm, sp.code, sp.leg1Date, 1);
          registerProbe(sp.code, to, sp.leg2Date, 1);
        }
      }

      let nearbyStateHubs = [];
      if (includeDestStateHubs && !tFilter) {
        nearbyStateHubs = stations.nearbySameStateHubs(to, { radiusKm: nearbyRadiusKm, limit: 2 });
        for (const [hubCode] of nearbyStateHubs) registerProbe(frm, hubCode, dateStrNorm, 2);
      }

      let nearbyOriginHubs = [];
      if (includeOriginStateHubs && !tFilter) {
        nearbyOriginHubs = stations.nearbySameStateHubs(frm, { radiusKm: nearbyRadiusKm, limit: 2 });
        for (const [hubCode] of nearbyOriginHubs) registerProbe(hubCode, to, dateStrNorm, 2);
      }

      const orderedProbes = [...probePriority.entries()]
        .sort((a, b) => b[1] - a[1])
        .map(([key]) => key.split("|"))
        .slice(0, Math.max(0, Number(maxProbes) || 0));

      const probeResults = {};
      const probeLog = [];
      let probesFailed = 0;
      let doneCount = 0;
      const totalProbes = orderedProbes.length;
      if (totalProbes) {
        let cursor = 0;
        const worker = async () => {
          while (cursor < orderedProbes.length) {
            const [src, dst, pDate, pq] = orderedProbes[cursor++];
            if (delay) await new Promise((r) => setTimeout(r, delay));
            let res;
            try {
              res = await availabilityClient.searchRoute(src, dst, pDate, pq);
            } catch (e) {
              res = { error: String((e && e.message) || e), trains: [], by_train: {} };
            }
            probeResults[`${src}|${dst}|${pDate}|${pq}`] = res;
            if (res && res.error) probesFailed += 1;
            probeLog.push({
              from: src, to: dst, date: pDate, quota: pq,
              trains_returned: (res && res.trains && res.trains.length) || 0,
              error: (res && res.error) || null,
            });
            doneCount += 1;
            if (progressCb) {
              try { progressCb(doneCount, totalProbes, `${src}->${dst} (${pq === "TQ" ? "TQ" : pDate})`); } catch { /* progress is cosmetic */ }
            }
          }
        };
        await Promise.all(Array.from({ length: Math.min(workers, totalProbes) }, worker));
      }

      const options = [];
      const dedupSeen = new Set();
      const addOption = (opt) => {
        const key = `${opt.trainNumber}|${opt.clsCode}|${opt.strategy}|${opt.bookFrom}|${opt.bookTo}`;
        if (dedupSeen.has(key)) return;
        dedupSeen.add(key);
        options.push(opt);
      };
      const probeHit = (src, dst, pDate, tnum) => {
        const pr = probeResults[`${src}|${dst}|${pDate}|${q}`] || {};
        return (pr.by_train || {})[tnum] || null;
      };
      const entryOf = (tHit, cls) => (tHit && tHit.availability && tHit.availability[cls]) || null;

      for (const [t, c, baseEntry] of needAlt) {
        const tnum = String(t.train_number);
        const tname = String(t.train_name || "");
        const baseRaw = String(baseEntry.raw_status || "");
        const baseStatus = formatPoolStatus(String(baseEntry.status || "\u2014"), baseRaw);
        const baseRank = classifyStatus(String(baseEntry.status || ""), baseRaw);
        const baseFare = await estimateFare(tnum, frm, to, c, q, dateStrNorm, Number(baseEntry.total_fare) || 0);
        const cands = trainCandidates[tnum] || { upstream: [], mid_split: [], extended_dest: [], nearby_dest: [] };

        for (const u of cands.upstream) {
          const e = entryOf(probeHit(u.code, to, u.probeDate, tnum), c);
          if (!e) continue;
          const eRaw = String(e.raw_status || "");
          const rank = classifyStatus(String(e.status || ""), eRaw);
          if (!isMeaningfulImprovement(baseRank, rank)) continue;
          const altFare = await estimateFare(tnum, u.code, to, c, q, u.probeDate, Number(e.total_fare) || 0);
          const eligible = rank[0] <= 1;
          const shiftNote = u.dayShift > 0 ? ` (D-${u.dayShift} date)` : "";
          addOption({
            trainNumber: tnum, trainName: tname, clsCode: c, quota: q,
            strategy: "upstream", bookFrom: u.code, bookTo: to, probeDate: u.probeDate,
            status: formatPoolStatus(String(e.status || ""), eRaw), rawStatus: eRaw,
            poolTag: rank[2], scoreTier: rank[0], scoreNum: rank[1],
            baseStatus, baseFare, altFare,
            fareDelta: altFare && baseFare ? altFare - baseFare : 0,
            extraKm: u.extraKm,
            note: eligible
              ? `Book ${u.code}->${to}${shiftNote}, set Boarding=${frm} (>=30m pre-origin dep, 1x)`
              : `Better ${rank[2]} pool; boarding change allowed ONLY if confirmed/RAC`,
            boardingEligible: eligible,
          });
        }

        for (const ext of cands.extended_dest) {
          const e = entryOf(probeHit(frm, ext.code, ext.probeDate, tnum), c);
          if (!e) continue;
          const eRaw = String(e.raw_status || "");
          const rank = classifyStatus(String(e.status || ""), eRaw);
          if (!isMeaningfulImprovement(baseRank, rank)) continue;
          const altFare = await estimateFare(tnum, frm, ext.code, c, q, ext.probeDate, Number(e.total_fare) || 0);
          addOption({
            trainNumber: tnum, trainName: tname, clsCode: c, quota: q,
            strategy: "extended_dest", bookFrom: frm, bookTo: ext.code, probeDate: ext.probeDate,
            status: formatPoolStatus(String(e.status || ""), eRaw), rawStatus: eRaw,
            poolTag: rank[2], scoreTier: rank[0], scoreNum: rank[1],
            baseStatus, baseFare, altFare,
            fareDelta: altFare && baseFare ? altFare - baseFare : 0,
            extraKm: ext.extraKm,
            note: `Book ${frm}->${ext.code} & alight early at ${to} (no unused-leg refund)`,
            boardingEligible: true,
          });
        }

        for (const sp of cands.mid_split) {
          const e1 = entryOf(probeHit(frm, sp.code, sp.leg1Date, tnum), c);
          const e2 = entryOf(probeHit(sp.code, to, sp.leg2Date, tnum), c);
          if (!e1 || !e2) continue;
          const e1Raw = String(e1.raw_status || "");
          const e2Raw = String(e2.raw_status || "");
          const r1 = classifyStatus(String(e1.status || ""), e1Raw);
          const r2 = classifyStatus(String(e2.status || ""), e2Raw);
          const worst = cmpRank(r1, r2) >= 0 ? r1 : r2;
          if (!isMeaningfulImprovement(baseRank, worst)) continue;
          const f1 = await estimateFare(tnum, frm, sp.code, c, q, sp.leg1Date, Number(e1.total_fare) || 0);
          const f2 = await estimateFare(tnum, sp.code, to, c, q, sp.leg2Date, Number(e2.total_fare) || 0);
          const combFare = f1 && f2 ? f1 + f2 : 0;
          const l1s = formatPoolStatus(String(e1.status || ""), e1Raw);
          const l2s = formatPoolStatus(String(e2.status || ""), e2Raw);
          addOption({
            trainNumber: tnum, trainName: tname, clsCode: c, quota: q,
            strategy: "mid_split", bookFrom: frm, bookTo: to, probeDate: sp.leg1Date,
            status: `${l1s} + ${l2s}`, rawStatus: `${e1Raw} | ${e2Raw}`,
            poolTag: worst[2], scoreTier: worst[0], scoreNum: worst[1],
            baseStatus, baseFare, altFare: combFare,
            fareDelta: combFare && baseFare ? combFare - baseFare : 0,
            extraKm: 0,
            note: `2 PNRs on same train; change berth at ${sp.code}`,
            boardingEligible: true,
            splitHub: sp.code, leg1Status: l1s, leg2Status: l2s, leg2Date: sp.leg2Date,
          });
        }

        for (const nd of cands.nearby_dest) {
          const e = entryOf(probeHit(frm, nd.code, nd.probeDate, tnum), c);
          if (!e) continue;
          const eRaw = String(e.raw_status || "");
          const rank = classifyStatus(String(e.status || ""), eRaw);
          if (!isMeaningfulImprovement(baseRank, rank)) continue;
          const altFare = await estimateFare(tnum, frm, nd.code, c, q, nd.probeDate, Number(e.total_fare) || 0);
          const hubMeta = stations.get(nd.code);
          const hubLbl = hubMeta ? `${nd.code} (${hubMeta.name})` : nd.code;
          addOption({
            trainNumber: tnum, trainName: tname, clsCode: c, quota: q,
            strategy: "nearby_dest", bookFrom: frm, bookTo: nd.code, probeDate: nd.probeDate,
            status: formatPoolStatus(String(e.status || ""), eRaw), rawStatus: eRaw,
            poolTag: rank[2], scoreTier: rank[0], scoreNum: rank[1],
            baseStatus, baseFare, altFare,
            fareDelta: altFare && baseFare ? altFare - baseFare : 0,
            extraKm: nd.extraKm,
            note: `Same state hub ${hubLbl}, ~${Math.round(nd.distFromDestKm)} km from ${to}`,
            boardingEligible: true,
            distFromDestKm: nd.distFromDestKm,
          });
        }
      }

      // Cross-quota fallback: when GN is waitlisted, surface Tatkal (TQ) if it has better status.
      if (crossQuotaWanted) {
        const tqRes = probeResults[`${frm}|${to}|${dateStrNorm}|TQ`] || {};
        let liveTqBudget = 2;
        for (const [t, c, baseEntry] of needAlt) {
          const tnum = String(t.train_number);
          const tname = String(t.train_name || "");
          const baseRaw = String(baseEntry.raw_status || "");
          const baseStatus = formatPoolStatus(String(baseEntry.status || "\u2014"), baseRaw);
          const baseRank = classifyStatus(String(baseEntry.status || ""), baseRaw);
          const baseFare = await estimateFare(tnum, frm, to, c, q, dateStrNorm, Number(baseEntry.total_fare) || 0);
          let e = (((tqRes.by_train || {})[tnum] || {}).availability || {})[c] || null;
          let eRank = e ? classifyStatus(String(e.status || ""), String(e.raw_status || "")) : [5, 99999, "NONE"];
          if ((!e || (eRank[0] === 5 && !String(e.raw_status || "").trim())) && liveTqBudget > 0 && typeof availabilityClient.getAvailability === "function") {
            liveTqBudget -= 1;
            try {
              const liveTq = await availabilityClient.getAvailability(tnum, frm, to, dateStrNorm, c, "TQ", { days: 1 });
              const firstTile = liveTq && !liveTq.error && Array.isArray(liveTq.dates) ? liveTq.dates[0] : null;
              if (firstTile) {
                e = firstTile;
                eRank = classifyStatus(String(e.status || ""), String(e.raw_status || ""));
              }
            } catch { /* ignore fallback failure */ }
          }
          if (!e || eRank[0] >= 5 || eRank[0] >= baseRank[0]) continue;
          const eRaw = String(e.raw_status || "");
          const altFare = await estimateFare(tnum, frm, to, c, "TQ", dateStrNorm, Number(e.total_fare) || 0);
          addOption({
            trainNumber: tnum, trainName: tname, clsCode: c, quota: "TQ",
            strategy: "cross_quota", bookFrom: frm, bookTo: to, probeDate: dateStrNorm,
            status: formatPoolStatus(String(e.status || ""), eRaw), rawStatus: eRaw,
            poolTag: eRank[2], scoreTier: eRank[0], scoreNum: eRank[1],
            baseStatus, baseFare, altFare,
            fareDelta: altFare && baseFare ? altFare - baseFare : 0,
            extraKm: 0,
            note: "Same train & route under Tatkal (TQ) quota (opens 10 AM AC / 11 AM Non-AC IST, D-1 origin)",
            boardingEligible: true,
          });
        }
      }

      const directTnums = new Set(directTrains.map((t) => String(t.train_number)));
      for (const [hubCode, distKm] of nearbyStateHubs) {
        const pr = probeResults[`${frm}|${hubCode}|${dateStrNorm}|${q}`] || {};
        const hubMeta = stations.get(hubCode);
        const hubLbl = hubMeta ? `${hubCode} (${hubMeta.name})` : hubCode;
        for (const tAlt of pr.trains || []) {
          const tnum = String(tAlt.train_number || "");
          if (!tnum || directTnums.has(tnum)) continue;
          const classes = clsU ? [clsU] : (tAlt.classes || []).filter((cc) => cc !== "GS");
          for (const c of classes) {
            const e = (tAlt.availability || {})[c];
            if (!e) continue;
            const eRaw = String(e.raw_status || "");
            const rank = classifyStatus(String(e.status || ""), eRaw);
            if (rank[0] > 1) continue;
            const altFare = await estimateFare(tnum, frm, hubCode, c, q, dateStrNorm, Number(e.total_fare) || 0);
            addOption({
              trainNumber: tnum, trainName: String(tAlt.train_name || ""), clsCode: c, quota: q,
              strategy: "nearby_dest", bookFrom: frm, bookTo: hubCode, probeDate: dateStrNorm,
              status: formatPoolStatus(String(e.status || ""), eRaw), rawStatus: eRaw,
              poolTag: rank[2], scoreTier: rank[0], scoreNum: rank[1],
              baseStatus: "NO DIRECT", baseFare: 0, altFare,
              fareDelta: 0, extraKm: 0,
              note: `Alt train to ${hubLbl} (~${Math.round(distKm)} km from ${to})`,
              boardingEligible: true,
              distFromDestKm: distKm,
            });
          }
        }
      }

      for (const [hubCode, distKm] of nearbyOriginHubs) {
        const pr = probeResults[`${hubCode}|${to}|${dateStrNorm}|${q}`] || {};
        const hubMeta = stations.get(hubCode);
        const hubLbl = hubMeta ? `${hubCode} (${hubMeta.name})` : hubCode;
        for (const tAlt of pr.trains || []) {
          const tnum = String(tAlt.train_number || "");
          if (!tnum || directTnums.has(tnum)) continue;
          const classes = clsU ? [clsU] : (tAlt.classes || []).filter((cc) => cc !== "GS");
          for (const c of classes) {
            const e = (tAlt.availability || {})[c];
            if (!e) continue;
            const eRaw = String(e.raw_status || "");
            const rank = classifyStatus(String(e.status || ""), eRaw);
            if (rank[0] > 1) continue;
            const altFare = await estimateFare(tnum, hubCode, to, c, q, dateStrNorm, Number(e.total_fare) || 0);
            addOption({
              trainNumber: tnum, trainName: String(tAlt.train_name || ""), clsCode: c, quota: q,
              strategy: "nearby_origin", bookFrom: hubCode, bookTo: to, probeDate: dateStrNorm,
              status: formatPoolStatus(String(e.status || ""), eRaw), rawStatus: eRaw,
              poolTag: rank[2], scoreTier: rank[0], scoreNum: rank[1],
              baseStatus: "ALT ORIGIN", baseFare: 0, altFare,
              fareDelta: 0, extraKm: 0,
              note: `Depart from ${hubLbl} (~${Math.round(distKm)} km from ${frm})`,
              boardingEligible: true,
              distFromOriginKm: distKm,
            });
          }
        }
      }

      options.sort((a, b) =>
        a.scoreTier - b.scoreTier ||
        Number(b.boardingEligible) - Number(a.boardingEligible) ||
        a.scoreNum - b.scoreNum ||
        ((a.baseFare ? a.fareDelta : a.altFare) - (b.baseFare ? b.fareDelta : b.altFare)) ||
        String(a.trainNumber).localeCompare(String(b.trainNumber)));

      return {
        fromStation: frm, toStation: to, journeyDate: dateStrNorm, quota: q,
        clsFilter: clsU, directTrains, alternates: options,
        probesRun: totalProbes, probesFailed, probeLog, error: null,
      };
    }

    function listOrEmpty(v) {
      return Array.isArray(v) ? v : [];
    }

    return { scan, stations };
  }

  return {
      createAlternateSeatFinder,
      classifyStatus,
      formatPoolStatus,
      isNeedsAlternate,
      isMeaningfulImprovement,
      StationIndex,
      METRO_CLUSTERS,
      _test: { monotonicStopDays, parseTimeMinutes, haversineKm, addDays, isHaltingStop },
    };
  }
);