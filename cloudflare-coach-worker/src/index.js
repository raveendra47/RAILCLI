const PAGE_BASE = "https://trainmate.in/train-coach/";
const DEFAULT_ORIGIN = "https://raveendra47.github.io";
const COACH_CODE = /\b(SLRDP|SLRD|SLR|EOG|LPR|VPH|VP|GEN|GS|D\d{1,2}|S\d{1,2}|M\d{1,2}|B\d{1,2}|A\d{1,2}|HA\d?|H\d?|PC|C\d{1,2}|E\d{1,2})\b/gi;

function json(data, status, origin) {
  const headers = new Headers({
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff"
  });
  if (origin) {
    headers.set("Access-Control-Allow-Origin", origin);
    headers.set("Vary", "Origin");
  }
  headers.set("Access-Control-Allow-Methods", "GET, OPTIONS");
  headers.set("Access-Control-Allow-Headers", "Content-Type");
  return new Response(JSON.stringify(data), { status, headers });
}

function fail(status, code, error, origin) {
  return json({ success: false, code, error, source: "TrainMate" }, status, origin);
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
    try { flight += JSON.parse(match[1]) + "\n"; } catch (_) {}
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
  if (/^M\d/.test(code) || /^B\d/.test(code)) return "ac3";
  if (/^(A\d|HA\d?|H\d)/.test(code)) return /^H/.test(code) ? "ac1" : "ac2";
  if (/^PC$/.test(code)) return "pantry";
  if (/^C\d/.test(code) || /^E\d/.test(code)) return "chair";
  return "general";
}

function parseCount(text) {
  const match = text.match(/\b(\d{1,2})\s+coaches\b/i);
  return match ? Number(match[1]) : null;
}

function parseLocomotive(section) {
  const match = section.match(/\b(WAP[- ]?\d{1,2}|WAG[- ]?\d{1,2}|WDP[- ]?\d{1,2}|WDM[- ]?\d{1,2}|WCAM[- ]?\d{1,2})\b\s*[,#:-]?\s*(\d{4,6})?/i);
  if (!match) return null;
  return { model: match[1].replace(/\s+/g, "-").toUpperCase(), number: match[2] || "" };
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
  const match = text.match(/Classes?:\s*([\s\S]{0,180}?)(?:\b\d{1,2}\s+Coaches\b|Train Coach Sequence)/i);
  if (!match) return [];
  return Array.from(new Set(
    (match[1].match(/\b(GN|SL|1A|2A|3A|3E|CC|EC|2S|FC|EA|EV)\b/g) || [])
      .map((value) => value.toUpperCase())
  ));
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
      code: code,
      type: coachType(code),
      kind: coachKind(code),
      position: index + 1
    })),
    source: "TrainMate",
    source_url: PAGE_BASE + number,
    fetched_at: new Date().toISOString()
  };
}

export default {
  async fetch(request, env, ctx) {
    const requestUrl = new URL(request.url);
    const allowedOrigin = env.ALLOWED_ORIGIN || DEFAULT_ORIGIN;
    const requestOrigin = request.headers.get("Origin");
    const corsOrigin = requestOrigin === allowedOrigin ? allowedOrigin : "";

    if (request.method === "OPTIONS") {
      if (requestOrigin && !corsOrigin) return fail(403, "origin_not_allowed", "Origin not allowed.");
      const headers = new Headers({
        "Cache-Control": "no-store",
        "Access-Control-Allow-Methods": "GET, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type"
      });
      if (corsOrigin) {
        headers.set("Access-Control-Allow-Origin", corsOrigin);
        headers.set("Vary", "Origin");
      }
      return new Response(null, { status: 204, headers: headers });
    }
    if (request.method !== "GET") return fail(405, "method_not_allowed", "Use GET.", corsOrigin);
    if (requestOrigin && !corsOrigin) return fail(403, "origin_not_allowed", "Origin not allowed.", "");

    if (!["/coach", "/api/coach"].includes(requestUrl.pathname)) {
      return fail(404, "not_found", "Use /coach?train=17210.", corsOrigin);
    }

    const number = String(requestUrl.searchParams.get("train") || requestUrl.searchParams.get("number") || "").trim();
    if (!/^\d{5}$/.test(number)) {
      return fail(400, "invalid_train", "Enter a valid 5-digit train number.", corsOrigin);
    }

    // Cache only successful TrainMate results for two minutes at the edge.
    const cacheKeyUrl = new URL(requestUrl.origin + "/__coach-cache?train=" + encodeURIComponent(number));
    const cacheKey = new Request(cacheKeyUrl.toString(), { method: "GET" });
    const edgeCache = caches.default;
    try {
      const cached = await edgeCache.match(cacheKey);
      if (cached) {
        const headers = new Headers(cached.headers);
        if (corsOrigin) headers.set("Access-Control-Allow-Origin", corsOrigin);
        headers.set("Vary", "Origin");
        return new Response(cached.body, { status: cached.status, headers: headers });
      }
    } catch (_) {
      // Continue to the live source if cache is unavailable.
    }

    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const sourceResponse = await fetch(PAGE_BASE + encodeURIComponent(number), {
        method: "GET",
        signal: controller.signal,
        headers: {
          Accept: "text/html,application/xhtml+xml",
          "Accept-Language": "en-IN,en;q=0.9",
          "User-Agent": "Mozilla/5.0 (compatible; RAILCLI Coach Position/1.0)"
        }
      });

      // Some sites return a branded/soft 404 status while still serving a
      // valid client-rendered page. Read the body first and trust the actual
      // TrainMate coach-sequence marker, not the HTTP status alone.
      const html = await sourceResponse.text();
      const hasCoachPage = /train coach sequence/i.test(pageText(html));
      if (sourceResponse.status === 404 && !hasCoachPage) {
        return fail(502, "upstream_404", "TrainMate returned HTTP 404 and no coach-sequence content for this request. The source page may be blocking server-side requests or using a different route.", corsOrigin);
      }
      if (!sourceResponse.ok && !hasCoachPage) {
        return fail(502, "source_error", "TrainMate returned HTTP " + sourceResponse.status + " without coach-sequence content.", corsOrigin);
      }

      let data;
      try {
        data = normalize(html, number);
      } catch (error) {
        return fail(502, error.code || "parse_failed", error.message || "Could not parse TrainMate's coach sequence.", corsOrigin);
      }

      const headers = new Headers({
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "public, max-age=0, s-maxage=120, stale-while-revalidate=180",
        "X-Content-Type-Options": "nosniff"
      });
      if (corsOrigin) headers.set("Access-Control-Allow-Origin", corsOrigin);
      headers.set("Access-Control-Allow-Methods", "GET, OPTIONS");
      headers.set("Access-Control-Allow-Headers", "Content-Type");
      headers.set("Vary", "Origin");

      const response = new Response(JSON.stringify(data), { status: 200, headers: headers });
      try {
        ctx.waitUntil(edgeCache.put(cacheKey, response.clone()));
      } catch (_) {}
      return response;
    } catch (error) {
      if (error && error.name === "AbortError") {
        return fail(504, "source_timeout", "TrainMate took too long to respond.", corsOrigin);
      }
      return fail(502, "source_unreachable", "The Worker could not reach TrainMate.", corsOrigin);
    } finally {
      clearTimeout(timeout);
    }
  }
};
