/**
 * calendar-alerts.js
 * Pure client-side RFC 5545 (.ics) generator for RailTools booking and
 * refund-cliff alerts (60-day ARP, D-1 Tatkal from origin, Standard &
 * G.S.R. 41(E) refund slabs).
 *
 * Uses UTC Z timestamps computed from IST (Asia/Kolkata, fixed UTC+05:30,
 * no DST) so events import accurately across Google, Apple, and Outlook.
 */
(function (root) {
  "use strict";

  const IST_OFFSET_MS = (5 * 60 + 30) * 60 * 1000;
  const AC_CLASSES = new Set(["1A", "2A", "3A", "3E", "CC", "EC", "EA", "EV"]);

  const pad = (n) => String(Math.floor(Math.max(0, n))).padStart(2, "0");

  function parseIsoDate(iso) {
    const m = String(iso || "").trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!m) return null;
    const y = Number(m[1]);
    const mo = Number(m[2]);
    const d = Number(m[3]);
    if (mo < 1 || mo > 12 || d < 1 || d > 31) return null;
    return { y, mo, d };
  }

  function parseTimeHHMM(raw) {
    const m = String(raw || "").match(/(\d{1,2}):(\d{2})/);
    if (!m) return null;
    const hh = Number(m[1]);
    const mm = Number(m[2]);
    if (hh < 0 || hh > 23 || mm < 0 || mm > 59) return null;
    return { hh, mm };
  }

  function addDaysToIso(iso, deltaDays) {
    const p = parseIsoDate(iso);
    if (!p) return null;
    const dt = new Date(Date.UTC(p.y, p.mo - 1, p.d + Number(deltaDays || 0)));
    return `${dt.getUTCFullYear()}-${pad(dt.getUTCMonth() + 1)}-${pad(dt.getUTCDate())}`;
  }

  /**
   * Convert an IST wall-clock date + time into a UTC timestamp (ms).
   */
  function istToUtcMs(isoDate, hh, mm, ss) {
    const p = parseIsoDate(isoDate);
    if (!p) return null;
    return Date.UTC(p.y, p.mo - 1, p.d, Number(hh || 0), Number(mm || 0), Number(ss || 0)) - IST_OFFSET_MS;
  }

  function formatUtcIcs(utcMs) {
    const d = new Date(utcMs);
    return (
      `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}` +
      `T${pad(d.getUTCHours())}${pad(d.getUTCMinutes())}${pad(d.getUTCSeconds())}Z`
    );
  }

  function formatIstDisplay(utcMs) {
    const d = new Date(utcMs + IST_OFFSET_MS);
    const months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
    return `${pad(d.getUTCDate())} ${months[d.getUTCMonth()]} ${d.getUTCFullYear()}, ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())} IST`;
  }

  function escapeIcsText(value) {
    return String(value ?? "")
      .replace(/\\/g, "\\\\")
      .replace(/\r\n|\r|\n/g, "\\n")
      .replace(/;/g, "\\;")
      .replace(/,/g, "\\,");
  }

  function utf8ByteLength(str) {
    if (typeof TextEncoder !== "undefined") {
      return new TextEncoder().encode(str).length;
    }
    return unescape(encodeURIComponent(str)).length;
  }

  /**
   * Fold a single RFC 5545 content line at 75 UTF-8 octets without splitting
   * multi-byte characters.
   */
  function foldIcsLine(line) {
    if (utf8ByteLength(line) <= 75) return line;
    const chunks = [];
    let current = "";
    let currentBytes = 0;
    let limit = 75;
    for (const ch of line) {
      const chBytes = utf8ByteLength(ch);
      if (currentBytes + chBytes > limit && current) {
        chunks.push(current);
        current = " " + ch;
        currentBytes = 1 + chBytes;
        limit = 75;
      } else {
        current += ch;
        currentBytes += chBytes;
      }
    }
    if (current) chunks.push(current);
    return chunks.join("\r\n");
  }

  function safeSlug(value) {
    return String(value || "rail")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "") || "rail";
  }

  function buildArpEvent(opts = {}) {
    const {
      trainNo = "",
      trainName = "",
      fromCode = "",
      toCode = "",
      cls = "",
      journeyDateIso = "",
      originDayOffset = 0,
      nowMs = Date.now()
    } = opts;
    if (!parseIsoDate(journeyDateIso)) return null;

    const originDateIso = addDaysToIso(journeyDateIso, -Math.max(0, Number(originDayOffset) || 0));
    const arpDateIso = addDaysToIso(originDateIso, -60);
    const startUtc = istToUtcMs(arpDateIso, 8, 0, 0);
    const endUtc = startUtc + 30 * 60 * 1000;
    const routeTag = [fromCode, toCode].filter(Boolean).join(" -> ");
    const trainTag = [trainNo, trainName].filter(Boolean).join(" ");

    return {
      id: `arp-${safeSlug(trainNo || "train")}-${arpDateIso}`,
      kind: "arp",
      title: `IRCTC ARP Opens — ${trainNo || "Train"}${routeTag ? ` (${routeTag})` : ""}`,
      label: "60-day ARP Booking Open",
      startUtc,
      endUtc,
      istDisplay: formatIstDisplay(startUtc),
      isPast: startUtc < nowMs,
      description: [
        `General 60-day Advance Reservation Period (ARP) opens at 08:00 IST.`,
        trainTag ? `Train: ${trainTag}` : "",
        routeTag ? `Route: ${routeTag}${cls ? ` (${cls})` : ""}` : "",
        `Journey date: ${journeyDateIso}${originDayOffset > 0 ? ` (origin departs ${originDateIso})` : ""}`
      ].filter(Boolean).join("\n"),
      alarms: ["-PT15M"]
    };
  }

  function buildTatkalEvent(opts = {}) {
    const {
      trainNo = "",
      trainName = "",
      fromCode = "",
      toCode = "",
      cls = "3A",
      journeyDateIso = "",
      originDayOffset = 0,
      nowMs = Date.now()
    } = opts;
    if (!parseIsoDate(journeyDateIso)) return null;

    const clsCode = String(cls || "3A").trim().toUpperCase();
    const isAc = AC_CLASSES.has(clsCode);
    const openHour = isAc ? 10 : 11;
    // Tatkal opens D-1 relative to the train's ORIGIN station departure date.
    const originDateIso = addDaysToIso(journeyDateIso, -Math.max(0, Number(originDayOffset) || 0));
    const tatkalDateIso = addDaysToIso(originDateIso, -1);
    const startUtc = istToUtcMs(tatkalDateIso, openHour, 0, 0);
    const endUtc = startUtc + 30 * 60 * 1000;
    const poolLabel = isAc ? "AC Tatkal" : "Non-AC Tatkal";
    const routeTag = [fromCode, toCode].filter(Boolean).join(" -> ");
    const trainTag = [trainNo, trainName].filter(Boolean).join(" ");

    return {
      id: `tatkal-${isAc ? "ac" : "sl"}-${safeSlug(trainNo || "train")}-${tatkalDateIso}`,
      kind: "tatkal",
      isAc,
      title: `${poolLabel} Opens — ${trainNo || "Train"}${routeTag ? ` (${routeTag})` : ""}`,
      label: `${poolLabel} (${pad(openHour)}:00 IST)`,
      startUtc,
      endUtc,
      istDisplay: formatIstDisplay(startUtc),
      isPast: startUtc < nowMs,
      description: [
        `${poolLabel} booking opens at ${pad(openHour)}:00 IST (D-1 from origin station).`,
        trainTag ? `Train: ${trainTag}` : "",
        routeTag ? `Route: ${routeTag}${clsCode ? ` (${clsCode})` : ""}` : "",
        `Origin departs: ${originDateIso} · Your boarding: ${journeyDateIso}`,
        `Tip: Keep Aadhaar-verified IRCTC login and OTP ready before ${pad(openHour - 1)}:55 IST.`
      ].filter(Boolean).join("\n"),
      alarms: ["-PT15M", "-PT5M"]
    };
  }

  function calcChargeForSlab(baseFare, flatCharge, pct, useFlat, isAc) {
    const base = Math.max(0, Number(baseFare) || 0);
    const pctAmt = Math.ceil(base * pct);
    const raw = useFlat ? Math.max(Number(flatCharge) || 60, pctAmt) : pctAmt;
    const charge = Math.min(raw, base);
    const gst = isAc && charge > 0 ? Math.ceil(charge * 0.05) : 0;
    return charge + gst;
  }

  /**
   * Build refund-cliff calendar alerts matching RailTools static-api.js:
   * - G.S.R. 41(E) (Vande Bharat Sleeper / Amrit Bharat II): 72h & 8h cliffs
   * - Standard confirmed: 72h, 24h & 8h cliffs
   */
  function buildRefundCliffEvents(opts = {}) {
    const {
      trainNo = "",
      trainName = "",
      fromCode = "",
      toCode = "",
      cls = "3A",
      journeyDateIso = "",
      depTime = "00:00",
      isGsr41e = false,
      baseFarePerPax = 0,
      flatChargePerPax = 60,
      pax = 1,
      status = "confirmed",
      quota = "GN",
      nowMs = Date.now()
    } = opts;
    if (!parseIsoDate(journeyDateIso)) return [];

    const st = String(status || "confirmed").toLowerCase();
    const q = String(quota || "GN").toUpperCase();
    if (st !== "confirmed" || q === "TATKAL" || q === "TQ" || q === "PREMIUM_TATKAL" || q === "PT") {
      return [];
    }

    const t = parseTimeHHMM(depTime) || { hh: 0, mm: 0 };
    const depUtc = istToUtcMs(journeyDateIso, t.hh, t.mm, 0);
    const clsCode = String(cls || "3A").toUpperCase();
    const isAc = AC_CLASSES.has(clsCode);
    const count = Math.max(1, Number(pax) || 1);
    const base = Math.max(0, Number(baseFarePerPax) || 0);
    const routeTag = [fromCode, toCode].filter(Boolean).join(" -> ");
    const trainTag = [trainNo, trainName].filter(Boolean).join(" ");

    const cliffs = isGsr41e
      ? [
          {
            hours: 72,
            label: "72h Refund Cliff (G.S.R. 41(E): 25% -> 50%)",
            before: calcChargeForSlab(base, flatChargePerPax, 0.25, false, isAc),
            after: calcChargeForSlab(base, flatChargePerPax, 0.50, false, isAc)
          },
          {
            hours: 8,
            label: "8h Final Refund Cliff (G.S.R. 41(E): 50% -> 0 Refund)",
            before: calcChargeForSlab(base, flatChargePerPax, 0.50, false, isAc),
            after: base
          }
        ]
      : [
          {
            hours: 72,
            label: "72h Refund Cliff (Flat -> 25%)",
            before: Math.min(Number(flatChargePerPax) || 60, base) + (isAc && base > 0 ? Math.ceil(Math.min(Number(flatChargePerPax) || 60, base) * 0.05) : 0),
            after: calcChargeForSlab(base, flatChargePerPax, 0.25, true, isAc)
          },
          {
            hours: 24,
            label: "24h Refund Cliff (25% -> 50%)",
            before: calcChargeForSlab(base, flatChargePerPax, 0.25, true, isAc),
            after: calcChargeForSlab(base, flatChargePerPax, 0.50, true, isAc)
          },
          {
            hours: 8,
            label: "8h Final Refund Cliff (50% -> 0 Refund)",
            before: calcChargeForSlab(base, flatChargePerPax, 0.50, true, isAc),
            after: base
          }
        ];

    return cliffs.map((cliff) => {
      const deadlineUtc = depUtc - cliff.hours * 3600 * 1000;
      const beforeTot = cliff.before * count;
      const afterTot = cliff.after * count;
      const deltaTot = Math.max(0, afterTot - beforeTot);
      const savingsLine = base > 0
        ? `Cancel before this deadline to save Rs.${deltaTot} (deduction jumps Rs.${beforeTot} -> Rs.${afterTot} for ${count} pax).`
        : `Cancellation deduction slab jumps at ${cliff.hours}h before departure.`;

      return {
        id: `refund-${cliff.hours}h-${safeSlug(trainNo || "train")}-${journeyDateIso}`,
        kind: "refund",
        hoursBefore: cliff.hours,
        title: `${cliff.hours}h Refund Cutoff — ${trainNo || "Train"}${routeTag ? ` (${routeTag})` : ""}`,
        label: cliff.label,
        startUtc: deadlineUtc,
        endUtc: deadlineUtc + 15 * 60 * 1000,
        istDisplay: formatIstDisplay(deadlineUtc),
        isPast: deadlineUtc < nowMs,
        deltaSavings: deltaTot,
        description: [
          cliff.label,
          savingsLine,
          trainTag ? `Train: ${trainTag}` : "",
          routeTag ? `Route: ${routeTag} (${clsCode})` : "",
          `Departure: ${formatIstDisplay(depUtc)}`
        ].filter(Boolean).join("\n"),
        alarms: ["-PT2H", "-PT15M"]
      };
    });
  }

  function buildIcs(events, opts = {}) {
    const list = (Array.isArray(events) ? events : [events]).filter(Boolean);
    const dtStamp = formatUtcIcs(opts.nowMs ?? Date.now());
    const lines = [
      "BEGIN:VCALENDAR",
      "VERSION:2.0",
      "PRODID:-//RailTools//RAILCLI Calendar Alerts//EN",
      "CALSCALE:GREGORIAN",
      "METHOD:PUBLISH"
    ];

    for (const ev of list) {
      lines.push("BEGIN:VEVENT");
      lines.push(`UID:${ev.id}@railtools.railcli`);
      lines.push(`DTSTAMP:${dtStamp}`);
      lines.push(`DTSTART:${formatUtcIcs(ev.startUtc)}`);
      lines.push(`DTEND:${formatUtcIcs(ev.endUtc || ev.startUtc + 30 * 60 * 1000)}`);
      lines.push(`SUMMARY:${escapeIcsText(ev.title)}`);
      if (ev.description) {
        lines.push(`DESCRIPTION:${escapeIcsText(ev.description)}`);
      }
      for (const trigger of ev.alarms || ["-PT15M"]) {
        lines.push("BEGIN:VALARM");
        lines.push("ACTION:DISPLAY");
        lines.push(`DESCRIPTION:${escapeIcsText(ev.title)}`);
        lines.push(`TRIGGER:${trigger}`);
        lines.push("END:VALARM");
      }
      lines.push("END:VEVENT");
    }

    lines.push("END:VCALENDAR");
    return lines.map(foldIcsLine).join("\r\n") + "\r\n";
  }

  function downloadIcs(filename, events) {
    const ics = buildIcs(events);
    if (typeof document === "undefined" || typeof Blob === "undefined") return ics;
    const blob = new Blob([ics], { type: "text/calendar;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename.endsWith(".ics") ? filename : `${filename}.ics`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return ics;
  }

  const api = {
    AC_CLASSES,
    parseIsoDate,
    parseTimeHHMM,
    addDaysToIso,
    istToUtcMs,
    formatUtcIcs,
    formatIstDisplay,
    escapeIcsText,
    foldIcsLine,
    buildArpEvent,
    buildTatkalEvent,
    buildRefundCliffEvents,
    buildIcs,
    downloadIcs
  };

  root.RailToolsCalendarAlerts = api;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
