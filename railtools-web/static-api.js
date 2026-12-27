(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.RailToolsStatic = api;
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";

  const AC_CLASSES = new Set(["1A", "2A", "3A", "3E", "CC", "EC", "EA", "EV"]);
  const CLASS_ALIASES = { UG: "GS", CC2: "CC", CC3: "CC", CC4: "CC", EC2: "EC", EC3: "EC", EC4: "EC" };
  const SUPERFAST_CATEGORIES = new Set([
    "Superfast", "Vande Bharat", "Shatabdi", "Jan Shatabdi",
    "Rajdhani", "Duronto", "Humsafar", "Garib Rath"
  ]);
  const SL_MIN_200_TABLES = new Set(["Mail_Express_NonAC", "Ordinary_NonSuburban", "Amrit_Bharat"]);
  const BEYOND_5000_PER_50KM = {
    Ordinary_NonSuburban: { "2S": 6, SL: 9, FC: 41 },
    Mail_Express_NonAC: { "2S": 10, SL: 14, FC: 46 },
    Mail_Express_AC: { CC: 29, "3E": 33, "3A": 34, FC: 46, "2A": 49, "1A": 82 }
  };

  function pyRound(value, digits = 0) {
    const scale = 10 ** digits;
    const scaled = Number(value) * scale;
    const sign = scaled < 0 ? -1 : 1;
    const absolute = Math.abs(scaled);
    const lower = Math.floor(absolute);
    const fraction = absolute - lower;
    const rounded = Math.abs(fraction - 0.5) < 1e-10
      ? (lower % 2 === 0 ? lower : lower + 1)
      : Math.floor(absolute + 0.5);
    return sign * rounded / scale;
  }

  function classAlias(code) {
    return CLASS_ALIASES[code] || code;
  }

  function peakSeason(date) {
    if (!date) return null;
    let month;
    let day;
    let match = String(date).match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (match) {
      month = Number(match[2]);
      day = Number(match[3]);
    } else {
      match = String(date).match(/^(\d{2})-(\d{2})-\d{4}$/);
      if (match) {
        month = Number(match[2]);
        day = Number(match[1]);
      } else {
        const parsed = new Date(date);
        if (Number.isNaN(parsed.getTime())) return null;
        month = parsed.getMonth() + 1;
        day = parsed.getDate();
      }
    }
    if (month === 4 && day >= 1 || month > 4 && month < 8 || month === 7 && day <= 31) return true;
    if (month === 9 && day >= 1 || month > 9 || month === 1 && day <= 31) return true;
    return false;
  }

  function createFareEngine({ fareRates, surcharges, tatkalRules, getTrain }) {
    function fareTable(category, trainName, classCode, serviceProfile) {
      const name = String(trainName || "").toUpperCase();
      const cls = classAlias(classCode);
      const isAc = AC_CLASSES.has(cls);
      if (classCode === "EV") return "AC_Vistadome";
      if (classCode === "EA") return "Executive";
      if (category === "Amrit Bharat" || name.includes("AMRIT BHARAT") || name.includes("AMRITBHARAT")) {
        return isAc ? "Mail_Express_AC" : "Amrit_Bharat";
      }
      if (category === "Namo Bharat RRTS" || name.includes("NAMO BHARAT")) return "Namo_Bharat_RRTS";
      if (category === "Rajdhani") return name.includes("TEJAS") ? "Tejas_Rajdhani" : "Rajdhani";
      if ((name.includes("TEJAS") || name.includes("GATIMAAN")) && ["CC", "EC"].includes(cls)) return "Shatabdi_Vande";
      if (name.includes("YUVA") && cls === "CC") return "Yuva";
      if (name.includes("MAHAMANA")) return "Mahamana";
      if (name.includes("ANTYODAYA") && ["2S", "GS"].includes(cls)) return "Antyodaya";
      if (serviceProfile === "vande_bharat_sleeper" || (name.includes("VANDE BHARAT") && (name.includes("SLEEPER") || name.endsWith(" SL")))) return "Vande_Bharat_Sleeper";
      if (category === "Vande Bharat") return "Shatabdi_Vande";
      if (category === "Duronto") return "Duronto";
      if (category === "Shatabdi") return "Shatabdi_Vande";
      if (category === "Jan Shatabdi") return "Jan_Shatabdi";
      if (category === "Humsafar") return "Humsafar";
      if (category === "Garib Rath") return "Garib_Rath";
      if (category === "Passenger/Local") return "Ordinary_NonSuburban";
      return isAc ? "Mail_Express_AC" : "Mail_Express_NonAC";
    }

    function effectiveFareClass(tableName, category, trainName, classCode) {
      const name = String(trainName || "").toUpperCase();
      if (tableName === "Executive" && classCode === "EA") return "EC";
      if (tableName === "Garib_Rath" && classCode === "3E") return "3A";
      if (tableName === "Shatabdi_Vande") {
        if (name.includes("TEJAS")) return ({ CC: "CC2", EC: "EC2" })[classCode] || classCode;
        if (category === "Vande Bharat" || name.includes("VANDE BHARAT")) {
          return ({ CC: "CC3", EC: "EC3" })[classCode] || classCode;
        }
        if (name.includes("GATIMAAN")) return ({ CC: "CC4", EC: "EC4" })[classCode] || classCode;
      }
      if (tableName === "Namo_Bharat_RRTS" && ["GS", "UG"].includes(classCode)) return "CC";
      if (["Antyodaya", "Ordinary_NonSuburban", "Mail_Express_NonAC", "Amrit_Bharat", "Mahamana"].includes(tableName)
        && ["GS", "UG"].includes(classCode)) return "2S";
      return classCode;
    }

    function effectiveDistance(tableName, classCode, distance) {
      if (tableName === "Vande_Bharat_Sleeper") return Math.max(400, distance);
      return SL_MIN_200_TABLES.has(tableName) && classAlias(classCode) === "SL" && distance < 200 ? 200 : distance;
    }

    function baseFare(tableName, classCode, distance, isPeak = null) {
      const table = fareRates[tableName] || {};
      const slabs = Object.entries(table)
        .map(([key, fares]) => {
          const [start, end] = key.split("-").map(Number);
          return { start, end, fares };
        })
        .sort((a, b) => a.start - b.start || (a.end - a.start) - (b.end - b.start));
      if (!slabs.length) return null;

      if (tableName === "Vande_Bharat_Sleeper" && distance > 3500) {
        const rates = { "1A": 38, "2A": 31, "3A": 24 };  // tenths of Rs per km (CC 06/2026)
        const cls0 = classAlias(classCode);
        if (Object.hasOwn(rates, cls0)) return pyRound(rates[cls0] * distance / 10, 1);
      }

      let slab = null;
      for (const candidate of slabs) {
        if (candidate.start <= distance) slab = candidate;
        else break;
      }
      if (!slab) slab = slabs.find((candidate) => candidate.start > distance) || null;
      if (!slab) return null;

      const cls = classAlias(classCode);
      let fare;
      if (Object.hasOwn(slab.fares, classCode)) fare = slab.fares[classCode];
      else if (isPeak === true && Object.hasOwn(slab.fares, `${cls}_Peak`)) fare = slab.fares[`${cls}_Peak`];
      else if (isPeak === false && Object.hasOwn(slab.fares, `${cls}_Lean`)) fare = slab.fares[`${cls}_Lean`];
      else if (isPeak === null && Object.hasOwn(slab.fares, `${cls}_Peak`)) fare = slab.fares[`${cls}_Peak`];
      else if (isPeak === null && Object.hasOwn(slab.fares, `${cls}_Lean`)) fare = slab.fares[`${cls}_Lean`];
      else if (Object.hasOwn(slab.fares, cls)) fare = slab.fares[cls];
      else if (cls !== classCode && Object.hasOwn(slab.fares, classCode)) fare = slab.fares[classCode];
      if (fare == null) return null;

      const extraRate = distance > 5000 ? (BEYOND_5000_PER_50KM[tableName]?.[cls] || 0) : 0;
      if (extraRate) fare += Math.ceil((distance - 5000) / 50) * extraRate;
      return fare;
    }

    function tatkalCharge(base, classCode, quota) {
      if (!["TATKAL", "PREMIUM_TATKAL", "PT"].includes(quota)) return 0;
      const cls = classAlias(classCode);
      const rules = tatkalRules.regular_tatkal;
      if (!Object.hasOwn(rules.minimum_distance_km || {}, cls)) return 0;
      const rate = (rules.charge_percentage[cls] ?? rules.charge_percentage.default ?? 30) / 100;
      let raw = pyRound(base * rate);
      const minMax = rules.min_max_charges[cls];
      if (minMax) raw = Math.max(minMax.min, Math.min(raw, minMax.max));
      if (["PREMIUM_TATKAL", "PT"].includes(quota)) {
        raw = pyRound(raw * tatkalRules.premium_tatkal.base_multiplier);
        const cap = pyRound(base * (tatkalRules.premium_tatkal.maximum_cap_multiplier - 1));
        raw = Math.min(raw, cap);
      }
      return raw;
    }

    function surchargeBreakdown(classCode, category, paymentMethod, gateway, paymentMode) {
      const cls = classAlias(classCode);
      const ac = AC_CLASSES.has(cls);
      const reservationFee = surcharges.reservation_fee.rules[cls] ?? surcharges.reservation_fee.rules.default ?? 40;
      const feeOptions = surcharges.convenience_fee.e_ticket;
      const paymentModeNumber = paymentMode == null ? null : Number(paymentMode);
      const feeSection = paymentModeNumber === 2 ? feeOptions.upi_bhim
        : paymentModeNumber === 1 ? feeOptions.regular
          : ["upi", "bhim", "rupay"].includes(String(paymentMethod || "").toLowerCase())
            ? feeOptions.upi_bhim : feeOptions.regular;
      const convenienceFee = feeSection[ac ? "ac" : "non_ac"] || 0;
      const convenienceFeeGst = pyRound(convenienceFee * 0.18, 2);
      const superfastSurcharge = SUPERFAST_CATEGORIES.has(category)
        ? (surcharges.superfast_surcharge[cls] ?? surcharges.superfast_surcharge.default ?? 0)
        : 0;

      const gatewayTable = surcharges.payment_gateway_charges;
      const selectedGateway = gateway || gatewayTable._default_gateway || "irctc_ipay";
      const gatewayCharges = gatewayTable._gateways[selectedGateway] || {};
      const methodKey = ({
        upi: "upi", bhim: "upi", rupay: "rupay_debit", rupay_debit: "rupay_debit",
        debit: "domestic_debit_up_to_2000", credit: "domestic_credit", domestic_credit: "domestic_credit",
        net_banking: "net_banking", netbanking: "net_banking", international: "international_cards",
        international_cards: "international_cards", wallet: "wallets", wallets: "wallets",
        autopay: "autopay", upi_cc: "upi_cc", upi_cl: "upi_cl",
        irctc_ewallet: "irctc_ewallet", ewallet: "irctc_ewallet"
      })[String(paymentMethod || "upi").toLowerCase()] || "upi";

      let chargeValue = gatewayCharges[methodKey];
      if (chargeValue == null && selectedGateway !== gatewayTable._default_gateway) {
        chargeValue = gatewayTable._gateways[gatewayTable._default_gateway]?.[methodKey];
      }
      const isPercent = !(chargeValue && typeof chargeValue === "object" && chargeValue.type === "flat");
      const charge = chargeValue && typeof chargeValue === "object" ? Number(chargeValue.amount) : Number(chargeValue || 0);
      return {
        reservation_fee: reservationFee,
        convenience_fee: convenienceFee,
        convenience_fee_gst: convenienceFeeGst,
        superfast_surcharge: superfastSurcharge,
        pg_charge: Number.isFinite(charge) ? charge : 0,
        pg_gst: charge > 0 ? pyRound(charge * 0.18, 2) : 0,
        pg_is_percent: isPercent
      };
    }

    function gst(base, tatkal, superfast, reservation, classCode) {
      return AC_CLASSES.has(classAlias(classCode)) ? Math.ceil((base + tatkal + superfast + reservation) * 0.05) : 0;
    }

    async function calculateFare(params) {
      const trainNumber = String(params.train || params.train_number || "");
      const train = await getTrain(trainNumber);
      if (!train) return { error: `Train ${trainNumber} not found` };

      const classCode = String(params.class || "").trim().toUpperCase();
      const quota = String(params.quota || "GN").trim().toUpperCase();
      const category = train.category;
      let peak = params.peak_season;
      if (peak == null && category === "Suvidha" && ["1A", "2A"].includes(classAlias(classCode))) peak = false;
      if (peak == null && params.date) peak = peakSeason(params.date);
      if (peak === undefined) peak = null;

      const allowStatic = params.allow_static_estimate === true || params.allow_static_estimate === "true" || params.allow_static_estimate === "1";
      if (category === "Suvidha" && !allowStatic) {
        return {
          error: "Suvidha trains use dynamic pricing; no static fare is available. Pass allow_static_estimate for a static-table estimate.",
          error_code: "unsupported_dynamic_tariff",
          train_number: trainNumber,
          train_name: train.train_name || "",
          category,
          pricing_type: "dynamic_unsupported"
        };
      }

      const route = train.route || [];
      const from = String(params.from || "").trim().toUpperCase();
      const to = String(params.to || "").trim().toUpperCase();
      const fromStop = route.find((stop) => stop.station_code === from);
      const toStop = route.find((stop) => stop.station_code === to);
      if (!fromStop || !toStop) return { error: `Could not find distance between ${from} and ${to} for train ${trainNumber}` };
      if (Number(toStop.distance_km) < Number(fromStop.distance_km)) {
        return { error: `Invalid direction: ${from} (${fromStop.distance_km}km) comes after ${to} (${toStop.distance_km}km) on this route. Train ${trainNumber} runs from ${route[0]?.station_code || "?"} to ${route.at(-1)?.station_code || "?"}.` };
      }
      const distance = Number(toStop.distance_km) - Number(fromStop.distance_km);
      const tableName = fareTable(category, train.train_name, classCode, train.service_profile);
      const effectiveClass = effectiveFareClass(tableName, category, train.train_name, classCode);
      let chargeableDistance = effectiveDistance(tableName, classCode, distance);
      if (["TATKAL", "PREMIUM_TATKAL", "PT"].includes(quota)) {
        if (tableName === "Vande_Bharat_Sleeper") {
          return { error: "Tatkal / Premium Tatkal quota is not available on Vande Bharat Sleeper (confirmed tickets only)" };
        }
        const minimumDistances = tatkalRules.regular_tatkal.minimum_distance_km || {};
        const cls = classAlias(classCode);
        if (!Object.hasOwn(minimumDistances, cls)) {
          return { error: `Tatkal / Premium Tatkal quota is not available for class ${classCode}` };
        }
        const minimum = minimumDistances[cls];
        if (minimum > 0 && chargeableDistance < minimum) {
          const totalRoute = Number(route.at(-1)?.distance_km || 0);
          chargeableDistance = totalRoute > 0 && totalRoute < minimum ? totalRoute : minimum;
        }
      }
      const base = baseFare(tableName, effectiveClass, chargeableDistance, peak);
      if (base == null) return { error: `No base fare found for class ${classCode} in table ${tableName} at distance ${distance}km` };

      const hasPeakLean = ["1A", "2A"].includes(classAlias(classCode))
        && category !== "Suvidha"
        && ["Mail_Express_AC", "Rajdhani", "Tejas_Rajdhani", "Duronto"].includes(tableName);
      const leanBase = hasPeakLean && peak == null ? baseFare(tableName, effectiveClass, chargeableDistance, false) : null;
      const tatkal = tatkalCharge(base, classCode, quota);
      const method = String(params.payment_method || "upi").toLowerCase();
      const fees = surchargeBreakdown(classCode, category, method, params.gateway, params.pmode);
      if (tableName === "Vande_Bharat_Sleeper") {
        // CC 06/2026: basic fare + GST only (no reservation/superfast)
        fees.reservation_fee = 0;
        fees.superfast_surcharge = 0;
      }
      const adults = Math.max(1, Number(params.adults ?? params.num_adults ?? 1));
      const children = Math.max(0, Number(params.children ?? params.num_children ?? 0));
      const totalPax = adults + children;
      const childFactor = ["TATKAL", "PREMIUM_TATKAL", "PT"].includes(quota) ? 1 : 0.5;
      const childBase = pyRound(base * childFactor);
      const sf = fees.superfast_surcharge;
      const reservation = fees.reservation_fee;
      const baseTotal = pyRound(adults * base + children * childBase, 2);
      const tatkalTotal = totalPax * tatkal;
      const superfastTotal = totalPax * sf;
      const reservationTotal = totalPax * reservation;
      const gstPer = gst(base, tatkal, sf, reservation, classCode);
      const gstChild = gst(childBase, tatkal, sf, reservation, classCode);
      const gstTotal = adults * gstPer + children * gstChild;
      const rawSubtotal = baseTotal + tatkalTotal + superfastTotal + reservationTotal + gstTotal;
      const roundedSubtotal = tableName === "Namo_Bharat_RRTS" ? pyRound(rawSubtotal, 2) : Math.ceil(rawSubtotal / 5) * 5;
      const rounding = pyRound(roundedSubtotal - rawSubtotal, 2);
      let pgCharge = fees.pg_charge;
      if (fees.pg_is_percent) {
        const pgBase = baseTotal + tatkalTotal + superfastTotal + reservationTotal + rounding + fees.convenience_fee;
        if (method === "debit") {
          const gwTable = surcharges.payment_gateway_charges;
          const gw = gwTable._gateways[params.gateway || gwTable._default_gateway] || {};
          const debitKey = pgBase > 2000 ? "domestic_debit_above_2000" : "domestic_debit_up_to_2000";
          pgCharge = pyRound(pgBase * Number(gw[debitKey] ?? pgCharge ?? 0) / 100);
        } else {
          pgCharge = pyRound(pgBase * pgCharge / 100);
        }
      }
      const pgGst = pgCharge > 0 ? pyRound(pgCharge * 0.18, 2) : 0;
      const total = pyRound(
        roundedSubtotal + fees.convenience_fee + fees.convenience_fee_gst + pgCharge + pgGst,
        2
      );
      return {
        train_number: trainNumber,
        train_name: train.train_name || "",
        category,
        service_profile: train.service_profile || null,
        from_station: from,
        to_station: to,
        class: classCode,
        quota,
        gateway: params.gateway || surcharges.payment_gateway_charges._default_gateway || "irctc_ipay",
        payment_mode: params.pmode == null ? null : Number(params.pmode),
        peak_season: peak,
        has_peak_lean: hasPeakLean,
        lean_base_fare: leanBase,
        distance_km: distance,
        chargeable_distance_km: chargeableDistance,
        num_adults: adults,
        num_children: children,
        child_factor: childFactor,
        base_fare: base,
        tatkal_charge: tatkal,
        tatkal_pricing_type: ["PREMIUM_TATKAL", "PT"].includes(quota) ? "dynamic_starting_estimate" : null,
        superfast_surcharge: sf,
        reservation_fee: reservation,
        convenience_fee: fees.convenience_fee,
        convenience_fee_gst: fees.convenience_fee_gst,
        payment_gateway_charge: pgCharge,
        payment_gateway_gst: pgGst,
        gst_on_fare: gstPer,
        rounding_adjustment: rounding,
        base_total: baseTotal,
        tatkal_total: tatkalTotal,
        superfast_total: superfastTotal,
        reservation_total: reservationTotal,
        gst_on_fare_total: gstTotal,
        total
      };
    }

    function isStrictCancellationTrain(category, trainName, classCode, serviceProfile) {
      if (serviceProfile === "vande_bharat_sleeper" || serviceProfile === "amrit_bharat_2") return true;
      const cat = String(category || "").trim().toLowerCase();
      const name = String(trainName || "").trim();
      const cls = classAlias(classCode);
      if (cat === "amrit bharat" || cat === "amrit bharat ii" || /amrit\s*bharat/i.test(name)) return true;
      if (cat === "vande bharat sleeper") return true;
      if (/vande\s*bharat.*sleeper|vb\s*sleeper/i.test(name)) return true;
      if (cat === "vande bharat" && (["SL", "3A", "3E", "2A", "1A"].includes(cls) || /sleeper/i.test(name))) return true;
      return false;
    }

    function cancellation(base, classCode, hours, quota, status, trainMeta = {}) {
      const cls = classAlias(classCode);
      if (["PREMIUM_TATKAL", "PT"].includes(quota)) {
        return { charge: base, gst: 0, no_refund: true, note: "Premium Tatkal - no refund on any cancellation" };
      }
      if (quota === "TATKAL" && status === "confirmed") {
        return { charge: base, gst: 0, no_refund: true, note: "Confirmed Tatkal - no refund" };
      }
      if (status === "rac" || status === "waitlisted") {
        const charge = Math.min(60, base);
        return { charge, gst: AC_CLASSES.has(cls) && charge > 0 ? Math.ceil(charge * 0.05) : 0, no_refund: false,
          note: `${status === "rac" ? "RAC" : "Waitlisted"} ticket - Rs.60 clerkage per passenger` };
      }
      if (status === "confirmed") {
        if (isStrictCancellationTrain(trainMeta.category, trainMeta.train_name, cls, trainMeta.service_profile)) {
          if (hours == null || hours >= 72) {
            const charge = Math.min(Math.ceil(0.25 * base), base);
            return { charge, gst: AC_CLASSES.has(cls) && charge > 0 ? Math.ceil(charge * 0.05) : 0, no_refund: false,
              note: "Vande Bharat Sleeper / Amrit Bharat II (G.S.R. 41(E)) - 25% cancellation charge (>72h, no flat fee)" };
          }
          if (hours >= 8) {
            const charge = Math.min(Math.ceil(0.5 * base), base);
            return { charge, gst: AC_CLASSES.has(cls) && charge > 0 ? Math.ceil(charge * 0.05) : 0, no_refund: false,
              note: "Vande Bharat Sleeper / Amrit Bharat II (G.S.R. 41(E)) - 50% cancellation charge (72h to 8h)" };
          }
          return { charge: base, gst: 0, no_refund: true,
            note: "Vande Bharat Sleeper / Amrit Bharat II (G.S.R. 41(E)) - no refund under 8 hours" };
        }
        const flat = surcharges.cancellation.confirmed_ticket.flat_charge[cls] ?? 60;
        if (hours == null || hours >= 72) {
          const charge = Math.min(flat, base);
          return { charge, gst: AC_CLASSES.has(cls) && charge > 0 ? Math.ceil(charge * 0.05) : 0, no_refund: false,
            note: "Confirmed ticket - cancellation charge applied" };
        }
        if (hours >= 24) {
          const charge = Math.min(Math.max(flat, Math.ceil(0.25 * base)), base);
          return { charge, gst: AC_CLASSES.has(cls) && charge > 0 ? Math.ceil(charge * 0.05) : 0, no_refund: false,
            note: "Confirmed ticket - cancellation charge applied" };
        }
        if (hours >= 8) {
          const charge = Math.min(Math.max(flat, Math.ceil(0.5 * base)), base);
          return { charge, gst: AC_CLASSES.has(cls) && charge > 0 ? Math.ceil(charge * 0.05) : 0, no_refund: false,
            note: "Confirmed ticket - cancellation charge applied" };
        }
        return { charge: base, gst: 0, no_refund: true, note: "No refund - less than 8 hours before departure" };
      }
      return { charge: base, gst: 0, no_refund: true, note: "Unknown status/quota combination - full deduction" };
    }

    async function calculateRefund(params) {
      const count = Math.max(1, Number(params.pax || 1));
      const status = params.status === "waiting" ? "waitlisted" : String(params.status || "confirmed").toLowerCase();
      const hours = params.hours == null || params.hours === "" ? null : Number(params.hours);
      if (hours != null && (!Number.isFinite(hours) || hours < 0)) {
        return { error: "Hours before departure must be a non-negative number." };
      }
      const fare = await calculateFare({
        ...params,
        adults: count,
        children: 0
      });
      if (fare.error) return fare;

      const cancel = hours == null ? null : cancellation(fare.base_fare, fare.class, hours, fare.quota, status, {
        category: fare.category,
        train_name: fare.train_name,
        service_profile: fare.service_profile
      });
      const forfeited = {};
      if (fare.quota === "TATKAL" && status === "confirmed") forfeited["Tatkal Charge"] = fare.tatkal_charge;
      else if (["PREMIUM_TATKAL", "PT"].includes(fare.quota)) forfeited["Premium Tatkal Charge"] = fare.tatkal_charge;
      const totalPaid = pyRound(fare.total, 2);
      const totalPaidPerPax = pyRound(totalPaid / count, 2);
      const nonRefundable = fare.convenience_fee + fare.convenience_fee_gst
        + fare.payment_gateway_charge + fare.payment_gateway_gst;
      const refundablePerPax = pyRound((totalPaid - nonRefundable) / count, 2);
      const forfeitedTotal = Object.values(forfeited).reduce((sum, value) => sum + Number(value || 0), 0);
      let cancellationCharge = cancel?.charge || 0;
      let cancellationGst = cancel?.gst || 0;
      let netPerPax;
      if (cancel?.no_refund) {
        cancellationCharge = pyRound(Math.max(0, refundablePerPax - forfeitedTotal), 2);
        cancellationGst = 0;
        netPerPax = 0;
      } else {
        netPerPax = pyRound(Math.max(0, refundablePerPax - cancellationCharge - cancellationGst - forfeitedTotal), 2);
      }
      return {
        mode: "ticket",
        train_number: fare.train_number,
        train_name: fare.train_name,
        category: fare.category,
        from_station: fare.from_station,
        to_station: fare.to_station,
        distance_km: fare.distance_km,
        class: fare.class,
        quota: fare.quota,
        status,
        num_passengers: count,
        cancellation_hours: hours,
        breakdown: {
          base_fare: fare.base_fare,
          tatkal_charge: fare.tatkal_charge,
          superfast_surcharge: fare.superfast_surcharge,
          reservation_fee: fare.reservation_fee,
          convenience_fee: fare.convenience_fee,
          convenience_fee_gst: fare.convenience_fee_gst,
          payment_gateway_charge: fare.payment_gateway_charge,
          payment_gateway_gst: fare.payment_gateway_gst,
          gst_on_fare: fare.gst_on_fare,
          rounding_adjustment: fare.rounding_adjustment
        },
        non_refundable_fees: pyRound(nonRefundable, 2),
        total_paid_per_pax: totalPaidPerPax,
        total_paid: totalPaid,
        forfeited_components: Object.keys(forfeited).length ? forfeited : null,
        cancellation_charge_per_pax: cancellationCharge,
        cancellation_gst_per_pax: cancellationGst,
        cancellation_note: cancel?.note || "No cancellation",
        no_refund: Boolean(cancel?.no_refund),
        net_refund_per_pax: netPerPax,
        net_refund_total: pyRound(netPerPax * count, 2)
      };
    }

    return { calculateFare, calculateRefund };
  }

  const CATEGORY_RANK = {
    Rajdhani: 0, Duronto: 1, Shatabdi: 2, "Vande Bharat": 3, "Jan Shatabdi": 4,
    "Garib Rath": 5, Humsafar: 6, Superfast: 7, "Express/Mail": 8, Suvidha: 9,
    "Amrit Bharat": 10, "Namo Bharat RRTS": 11, "Passenger/Local": 12
  };

  function parseTimeMinutes(text) {
    const value = String(text || "").trim();
    if (!value || value === "-" || value === "SRC" || value === "DSTN") return null;
    const dayMatch = value.match(/(\d{1,2}):(\d{2})\s*\(Day\s*(\d+)\)/);
    if (dayMatch) return (Number(dayMatch[3]) - 1) * 1440 + Number(dayMatch[1]) * 60 + Number(dayMatch[2]);
    const plain = value.match(/^(\d{1,2}):(\d{2})$/);
    return plain ? Number(plain[1]) * 60 + Number(plain[2]) : null;
  }

  function durationString(fromTime, toTime) {
    if (fromTime === null || toTime === null) return "";
    const diff = toTime - fromTime;
    if (diff < 0) return "";
    const h = Math.floor(diff / 60);
    const m = diff % 60;
    return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
  }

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
  const METRO_LOOKUP = new Map();
  for (const cluster of METRO_CLUSTERS) {
    for (const code of cluster) METRO_LOOKUP.set(code, cluster);
  }
  const WEEKDAYS = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"];

  function isHaltingStop(route, idx, minHaltMins = 1) {
    if (!Array.isArray(route) || idx < 0 || idx >= route.length) return false;
    if (idx === 0 || idx === route.length - 1) return true;
    const stop = route[idx] || {};
    const arr = parseTimeMinutes(stop.arrival);
    const dep = parseTimeMinutes(stop.departure);
    if (arr === null && dep === null) return false;
    if (arr !== null && dep !== null) {
      if (dep === arr) return false;
      const diff = dep >= arr ? dep - arr : (dep + 1440) - arr;
      return diff >= minHaltMins;
    }
    return true;
  }

  function shiftIsoDate(dateStr, offsetDays) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(dateStr || ""))) return null;
    const [y, m, d] = String(dateStr).split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d));
    dt.setUTCDate(dt.getUTCDate() + Number(offsetDays || 0));
    return dt.toISOString().slice(0, 10);
  }

  function runsOnDate(train, isoDate) {
    if (!isoDate || !/^\d{4}-\d{2}-\d{2}$/.test(String(isoDate))) return true;
    const raw = train?.run_days;
    if (!raw) return true;
    const [y, m, d] = String(isoDate).split("-").map(Number);
    const weekday = WEEKDAYS[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
    if (Array.isArray(raw)) {
      if (!raw.length) return true;
      return raw.some((item) => String(item).trim().toUpperCase().slice(0, 3) === weekday);
    }
    if (typeof raw === "object") {
      const vals = Object.values(raw);
      if (!vals.some(Boolean)) return true;
      const match = Object.entries(raw).find(([k]) => String(k).trim().toUpperCase().slice(0, 3) === weekday);
      return match ? Boolean(match[1]) : false;
    }
    return true;
  }

  function connectionComfortScore(layoverMins, isMetroTransfer, minBuffer) {
    // Sweet spot: 60–120 min buffer; penalize tight transfers harder than modest waits.
    let penalty = 0;
    if (layoverMins < 60) penalty = (60 - layoverMins) * 3;
    else if (layoverMins > 120) penalty = (layoverMins - 120) * 0.5;
    if (layoverMins < minBuffer) penalty += 1000;
    if (isMetroTransfer) penalty += 35;
    return penalty;
  }

  // Port of TrainsBetweenStations.find_trains (src/services/train_between.py):
  // intersect the trains serving both stations, then load only those candidates.
  async function findTrainsBetween(fromStation, toStation, { getTrain, getStationTrains, category = null } = {}) {
    const fromCode = String(fromStation || "").trim().toUpperCase();
    const toCode = String(toStation || "").trim().toUpperCase();
    if (!fromCode || !toCode || fromCode === toCode) return [];

    const [fromStops, toStops] = await Promise.all([
      getStationTrains(fromCode),
      getStationTrains(toCode)
    ]);
    const toNumbers = new Set((toStops || []).map((entry) => String(entry[0])));
    const candidates = [...new Set((fromStops || []).map((entry) => String(entry[0])))]
      .filter((number) => toNumbers.has(number));

    const trains = await Promise.all(candidates.map((number) => getTrain(number)));
    const results = [];

    trains.forEach((train, index) => {
      if (!train) return;
      if (category && train.category !== category) return;
      const route = train.route || [];
      let fromIdx = null;
      let toIdx = null;
      route.forEach((stop, i) => {
        const code = String(stop.station_code || "").trim().toUpperCase();
        if (code === fromCode && fromIdx === null) fromIdx = i;
        if (code === toCode) toIdx = i;
      });
      if (fromIdx === null || toIdx === null || fromIdx >= toIdx) return;
      if (!isHaltingStop(route, fromIdx) || !isHaltingStop(route, toIdx)) return;

      const fromStop = route[fromIdx];
      const toStop = route[toIdx];
      const distance = Math.abs(Number(toStop.distance_km || 0) - Number(fromStop.distance_km || 0));
      if (!distance) return;

      const fromArrival = fromStop.arrival || "";
      const fromDeparture = fromStop.departure || "";
      const toArrival = toStop.arrival || "";
      const toDeparture = toStop.departure || "";
      const fromTime = parseTimeMinutes(fromArrival && fromArrival !== "-" ? fromArrival : fromDeparture);
      const toTime = parseTimeMinutes(toArrival && toArrival !== "-" ? toArrival : toDeparture);

      results.push({
        train_number: String(train.train_number || candidates[index]),
        train_name: train.train_name || "",
        category: train.category || "",
        classes: train.classes || [],
        run_days: train.run_days || [],
        origin: route[0]?.station_code || "",
        destination: route[route.length - 1]?.station_code || "",
        from_station: fromCode,
        to_station: toCode,
        from_arrival: fromArrival,
        from_departure: fromDeparture,
        to_arrival: toArrival,
        to_departure: toDeparture,
        distance_km: distance,
        duration: durationString(fromTime, toTime)
      });
    });

    results.sort((a, b) =>
      (CATEGORY_RANK[a.category] ?? 99) - (CATEGORY_RANK[b.category] ?? 99) ||
      Number(a.train_number) - Number(b.train_number)
    );
    return results;
  }

  // One-change itineraries AAA -> HUB -> BBB via static timetable graph.
  // Supports running-day validation (when `date` is provided), metro-cluster
  // transfers with a wider buffer, halt-only hubs, and comfort-scored dedup.
  async function findConnectionsBetween(
    fromStation,
    toStation,
    {
      getTrain,
      getStationTrains,
      category = null,
      date = null,
      minBufferMins = 25,
      minMetroBufferMins = 60,
      maxLayoverMins = 720,
      includeMetroTransfers = true,
      maxResults = 10
    } = {}
  ) {
    const fromCode = String(fromStation || "").trim().toUpperCase();
    const toCode = String(toStation || "").trim().toUpperCase();
    if (!fromCode || !toCode || fromCode === toCode) return [];

    const [fromStops, toStops] = await Promise.all([getStationTrains(fromCode), getStationTrains(toCode)]);
    const fromNumbers = [...new Set((fromStops || []).map((e) => String(e[0])))];
    const toNumbers = [...new Set((toStops || []).map((e) => String(e[0])))];
    if (!fromNumbers.length || !toNumbers.length) return [];

    const [fromTrains, toTrains] = await Promise.all([
      Promise.all(fromNumbers.map((n) => getTrain(n))),
      Promise.all(toNumbers.map((n) => getTrain(n)))
    ]);

    const stopCode = (s) => String(s?.station_code || "").trim().toUpperCase();
    const absTime = (stop, fields) => {
      for (const f of fields) {
        const m = parseTimeMinutes(stop?.[f]);
        if (m !== null) return m;
      }
      return null;
    };
    const seriesCache = new Map();
    const seriesFor = (train) => {
      const num = String(train.train_number || "");
      if (seriesCache.has(num)) return seriesCache.get(num);
      const route = train.route || [];
      const mk = (fields) => {
        const out = [];
        let prev = null;
        route.forEach((stop) => {
          let t = absTime(stop, fields);
          if (t !== null && prev !== null && t < prev) t += 1440 * Math.ceil((prev - t) / 1440);
          out.push(t);
          if (t !== null) prev = t;
        });
        return out;
      };
      const s = { arr: mk(["arrival", "departure"]), dep: mk(["departure", "arrival"]) };
      seriesCache.set(num, s);
      return s;
    };

    const legView = (train, fIdx, tIdx) => {
      const route = train.route || [];
      const ser = seriesFor(train);
      const depAbs = ser.dep[fIdx];
      const arrAbs = ser.arr[tIdx];
      return {
        train_number: String(train.train_number || ""),
        train_name: train.train_name || "",
        category: train.category || "",
        classes: train.classes || [],
        from_station: stopCode(route[fIdx]),
        to_station: stopCode(route[tIdx]),
        from_arrival: route[fIdx].arrival || "",
        from_departure: route[fIdx].departure || "",
        to_arrival: route[tIdx].arrival || "",
        to_departure: route[tIdx].departure || "",
        distance_km: Math.abs(Number(route[tIdx].distance_km || 0) - Number(route[fIdx].distance_km || 0)),
        duration: durationString(depAbs, arrAbs),
      };
    };

    // A hub only counts where BOTH trains actually halt for passengers (>=2 min),
    // except origin/terminus stops which are legitimate changes. Missing times are rejected.
    const haltOk = (train, idx) => isHaltingStop(train.route || [], idx, 2);

    const byHub = new Map();
    toTrains.forEach((train) => {
      if (!train) return;
      if (category && train.category !== category) return;
      const route = train.route || [];
      const toIdx = route.findIndex((s) => stopCode(s) === toCode);
      if (toIdx < 0 || !isHaltingStop(route, toIdx)) return;
      for (let h = 0; h < toIdx; h++) {
        const hub = stopCode(route[h]);
        if (!hub || hub === fromCode || hub === toCode) continue;
        const depAbs = seriesFor(train).dep[h];
        if (depAbs === null || !haltOk(train, h)) continue;
        if (!byHub.has(hub)) byHub.set(hub, []);
        byHub.get(hub).push({ train, hubIdx: h, hubCode: hub, toIdx, depAbs });
      }
    });
    if (!byHub.size) return [];

    const results = [];
    const seen = new Set();
    fromTrains.forEach((train) => {
      if (!train) return;
      if (category && train.category !== category) return;
      const route = train.route || [];
      const fromIdx = route.findIndex((s) => stopCode(s) === fromCode);
      if (fromIdx < 0 || !isHaltingStop(route, fromIdx)) return;
      const depOriginAbs = seriesFor(train).dep[fromIdx];
      if (depOriginAbs === null) return;
      if (date) {
        const leg1OriginOffset = Math.floor(depOriginAbs / 1440);
        const leg1OriginDate = shiftIsoDate(date, -leg1OriginOffset);
        if (!runsOnDate(train, leg1OriginDate)) return;
      }
      const fromKm = Number(route[fromIdx].distance_km || 0);
      for (let h = fromIdx + 1; h < route.length; h++) {
        const hub = stopCode(route[h]);
        if (!hub || hub === toCode) continue;
        const arrAbs = seriesFor(train).arr[h];
        if (arrAbs === null || !haltOk(train, h)) continue;
        const l1Dist = Math.abs(Number(route[h].distance_km || 0) - fromKm);

        const transferHubs = [hub];
        if (includeMetroTransfers) {
          const cluster = METRO_LOOKUP.get(hub);
          if (cluster) {
            for (const alt of cluster) {
              if (alt !== hub && alt !== fromCode && alt !== toCode) transferHubs.push(alt);
            }
          }
        }

        for (const leg2Hub of transferHubs) {
          const leg2s = byHub.get(leg2Hub);
          if (!leg2s) continue;
          const isMetro = leg2Hub !== hub;
          const effMinBuffer = isMetro
            ? Math.max(minBufferMins, minMetroBufferMins)
            : (l1Dist > 800 ? Math.max(minBufferMins, 45) : minBufferMins);

          for (const leg2 of leg2s) {
            if (String(leg2.train.train_number) === String(train.train_number)) continue;
            const layover = leg2.depAbs - arrAbs;
            if (layover < effMinBuffer || layover > maxLayoverMins) continue;
            if (date) {
              const leg2DepDayOffset = Math.floor(leg2.depAbs / 1440) - Math.floor(depOriginAbs / 1440);
              const leg2BoardDate = shiftIsoDate(date, leg2DepDayOffset);
              const leg2OriginDate = shiftIsoDate(leg2BoardDate, -Math.floor(leg2.depAbs / 1440));
              if (!runsOnDate(leg2.train, leg2OriginDate)) continue;
            }
            const arrDestAbs = seriesFor(leg2.train).arr[leg2.toIdx];
            if (arrDestAbs === null) continue;
            const key = `${train.train_number}|${hub}|${leg2Hub}|${leg2.train.train_number}`;
            if (seen.has(key)) continue;
            seen.add(key);
            const l1 = legView(train, fromIdx, h);
            const l2 = legView(leg2.train, leg2.hubIdx, leg2.toIdx);
            const c1 = new Set((l1.classes || []).map((c) => String(c).toUpperCase()));
            const commonClasses = (l2.classes || []).map((c) => String(c).toUpperCase()).filter((c) => c1.has(c));
            const leg2Stop = (leg2.train.route || [])[leg2.hubIdx] || {};
            results.push({
              hub,
              hub_name: route[h].station_name || hub,
              hub_to: isMetro ? leg2Hub : hub,
              hub_to_name: isMetro ? (leg2Stop.station_name || leg2Hub) : (route[h].station_name || hub),
              transfer_type: isMetro ? "metro" : "same_station",
              common_classes: commonClasses,
              leg1: l1,
              leg2: l2,
              layover_mins: layover,
              duration_mins: arrDestAbs - depOriginAbs,
              distance_km: l1.distance_km + l2.distance_km,
              dep_abs: depOriginAbs,
              leg2_dep_abs: leg2.depAbs,
              arr_abs: arrDestAbs,
              _comfort: connectionComfortScore(layover, isMetro, effMinBuffer),
            });
          }
        }
      }
    });

    // One card per train pair: pick the hub with the best comfort score (60–120m sweet spot, same-station preferred).
    const byPair = new Map();
    for (const r of results) {
      const key = `${r.leg1.train_number}|${r.leg2.train_number}`;
      const prev = byPair.get(key);
      if (!prev || r._comfort < prev._comfort ||
          (r._comfort === prev._comfort && r.duration_mins < prev.duration_mins)) {
        byPair.set(key, r);
      }
    }
    const deduped = [...byPair.values()].map(({ _comfort, ...rest }) => rest);
    deduped.sort((a, b) => a.duration_mins - b.duration_mins || a.dep_abs - b.dep_abs);
    return deduped.slice(0, maxResults);
  }

  function createStaticApi({ baseURL, fetchImpl = globalThis.fetch } = {}) {
    const rootURL = baseURL || new URL("data/", globalThis.document?.baseURI || "http://localhost/");
    let catalogPromise;
    let configPromise;
    const shardPromises = new Map();
    const stationShardPromises = new Map();
    let engine;

    async function fetchJSON(relativePath) {
      const response = await fetchImpl(new URL(relativePath, rootURL), { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`Could not load static data (${response.status}): ${relativePath}`);
      return response.json();
    }

    async function loadConfig() {
      configPromise ||= fetchJSON("config.json");
      const config = await configPromise;
      if (!engine) {
        engine = createFareEngine({
          fareRates: config.fare_rates,
          surcharges: config.surcharges,
          tatkalRules: config.tatkal_rules,
          getTrain: loadTrain
        });
      }
      return config;
    }

    async function loadCatalog() {
      catalogPromise ||= fetchJSON("train-index.json");
      const [catalog, config] = await Promise.all([catalogPromise, loadConfig()]);
      return { trains: catalog.trains || [], surcharges: config.surcharges };
    }

    async function loadTrain(number) {
      const trainNumber = String(number);
      const shard = trainNumber.slice(0, 2);
      if (!shardPromises.has(shard)) {
        shardPromises.set(shard, fetchJSON(`trains/${shard}.json`));
      }
      const trains = await shardPromises.get(shard);
      return trains[trainNumber] || null;
    }

    async function loadStationTrains(code) {
      const stationCode = String(code || "").trim().toUpperCase();
      const shard = stationCode.slice(0, 2);
      if (!stationShardPromises.has(shard)) {
        stationShardPromises.set(shard, fetchJSON(`stations/${shard}.json`));
      }
      const stations = await stationShardPromises.get(shard);
      return stations[stationCode] || [];
    }

    return {
      loadCatalog,
      loadTrain,
      loadStationTrains,
      findTrainsBetween(from, to, category = null) {
        return findTrainsBetween(from, to, { getTrain: loadTrain, getStationTrains: loadStationTrains, category });
      },
      findConnectionsBetween(from, to, category = null, opts = {}) {
        return findConnectionsBetween(from, to, { getTrain: loadTrain, getStationTrains: loadStationTrains, category, ...opts });
      },
      async calculateFare(params) {
        await loadConfig();
        return engine.calculateFare(params);
      },
      async calculateRefund(params) {
        await loadConfig();
        return engine.calculateRefund(params);
      }
    };
  }

  return { createFareEngine, createStaticApi, pyRound, findTrainsBetween, findConnectionsBetween };
});
