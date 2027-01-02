const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const { createFareEngine, pyRound, findTrainsBetween, findConnectionsBetween } = require("../railtools-web/static-api.js");
const { createAvailabilityClient, shortformStatus, normalizeTrainItem } = require("../railtools-web/availability-api.js");
const { createLiveTrainClient, normalizeLivePayload, istDateString, distanceFraction } = require("../railtools-web/live-train-api.js");
const RailCoachPosition = require("../railtools-web/coach-position.js");
const RailAlternates = require("../railtools-web/alternate-seats.js");
const RailMapView = require("../railtools-web/map-view.js");

const root = path.resolve(__dirname, "..");
const readJson = (relativePath) => JSON.parse(fs.readFileSync(path.join(root, relativePath), "utf8"));
const categorized = readJson("data/processed/Trains/categorized_trains.json").categories;
const categoryByNumber = new Map(
  Object.entries(categorized).flatMap(([category, numbers]) => numbers.map((number) => [String(number), category]))
);
const trainFiles = ["Express_Mail.json", "Superfast.json"];
const rawTrains = Object.assign(
  {},
  ...trainFiles.map((file) => readJson(path.join("data", "processed", "Routes", file)))
);
const config = {
  fareRates: readJson("data/reference/fare_rates.json"),
  surcharges: readJson("data/reference/surcharges.json"),
  tatkalRules: readJson("data/reference/tatkal_rules.json")
};

function getTrain(number) {
  const raw = rawTrains[number];
  if (!raw) return null;
  return {
    train_number: number,
    train_name: raw.train_name,
    category: categoryByNumber.get(number) || "Superfast",
    classes: raw.classes || [],
    route: raw.route || []
  };
}

const engine = createFareEngine({ ...config, getTrain });

test("static fare calculation applies the sleeper minimum distance", async () => {
  const fare = await engine.calculateFare({
    train: "10103",
    from: "CSMT",
    to: "PNVL",
    class: "SL",
    quota: "GN",
    payment_method: "upi",
    pmode: 2,
    adults: 1,
    children: 0
  });

  assert.equal(fare.distance_km, 69);
  assert.equal(fare.chargeable_distance_km, 200);
  assert.equal(
    fare.base_fare + fare.superfast_surcharge + fare.reservation_fee
      + fare.gst_on_fare + fare.rounding_adjustment,
    150
  );
});

test("static Tatkal fare honors minimum chargeable distance", async () => {
  const fare = await engine.calculateFare({
    train: "10103",
    from: "CSMT",
    to: "RN",
    class: "SL",
    quota: "TATKAL",
    payment_method: "upi",
    pmode: 2,
    adults: 1,
    children: 0
  });

  assert.equal(fare.chargeable_distance_km, 500);
  assert.equal(fare.base_fare, 286);
  assert.equal(fare.tatkal_charge, 100);
});

test("static refund calculation handles waitlisted Tatkal tickets", async () => {
  const refund = await engine.calculateRefund({
    train: "12627",
    from: "SBC",
    to: "NDLS",
    class: "3A",
    quota: "TATKAL",
    status: "waiting",
    hours: 12,
    pax: 1,
    payment_method: "upi",
    pmode: 2,
    gateway: "irctc_ipay"
  });

  assert.equal(refund.cancellation_charge_per_pax, 60);
  assert.equal(refund.cancellation_gst_per_pax, 3);
  assert.ok(refund.net_refund_total > 200);
});

test("Python-compatible rounding uses ties-to-even", () => {
  assert.equal(pyRound(2.5), 2);
  assert.equal(pyRound(3.5), 4);
});

const fakeTrains = {
  "99999": {
    train_number: "99999", train_name: "FAKE RAJDHANI", category: "Rajdhani", classes: ["3A"],
    run_days: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    route: [
      { station_code: "MMCT", arrival: "-", departure: "17:00 (Day 1)", distance_km: 0 },
      { station_code: "NDLS", arrival: "08:32 (Day 2)", departure: "-", distance_km: 1384 }
    ]
  },
  "11111": {
    train_number: "11111", train_name: "FAKE EXPRESS", category: "Express/Mail", classes: ["SL"],
    route: [
      { station_code: "MMCT", arrival: "-", departure: "10:00 (Day 1)", distance_km: 0 },
      { station_code: "NDLS", arrival: "12:00 (Day 2)", departure: "-", distance_km: 1384 }
    ]
  },
  "22222": {
    train_number: "22222", train_name: "REVERSE ONLY", category: "Shatabdi", classes: ["CC"],
    route: [
      { station_code: "NDLS", arrival: "-", departure: "06:00 (Day 1)", distance_km: 0 },
      { station_code: "MMCT", arrival: "11:00 (Day 1)", departure: "-", distance_km: 1384 }
    ]
  }
};
const fakeStationTrains = async (code) => {
  const stops = {
    MMCT: [["99999"], ["11111"], ["22222"]],
    NDLS: [["99999"], ["11111"], ["22222"]]
  };
  return stops[String(code).toUpperCase()] || [];
};
const fakeGetTrain = async (number) => fakeTrains[String(number)] || null;

test("findTrainsBetween honors direction, distance, duration and rank sort", async () => {
  const deps = { getTrain: fakeGetTrain, getStationTrains: fakeStationTrains };
  const forward = await findTrainsBetween("MMCT", "NDLS", deps);
  assert.deepEqual(forward.map((t) => t.train_number), ["99999", "11111"]);
  assert.equal(forward[0].distance_km, 1384);
  assert.equal(forward[0].duration, "15h 32m");
  assert.equal(forward[0].from_departure, "17:00 (Day 1)");
  assert.deepEqual(forward[0].run_days, ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]);
  assert.deepEqual(forward[1].run_days, []);

  const reverse = await findTrainsBetween("NDLS", "MMCT", deps);
  assert.deepEqual(reverse.map((t) => t.train_number), ["22222"]);

  const filtered = await findTrainsBetween("MMCT", "NDLS", { ...deps, category: "Express/Mail" });
  assert.deepEqual(filtered.map((t) => t.train_number), ["11111"]);

  assert.deepEqual(await findTrainsBetween("NDLS", "NDLS", deps), []);
});

test("findConnectionsBetween finds buffered one-change itineraries only", async () => {
  const trains = {
    "10001": { train_number: "10001", train_name: "LEG1", category: "Express/Mail", classes: ["SL"], route: [
      { station_code: "AAA", station_name: "A", arrival: "-", departure: "08:00 (Day 1)", distance_km: 0 },
      { station_code: "PX", station_name: "PassThrough", arrival: "09:00 (Day 1)", departure: "09:00 (Day 1)", distance_km: 50 },
      { station_code: "HUB", station_name: "Hub", arrival: "10:00 (Day 1)", departure: "10:05 (Day 1)", distance_km: 100 },
      { station_code: "HUB2", station_name: "Hub2", arrival: "10:30 (Day 1)", departure: "10:35 (Day 1)", distance_km: 150 },
      { station_code: "CCC", station_name: "C", arrival: "12:00 (Day 1)", departure: "-", distance_km: 200 } ] },
    "10002": { train_number: "10002", train_name: "TIGHT", category: "Express/Mail", classes: ["SL"], route: [
      { station_code: "HUB", station_name: "Hub", arrival: "-", departure: "10:20 (Day 1)", distance_km: 0 },
      { station_code: "BBB", station_name: "B", arrival: "12:20 (Day 1)", departure: "-", distance_km: 120 } ] },
    "10003": { train_number: "10003", train_name: "GOOD", category: "Express/Mail", classes: ["SL"], route: [
      { station_code: "HUB", station_name: "Hub", arrival: "-", departure: "11:00 (Day 1)", distance_km: 0 },
      { station_code: "HUB2", station_name: "Hub2", arrival: "11:25 (Day 1)", departure: "11:30 (Day 1)", distance_km: 60 },
      { station_code: "BBB", station_name: "B", arrival: "13:00 (Day 1)", departure: "-", distance_km: 120 } ] },
    "10006": { train_number: "10006", train_name: "PASSTHROUGH", category: "Express/Mail", classes: ["SL"], route: [
      { station_code: "PX", station_name: "PassThrough", arrival: "-", departure: "09:30 (Day 1)", distance_km: 0 },
      { station_code: "BBB", station_name: "B", arrival: "11:30 (Day 1)", departure: "-", distance_km: 180 } ] },
    "10004": { train_number: "10004", train_name: "DAYBUG", category: "Express/Mail", classes: ["SL"], route: [
      { station_code: "AAA", station_name: "A", arrival: "-", departure: "08:00 (Day 2)", distance_km: 0 },
      { station_code: "HUB", station_name: "Hub", arrival: "10:00 (Day 1)", departure: "10:05 (Day 1)", distance_km: 100 } ] },
    "10005": { train_number: "10005", train_name: "REPAIRED", category: "Express/Mail", classes: ["SL"], route: [
      { station_code: "HUB", station_name: "Hub", arrival: "-", departure: "11:30 (Day 2)", distance_km: 0 },
      { station_code: "BBB", station_name: "B", arrival: "13:30 (Day 2)", departure: "-", distance_km: 120 } ] }
  };
  const stationTrains = async (code) => ({
    AAA: [["10001"], ["10004"]], BBB: [["10002"], ["10003"], ["10005"], ["10006"]],
    HUB: [["10001"], ["10002"], ["10003"], ["10004"], ["10005"]],
    HUB2: [["10001"], ["10003"]], PX: [["10001"], ["10006"]], CCC: [["10001"]]
  }[String(code).toUpperCase()] || []);
  const getTrain = async (n) => trains[String(n)] || null;
  const conns = await findConnectionsBetween("AAA", "BBB", { getTrain, getStationTrains: stationTrains });
  assert.equal(conns.length, 2); // 20-min buffer connection rejected, 60-min accepted
  assert.equal(conns[0].hub, "HUB");
  assert.equal(conns[0].leg1.train_number, "10001");
  assert.equal(conns[0].leg2.train_number, "10003");
  assert.equal(conns[0].layover_mins, 60);
  // Day-suffix time travel in 10004 repaired monotonic: dep Day2 08:00 -> arr Day1 10:00 +1 day
  // Same pair via HUB and HUB2 collapses to one card; 0-min pass-through hubPX rejected
  assert.equal(conns.filter((c) => c.leg1.train_number === "10001" && c.leg2.train_number === "10003").length, 1);
  assert.ok(!conns.some((c) => c.leg2.train_number === "10006"));
  const repaired = conns.find((c) => c.leg1.train_number === "10004");
  assert.ok(repaired);
  assert.equal(repaired.leg2.train_number, "10005");
  assert.equal(repaired.duration_mins, 330);
  assert.ok(conns.every((c) => c.duration_mins > 0));
});

test("shortformStatus matches the Python seat status rules", () => {
  assert.equal(shortformStatus("AVAILABLE-42"), "AVBL 42");
  assert.equal(shortformStatus("GNWL137/WL65"), "WL 65");
  assert.equal(shortformStatus("RLWL 12/RAC 3"), "WL 12");
  assert.equal(shortformStatus("RAC15"), "RAC 15");
  assert.equal(shortformStatus("NOT AVAILABLE"), "REGRET");
  assert.equal(shortformStatus("CURR_AVBL"), "CURR AVBL");
  assert.equal(shortformStatus(""), "—");
});

function fakeConfirmTrain() {
  return {
    trainNumber: "12951",
    trainName: "MUMBAI RAJDHANI",
    avlClasses: ["2A", "3A"],
    allowedQuotas: ["GN", "TQ"],
    runningDays: "1111111",
    fromStnCode: "MMCT",
    toStnCode: "NDLS",
    departureTime: "17:00",
    arrivalTime: "08:32",
    distance: 1384,
    duration: 932,
    availabilityCache: {
      "2A": {
        quota: "GN", availability: "RLWL16/WL11", availabilityDisplayName: "WL 11",
        fare: "3970", predictionPercentage: 29, predictionDisplayName: "Low Chance"
      }
    },
    availabilityCacheTatkal: {},
    availabilityCacheForQuota: {}
  };
}

test("normalizeTrainItem parses GN entries and applies TQ ARP / quota placeholders", () => {
  const today = new Date(2026, 11, 15);
  const tomorrow = new Date(2026, 11, 16);

  const gn = normalizeTrainItem(fakeConfirmTrain(), tomorrow, "GN", today);
  assert.equal(gn.availability["2A"].status, "WL 11");
  assert.equal(gn.availability["2A"].total_fare, 3970);
  assert.equal(gn.availability["2A"].cp_percentage, 29);
  assert.equal(gn.duration, "15h 32m");

  const farTq = normalizeTrainItem(fakeConfirmTrain(), new Date(2026, 11, 20), "TQ", today);
  assert.equal(farTq.availability["2A"].status, "ARP");
  assert.equal(farTq.availability["2A"].raw_status, "OUTSIDE TATKAL ARP");

  const ladies = normalizeTrainItem(fakeConfirmTrain(), tomorrow, "LD", today);
  assert.equal(ladies.availability["2A"].raw_status, "QUOTA NOT OFFERED");
});

const fixedNow = () => new Date(2026, 11, 15, 12, 0, 0);

test("availability client shares one route fetch per date across classes", async () => {
  let calls = 0;
  const fetchImpl = async () => {
    calls += 1;
    return { status: 200, json: async () => ({ data: { trainList: [fakeConfirmTrain()] } }) };
  };
  const client = createAvailabilityClient({ fetchImpl, now: fixedNow, retryDelayMs: 0 });

  const all = await client.getAllClasses("12951", "MMCT", "NDLS", "2026-12-16", ["2A", "3A"], "GN");
  assert.equal(calls, 6);
  assert.equal(all["2A"].dates.length, 6);
  assert.equal(all["2A"].dates[0].status, "WL 11");
  assert.equal(all["2A"].dates[0].date_label, "16 Dec");

  await client.getAvailability("12951", "MMCT", "NDLS", "2026-12-16", "2A", "GN");
  assert.equal(calls, 6);
});

test("availability client isolates a failed date and marks absent trains", async () => {
  const fetchImpl = async (url) => {
    const date = new URL(url).searchParams.get("dateOfJourney");
    if (date === "18-12-2026") return { status: 500, json: async () => ({}) };
    return { status: 200, json: async () => ({ data: { trainList: [fakeConfirmTrain()] } }) };
  };
  const client = createAvailabilityClient({ fetchImpl, now: fixedNow, retryDelayMs: 0 });
  const result = await client.getAvailability("12951", "MMCT", "NDLS", "2026-12-16", "2A", "GN");
  assert.equal(result.dates[2].status, "ERR");
  assert.equal(result.dates[0].status, "WL 11");

  const emptyClient = createAvailabilityClient({
    fetchImpl: async () => ({ status: 200, json: async () => ({ data: { trainList: [] } }) }),
    now: fixedNow,
    retryDelayMs: 0
  });
  const absent = await emptyClient.getAvailability("12951", "MMCT", "NDLS", "2026-12-16", "2A", "GN");
  assert.equal(absent.dates[0].status, "—");
  assert.equal(absent.dates[0].raw_status, "TRAIN NOT RUNNING");
});

function fakeLivePayload() {
  return {
    success: true,
    data: {
      trainNumber: "12951",
      status: "running",
      isLive: true,
      trackingMode: "real-time",
      startDate: "2026-12-15",
      delayMinutes: 19,
      lastUpdatedAt: "2026-12-15T20:30:53+05:30",
      currentLocation: {
        stationCode: "PAO", stationName: "Panoli", sequence: 68, status: "at-station",
        isHalt: false, distanceFromOriginKm: 304.72, segmentProgress: 0.36,
        speedKmh: 89.4, delayMinutes: 19
      },
      previousHalt: { stationCode: "ST", stationName: "Surat", sequence: 59, distance: 263.5 },
      nextHalt: { stationCode: "BRC", stationName: "Vadodara Jn", sequence: 83, distance: 393.4 },
      exceptions: [],
      train: {
        number: "12951",
        name: "Mumbai Central - New Delhi Tejas Rajdhani Express",
        type: "Rajdhani Express",
        runDays: ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        distance: 1386.5,
        duration: 932,
        avgSpeed: 89.3,
        totalHalts: 8,
        source: { code: "MMCT", name: "Mumbai Central" },
        destination: { code: "NDLS", name: "New Delhi" }
      },
      route: [
        {
          stationCode: "MMCT", stationName: "Mumbai Central", isHalt: true, status: "departed",
          scheduledDeparture: "2026-12-15T17:00:00+05:30", departureDay: 1, platform: "1", distance: 0
        },
        {
          stationCode: "BVI", stationName: "Borivali", isHalt: true, status: "departed",
          scheduledArrival: "2026-12-15T17:20:00+05:30", scheduledDeparture: "2026-12-15T17:22:00+05:30",
          actualArrival: "2026-12-15T17:36:47+05:30", actualDeparture: "2026-12-15T17:40:55+05:30",
          delayArrival: 17, delayDeparture: 19, provenance: "observed",
          arrivalDay: 1, departureDay: 1, platform: "6", distance: 29.8
        },
        {
          stationCode: "ST", stationName: "Surat", isHalt: true, status: "departed",
          scheduledArrival: "2026-12-15T19:43:00+05:30", scheduledDeparture: "2026-12-15T19:48:00+05:30",
          actualArrival: "2026-12-15T19:56:01+05:30", actualDeparture: "2026-12-15T20:04:29+05:30",
          delayArrival: 13, delayDeparture: 16, provenance: "observed",
          arrivalDay: 1, departureDay: 1, platform: "1", distance: 263.5
        },
        {
          stationCode: "BRC", stationName: "Vadodara Jn", isHalt: true, status: "upcoming",
          scheduledArrival: "2026-12-15T21:06:00+05:30", scheduledDeparture: "2026-12-15T21:16:00+05:30",
          actualArrival: "2026-12-15T21:20:00+05:30", delayArrival: 10, provenance: "predicted",
          arrivalDay: 1, departureDay: 1, platform: "2", distance: 393.4
        }
      ]
    }
  };
}

test("normalizeLivePayload maps RailRadar route, position and predicted times", () => {
  const live = normalizeLivePayload(fakeLivePayload(), "12951");
  assert.equal(live.train_number, "12951");
  assert.equal(live.train_status, "running");
  assert.equal(live.delay_minutes, 19);
  assert.equal(live.route, "MMCT → NDLS");
  assert.equal(live.current_station_code, "PAO");
  assert.equal(live.current_location.segment_progress, 0.36);
  assert.equal(live.previous_halt.station_code, "ST");
  assert.equal(live.next_halt.station_code, "BRC");
  assert.equal(live.stations.length, 4);

  const bvi = live.stations[1];
  assert.equal(bvi.scheduled_arrival, "17:20");
  assert.equal(bvi.actual_arrival, "17:36");
  assert.equal(bvi.delay_departure, 19);
  assert.equal(bvi.platform, "6");

  const brc = live.stations[3];
  assert.equal(brc.actual_arrival, "");
  assert.equal(brc.expected_arrival, "21:20");
  assert.equal(brc.status, "upcoming");

  assert.deepEqual(live.run_days, ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]);
  assert.equal(live.total_distance_km, 1386.5);
  assert.equal(live.duration_minutes, 932);
  assert.equal(live.avg_speed_kmh, 89.3);
  assert.equal(live.total_halts, 8);
  assert.equal(bvi.arrival_day, 1);
  assert.equal(bvi.departure_day, 1);
  assert.equal(distanceFraction(live.stations, 393.4), 1);
  assert.equal(distanceFraction(live.stations, null), null);
  assert.equal(distanceFraction([], 10), null);
});

test("istDateString uses the Asia/Kolkata calendar date", () => {
  const eveningUtc = new Date("2026-12-15T19:00:00Z"); // 00:30 IST on 16 Dec
  assert.equal(istDateString(0, eveningUtc), "2026-12-16");
  assert.equal(istDateString(1, eveningUtc), "2026-12-17");
});

test("live client builds haltsOnly/date URLs and maps errors", async () => {
  const seenUrls = [];
  const okClient = createLiveTrainClient({
    fetchImpl: async (url) => {
      seenUrls.push(String(url));
      return { ok: true, status: 200, json: async () => fakeLivePayload() };
    },
    now: () => new Date("2026-12-15T19:00:00Z")
  });
  const live = await okClient.getLiveStatus("12951", { startDay: 1 });
  assert.equal(live.train_status, "running");
  assert.match(seenUrls[0], /\/trains\/12951\/live\?/);
  assert.match(seenUrls[0], /haltsOnly=true/);
  assert.match(seenUrls[0], /date=2026-12-15/); // startDay 1 = yesterday in IST (16 Dec basis)

  const notFound = createLiveTrainClient({
    fetchImpl: async () => ({ ok: false, status: 404, json: async () => ({}) })
  });
  await assert.rejects(() => notFound.getLiveStatus("99999"), (err) => err.code === "TRAIN_NOT_FOUND");

  const notRunning = createLiveTrainClient({
    fetchImpl: async () => ({
      ok: true, status: 200,
      json: async () => ({ success: false, error: { code: "TRAIN_NOT_RUNNING", message: "Train does not run on this date." } })
    })
  });
  await assert.rejects(
    () => notRunning.getLiveStatus("12951", { date: "2026-12-20" }),
    (err) => err.code === "TRAIN_NOT_RUNNING"
  );
});

test("live client falls back to the proxy when the direct call fails", async () => {
  const seenUrls = [];
  let calls = 0;
  const client = createLiveTrainClient({
    proxyBase: "https://proxy.example/",
    fetchImpl: async (url) => {
      seenUrls.push(String(url));
      calls += 1;
      if (calls === 1) throw new TypeError("Failed to fetch");
      return { ok: true, status: 200, json: async () => fakeLivePayload() };
    }
  });
  const live = await client.getLiveStatus("12951");
  assert.equal(calls, 2);
  assert.match(seenUrls[1], /^https:\/\/proxy\.example\/api\/train-live\?number=12951/);
  assert.equal(live.train_number, "12951");
});

test("bento restyle hooks are present in the web assets", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  const css = read("railtools-web/styles.css");
  const html = read("railtools-web/index.html");

  assert.match(html, /JetBrains\+Mono/);
  assert.match(css, /\.pnr-pass \{/);
  assert.match(css, /\.bento-tiles/);
  assert.match(css, /\.st-row/);
  assert.match(app, /pnr-ticket/);
  assert.match(app, /bp-card/);
  assert.match(app, /data-st-filter/);
  assert.match(app, /bindStationFilters/);
});

function fakeRailRadarCoaches() {
  return {
    success: true,
    data: {
      trainNumber: "17209",
      trainName: "Seshadri Express",
      totalCoaches: 6,
      coachPosition: "ENG-LPR-GEN-S1-B1-SLRD",
      summary: { LOCO: 1, EOG: 1, GEN: 1, SL: 1, "3A": 1, SLRD: 1 },
      rake: [
        { position: 1, code: "ENG", category: "loco", className: "Locomotive Engine" },
        { position: 2, code: "LPR", category: "slrd", className: "Power Generator Car (EOG)" },
        { position: 3, code: "GEN", category: "gen", className: "General Unreserved (GS)", classType: "GEN", totalBerths: 90 },
        { position: 4, code: "S1", category: "sl", className: "Sleeper Class (SL)", classType: "SL", totalBerths: 80 },
        { position: 5, code: "B1", category: "3a", className: "AC 3-Tier (3A)", classType: "3A", totalBerths: 72 },
        { position: 6, code: "SLRD", category: "slrd", className: "Guard & Luggage Van (SLR)" }
      ],
      legs: [{ legIndex: 0, coaches: [{ code: "A1", category: "2a" }, { code: "B1", category: "3a" }] }],
      stationVariations: {
        stops: {
          VZA: { stationCode: "VZA", coaches: [{ code: "B1", category: "3a" }, { code: "A1", category: "2a" }] }
        }
      }
    }
  };
}

test("coach normalize maps RailRadar rake, extracts ENG, keeps unique positions", () => {
  const { normalizeRailRadar } = RailCoachPosition._test;
  const payload = fakeRailRadarCoaches();
  payload.data.legs = [];
  payload.data.stationVariations = { stops: {} };
  const out = normalizeRailRadar(payload, "17209");
  assert.deepEqual(out.coaches.map((c) => c.code), ["LPR", "GEN", "S1", "B1", "SLRD"]);
  assert.deepEqual(out.coaches.map((c) => c.kind), ["luggage", "general", "sleeper", "ac3", "luggage"]);
  assert.deepEqual(out.coaches.map((c) => c.position), [1, 2, 3, 4, 5]);
  assert.deepEqual(out.coaches.map((c) => c.detail), ["", "90 berths", "80 berths", "72 berths", ""]);
  assert.deepEqual(out.coaches.map((c) => c.chip), ["Generator", "General", "Sleeper", "3rd AC", "Luggage"]);
  assert.ok(out.locomotive);
  assert.equal(out.source, "RailRadar");
  assert.match(out.source_url, /railradar\.in\/train-status\/17209#screen=coach/);
});

test("coach formation prefers the current station variation after a reversal", () => {
  const { normalizeRailRadar } = RailCoachPosition._test;
  const atVza = normalizeRailRadar(fakeRailRadarCoaches(), "17209", "VZA");
  assert.deepEqual(atVza.coaches.map((c) => c.code), ["B1", "A1"]);
  const atOrigin = normalizeRailRadar(fakeRailRadarCoaches(), "17209", "");
  assert.deepEqual(atOrigin.coaches.map((c) => c.code), ["A1", "B1"]);
});

test("coach load fetches the RailRadar app backend and rejects on 404", async () => {
  const seenUrls = [];
  const payload = fakeRailRadarCoaches();
  payload.data.legs = [];
  payload.data.stationVariations = { stops: {} };
  const okFetch = async (url) => {
    seenUrls.push(String(url));
    return { ok: true, status: 200, json: async () => payload };
  };
  const data = await RailCoachPosition.load("17210", "", okFetch);
  assert.match(seenUrls[0], /^https:\/\/railradar\.in\/app\/v1\/trains\/17210\/coaches$/);
  assert.equal(data.coaches.length, 5);

  const missingFetch = async () => ({ ok: false, status: 404, json: async () => ({ success: false }) });
  await assert.rejects(() => RailCoachPosition.load("99999", "", missingFetch), /no coach composition/);
});

test("coach strip sits above the halt timeline in both themes, RailRadar only", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  const css = read("railtools-web/styles.css");
  const html = read("railtools-web/index.html");
  const coachJs = read("railtools-web/coach-position.js");

  const slotAt = app.indexOf('id="rr-coach-host"');
  const gridAt = app.indexOf('class="rr-live-grid"');
  assert.ok(slotAt > 0 && gridAt > slotAt, "coach slot must precede the halt timeline grid");
  assert.match(app, /RailCoachPosition\.mount\(document\.getElementById\("rr-coach-host"\), data,/);
  assert.match(css, /#rr-coach-host\s*\{\s*min-width:\s*0;/);
  assert.match(css, /\.coach-strip-scroll::-webkit-scrollbar-thumb/);
  assert.match(css, /\.coach-strip-train::after/);
  assert.match(css, /\[data-theme="light"\] \.coach-strip/);
  assert.match(css, /\.coach-unit\.guard/);
  assert.doesNotMatch(html, /rail-coach-api/);
  assert.doesNotMatch(coachJs, /trainmate/i);
});

test("station info loader uses 2-char shards", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const insights = read("railtools-web/insights.js");

  // Generated layout is station-info/{2-char}.json; the loader must extract
  // the station from the shard instead of returning the whole shard object.
  // The rsb renderer reads zone/platforms top-level from the profile info.
  assert.match(insights, /const shardName = code\.slice\(0, 2\)/);
  assert.match(insights, /d\?\.\[code\]/);
  assert.match(insights, /info\.zone/);
  assert.match(insights, /info\.platforms/);
});

test("tab switches push history entries so Back/Forward track tabs", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");

  assert.match(app, /history\.pushState\(null, "", `#\$\{valid\}`\)/);
  assert.doesNotMatch(app, /history\.replaceState\(null, "", `#\$\{valid\}`\)/);
  // Back/Forward arrives via hashchange and must not push again.
  assert.match(app, /addEventListener\("hashchange", \(\) => setTab\(location\.hash\.slice\(1\) \|\| "fare", false\)\)/);
});

test("mobile structural stylesheet is scoped to small screens only", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const html = read("railtools-web/index.html");
  const mobileCss = read("railtools-web/mobile.css");
  const app = read("railtools-web/app.js");

  assert.match(html, /<link rel="stylesheet" href="mobile\.css\?v=[^"]*" media="screen and \(max-width: 820px\)">/);
  assert.match(html, /href="styles\.css\?v=[^"]*"/);
  const stylesLinkAt = html.indexOf('href="styles.css');
  const mobileLinkAt = html.indexOf('href="mobile.css');
  assert.ok(
    stylesLinkAt !== -1 && mobileLinkAt !== -1 && stylesLinkAt < mobileLinkAt,
    "mobile.css must load after styles.css for cascade order"
  );

  // PNR digit circles shrink to fit the card instead of overflowing it.
  assert.match(mobileCss, /\.pnr-bar\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/);
  assert.match(mobileCss, /\.pnr-slots\s*\{[^}]*width:\s*100%/);
  assert.match(mobileCss, /\.pnr-slot\s*\{[^}]*flex:\s*1 1 0/);
  assert.match(mobileCss, /\.pnr-slot\s*\{[^}]*aspect-ratio:\s*1/);
  assert.match(mobileCss, /\.pnr-slot\s*\{[^}]*width:\s*auto !important/);
  assert.match(mobileCss, /font-size:\s*16px/);
  assert.match(mobileCss, /\.refresh-pill\s*\{[^}]*flex:\s*0 0 auto/);
  assert.match(mobileCss, /\.refresh-pill\s*\{[^}]*white-space:\s*nowrap/);
  assert.match(mobileCss, /min-width:\s*0/);
  assert.match(app, /matchMedia\("\(max-width: 820px\)"\)/);
  assert.match(app, /scrollIntoView\(\{ inline: "nearest", block: "nearest" \}\)/);

  // Mobile restructure: bottom nav replaces the top tab row; the flip clock
  // leaves the header; panels/charts are clamped to the viewport width.
  assert.match(html, /viewport-fit=cover/);
  assert.match(html, /id="mobile-nav"/);
  assert.match(html, /class="tab mnav-btn active" data-tab="fare"/);
  assert.match(html, /class="tab mnav-btn" data-tab="pnr"/);
  assert.match(html, /class="tab mnav-btn" data-tab="live"/);
  assert.match(html, /class="tab mnav-btn" data-tab="trains"/);
  // Bottom nav carries ALL 9 tabs in current-ranking order (More expanded
  // in place); the More button/sheet no longer exist.
  assert.match(html, /class="tab mnav-btn" data-tab="refund"/);
  assert.match(html, /class="tab mnav-btn" data-tab="station"/);
  assert.match(html, /class="tab mnav-btn" data-tab="station-info"/);
  assert.match(html, /class="tab mnav-btn" data-tab="train"/);
  assert.match(html, /class="tab mnav-btn" data-tab="map"/);
  assert.doesNotMatch(html, /mnav-more-btn|mobile-more-sheet|mobile-more-backdrop/);
  const navAt = html.indexOf('id="mobile-nav"');
  const navOrder = ["fare", "pnr", "live", "trains", "refund", "station", "station-info", "train", "map"]
    .map((t) => html.indexOf(`data-tab="${t}"`, navAt));
  assert.ok(
    navAt !== -1 && navOrder.every((v, i) => v > navAt && (i === 0 || v > navOrder[i - 1])),
    "mobile nav must list all 9 tabs in current-ranking order"
  );
  assert.match(html, /id="mobile-summary-bar"/);
  assert.match(mobileCss, /\.tabs\s*\{[^}]*display:\s*none/);
  // Clock is restored on mobile: pill not hidden, compact <=560px sizing back.
  assert.doesNotMatch(mobileCss, /\.ist-pill\s*\{[^}]*display:\s*none/);
  assert.match(mobileCss, /\.fc-digit\s*\{[^}]*width:\s*16px;[^}]*height:\s*22px/);
  assert.match(mobileCss, /\.mobile-nav\s*\{[^}]*position:\s*fixed/);
  assert.match(mobileCss, /\.mobile-nav\s*\{[^}]*overflow-x:\s*auto/);
  assert.match(mobileCss, /\.mobile-nav \.mnav-btn\s*\{[^}]*flex:\s*0 0 auto/);
  assert.doesNotMatch(mobileCss, /mobile-more/);
  assert.match(mobileCss, /safe-area-inset-bottom/);
  assert.match(mobileCss, /\.dd-panel\s*\{[^}]*max-width:\s*calc\(100vw - 24px\)/s);
  assert.match(mobileCss, /\.ri-hchart\s*\{[^}]*min-width:\s*0/);
  assert.match(mobileCss, /overflow-x:\s*clip/);
  assert.doesNotMatch(mobileCss, /existing code/);
  assert.match(app, /function initMobileChrome\(\)/);
  assert.match(app, /function updateMobileSummary\(\)/);
  assert.doesNotMatch(app, /mnav-more-btn|mobile-more|primaryTabs/);
  // Live Train rides the same sticky strip: mirrored from the rendered
  // .rr-stat tiles, observed for auto-refresh re-renders, Details button.
  assert.match(app, /activeId === "live-tool"/);
  assert.match(app, /\["fare-result", "refund-result", "live-result"\]/);
  assert.match(app, /stat\("Live Status"\)/);
  assert.match(app, /stat\("Current Location"\)/);
  assert.match(app, /stat\("Next Halt \+ ETA"\)/);
  assert.match(app, /"Details ↓"/);
  assert.match(app, /codeMatch/);
  assert.match(mobileCss, /\.mobile-summary-value\.is-live\s*\{[^}]*font-size:\s*16px/);
  assert.match(mobileCss, /\.mobile-summary-value\.is-late\s*\{[^}]*color:\s*var\(--amber\)/);
  assert.match(mobileCss, /\.mobile-summary-value\.is-severe\s*\{[^}]*color:\s*var\(--red\)/);
  assert.match(mobileCss, /\.mobile-summary-value\.is-ontime\s*\{[^}]*color:\s*var\(--green\)/);
  // Details on the live strip centres the current-station timeline row
  // (shared helper with the timeline's floating jump button).
  assert.match(app, /function scrollToLiveCurrent\(\)/);
  assert.match(app, /activeId === "live-tool" && scrollToLiveCurrent\(\)/);
  assert.match(app, /\$\("rr-jump-current"\)\?\.addEventListener\("click", \(\) => \{\s*scrollToLiveCurrent\(\);/);
});

test("station info renderer falls back to arr/dep hourlies and graph nearby", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const insights = read("railtools-web/insights.js");

  assert.match(insights, /info\.nearest_by_grade \|\| info\.nearby_by_grade/);
  assert.match(insights, /Array\.isArray\(info\.arr_h\)/);
  assert.match(insights, /Trains indexed/);
  assert.match(insights, /No trains indexed in the local timetable/);
});

test("station info tab shows the insights block first, schedule below", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");

  assert.doesNotMatch(app, /stationProfileHeader/);
  assert.doesNotMatch(app, /station-nameboard/);
  assert.match(app, /<div id="station-info-insights"><\/div>\$\{stationScheduleHtml\(station, stationTrains\)\}/);
  // Station tab shows only the live board: no insights block mount there.
  assert.doesNotMatch(app, /mountStationInfo/);
  assert.doesNotMatch(app, /station-info-mount/);
});

test("map projection, live interpolation and zone colours are sane", () => {
  const { project, interpolate, zoneColor, scaleBarKm, graticuleLines, gradeMinScale, composeSegmentGeom } = RailMapView._test;
  const [x, y] = project(77.22, 28.64); // NDLS
  assert.ok(x > 0 && y < 0);
  assert.deepEqual(interpolate([77, 28], [78, 29], 0.5), [77.5, 28.5]);
  assert.deepEqual(interpolate([77, 28], [78, 29], 2), [78, 29]); // clamped
  const { pointAlongPolyline } = RailMapView._test;
  const bent = [[0, 0], [3, 0], [3, 4]]; // arc lengths 3 + 4
  assert.deepEqual(pointAlongPolyline(bent, 0), [0, 0]);
  assert.deepEqual(pointAlongPolyline(bent, 1), [3, 4]);
  assert.deepEqual(pointAlongPolyline(bent, 0.5), [3, 0.5]); // 3.5 along: 3 + 0.5 up
  assert.deepEqual(pointAlongPolyline(bent, 2), [3, 4]); // clamped
  assert.equal(pointAlongPolyline(null, 0.5), null);
  // composeSegmentGeom: direct edge wins; missing direct edge composes via intermediates
  const cNodes = [[0, 0], [1, 0], [1, 1], [2, 1], [9, 9]];
  const cEdges = [[0, 1], [1, 3], [1, 2], [0, 3]];
  const cGeoms = [null, [[1, 0], [2, 0], [2, 1]], [[1, 0], [1, 1]], null]; // direct 0-3 edge exists but has no geometry
  const directSeg = composeSegmentGeom(cEdges, cGeoms, cNodes, 1, 3);
  assert.equal(directSeg.composed, false);
  assert.deepEqual(directSeg.pts, [[1, 0], [2, 0], [2, 1]]);
  const compSeg = composeSegmentGeom(cEdges, cGeoms, cNodes, 0, 3);
  assert.equal(compSeg.composed, true);
  assert.deepEqual(compSeg.pts, [[0, 0], [1, 0], [2, 0], [2, 1]]);
  const revSeg = composeSegmentGeom(cEdges, cGeoms, cNodes, 3, 0);
  assert.deepEqual(revSeg.pts, [[2, 1], [2, 0], [1, 0], [0, 0]]);
  assert.equal(composeSegmentGeom(cEdges, cGeoms, cNodes, 0, 4), null); // isolated node
  const sb = scaleBarKm(30, 20);
  assert.ok([10, 20, 50, 100, 200, 250, 500, 1000, 2000].includes(sb.km));
  assert.ok(sb.px > 30 && sb.px <= 190);
  const gr = graticuleLines(68.5, 97.2, 8.5, 35.4, 2);
  assert.equal(gr.lons[0], 70);
  assert.equal(gr.lats[0], 10);
  assert.ok(gr.lats.includes(34));
  assert.ok(gradeMinScale("A+") < gradeMinScale("A") && gradeMinScale("A") < gradeMinScale("O"));
  assert.notEqual(zoneColor("NR"), zoneColor("SCR"));
  assert.equal(zoneColor("XX"), zoneColor("Unknown"));
});

test("network map defaults to single-colour lines", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const html = read("railtools-web/index.html");
  const mv = read("railtools-web/map-view.js");
  assert.doesNotMatch(html, /id="map-zone-toggle" checked/);
  assert.match(mv, /this\.zoneMode = false;/);
});

test("trains tab does not invent classes when static data has none", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  assert.doesNotMatch(app, /classes\.length \? train\.classes : \["1A"/);
  assert.match(app, /Classes not listed for this train/);
  assert.match(app, /dt\.status !== "—"/);
  assert.match(app, /AVAIL\.searchRoute\(fromCode, toCode, searchDate, searchQuota\)/);
  assert.match(app, /date filter unavailable/);
});

test("pnr input is round circles without 3-7 grouping, ticket result has no brand footer", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const html = read("railtools-web/index.html");
  const app = read("railtools-web/app.js");
  const css = read("railtools-web/styles.css");
  assert.doesNotMatch(html, /3 \+ 7 format/);
  assert.doesNotMatch(html, /pnr-sep/);
  assert.match(css, /\.pnr-slot \{[^}]*border-radius:\s*50%/s);
  assert.match(css, /\.pnr-slot\.is-next/);
  assert.match(css, /\.pnr-pass \{[^}]*max-width:\s*460px/);
  assert.match(app, /refreshPnrNext/);
  assert.match(app, /pnr-pass/);
  assert.doesNotMatch(app, /Powered by|ConfirmTKT returned|Could not reach ConfirmTKT|ConfirmTKT sent/);
});

test("state boundaries normalize Polygon/MultiPolygon with label points", () => {
  const { normalizeBoundaries } = RailMapView._test;
  const out = normalizeBoundaries({
    type: "FeatureCollection",
    features: [
      {
        type: "Feature",
        properties: { name: "Goa", latitude: 15.3, longitude: 74.1 },
        geometry: { type: "Polygon", coordinates: [[[73, 15], [74, 15], [74, 16], [73, 16], [73, 15]]] }
      },
      {
        type: "Feature",
        properties: { name: "Andaman and Nicobar" },
        geometry: {
          type: "MultiPolygon",
          coordinates: [[[[92, 10], [93, 10], [93, 11], [92, 11], [92, 10]]], [[[93, 12], [94, 12], [93.5, 13], [93, 12]]]]
        }
      }
    ]
  });
  assert.equal(out.length, 2);
  assert.equal(out[0].polygons.length, 1);
  assert.equal(out[0].lat, 15.3);
  assert.equal(out[1].polygons.length, 2);
  assert.ok(isFinite(out[1].lat) && isFinite(out[1].lng)); // centroid fallback
});

test("bundled state boundaries show the full northern extent (SOI source)", () => {
  const geojson = JSON.parse(fs.readFileSync(path.join(root, "data/reference/india-states-simplified.geojson"), "utf8"));
  const byName = new Map(geojson.features.map((f) => [f.properties.name, f]));
  assert.equal(geojson.features.length, 36);
  const boundsOf = (name) => {
    const g = byName.get(name).geometry;
    const polys = g.type === "MultiPolygon" ? g.coordinates : [g.coordinates];
    const pts = polys.flatMap((poly) => poly.flatMap((ring) => ring));
    return {
      minLon: Math.min(...pts.map((p) => p[0])), maxLon: Math.max(...pts.map((p) => p[0])),
      minLat: Math.min(...pts.map((p) => p[1])), maxLat: Math.max(...pts.map((p) => p[1]))
    };
  };
  const jk = boundsOf("Jammu and Kashmir");
  const ladakh = boundsOf("Ladakh");
  // Union must reach the full claimed extent (Natural Earth LoC data topped
  // out at 34.77N for J&K and 79.62E for Ladakh).
  assert.ok(Math.max(jk.maxLat, ladakh.maxLat) > 36.5, `north extent ${Math.max(jk.maxLat, ladakh.maxLat)}`);
  assert.ok(Math.min(jk.minLon, ladakh.minLon) < 73.5, `west extent ${Math.min(jk.minLon, ladakh.minLon)}`);
  assert.ok(ladakh.maxLon > 79.8, `Aksai Chin extent ${ladakh.maxLon}`);
  assert.ok(boundsOf("Arunachal Pradesh").maxLon > 97.2);
});

test("map zoom controls are wired in embed and live maps", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  const css = read("railtools-web/styles.css");
  const mapView = read("railtools-web/map-view.js");

  assert.match(app, /data-map-zoom="in"/);
  assert.match(app, /wireMapControls\(host, embedMapView, codes\)/);
  assert.match(app, /wireMapControls\(host, liveMapView, codes\)/);
  assert.match(css, /\.map-zoom-controls/);
  assert.match(mapView, /_pinch/); // two-pointer pinch zoom
});

test("renamed-station aliases merge into canonical profiles in the builder", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const builder = read("scripts/build_railtools_pages.py");

  assert.match(builder, /STATION_ALIASES/);
  assert.match(builder, /"VGLJ": \["JHS"\]/);
  assert.match(builder, /"PRYJ": \["ALD"\]/);
  assert.match(builder, /"MMCT": \["BCT"\]/);
  assert.match(builder, /ALIAS_TO_CANONICAL/);
  // Distinct neighbours must not be merged.
  assert.doesNotMatch(builder, /"LJN": \["LKO"\]/);
  assert.doesNotMatch(builder, /"VGLJ": \[[^\]]*"JHSA"/);
});

test("network map is wired into Train Info, overlay and the page builder", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  const html = read("railtools-web/index.html");
  const builder = read("scripts/build_railtools_pages.py");

  assert.match(builder, /def build_map_data/);
  assert.match(builder, /map-nodes\.json/);
  assert.match(builder, /map-edges\.json/);
  assert.match(builder, /india-states\.json/);
  assert.match(app, /setBoundaries\(data\.boundaries\)/);
  assert.match(app, /setStateBorders\(e\.target\.checked\)/);
  assert.match(html, /id="map-state-toggle" checked/);
  assert.match(app, /mountTrainMap\(result, train, token\)/);
  assert.match(app, /mountLiveMap\(result, data\)/);
  assert.match(app, /id="rr-live-map-host"/);
  assert.doesNotMatch(app, /liveCorridor/);
  assert.doesNotMatch(app, /rr-corridor/);
  assert.match(html, /id="map-overlay"/);
  assert.match(html, /map-view\.js/);
});

test("PNR result renders the digital ticket (Concept 01)", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  const css = read("railtools-web/styles.css");

  // Ticket structure: status pill, route timeline, copyable PNR strip,
  // perforation, passenger/chart/fare blocks, and the four mockup actions.
  assert.match(app, /class="pnr-pass"/);
  assert.match(app, /pnr-status-pill \$\{overallClass\}/);
  assert.match(app, /id="pnr-copy-number"/);
  assert.match(app, /id="pnr-act-running">Live Train Status/);
  assert.match(app, /id="pnr-act-coach">Coach Position/);
  assert.match(app, /id="pnr-act-schedule">Train Schedule/);
  assert.match(app, /id="pnr-act-share">Share Ticket/);
  assert.match(app, /navigator\.share/);

  // ConfirmTKT payload fields the ticket relies on.
  assert.match(app, /"currentBerthCode", "bookingBerthCode"/);
  assert.match(app, /"ticketFare", "bookingFare"/);
  assert.match(app, /"destinationDoj"/);
  assert.match(app, /"arrivalTime", "arrTime"/);
  assert.match(app, /"expectedPlatformNo"/);

  // Helpers: overall status, berth-type and class/quota labels, route times
  // with static-timetable fallback for anything the payload omits.
  assert.match(app, /function pnrOverallStatus\(passengers\)/);
  assert.match(app, /label: "CNF • CONFIRMED"/);
  assert.match(app, /PARTIAL CNF •/);
  assert.match(app, /"LB": "Lower Berth"/);
  assert.match(app, /"3A": "AC 3-Tier"/);
  assert.match(app, /async function pnrRouteTimes\(data, srcCode, dstCode\)/);
  assert.match(app, /STATIC\.loadTrain\(trainNumber\)/);

  // Fare block renders only when the payload carries a fare.
  assert.match(app, /const fareBlock = data\.fare \?/);

  // Ticket CSS replaces the old blue stub; dead bento styles are gone.
  assert.match(css, /\.pnr-pass \{/);
  assert.match(css, /\.pnr-pass-seam-line \{/);
  assert.match(css, /\.pnr-pass-notch\.is-top \{/);
  assert.match(css, /@media \(min-width: 1024px\) \{[^}]*\.pnr-pass \{ max-width: 980px; \}/s);
  assert.match(css, /\.pnr-status-pill\.is-cnf|\.pnr-status-pill \{/);
  assert.doesNotMatch(css, /\.pnr-bento/);
  assert.doesNotMatch(css, /\.pnr-stub-/);
  assert.doesNotMatch(app, /pnr-stub-/);

  // Responsive themed ticket: stacked base, side-by-side stub/detail/footer
  // at >=1024px, duration pill + copy label desktop-only, pax chips/scroll.
  assert.match(app, /class="pnr-pass-main"/);
  assert.match(app, /class="pnr-pass-stub"/);
  assert.match(app, /class="pnr-pass-seam"/);
  assert.match(app, /class="pnr-pass-detail"/);
  assert.match(app, /class="pnr-pass-footer"/);
  assert.match(app, /pnr-pass-duration/);
  assert.match(app, /pnr-pax-chip/);
  assert.match(app, /Side Lower \(Shared\)/);
  assert.match(app, /Expected by .*IST today\./);
  assert.match(app, /Auto-refund if unconfirmed/);
  assert.match(css, /--pnr-bg: var\(--surface\)/);
  assert.match(css, /--pnr-live-bg: var\(--accent\)/);
  assert.match(css, /\.pnr-pass-paxlist::-webkit-scrollbar/);
  assert.doesNotMatch(css, /\.pnr-pass \{[^}]*#f7f8fa/);
});

test("trains + seats shows running days (frequency pill + day strip)", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  const css = read("railtools-web/styles.css");
  const availApi = read("railtools-web/availability-api.js");

  // The availability client already parses ConfirmTKT runningDays.
  assert.match(availApi, /running_days: String\(trainRaw\.runningDays/);
  assert.match(availApi, /run_days: runningDaysDict\(trainRaw\.runningDays\)/);

  // Static fallback carries run_days from the timetable shards.
  const builder = read("scripts/build_railtools_pages.py");
  assert.match(builder, /"run_days": record\.get\("run_days"\) or \[\]/);
  const staticApi = read("railtools-web/static-api.js");
  assert.match(staticApi, /run_days: train\.run_days \|\| \[\]/);

  // Direct-train search merges run days from the live route result.
  assert.match(app, /const liveDays = live\.run_days && Object\.values\(live\.run_days\)\.some\(Boolean\) \? live\.run_days : t\.run_days/);

  // Shared helpers: frequency from rrRunDays, pill + M T W T F S S strip,
  // and the searched-date weekday marker.
  assert.match(app, /function runsInfo\(trainLike\)/);
  assert.match(app, /function runsHtml\(trainLike, selectedWeekday = -1\)/);
  assert.match(app, /class="runs-pill"/);
  assert.match(app, /class="runs-strip"/);
  assert.match(app, /function weekdayMonFirst\(isoDate\)/);
  assert.match(app, /runsHtml\(train, selectedWeekday\)/);

  // No run data (static-only fallback) renders nothing.
  assert.match(app, /if \(!info\) return "";/);

  // Connection legs get slots filled from one grouped searchRoute per
  // unique (from, to, legDate) pair.
  assert.match(app, /data-runs-slot/);
  assert.match(app, /slot\.innerHTML = runsHtml\(live, weekdayMonFirst\(date\)\)/);

  assert.match(css, /\.runs-pill \{/);
  assert.match(css, /\.runs-strip i\.is-on/);
  assert.match(css, /\.runs-strip i\.is-selected/);
});

test("PNR coach position button highlights the passenger coach in the live rake", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  const coachJs = read("railtools-web/coach-position.js");

  // PNR button stashes the first allotted coach, Live mount consumes it once.
  assert.match(app, /pendingCoachHighlight = \(passengers\.find\(\(p\) => p\.coach\)\?\.coach \|\| null\)/);
  assert.match(app, /highlightCoach: pendingCoachHighlight/);
  assert.match(app, /pendingCoachHighlight = null;/);

  // mount/render accept and apply the highlight by coach code.
  assert.match(coachJs, /function mount\(host, data, options = \{\}\)/);
  assert.match(coachJs, /options\?\.highlightCoach/);
  assert.match(coachJs, /function render\(host, data, highlightCoach = null\)/);
  assert.match(coachJs, /c\.code === String\(highlightCoach\)\.trim\(\)\.toUpperCase\(\)/);
  assert.match(coachJs, /selectCoach\(highlighted\.position\)/);
});

test("topbar flip clock is well-formed and themed", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const html = read("railtools-web/index.html");
  const css = read("railtools-web/styles.css");
  const app = read("railtools-web/app.js");

  assert.match(html, /id="flip-clock-host" data-compact="true"/);
  assert.match(html, /<script src="flip-clock\.js(?:\?v=[^"]*)?"><\/script>/);
  assert.doesNotMatch(html, /id="ist-clock"/);
  assert.doesNotMatch(app, /updateIstClock/);

  // The IST tag must not be stranded outside .ist-pill by a premature close.
  const pillAt = html.indexOf('class="ist-pill"');
  const hostAt = html.indexOf('id="flip-clock-host"');
  const tagAt = html.indexOf('class="ist-tag"');
  assert.ok(pillAt > 0 && hostAt > pillAt, "flip-clock host must sit inside .ist-pill");
  assert.ok(tagAt === -1 || tagAt > hostAt, "ist-tag, if present, must follow the host inside the pill");

  // Default (dark) theme gets the gold clock vars; light theme overrides.
  assert.match(css, /:root:not\(\[data-theme="light"\]\) \.flip-clock/);
  assert.match(css, /\[data-theme="light"\] \.flip-clock/);
  assert.match(css, /\.ist-pill \{ width: auto; height: auto;/);

  // Compact Stacked: meta row (date + dot/IST), 21x26 tiles, hinge seam and
  // notches, muted seconds, and a year-less date line.
  const flipJs = read("railtools-web/flip-clock.js");
  assert.match(flipJs, /className = "fc-meta"/);
  assert.match(flipJs, /className = "fc-status"/);
  assert.match(flipJs, /<span class="fc-tz">IST<\/span>/);
  assert.doesNotMatch(flipJs, /\$\{year\} IST/);
  assert.match(flipJs, /msToNextSecond/);
  assert.match(css, /\.fc-digit \{[^}]*width: 21px;[^}]*height: 26px;/s);
  assert.match(css, /\.fc-digit::after \{/);
  assert.match(css, /\.fc-digit::before \{/);
  assert.match(css, /\.fc-group\[data-group="ss"\] \.fc-digit \{/);
  assert.match(css, /\.ist-pill:has\(> #flip-clock-host\)/);

  // Light clock tracks the Daylight theme tokens, not cool slate literals.
  assert.match(css, /\[data-theme="light"\] \.flip-clock \{[^}]*--clock-bg: var\(--surface\)/s);
  assert.match(css, /--clock-border: var\(--line\)/);
  assert.match(css, /--clock-digit: var\(--ink\)/);
  assert.match(css, /--clock-digit-sec: var\(--accent\)/);
  assert.doesNotMatch(css, /--clock-bg: #f8fafc|--clock-digit: #0f172a|--clock-border: #cbd5e1|--flap-notch: #94a3b8/);
});

test("alternate seat finder ranks statuses and probes upstream with D-1 rollover", async () => {
  const { classifyStatus, createAlternateSeatFinder, StationIndex } = RailAlternates;
  const cmp = (a, b) => (a[0] - b[0]) || (a[1] - b[1]);
  assert.ok(cmp(classifyStatus("AVBL 25", "AVAILABLE-0025"), classifyStatus("RAC 6", "RAC6/RAC6")) < 0);
  assert.ok(cmp(classifyStatus("RAC 6", "RAC6/RAC6"), classifyStatus("WL 10", "GNWL12/WL10")) < 0);
  assert.ok(cmp(classifyStatus("WL 10", "GNWL12/WL10"), classifyStatus("WL 4", "RLWL5/WL4")) < 0);
  assert.ok(cmp(classifyStatus("WL 4", "RLWL5/WL4"), classifyStatus("WL 2", "PQWL3/WL2")) < 0);

  const calls = [];
  const mkTrain = (status, raw, fare) => ({
    train_number: "12863", train_name: "HWH SMVB EXP", classes: ["3A"],
    availability: { "3A": { status, raw_status: raw, total_fare: fare } },
  });
  const availabilityClient = {
    async searchRoute(frm, to, dateStr, quota) {
      calls.push([frm, to, dateStr, quota]);
      if (frm === "BZA" && to === "SBC" && dateStr === "2026-12-26") {
        const t = mkTrain("AVBL 19", "AVAILABLE-0019", 1180);
        return { error: null, trains: [t], by_train: { "12863": t } };
      }
      if (frm === "OGL" && to === "KJM" && dateStr === "2026-12-27") {
        const t = mkTrain("RAC 4", "RAC4/RAC4", 960);
        return { error: null, trains: [t], by_train: { "12863": t } };
      }
      return { error: null, trains: [], by_train: {} };
    },
  };
  const stop = (code, arr, dep, km) => ({ station_code: code, station_name: code, arrival: arr, departure: dep, distance_km: km });
  const staticApi = {
    async loadTrain() {
      return {
        train_number: "12863", train_name: "HWH SMVB EXP", category: "Superfast", classes: ["3A"],
        route: [
          stop("HWH", "SRC", "20:35 (Day 1)", 0),
          stop("BZA", "22:50 (Day 2)", "23:05 (Day 2)", 1220),
          stop("OGL", "01:10 (Day 3)", "01:12 (Day 3)", 1358),
          stop("RU", "05:15 (Day 3)", "05:25 (Day 3)", 1610),
          stop("KJM", "09:40 (Day 3)", "09:42 (Day 3)", 1915),
          stop("SBC", "10:30 (Day 3)", "DSTN", 1930),
        ],
      };
    },
  };
  const fareCalc = {
    async calculateFare({ from, to }) {
      const fares = { "OGL|SBC": 980, "BZA|SBC": 1180, "HWH|SBC": 1950, "OGL|KJM": 960, "OGL|RU": 560, "RU|SBC": 610 };
      return { total: fares[`${from}|${to}`] ?? 1000 };
    },
  };
  const meta = (code, name, state, district, zone, count, lat, lng) =>
    ({ code, name, state, district, zone, count, lat, lng, station_type: "passenger" });
  const stationIndex = new StationIndex([
    meta("HWH", "Howrah", "West Bengal", "Howrah", "ER", 300, 22.58, 88.34),
    meta("BZA", "Vijayawada", "Andhra Pradesh", "Krishna", "SCR", 260, 16.51, 80.62),
    meta("OGL", "Ongole", "Andhra Pradesh", "Prakasam", "SCR", 95, 15.5, 80.05),
    meta("RU", "Renigunta", "Andhra Pradesh", "Tirupati", "SCR", 140, 13.63, 79.51),
    meta("KJM", "Krishnarajapuram", "Karnataka", "Bangalore", "SWR", 130, 13.0, 77.68),
    meta("SBC", "KSR Bengaluru", "Karnataka", "Bangalore", "SWR", 240, 12.97, 77.57),
  ]);
  const finder = createAlternateSeatFinder({ availabilityClient, staticApi, fareCalc, stationIndex, probeDelay: 0 });
  const direct = {
    error: null,
    trains: [mkTrain("WL 18", "PQWL24/WL18", 980)],
    by_train: { "12863": mkTrain("WL 18", "PQWL24/WL18", 980) },
  };
  const scan = await finder.scan("OGL", "SBC", "2026-12-27", { quota: "GN", clsCode: "3A", directResult: direct });
  assert.equal(scan.error, null);
  assert.ok(calls.some((c) => c[0] === "BZA" && c[1] === "SBC" && c[2] === "2026-12-26" && c[3] === "GN"),
    "expected D-1 rollover probe BZA->SBC on 2026-12-26");
  assert.equal(scan.alternates[0].strategy, "upstream");
  assert.equal(scan.alternates[0].bookFrom, "BZA");
  assert.equal(scan.alternates[0].fareDelta, 200);
  assert.equal(scan.alternates[0].boardingEligible, true);
  assert.ok(scan.alternates.some((o) => o.strategy === "nearby_dest" && o.bookTo === "KJM"));

  // UI hooks + builder coords in the station index.
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const app = read("railtools-web/app.js");
  const html = read("railtools-web/index.html");
  const builder = read("scripts/build_railtools_pages.py");
  assert.match(html, /<script src="alternate-seats\.js(?:\?v=[^"]+)?"><\/script>/);
  assert.match(app, /data-alt-train=/);
  assert.match(app, /id="trains-alt-scan"/);
  assert.match(app, /runAlternatesScan\(/);
  assert.match(builder, /round\(lat, 4\) if lat is not None else None/);
});

test("MapExplorer palettes, filters, boundary rings, and tab wiring", () => {
  const RailMapExplorer = require("../railtools-web/map-explorer.js");
  const { project, getPalette, matchesFilters, normalizeBoundaryRings } = RailMapExplorer._test;

  const dark = getPalette(false);
  const light = getPalette(true);
  assert.equal(dark.bg, "#0B0D11");
  assert.equal(light.bg, "#EDEAE0");
  assert.equal(dark.accent, "#F59E0B");
  assert.equal(light.accent, "#B45309");
  assert.notEqual(dark.zones.NR, light.zones.NR);

  const [px, py] = project(28.64, 77.22);
  assert.ok(px > 0 && px < 1);
  assert.ok(py > 0 && py < 1);

  const hub = { code: "NDLS", name: "New Delhi", zone: "NR", grade: "A+", opCat: "passenger", state: "Delhi", district: "Central", isNew: false };
  const shed = { code: "KYNE", name: "Kalyan Shed", zone: "CR", grade: "O", opCat: "loco_shed", state: "Maharashtra", district: "Thane", isNew: false };
  const rgNew = { code: "AAGH", name: "Antagarh", zone: "SECR", grade: "O", opCat: "passenger", state: "Chhatisgarh", district: "Kanker", isNew: true };

  assert.equal(matchesFilters(hub, { preset: "hubs" }), true);
  assert.equal(matchesFilters(shed, { preset: "hubs" }), false);
  assert.equal(matchesFilters(shed, { preset: "ops" }), true);
  assert.equal(matchesFilters(hub, { preset: "ops" }), false);
  assert.equal(matchesFilters(rgNew, { preset: "new166" }), true);
  assert.equal(matchesFilters(hub, { preset: "new166" }), false);
  assert.equal(matchesFilters(hub, { preset: "all", activeZone: "NR", activeGrade: "A+", query: "delhi" }), true);
  assert.equal(matchesFilters(hub, { preset: "all", activeZone: "WR" }), false);

  const rings = normalizeBoundaryRings([{ polygons: [[[[70, 20], [72, 22]]]] }]);
  assert.equal(rings.length, 1);
  assert.equal(rings[0].length, 2);

  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const html = read("railtools-web/index.html");
  const app = read("railtools-web/app.js");
  const builder = read("scripts/build_railtools_pages.py");
  assert.match(html, /data-tab="map"/);
  assert.match(html, /id="map-tool"/);
  assert.match(html, /<script src="map-explorer\.js\?v=map-explorer-20261226-1"><\/script>/);
  assert.match(app, /railtools:themechange/);
  assert.match(app, /validTabs\.push\("map"\)/);
  assert.match(app, /ensureMapExplorer\(\)\?\.init\(\)/);
  assert.match(builder, /railgrid_geo_coords\.json/);
  assert.match(builder, /operational_category/);
});

test("Tatkal auto-fetches live fetchAvailability, accepts aliases, prioritizes ARP, and uses per-train refresh", async () => {
  // 1) Alias tolerance inside availabilityCacheTatkal + ARP ahead of QUOTA NOT OFFERED.
  const tqTrain = fakeConfirmTrain();
  tqTrain.availabilityCacheTatkal = {
    "3A": { quota: "TATKAL", availability: "AVAILABLE-76", availabilityDisplayName: "AVL 76", fare: "1125" }
  };
  tqTrain.allowedQuotas = ["GN"];
  const istDay = new Date(2026, 11, 27);
  const tomorrow = new Date(2026, 11, 28);
  const farDay = new Date(2027, 0, 2);
  const normTomorrow = normalizeTrainItem(tqTrain, tomorrow, "TQ", istDay);
  assert.equal(normTomorrow.availability["3A"].status, "AVBL 76");
  const normFar = normalizeTrainItem(tqTrain, farDay, "TQ", istDay);
  assert.equal(normFar.availability["2A"].status, "ARP");
  assert.equal(normFar.availability["2A"].raw_status, "OUTSIDE TATKAL ARP");

  // 2) Auto-live POST fetchAvailability on first click for TQ (without forceRefresh).
  const hits = [];
  const client = createAvailabilityClient({
    fetchImpl: async (url, opts = {}) => {
      hits.push({ method: opts.method || "GET", url: String(url) });
      return {
        status: 200,
        json: async () => ({
          data: {
            trainName: "COCANADA EXP",
            fromStationName: "Tanuku",
            toStationName: "Secunderabad Junction",
            timeStamp: "09:10",
            fromCache: 0,
            avlDayList: [
              { availablityDate: "28-12-2026", availablityStatus: "AVAILABLE-42", fare: "1125" }
            ]
          }
        })
      };
    },
    now: () => new Date("2026-12-26T20:00:00Z"), // 2026-12-27 01:30 IST
    retryDelayMs: 0
  });
  const res = await client.getAvailability("12775", "TNKU", "SC", "2026-12-28", "3A", "TQ");
  assert.equal(hits.length, 1);
  assert.equal(hits[0].method, "POST");
  assert.match(hits[0].url, /\/api\/v1\/availability\/fetchAvailability\?/);
  assert.equal(res.dates[0].status, "AVBL 42");
  assert.equal(res.cache_time, "09:10");

  // 3) Fallback to searchRoute when fetchAvailability fails, using IST today (2026-12-27) so 2026-12-28 is NOT ARP.
  const fbHits = [];
  const fbClient = createAvailabilityClient({
    fetchImpl: async (url, opts = {}) => {
      fbHits.push({ method: opts.method || "GET", url: String(url) });
      if ((opts.method || "GET") === "POST") return { status: 500, json: async () => ({}) };
      return {
        status: 200,
        json: async () => ({
          data: {
            trainList: [{
              trainNumber: "12775",
              avlClasses: ["3A"],
              allowedQuotas: ["GN", "TQ"],
              availabilityCache: {},
              availabilityCacheTatkal: {},
              availabilityCacheForQuota: {}
            }]
          }
        })
      };
    },
    now: () => new Date("2026-12-26T20:00:00Z"), // 2026-12-27 01:30 IST
    retryDelayMs: 0
  });
  const fb = await fbClient.getAvailability("12775", "TNKU", "SC", "2026-12-28", "3A", "TQ", { days: 2 });
  assert.ok(fbHits.some((h) => h.method === "POST"));
  assert.ok(fbHits.some((h) => h.method === "GET"));
  assert.equal(fb.dates[0].status, "—"); // Dec 28 = daysAhead 1 in IST (NOT ARP)
  assert.equal(fb.dates[1].status, "ARP"); // Dec 29 = daysAhead 2 in IST

  // 4) Global seat-refresh.js removed; per-train refresh wired in app.js.
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const html = read("railtools-web/index.html");
  const app = read("railtools-web/app.js");
  assert.doesNotMatch(html, /seat-refresh\.js/);
  assert.equal(fs.existsSync(path.join(root, "railtools-web/seat-refresh.js")), false);
  assert.match(app, /data-avail-refresh/);
  assert.match(app, /forceRefresh:\s*true/);
});

test("findTrainsBetween skips pass-through stops and findConnectionsBetween validates run_days, metro transfers, and comfort scoring", async () => {
  const stop = (code, arr, dep, km, name = code) => ({ station_code: code, station_name: name, arrival: arr, departure: dep, distance_km: km });
  const trains = {
    "20001": {
      train_number: "20001", train_name: "PASS-THROUGH", category: "Superfast", classes: ["3A", "SL"], run_days: ["Mon"],
      route: [
        stop("AAA", "-", "06:00 (Day 1)", 0),
        stop("MX", "07:00 (Day 1)", "07:00 (Day 1)", 50), // pass-through
        stop("NZM", "10:00 (Day 1)", "10:05 (Day 1)", 200, "Hazrat Nizamuddin"),
        stop("H2", "11:00 (Day 1)", "11:05 (Day 1)", 240, "Hub Two"),
        stop("XXX", "12:00 (Day 1)", "-", 300),
      ],
    },
    "20002": {
      train_number: "20002", train_name: "METRO-LINK-MON", category: "Express/Mail", classes: ["3A", "2A"], run_days: ["Mon"],
      route: [
        stop("NDLS", "-", "11:15 (Day 1)", 0, "New Delhi"), // 70 min after NZM arr -> OK for metro
        stop("BBB", "14:00 (Day 1)", "-", 200),
      ],
    },
    "20003": {
      train_number: "20003", train_name: "METRO-TIGHT", category: "Express/Mail", classes: ["3A"], run_days: ["Mon"],
      route: [
        stop("NDLS", "-", "10:40 (Day 1)", 0, "New Delhi"), // 35 min after NZM arr -> too tight for metro
        stop("BBB", "13:00 (Day 1)", "-", 200),
      ],
    },
    "20004": {
      train_number: "20004", train_name: "WRONG-DAY-FRI", category: "Express/Mail", classes: ["3A"], run_days: ["Fri"],
      route: [
        stop("NZM", "-", "11:00 (Day 1)", 0, "Hazrat Nizamuddin"),
        stop("BBB", "14:00 (Day 1)", "-", 200),
      ],
    },
    "20005": {
      train_number: "20005", train_name: "COMFORT-TEST", category: "Express/Mail", classes: ["SL"], run_days: ["Mon"],
      route: [
        stop("NZM", "-", "11:10 (Day 1)", 0, "Hazrat Nizamuddin"), // 70m wait at NZM (sweet spot)
        stop("H2", "18:00 (Day 1)", "18:05 (Day 1)", 100, "Hub Two"), // 415m wait at H2 (bad)
        stop("BBB", "21:00 (Day 1)", "-", 250),
      ],
    },
  };
  const stnMap = {
    AAA: [["20001"]], MX: [["20001"]], NZM: [["20001"], ["20004"], ["20005"]],
    NDLS: [["20002"], ["20003"]], H2: [["20001"], ["20005"]], BBB: [["20002"], ["20003"], ["20004"], ["20005"]],
  };
  const deps = {
    getTrain: async (n) => trains[String(n)] || null,
    getStationTrains: async (c) => stnMap[String(c).toUpperCase()] || [],
  };

  // Pass-through MX excluded from direct trains.
  assert.deepEqual(await findTrainsBetween("MX", "NZM", deps), []);
  assert.equal((await findTrainsBetween("AAA", "NZM", deps)).length, 1);

  // 2026-12-28 is a Monday.
  const conns = await findConnectionsBetween("AAA", "BBB", { ...deps, date: "2026-12-28" });
  const pairs = conns.map((c) => `${c.leg1.train_number}->${c.leg2.train_number}`);
  assert.ok(pairs.includes("20001->20002"), "expected metro transfer NZM->NDLS with 70m buffer");
  assert.ok(!pairs.includes("20001->20003"), "expected tight 35m metro transfer rejected");
  assert.ok(!pairs.includes("20001->20004"), "expected Friday-only leg2 rejected on Monday");

  const metro = conns.find((c) => c.leg2.train_number === "20002");
  assert.equal(metro.transfer_type, "metro");
  assert.equal(metro.hub, "NZM");
  assert.equal(metro.hub_to, "NDLS");
  assert.deepEqual(metro.common_classes, ["3A"]);

  const comfort = conns.find((c) => c.leg2.train_number === "20005");
  assert.equal(comfort.hub, "NZM"); // 70m sweet spot wins over 415m wait at H2
  assert.equal(comfort.transfer_type, "same_station");
  assert.deepEqual(comfort.common_classes, ["SL"]);

  // Tuesday (2026-12-29): Monday-only leg1 returns no connections.
  assert.deepEqual(await findConnectionsBetween("AAA", "BBB", { ...deps, date: "2026-12-29" }), []);
});

test("AlternateSeatFinder supports halt-only candidates, cross_quota live TQ fallback, nearby_origin, and hub metadata", async () => {
  const { createAlternateSeatFinder, StationIndex, _test: altTest } = RailAlternates;
  const stop = (code, arr, dep, km) => ({ station_code: code, station_name: code, arrival: arr, departure: dep, distance_km: km });
  const route = [
    stop("SRC", "-", "06:00 (Day 1)", 0),
    stop("PX", "07:00 (Day 1)", "07:00 (Day 1)", 50),
    stop("DST", "10:00 (Day 1)", "-", 200),
  ];
  assert.equal(altTest.isHaltingStop(route, 0), true);
  assert.equal(altTest.isHaltingStop(route, 1), false);
  assert.equal(altTest.isHaltingStop(route, 2), true);

  const mkTrain = (num, name, status, raw, fare, cls = "3A") => ({
    train_number: num, train_name: name, classes: [cls],
    availability: { [cls]: { status, raw_status: raw, total_fare: fare } },
  });
  const availabilityClient = {
    async searchRoute(src, dst, _date, quota) {
      if (src === "NDLS" && dst === "MMCT" && quota === "TQ") {
        // Simulate empty searchRoute TQ cache (real-world bug!).
        return { error: null, trains: [], by_train: {} };
      }
      if (src === "NZM" && dst === "MMCT" && quota === "GN") {
        const alt = mkTrain("12954", "AK RAJDHANI", "AVBL 12", "AVAILABLE-12", 2900);
        return { error: null, trains: [alt], by_train: { "12954": alt } };
      }
      return { error: null, trains: [], by_train: {} };
    },
    async getAvailability(tnum, src, dst, _date, cls, quota) {
      if (tnum === "12952" && quota === "TQ") {
        return {
          error: null,
          dates: [{ status: "AVBL 34", raw_status: "AVAILABLE-34", total_fare: 3600 }],
        };
      }
      return { error: null, dates: [] };
    },
  };
  const staticApi = {
    async loadTrain() {
      return { train_number: "12952", train_name: "MUMBAI RAJDHANI", classes: ["3A"], route: [stop("NDLS", "-", "16:55 (Day 1)", 0), stop("MMCT", "08:35 (Day 2)", "-", 1384)] };
    },
  };
  const stationIndex = new StationIndex([
    { code: "NDLS", name: "New Delhi", state: "Delhi", lat: 28.64, lng: 77.22, count: 300, station_type: "passenger" },
    { code: "NZM", name: "Hazrat Nizamuddin", state: "Delhi", lat: 28.58, lng: 77.25, count: 220, station_type: "passenger" },
    { code: "MMCT", name: "Mumbai Central", state: "Maharashtra", lat: 18.97, lng: 72.82, count: 250, station_type: "passenger" },
  ]);
  const direct = {
    error: null,
    trains: [mkTrain("12952", "MUMBAI RAJDHANI", "WL 30", "GNWL45/WL30", 3000)],
    by_train: { "12952": mkTrain("12952", "MUMBAI RAJDHANI", "WL 30", "GNWL45/WL30", 3000) },
  };
  const finder = createAlternateSeatFinder({ availabilityClient, staticApi, fareCalc: { async calculateFare() { return { total: 3000 }; } }, stationIndex });
  const scan = await finder.scan("NDLS", "MMCT", "2026-12-28", { quota: "GN", clsCode: "3A", directResult: direct });
  assert.equal(scan.error, null);

  const cross = scan.alternates.find((o) => o.strategy === "cross_quota");
  assert.ok(cross, "expected cross_quota TQ option from live getAvailability fallback");
  assert.equal(cross.quota, "TQ");
  assert.equal(cross.status, "AVBL 34");
  assert.equal(cross.fareDelta, 600);

  const originAlt = scan.alternates.find((o) => o.strategy === "nearby_origin");
  assert.ok(originAlt, "expected nearby_origin option from NZM");
  assert.equal(originAlt.bookFrom, "NZM");
  assert.match(originAlt.note, /Hazrat Nizamuddin/); // verifies stations.get(hubCode) bugfix
});

test("G.S.R. 41(E) cancellation rules apply to Amrit Bharat II / Vande Bharat Sleeper only, and SS label/hint updated", async () => {
  const sampleTrains = {
    "11031": { train_number: "11031", train_name: "APDJ AMRITBHARAT", category: "Amrit Bharat", classes: ["SL"], route: [
      { station_code: "AAA", arrival: "-", departure: "08:00 (Day 1)", distance_km: 0 },
      { station_code: "BBB", arrival: "20:00 (Day 1)", departure: "-", distance_km: 600 }
    ] },
    "20607": { train_number: "20607", train_name: "MYS VANDEBHARAT", category: "Vande Bharat", classes: ["CC"], route: [
      { station_code: "AAA", arrival: "-", departure: "06:00 (Day 1)", distance_km: 0 },
      { station_code: "BBB", arrival: "12:00 (Day 1)", departure: "-", distance_km: 400 }
    ] },
    "22999": { train_number: "22999", train_name: "VANDE BHARAT SLEEPER", category: "Rajdhani", classes: ["3A"], route: [
      { station_code: "AAA", arrival: "-", departure: "18:00 (Day 1)", distance_km: 0 },
      { station_code: "BBB", arrival: "08:00 (Day 2)", departure: "-", distance_km: 900 }
    ] },
  };
  const refundEngine = createFareEngine({ ...config, getTrain: (n) => sampleTrains[String(n)] || null });

  // Amrit Bharat II: >72h deducts 25% of base fare (no flat fee); 72-8h deducts 50%; <8h no refund.
  const abEarly = await refundEngine.calculateRefund({ train: "11031", from: "AAA", to: "BBB", class: "SL", quota: "GN", status: "confirmed", hours: 96, pax: 1, payment_method: "upi", pmode: 2, gateway: "irctc_ipay" });
  assert.equal(abEarly.cancellation_charge_per_pax, Math.ceil(abEarly.breakdown.base_fare * 0.25));
  assert.match(abEarly.cancellation_note, /G\.S\.R\. 41\(E\)/);

  const abMid = await refundEngine.calculateRefund({ train: "11031", from: "AAA", to: "BBB", class: "SL", quota: "GN", status: "confirmed", hours: 48, pax: 1, payment_method: "upi", pmode: 2, gateway: "irctc_ipay" });
  assert.equal(abMid.cancellation_charge_per_pax, Math.ceil(abMid.breakdown.base_fare * 0.5));

  const abLate = await refundEngine.calculateRefund({ train: "11031", from: "AAA", to: "BBB", class: "SL", quota: "GN", status: "confirmed", hours: 5, pax: 1, payment_method: "upi", pmode: 2, gateway: "irctc_ipay" });
  assert.equal(abLate.no_refund, true);

  // Waitlisted Amrit Bharat still uses Rs.60 clerkage.
  const abWl = await refundEngine.calculateRefund({ train: "11031", from: "AAA", to: "BBB", class: "SL", quota: "GN", status: "waiting", hours: 48, pax: 1, payment_method: "upi", pmode: 2, gateway: "irctc_ipay" });
  assert.equal(abWl.cancellation_charge_per_pax, 60);

  // Vande Bharat Chair Car keeps ordinary flat charge >72h.
  const vbCc = await refundEngine.calculateRefund({ train: "20607", from: "AAA", to: "BBB", class: "CC", quota: "GN", status: "confirmed", hours: 96, pax: 1, payment_method: "upi", pmode: 2, gateway: "irctc_ipay" });
  assert.equal(vbCc.cancellation_charge_per_pax, config.surcharges.cancellation.confirmed_ticket.flat_charge.CC);
  assert.doesNotMatch(vbCc.cancellation_note, /G\.S\.R\. 41\(E\)/);

  // Vande Bharat Sleeper gets 25% >72h under G.S.R. 41(E).
  const vbSl = await refundEngine.calculateRefund({ train: "22999", from: "AAA", to: "BBB", class: "3A", quota: "GN", status: "confirmed", hours: 96, pax: 1, payment_method: "upi", pmode: 2, gateway: "irctc_ipay" });
  assert.equal(vbSl.cancellation_charge_per_pax, Math.ceil(vbSl.breakdown.base_fare * 0.25));
  assert.match(vbSl.cancellation_note, /G\.S\.R\. 41\(E\)/);

  // UI label & hint checks.
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const html = read("railtools-web/index.html");
  const app = read("railtools-web/app.js");
  assert.match(html, /<option value="SS">Lower Berth \/ Sr\. Citizen<\/option>/);
  assert.match(html, /id="trains-quota-hint"/);
  assert.match(app, /"SS": "Lower Berth \/ Sr\. Citizen"/);
  assert.match(app, /syncTrainsQuotaHint\(\)/);
});

test("Selective Glass UI and split-pane Fare/Refund boarding-pass hooks are wired", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const html = read("railtools-web/index.html");
  const css = read("railtools-web/styles.css");
  const mobile = read("railtools-web/mobile.css");
  const app = read("railtools-web/app.js");

  // Selective glass tokens, ambient glows, and reduced-transparency fallback.
  assert.match(css, /--glass-bg:/);
  assert.match(css, /--glass-blur:\s*blur\(8px\)/);
  assert.match(css, /radial-gradient\(640px 480px at 12% 4%, var\(--glow-1\)/);
  assert.match(css, /prefers-reduced-transparency: reduce/);
  assert.doesNotMatch(css, /\.mex-detail-card \{[^}]*backdrop-filter:\s*blur/s);
  assert.doesNotMatch(css, /\.train-item \{[^}]*backdrop-filter:\s*blur/s);
  assert.match(css, /\.topbar \{[^}]*backdrop-filter:\s*blur\(8px\)/s);
  assert.match(app, /decayCacheKey/);
  assert.match(app, /decayCacheSims/);

  // Split-pane Fare & Refund IDs preserved and backing selects kept outside .field.
  for (const id of [
    "fare-form", "fare-train", "fare-from", "fare-to", "fare-class", "fare-quota",
    "fare-date", "fare-adults", "fare-children", "fare-pmode", "fare-payment", "fare-gateway",
    "fare-reset", "fare-result", "fare-class-grid", "fare-swap",
    "refund-form", "refund-train", "refund-from", "refund-to", "refund-class", "refund-quota",
    "refund-status", "refund-pax", "refund-hours", "refund-hours-range", "refund-pmode",
    "refund-payment", "refund-gateway", "refund-reset", "refund-result", "refund-class-grid",
    "refund-decay-grid", "refund-cliff-alert", "calc-compare-modal"
  ]) {
    assert.ok(html.includes(`id="${id}"`), `expected #${id} in index.html`);
  }
  assert.match(html, /class="sr-backing"[\s\S]*?id="fare-class"/);
  assert.match(html, /class="sr-backing"[\s\S]*?id="refund-class"/);
  assert.match(html, /class="sr-backing"[\s\S]*?id="refund-status"/);

  // Boarding-pass receipts, ring gauge, G.S.R. 41(E) adaptive decay, CLI copy, compare modal.
  assert.match(app, /function isGsr41eTrain/);
  assert.match(app, /function updateRefundDecayUI/);
  assert.match(app, /function openCompareModal/);
  assert.match(app, /function buildFareCliSummary/);
  assert.match(app, /function buildRefundCliSummary/);
  assert.doesNotMatch(app, /python main\.py (fare|refund)[^\n]*--from/);
  assert.match(app, /trainData\?\.return_train/);
  assert.match(read("scripts/build_railtools_pages.py"), /train\["return_train"\]/);
  assert.match(read("scripts/build_railtools_pages.py"), /train\["zone_code"\]/);
  assert.match(read("scripts/build_railtools_pages.py"), /train\["train_status"\]/);
  assert.match(app, /bp-ring-svg/);
  assert.match(app, /bp-divider-line/);
  assert.match(mobile, /\.calc-route-row/);
  assert.match(mobile, /\.calc-decay-grid/);
});

test("offline service worker uses relative subpath URLs, bypasses live APIs, and is stamped at build time", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const sw = read("railtools-web/sw.js");
  const builder = read("scripts/build_railtools_pages.py");
  const html = read("railtools-web/index.html");
  const app = read("railtools-web/app.js");

  assert.match(sw, /__RAILTOOLS_SW_VERSION__/);
  assert.match(sw, /railtools-shell-/);
  assert.match(sw, /railtools-data-/);
  assert.match(sw, /MAX_DATA_ENTRIES\s*=/);
  // All precache paths must be relative ./ for GitHub Pages /RAILCLI/ subpath safety.
  assert.match(sw, /"\.\/index\.html"/);
  assert.doesNotMatch(sw, /"\/index\.html"/);
  assert.doesNotMatch(sw, /"\/styles\.css"/);
  // Same-origin GET guard + live API bypass.
  assert.match(sw, /request\.method\s*!==\s*"GET"/);
  assert.match(sw, /url\.origin\s*===\s*self\.location\.origin/);
  assert.match(sw, /rel\.startsWith\("api\/"\)/);
  assert.match(sw, /rel\s*===\s*"sw\.js"/);

  assert.match(builder, /__RAILTOOLS_SW_VERSION__/);
  assert.match(html, /id="offline-pill"/);
  assert.match(app, /navigator\.serviceWorker\.register\("sw\.js"\)/);
  assert.match(app, /controllerchange/);
});

test("flip-clock.js Tatkal window state machine handles AC/SL boundaries in IST", () => {
  const clock = require(path.join(root, "railtools-web", "flip-clock.js"));
  const ist = (isoDate, hh, mm, ss) => {
    const [y, mo, d] = isoDate.split("-").map(Number);
    return new Date(Date.UTC(y, mo - 1, d, hh, mm, ss) - (5 * 60 + 30) * 60 * 1000);
  };

  assert.equal(clock.getTatkalWindowState(ist("2026-12-27", 9, 44, 59)).phase, "idle");

  const acStart = clock.getTatkalWindowState(ist("2026-12-27", 9, 45, 0));
  assert.equal(acStart.phase, "countdown");
  assert.equal(acStart.urgent, false);
  assert.equal(acStart.quotaClass, "AC");
  assert.equal(acStart.label, "AC TQ · 15:00");
  assert.equal(acStart.targetDate, "2026-12-28");

  const acUrgent = clock.getTatkalWindowState(ist("2026-12-27", 9, 58, 0));
  assert.equal(acUrgent.phase, "countdown");
  assert.equal(acUrgent.urgent, true);
  assert.equal(acUrgent.label, "AC TQ · 02:00");

  const acOpen = clock.getTatkalWindowState(ist("2026-12-27", 10, 0, 15));
  assert.equal(acOpen.phase, "open");
  assert.equal(acOpen.quotaClass, "AC");
  assert.equal(acOpen.label, "AC TQ OPEN");

  assert.equal(clock.getTatkalWindowState(ist("2026-12-27", 10, 5, 0)).phase, "idle");

  const slPre = clock.getTatkalWindowState(ist("2026-12-27", 10, 45, 30));
  assert.equal(slPre.phase, "countdown");
  assert.equal(slPre.quotaClass, "SL");
  assert.equal(slPre.urgent, false);
  assert.equal(slPre.label, "SL TQ · 14:30");

  const slUrgent = clock.getTatkalWindowState(ist("2026-12-27", 10, 59, 40));
  assert.equal(slUrgent.phase, "countdown");
  assert.equal(slUrgent.urgent, true);
  assert.equal(slUrgent.quotaClass, "SL");

  const slOpen = clock.getTatkalWindowState(ist("2026-12-27", 11, 2, 0));
  assert.equal(slOpen.phase, "open");
  assert.equal(slOpen.label, "SL TQ OPEN");

  assert.equal(clock.getTatkalWindowState(ist("2026-12-27", 11, 5, 0)).phase, "idle");
});

test("calendar-alerts.js generates RFC 5545 .ics events with exact IST->UTC math, origin D-1 offset, and GSR 41(E) cliffs", () => {
  const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
  const cal = require(path.join(root, "railtools-web", "calendar-alerts.js"));
  const html = read("railtools-web/index.html");
  const css = read("railtools-web/styles.css");
  const app = read("railtools-web/app.js");

  // 08:00 IST -> 02:30:00Z, 10:00 IST -> 04:30:00Z, 11:00 IST -> 05:30:00Z
  assert.equal(cal.formatUtcIcs(cal.istToUtcMs("2026-12-27", 8, 0, 0)), "20261227T023000Z");
  assert.equal(cal.formatUtcIcs(cal.istToUtcMs("2026-12-27", 10, 0, 0)), "20261227T043000Z");
  assert.equal(cal.formatUtcIcs(cal.istToUtcMs("2026-12-27", 11, 0, 0)), "20261227T053000Z");

  // Day-2 boarding (2026-12-29, originDayOffset=1) => origin departs 2026-12-28 => Tatkal opens 2026-12-27
  const tqAc = cal.buildTatkalEvent({
    trainNo: "12951",
    trainName: "Tejas Rajdhani",
    fromCode: "BRC",
    toCode: "NDLS",
    cls: "3A",
    journeyDateIso: "2026-12-29",
    originDayOffset: 1,
    nowMs: 0
  });
  assert.equal(cal.formatUtcIcs(tqAc.startUtc), "20261227T043000Z");
  assert.equal(tqAc.isAc, true);

  const tqSl = cal.buildTatkalEvent({
    trainNo: "12627",
    fromCode: "SBC",
    toCode: "NDLS",
    cls: "SL",
    journeyDateIso: "2026-12-28",
    originDayOffset: 0,
    nowMs: 0
  });
  assert.equal(cal.formatUtcIcs(tqSl.startUtc), "20261227T053000Z");
  assert.equal(tqSl.isAc, false);

  const arp = cal.buildArpEvent({
    trainNo: "12951",
    fromCode: "MMCT",
    toCode: "NDLS",
    cls: "2A",
    journeyDateIso: "2027-02-26",
    originDayOffset: 0,
    nowMs: 0
  });
  assert.equal(cal.formatUtcIcs(arp.startUtc), "20261228T023000Z");

  // Standard (72h, 24h, 8h) vs G.S.R. 41(E) (72h, 8h) refund cliffs
  const stdCliffs = cal.buildRefundCliffEvents({
    trainNo: "12951",
    fromCode: "MMCT",
    toCode: "NDLS",
    cls: "3A",
    journeyDateIso: "2027-01-10",
    depTime: "17:00",
    isGsr41e: false,
    baseFarePerPax: 2000,
    flatChargePerPax: 180,
    pax: 2,
    status: "confirmed",
    quota: "GN",
    nowMs: 0
  });
  assert.deepEqual(stdCliffs.map((e) => e.hoursBefore), [72, 24, 8]);
  assert.ok(stdCliffs[0].deltaSavings > 0);

  const gsrCliffs = cal.buildRefundCliffEvents({
    trainNo: "27575",
    fromCode: "HWH",
    toCode: "KYQ",
    cls: "3A",
    journeyDateIso: "2027-01-10",
    depTime: "18:20",
    isGsr41e: true,
    baseFarePerPax: 2000,
    flatChargePerPax: 180,
    pax: 1,
    status: "confirmed",
    quota: "GN",
    nowMs: 0
  });
  assert.deepEqual(gsrCliffs.map((e) => e.hoursBefore), [72, 8]);
  assert.equal(cal.buildRefundCliffEvents({ journeyDateIso: "2027-01-10", status: "rac", quota: "GN" }).length, 0);
  assert.equal(cal.buildRefundCliffEvents({ journeyDateIso: "2027-01-10", status: "confirmed", quota: "TQ" }).length, 0);

  // RFC 5545 CRLF, VALARM, escaping, and 75-octet folding
  const ics = cal.buildIcs([tqAc, arp], { nowMs: cal.istToUtcMs("2026-12-27", 9, 0, 0) });
  assert.ok(ics.startsWith("BEGIN:VCALENDAR\r\n"));
  assert.ok(ics.endsWith("END:VCALENDAR\r\n"));
  assert.match(ics, /BEGIN:VALARM\r\n/);
  assert.match(ics, /TRIGGER:-PT15M\r\n/);
  assert.equal(cal.escapeIcsText("a;b,c\\d\ne"), "a\\;b\\,c\\\\d\\ne");
  const folded = cal.foldIcsLine("DESCRIPTION:" + "x".repeat(120));
  for (const part of folded.split("\r\n")) {
    assert.ok(Buffer.byteLength(part, "utf8") <= 75, `line exceeded 75 bytes: ${part.length}`);
  }

  // Wiring checks
  assert.match(html, /id="ics-alert-modal"/);
  assert.match(html, /src="calendar-alerts\.js\?/);
  assert.match(app, /id="fare-ics-btn"/);
  assert.match(app, /id="refund-ics-btn"/);
  assert.match(app, /id="trains-tatkal-ics-btn"/);
  assert.match(app, /railtools:open-tatkal/);
  assert.match(app, /railtools:tatkal-phase/);
  assert.doesNotMatch(css, /\.fc-tatkal-strip\s*\{[^}]*backdrop-filter:\s*blur/);
  assert.doesNotMatch(css, /\.offline-pill\s*\{[^}]*backdrop-filter:\s*blur/);
});





