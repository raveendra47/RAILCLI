// GET /api/coach?number=17210
// Fetches the public TrainMate coach-position page server-side and returns
// a normalized, short-lived coach sequence for the RAILCLI browser UI.
//
// Deploy this file with the existing live-api serverless project.
// Environment variable: ALLOWED_ORIGIN=https://raveendra47.github.io

const ALLOWED_ORIGIN = process.env.ALLOWED_ORIGIN || "https://raveendra47.github.io";
const PAGE_BASE = "https://trainmate.in/train-coach/";
const COACH_CODE = /\b(SLRDP|SLRD|SLR|EOG|LPR|VPH|VP|GEN|GS|D\d{1,2}|S\d{1,2}|M\d{1,2}|B\d{1,2}|A\d{1,2}|HA\d?|H\d?|PC|C\d{1,2}|E\d{1,2})\b/gi;

function fail(res, status, code, error) {
  return res.status(status).json({ success: false, code, error });
}

function decodeEntities(value) {
  return String(value || "")
    .replace(/&nbsp;|&#160;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(Number(n)))
    .replace(/&#x([0-9a-f]+);/gi, (_, n) => String.fromCodePoint(parseInt(n, 16)));
}

function collectNextFlight(html) {
  let flight = "";
  const pattern = /<script[^>]*>\s*self\.__next_f\.push\(\[1,(.*?)\]\);?\s*<\/script>/gs;
  for (const match of html.matchAll(pattern)) {
    try { flight += JSON.parse(match[1]) + "\n"; } catch { /* ignore non-text chunks */ }
  }
  return flight;
}

function toText(source) {
  return decodeEntities(String(source || "")
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, " ")
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/\\u003c/gi, "<")
    .replace(/\\u003e/gi, ">")
    .replace(/\\u0026/gi, "&")
    .replace(/\\n/g, " ")
    .replace(/\\t/g, " "))
    .replace(/[\u200B-\u200D\uFEFF]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function pageText(html) {
  const direct = toText(html);
  if (/train coach sequence/i.test(direct) && /front\s*\/\s*engine/i.test(direct)) return direct;
  const flight = toText(collectNextFlight(html));
  return flight || direct;
}

function getSection(text) {
  const lower = text.toLowerCase();
  const heading = lower.indexOf("train coach sequence");
  const front = lower.indexOf("front / engine", heading >= 0 ? heading : 0);
  const find = lower.search(/find\s*&\s*highlight\s*your\s*coach/i);
  if (front < 0) return "";
  const start = front + "front / engine".length;
  return text.slice(start, find > start ? find : Math.min(text.length, start + 12000));
}

function parseCoachCodes(section) {
  const found = [];
  for (const match of section.matchAll(COACH_CODE)) {
    const code = String(match[1] || match[0]).toUpperCase();
    // GUARD is a rear-end label on TrainMate, not an individual passenger coach.
    if (code === "GUARD") continue;
    found.push(code);
  }
  return found;
}

function coachType(code) {
  if (/^(SLRDP|SLRD|SLR|LPR|EOG|VP|VPH)$/.test(code)) {
    return /^(SLRD|SLR|SLRDP)$/.test(code) ? "Luggage / Brake Van" : "Generator / Luggage";
  }
  if (/^(GEN|GS|D\d)/.test(code)) return "General";
  if (/^S\d/.test(code)) return "Sleeper";
  if (/^M\d/.test(code)) return "AC 3 Economy";
  if (/^B\d/.test(code)) return "3rd AC";
  if (/^(A\d|HA\d?|H\d)/.test(code)) return /^HA/.test(code) ? "1st AC / 2nd AC" : /^H/.test(code) ? "1st AC" : "2nd AC";
  if (/^PC$/.test(code)) return "Pantry";
  if (/^C\d/.test(code)) return "Chair Car";
  if (/^E\d/.test(code)) return "Executive Chair Car";
  return "Coach";
}

function coachKind(code) {
  if (/^(SLRDP|SLRD|SLR|LPR|EOG|VP|VPH)$/.test(code)) return "luggage";
  if (/^(GEN|GS|D\d)/.test(code)) return "general";
  if (/^S\d/.test(code)) return "sleeper";
  if (/^M\d/.test(code)) return "ac3";
  if (/^B\d/.test(code)) return "ac3";
  if (/^(A\d|HA\d?|H\d)/.test(code)) return /^H/.test(code) ? "ac1" : "ac2";
  if (/^PC$/.test(code)) return "pantry";
  if (/^C\d/.test(code)) return "chair";
  if (/^E\d/.test(code)) return "chair";
  return "general";
}

function parseCount(text) {
  const m = text.match(/\b(\d{1,2})\s+coaches\b/i);
  return m ? Number(m[1]) : null;
}

function parseLocomotive(section) {
  const m = section.match(/\b(WAP[- ]?\d{1,2}|WAG[- ]?\d{1,2}|WDP[- ]?\d{1,2}|WDM[- ]?\d{1,2}|WCAM[- ]?\d{1,2})\b\s*[,#:-]?\s*(\d{4,6})?/i);
  if (!m) return null;
  return { model: m[1].replace(/\s+/g, "-").toUpperCase(), number: m[2] || "" };
}

function parseTrainName(html, text, number) {
  const title = (html.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || "";
  const cleanTitle = decodeEntities(title).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
  const fromTitle = cleanTitle.match(new RegExp(number + "\\s+(.+?)\\s+(?:Coach Position|Coach Sequence)", "i"));
  if (fromTitle) return fromTitle[1].replace(/[|·-]+$/, "").trim();
  const heading = text.match(new RegExp("#?\\s*" + number + "\\s+([A-Z0-9 &'-]+)", "i"));
  return heading ? heading[1].trim() : "";
}

function parseClasses(text) {
  const m = text.match(/Classes?:\s*([\s\S]{0,180}?)(?:\b\d{1,2}\s+Coaches\b|Train Coach Sequence)/i);
  if (!m) return [];
  return [...new Set((m[1].match(/\b(GN|SL|1A|2A|3A|3E|CC|EC|2S|FC|EA|EV)\b/g) || []).map(x => x.toUpperCase()))];
}

function normalize(html, number) {
  const text = pageText(html);
  if (!/train coach sequence/i.test(text)) {
    throw Object.assign(new Error("TrainMate response did not contain the coach-sequence section."), { code: "coach_section_missing" });
  }
  const section = getSection(text);
  const codes = parseCoachCodes(section);
  const expected = parseCount(text);
  if (!codes.length) {
    throw Object.assign(new Error("The coach sequence could not be extracted from the TrainMate page."), { code: "coach_sequence_missing" });
  }
  if (expected !== null && codes.length !== expected) {
    throw Object.assign(new Error("TrainMate reports " + expected + " coaches, but the page parser found " + codes.length + ". The sequence was withheld rather than showing incomplete data."), { code: "coach_count_mismatch" });
  }
  const rakeMatch = text.match(/Verified\s+(LHB|ICF)\s+Rake/i);
  return {
    success: true,
    train_number: number,
    train_name: parseTrainName(html, text, number),
    coach_count: codes.length,
    reported_coach_count: expected,
    rake_type: rakeMatch ? rakeMatch[1].toUpperCase() : "",
    verified: /verified\s+(?:LHB|ICF)\s+rake/i.test(text),
    classes: parseClasses(text),
    locomotive: parseLocomotive(section),
    coaches: codes.map((code, index) => ({
      code,
      type: coachType(code),
      kind: coachKind(code),
      position: index + 1
    })),
    source: "TrainMate",
    source_url: PAGE_BASE + number,
    fetched_at: new Date().toISOString()
  };
}

module.exports = async function handler(req, res) {
  const origin = req.headers.origin;
  if (origin && origin === ALLOWED_ORIGIN) {
    res.setHeader("Access-Control-Allow-Origin", origin);
    res.setHeader("Vary", "Origin");
  }
  res.setHeader("Access-Control-Allow-Methods", "GET, OPTIONS");
  res.setHeader("Access-Control-Allow-Headers", "Content-Type");
  res.setHeader("Cache-Control", "public, max-age=0, s-maxage=60, stale-while-revalidate=120");

  if (req.method === "OPTIONS") return res.status(204).end();
  if (req.method !== "GET") return fail(res, 405, "method_not_allowed", "Use GET.");
  if (!ALLOWED_ORIGIN) return fail(res, 500, "not_configured", "Coach proxy is not configured.");

  const number = String(req.query?.number || req.query?.train || "").trim();
  if (!/^\d{5}$/.test(number)) return fail(res, 400, "invalid_train", "Enter a valid 5-digit train number.");
  if (origin && origin !== ALLOWED_ORIGIN) return fail(res, 403, "origin_not_allowed", "Origin not allowed.");

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(PAGE_BASE + encodeURIComponent(number), {
      method: "GET",
      signal: controller.signal,
      headers: {
        Accept: "text/html,application/xhtml+xml",
        "Accept-Language": "en-IN,en;q=0.9",
        "User-Agent": "Mozilla/5.0 (compatible; RAILCLI Coach Position/1.0)"
      }
    });
    if (response.status === 404) return fail(res, 404, "train_not_found", "TrainMate does not have a coach page for this train.");
    if (!response.ok) return fail(res, 502, "source_error", "TrainMate returned HTTP " + response.status + ".");
    const html = await response.text();
    const data = normalize(html, number);
    return res.status(200).json(data);
  } catch (error) {
    const status = error?.name === "AbortError" ? 504 : 502;
    return fail(res, status, error.code || "coach_source_error", error.message || "Could not retrieve the TrainMate coach sequence.");
  } finally {
    clearTimeout(timer);
  }
};

// Expose parser helpers for local tests without affecting the serverless handler.
module.exports._test = { normalize, pageText, getSection, parseCoachCodes, parseCount, parseLocomotive };
