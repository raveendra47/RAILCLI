(() => {
  "use strict";

  const configured = (document.querySelector('meta[name="rail-api-base"]')?.content || "").trim().replace(/\/+$/, "");
  const API = configured || (location.protocol === "file:" ? "http://127.0.0.1:8765" : "");
  const state = {
    trains: [],
    catalogLoaded: false,
    stations: new Map(),
    fareRoute: null,
    refundRoute: null,
    loadedTrain: { fare: "", refund: "" }
  };
  const autocompleteRefreshers = [];
  let toastTimer = null;

  const $ = (id) => document.getElementById(id);
  const esc = (value) =>
    String(value ?? "").replace(/[&<>'"]/g, (c) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      "'": "&#39;",
      '"': "&quot;"
    }[c]));

  function inr(value) {
    const num = Number(value || 0);
    const abs = Math.abs(num);
    const isWhole = Math.abs(abs - Math.round(abs)) < 1e-6;
    const formatted = abs.toLocaleString(
      "en-IN",
      isWhole
        ? { maximumFractionDigits: 0 }
        : { minimumFractionDigits: 2, maximumFractionDigits: 2 }
    );
    return `${num < 0 ? "-" : ""}₹${formatted}`;
  }

  function formatQuota(code) {
    const map = {
      GN: "General",
      GENERAL: "General",
      TQ: "Tatkal",
      TATKAL: "Tatkal",
      PT: "Premium Tatkal",
      PREMIUM_TATKAL: "Premium Tatkal"
    };
    const key = String(code || "GN").toUpperCase();
    return map[key] || String(code || "General");
  }

  function normalizeQuotaValue(raw) {
    const text = String(raw || "").toUpperCase();
    if (/PT|PREMIUM/.test(text)) return "PREMIUM_TATKAL";
    if (/TQ|TATKAL/.test(text)) return "TATKAL";
    return "GN";
  }

  function formatStatusShort(status) {
    const key = String(status || "confirmed").toLowerCase();
    if (key.startsWith("conf") || key === "cnf") return "CONF";
    if (key.startsWith("rac")) return "RAC";
    if (key.startsWith("wait") || key === "wl") return "WL";
    return key.toUpperCase();
  }

  function selectedOptionLabel(selectEl) {
    return selectEl?.selectedOptions?.[0]?.textContent?.trim() || selectEl?.value || "";
  }

  async function api(path, params = {}) {
    const url = new URL(API + path, location.href);
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== null && String(value).trim() !== "") {
        url.searchParams.set(key, String(value).trim());
      }
    });
    let response;
    try {
      response = await fetch(url, { headers: { Accept: "application/json" } });
    } catch {
      throw new Error(`Cannot reach ${url.origin}. Is live_server.py running on that port?`);
    }
    const raw = await response.text();
    let data = null;
    try { data = JSON.parse(raw); } catch { /* not JSON */ }
    if (data === null) {
      throw new Error(`${url.origin}${url.pathname} returned ${response.status} but not JSON. This address is a plain file server, not live_server.py. Check the rail-api-base port in index.html.`);
    }
    if (!response.ok || data.error) {
      throw new Error(data.error || `Request failed (${response.status})`);
    }
    return data;
  }

  function toast(message) {
    const el = $("toast");
    if (!el) return;
    el.textContent = message;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2800);
  }

  function extractTrainNumber(value) {
    const match = String(value || "").match(/\b\d{5}\b/);
    return match ? match[0] : String(value || "").trim();
  }

  function stationLabel(station) {
    if (typeof station === "string") return station;
    const code = station.code || station.station_code || "";
    return `${code}${station.name ? ` - ${station.name}` : ""}`;
  }

  async function loadCatalog() {
    try {
      const catalog = await api("/api/catalog");
      state.trains = (catalog.trains || [])
        .map((train) => {
          const number = extractTrainNumber(train.n || train.train_number);
          const name = String(train.name || train.train_name || "").trim();
          return {
            number,
            name,
            nameLower: name.toLowerCase(),
            search: `${number} ${name}`.toLowerCase()
          };
        })
        .filter((train) => train.number);
      (catalog.stations || []).forEach((station) => state.stations.set(station.code, station));
      state.catalogLoaded = true;
      state.surcharges = catalog.surcharges || null;
      ["fare", "refund"].forEach((k) => syncPay(k));
      autocompleteRefreshers.forEach((refresh) => refresh());
    } catch (error) {
      state.catalogLoaded = true;
      toast(`Catalog unavailable: ${error.message}`);
    }
  }

  function searchTrains(rawQuery, limit = 20) {
    const q = String(rawQuery || "")
      .replace(/[-–—]+/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
    if (!q) return state.trains.slice(0, limit);

    const tokens = q.split(" ").filter(Boolean);
    const exact = [];
    const prefix = [];
    const contains = [];

    for (const train of state.trains) {
      if (train.number === q || train.nameLower === q) {
        exact.push(train);
      } else if (train.number.startsWith(q) || train.nameLower.startsWith(q)) {
        prefix.push(train);
      } else if (tokens.every((token) => train.search.includes(token))) {
        contains.push(train);
      }
      if (exact.length + prefix.length >= limit && contains.length >= limit) break;
    }

    return [...exact, ...prefix, ...contains].slice(0, limit);
  }

  function initTrainAutocomplete(kind) {
    const input = $(`${kind}-train`);
    const menu = $(`${kind}-train-menu`);
    if (!input || !menu) return;

    let matches = [];
    let activeIndex = -1;

    function close() {
      menu.classList.remove("open");
      input.setAttribute("aria-expanded", "false");
      activeIndex = -1;
    }

    function selectTrain(train) {
      input.value = train.name ? `${train.number} - ${train.name}` : train.number;
      close();
      loadTrainRoute(kind, { force: true });
    }

    function highlight(index) {
      const items = [...menu.querySelectorAll(".combo-item")];
      if (!items.length) return;
      activeIndex = (index + items.length) % items.length;
      items.forEach((el, i) => el.classList.toggle("active", i === activeIndex));
      items[activeIndex].scrollIntoView({ block: "nearest" });
    }

    function render() {
      matches = searchTrains(input.value, 20);
      activeIndex = -1;

      if (!state.catalogLoaded && !state.trains.length) {
        menu.innerHTML = `<div class="combo-empty">Loading train catalog…</div>`;
      } else if (!matches.length) {
        menu.innerHTML = `<div class="combo-empty">No matching trains found</div>`;
      } else {
        menu.innerHTML = matches
          .map(
            (train, idx) => `<button type="button" class="combo-item" role="option" data-idx="${idx}">
              <span class="combo-num">${esc(train.number)}</span>
              <span class="combo-name">${esc(train.name || "Unnamed Train")}</span>
            </button>`
          )
          .join("");
      }

      menu.classList.add("open");
      input.setAttribute("aria-expanded", "true");
    }

    autocompleteRefreshers.push(() => {
      if (menu.classList.contains("open")) render();
    });

    input.addEventListener("focus", render);
    input.addEventListener("input", render);

    input.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        if (!menu.classList.contains("open")) render();
        highlight(activeIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        if (!menu.classList.contains("open")) render();
        highlight(activeIndex - 1);
      } else if (event.key === "Enter" && menu.classList.contains("open")) {
        if (activeIndex >= 0 && matches[activeIndex]) {
          event.preventDefault();
          selectTrain(matches[activeIndex]);
        } else if (matches.length === 1) {
          event.preventDefault();
          selectTrain(matches[0]);
        } else {
          close();
        }
      } else if (event.key === "Escape") {
        close();
      }
    });

    menu.addEventListener("mousedown", (event) => {
      const btn = event.target.closest(".combo-item");
      if (!btn) return;
      event.preventDefault();
      const train = matches[Number(btn.dataset.idx)];
      if (train) selectTrain(train);
    });

    document.addEventListener("click", (event) => {
      if (!input.contains(event.target) && !menu.contains(event.target)) close();
    });
  }

  function routeStations(data) {
    const route = data.route || data.timetable || data.stations || [];
    return route
      .map((item) => {
        if (typeof item === "string") return { code: item.toUpperCase(), name: "" };
        const code = String(item.station_code || item.code || item.station || "").toUpperCase();
        const name = item.station_name || item.name || "";
        return {
          code,
          name,
          distance: item.distance_km ?? item.distance ?? "",
          arrival: item.arrival || "",
          departure: item.departure || ""
        };
      })
      .filter((item) => item.code);
  }

  function setOptions(select, stations, placeholder = "Select station") {
    select.innerHTML =
      `<option value="">${esc(placeholder)}</option>` +
      stations
        .map((station) => `<option value="${esc(station.code)}"${station.distance !== undefined && station.distance !== "" ? ` data-sub="${esc(station.distance)} km"` : ""}>${esc(stationLabel(station))}</option>`)
        .join("");
  }

  async function loadTrainRoute(kind, { force = false } = {}) {
    const input = $(`${kind}-train`);
    const from = $(`${kind}-from`);
    const to = $(`${kind}-to`);
    const classSelect = $(`${kind}-class`);
    const routeKey = kind === "fare" ? "fareRoute" : "refundRoute";

    let number = extractTrainNumber(input.value);
    if (!/^\d{5}$/.test(number)) {
      const query = String(input.value || "")
        .replace(/[-–—]+/g, " ")
        .replace(/\s+/g, " ")
        .trim()
        .toLowerCase();
      const match = state.trains.find(
        (train) => train.nameLower === query || train.nameLower.includes(query) || train.number === query
      );
      if (match) number = match.number;
    }

    if (!/^\d{5}$/.test(number)) {
      state[routeKey] = null;
      state.loadedTrain[kind] = "";
      setOptions(from, [], "Select train first");
      setOptions(to, [], "Select from station first");
      classSelect.innerHTML = `<option value="">Select class</option>`;
      return false;
    }

    if (!force && state.loadedTrain[kind] === number && (state[routeKey] || []).length) {
      return true;
    }

    try {
      const data = await api("/api/train", { number });
      const route = routeStations(data);
      state[routeKey] = route;
      state.loadedTrain[kind] = number;
      setOptions(from, route, "Select station");
      setOptions(to, [], "Select from station first");

      const classes = data.classes || data.available_classes || [];
      classSelect.innerHTML =
        `<option value="">Select class</option>` +
        classes
          .map((cls) => {
            const code = String(cls).trim().toUpperCase();
            return `<option value="${esc(code)}">${esc(cls)}</option>`;
          })
          .join("");

      input.value = data.train_name ? `${number} - ${data.train_name}` : number;
      toast(`Loaded ${route.length} stations for ${number}`);
      return true;
    } catch (error) {
      state[routeKey] = null;
      state.loadedTrain[kind] = "";
      setOptions(from, [], "Select train first");
      setOptions(to, [], "Select from station first");
      classSelect.innerHTML = `<option value="">Select class</option>`;
      toast(error.message);
      return false;
    }
  }

  function populateTo(kind, fromCode) {
    const route = state[kind === "fare" ? "fareRoute" : "refundRoute"] || [];
    const to = $(`${kind}-to`);
    const code = String(fromCode || "").toUpperCase();
    if (!route.length || !code) {
      setOptions(to, [], "Select from station first");
      return;
    }
    const index = route.findIndex((station) => station.code === code);
    setOptions(to, route, "Select station");
    [...to.options].forEach((option) => {
      if (!option.value) return;
      const optionIndex = route.findIndex((station) => station.code === option.value);
      option.disabled = optionIndex <= index;
    });
  }

  function setTab(tab, updateHash = true) {
    const valid = ["fare", "refund", "pnr"].includes(tab) ? tab : "fare";
    document.querySelectorAll(".tab").forEach((button) => {
      button.classList.toggle("active", button.dataset.tab === valid);
    });
    document.querySelectorAll(".tool").forEach((tool) => tool.classList.remove("active"));
    $(`${valid}-tool`)?.classList.add("active");
    if (updateHash && location.hash !== `#${valid}`) {
      history.replaceState(null, "", `#${valid}`);
    }
  }

  function tableRow(component, per, total, className = "") {
    const dash = `<span class="stmt-dash">—</span>`;
    return `<tr${className ? ` class="${className}"` : ""}>
      <td class="stmt-comp">${esc(component)}</td>
      <td class="stmt-num">${per === null ? dash : esc(per)}</td>
      <td class="stmt-num">${total === null ? dash : esc(total)}</td>
    </tr>`;
  }

  function renderFareStatement(container, data, train, adults, children, paymentLabel) {
    const totalPax = Math.max(1, adults + children);
    const basePer = Number(data.base_fare || 0);
    const baseTotal = data.base_total != null ? Number(data.base_total) : basePer * totalPax;
    const tatkalPer = Number(data.tatkal_charge || 0);
    const tatkalTotal = data.tatkal_total != null ? Number(data.tatkal_total) : tatkalPer * totalPax;
    const sfPer = Number(data.superfast_surcharge ?? data.surcharge ?? 0);
    const sfTotal = data.superfast_total != null ? Number(data.superfast_total) : sfPer * totalPax;
    const reservationPer = Number(data.reservation_fee || 0);
    const reservationTotal = data.reservation_total != null ? Number(data.reservation_total) : reservationPer * totalPax;
    const gstPer = Number(data.gst_on_fare || 0);
    const gstTotal = data.gst_on_fare_total != null ? Number(data.gst_on_fare_total) : gstPer * totalPax;
    const rounding = Number(data.rounding_adjustment || 0);

    const subtotalPer = basePer + tatkalPer + sfPer + reservationPer + gstPer;
    const subtotalTotal =
      data.ticket_subtotal != null
        ? Number(data.ticket_subtotal)
        : baseTotal + tatkalTotal + sfTotal + reservationTotal + gstTotal + rounding;

    const convenience = Number(data.convenience_fee || 0) + Number(data.convenience_fee_gst || 0);
    const gateway = Number(data.payment_gateway_charge || 0) + Number(data.payment_gateway_gst || 0);
    const grandTotal = Number(data.total ?? subtotalTotal + convenience + gateway);
    const grandPer = data.total_per_pax != null ? Number(data.total_per_pax) : grandTotal / totalPax;

    const peakTag = data.peak_season === true ? "PEAK" : data.peak_season === false ? "LEAN" : "STD";
    const paxLabel = `${adults} Adult${adults === 1 ? "" : "s"}${children > 0 ? `, ${children} Child${children === 1 ? "" : "ren"}` : ""}`;
    const perColHeader = children > 0 ? "Per pax" : "Per adult";
    const trainLabel = `${data.train_number || train}${data.train_name ? ` ${data.train_name}` : ""}`;
    const routeLabel = `${data.from_station || $("fare-from").value} → ${data.to_station || $("fare-to").value}`;

    const fromC = data.from_station || $("fare-from").value;
    const cfee = Number(data.convenience_fee || 0), cfeeGst = Number(data.convenience_fee_gst || 0);
    const pgFee = Number(data.payment_gateway_charge || 0), pgGst = Number(data.payment_gateway_gst || 0);
    const gwName = GWL[data.gateway] || "";
    const other = Math.round((grandTotal - (subtotalTotal + convenience + gateway)) * 100) / 100;
    const hasOther = Math.abs(other) > 0.009;
    const toC = data.to_station || $("fare-to").value;
    const parts = [
      ["Base fare", baseTotal, "s0"],
      ["Charges", tatkalTotal + sfTotal + reservationTotal, "s1"],
      ["GST", gstTotal + rounding, "s2"],
      ["Online fees", convenience + gateway, "s3"]
    ].filter((p) => p[1] > 0);
    const mixSum = parts.reduce((s, p) => s + p[1], 0) || 1;
    const seasonChip = data.peak_season === true ? `<span class="chip hot">Peak season</span>` : data.peak_season === false ? `<span class="chip cool">Lean season</span>` : "";

    container.innerHTML = `<article class="ticket fare-ticket">
      <header class="tk-head">
        <div class="tk-train"><b>${esc(data.train_number || train)}</b><span>${esc(data.train_name || "")}</span></div>
        <div class="tk-route">
          <div><strong>${esc(fromC)}</strong></div>
          <i class="track">${data.distance_km ? `<em>${esc(data.distance_km)} km</em>` : ""}</i>
          <div><strong>${esc(toC)}</strong></div>
        </div>
      </header>
      <div class="tk-chips">
        <span class="chip">${esc(data.class || $("fare-class").value || "-")}</span>
        <span class="chip">${esc(formatQuota(data.quota || $("fare-quota").value))}</span>
        <span class="chip">${esc(paxLabel)}</span>
        <span class="chip">${esc(paymentLabel)}${gwName ? ` via ${esc(gwName)}` : ""}</span>
        ${seasonChip}
      </div>
      <div class="tk-total"><small>Total to pay</small><strong>${inr(grandTotal)}</strong><span>${inr(grandPer)} per ${children > 0 ? "passenger" : "adult"}</span></div>
      <div class="mix" role="img" aria-label="Fare composition">${parts.map((p) => `<i class="${p[2]}" style="width:${((p[1] / mixSum) * 100).toFixed(1)}%"></i>`).join("")}</div>
      <div class="legend">${parts.map((p) => `<span style="--c:${{s0:"#1b3f8b",s1:"#f2a900",s2:"#6b8fd6",s3:"#9aa8c0"}[p[2]]}">${p[0]} ${inr(p[1])}</span>`).join("")}</div>
      <div class="stub"></div>
      <div class="table-scroll">
        <table class="statement-table">
          <thead><tr><th class="stmt-comp" align="left">Component</th><th class="stmt-num">${esc(perColHeader)}</th><th class="stmt-num">Total</th></tr></thead>
          <tbody>
            ${tableRow("Base fare", inr(basePer), inr(baseTotal))}
            ${tableRow("Tatkal charge", tatkalPer ? inr(tatkalPer) : null, tatkalTotal ? inr(tatkalTotal) : null)}
            ${tableRow("Superfast surcharge", sfPer ? inr(sfPer) : null, sfTotal ? inr(sfTotal) : null)}
            ${tableRow("Reservation fee", reservationPer ? inr(reservationPer) : null, reservationTotal ? inr(reservationTotal) : null)}
            ${tableRow("GST on fare (5%)", gstPer ? inr(gstPer) : null, gstTotal ? inr(gstTotal) : null)}
            ${tableRow("Rounding (to ₹5)", null, rounding ? inr(rounding) : null, "stmt-divider-after")}
            ${tableRow("Ticket subtotal", inr(subtotalPer), inr(subtotalTotal), "stmt-subtotal-row")}
            ${tableRow("Convenience fee", null, cfee ? inr(cfee) : null, "stmt-muted-row")}
            ${tableRow("GST on convenience fee (18%)", null, cfeeGst ? inr(cfeeGst) : null, "stmt-muted-row")}
            ${tableRow("Gateway charge", null, pgFee ? inr(pgFee) : null, "stmt-muted-row")}
            ${tableRow("GST on gateway charge (18%)", null, pgGst ? inr(pgGst) : null, "stmt-muted-row" + (hasOther ? "" : " stmt-divider-after"))}
            ${hasOther ? tableRow("Other charges", null, inr(other), "stmt-muted-row stmt-divider-after") : ""}
            ${tableRow("Grand total", inr(grandPer), inr(grandTotal), "stmt-grand-row")}
          </tbody>
        </table>
      </div>
      <div class="statement-foot">Convenience and gateway fees are not refunded on cancellation.</div>
    </article>`;
  }

  function renderRefundStatement(container, data, train, hrs, pax) {
    const breakdown = data.breakdown || {};
    const count = Math.max(1, Number(data.num_passengers || pax || 1));
    const bf = Number(breakdown.base_fare ?? data.base_fare ?? 0);
    const tatkal = Number(breakdown.tatkal_charge || 0);
    const superfast = Number(breakdown.superfast_surcharge || 0);
    const reservation = Number(breakdown.reservation_fee || 0);
    const gst = Number(breakdown.gst_on_fare || 0);
    const rounding = Number(breakdown.rounding_adjustment || 0);

    const extrasPer = tatkal + superfast + reservation;
    const extrasTotal = extrasPer * count;
    const gstTotal = gst * count + rounding;
    const nonRefund = Number(data.non_refundable_fees || 0);
    const totalPaid = Number(data.total_paid ?? bf * count + extrasTotal + gstTotal + nonRefund);
    const totalPaidPer = Number(data.total_paid_per_pax ?? totalPaid / count);

    const cancelPer = Number(data.cancellation_charge_per_pax || 0);
    const cancelGstPer = Number(data.cancellation_gst_per_pax || 0);
    const forfeited = data.forfeited_components || {};
    const forfeitedPer = Object.values(forfeited).reduce((sum, value) => sum + Number(value || 0), 0);

    const cancelTotal = cancelPer * count;
    const cancelGstTotal = cancelGstPer * count;
    const forfeitedTotal = forfeitedPer * count;
    const totalDeducted =
      data.total_deducted != null
        ? Number(data.total_deducted)
        : cancelTotal + cancelGstTotal + nonRefund + forfeitedTotal;
    const totalDeductedPer = totalDeducted / count;

    const netPer = Number(data.net_refund_per_pax || 0);
    const netTotal = Number(data.net_refund_total ?? netPer * count);
    const refundPercent = totalPaid > 0 ? Math.max(0, Math.min(100, (netTotal / totalPaid) * 100)) : 0;

    const hrsDisplay = `${hrs}h`;
    const trainLabel = `${data.train_number || train}${data.train_name ? ` ${data.train_name}` : ""}`;
    const routeLabel = `${data.from_station || $("refund-from").value} → ${data.to_station || $("refund-to").value}`;

    const rFrom = data.from_station || $("refund-from").value;
    const bCf = Number(breakdown.convenience_fee || 0), bCfGst = Number(breakdown.convenience_fee_gst || 0);
    const bPg = Number(breakdown.payment_gateway_charge || 0), bPgGst = Number(breakdown.payment_gateway_gst || 0);
    const rTo = data.to_station || $("refund-to").value;
    container.innerHTML = `<article class="ticket refund-ticket">
      <header class="tk-head">
        <div class="tk-train"><b>${esc(data.train_number || train)}</b><span>${esc(data.train_name || "")}</span></div>
        <div class="tk-route">
          <div><strong>${esc(rFrom)}</strong></div><i class="track"></i><div><strong>${esc(rTo)}</strong></div>
        </div>
      </header>
      <div class="tk-chips">
        <span class="chip">${esc(data.class || $("refund-class").value || "-")}</span>
        <span class="chip">${esc(formatQuota(data.quota || $("refund-quota").value))}</span>
        <span class="chip">${count} passenger${count === 1 ? "" : "s"}</span>
        <span class="chip ${/WL|RAC/.test(formatStatusShort(data.status || $("refund-status").value)) ? "hot" : "cool"}">${esc(formatStatusShort(data.status || $("refund-status").value))}</span>
        <span class="chip">Cancelled ${esc(hrsDisplay)} before</span>
      </div>
      <div class="tk-total refund">
        <div class="ring" style="--p:${refundPercent.toFixed(1)}" role="img" aria-label="${refundPercent.toFixed(1)}% refunded"><span>${refundPercent.toFixed(0)}%</span></div>
        <div><small>You get back</small><strong>${inr(netTotal)}</strong><span>of ${inr(totalPaid)} paid · ${inr(netPer)} per passenger</span></div>
      </div>
      ${data.cancellation_note ? `<div class="refund-note">${esc(data.cancellation_note)}</div>` : ""}
      <div class="stub"></div>
      <div class="table-scroll">
        <table class="statement-table">
          <thead><tr><th class="stmt-comp" align="left">Component</th><th class="stmt-num">Per pax</th><th class="stmt-num">Total</th></tr></thead>
          <tbody>
            ${tableRow("Base fare", inr(bf), inr(bf * count))}
            ${tableRow("Tatkal / superfast / reservation", extrasPer ? inr(extrasPer) : null, extrasTotal ? inr(extrasTotal) : null)}
            ${tableRow("GST + rounding", gst ? inr(gst) : null, gstTotal ? inr(gstTotal) : null)}
            ${tableRow("Convenience fee", null, bCf ? inr(bCf) : null, "stmt-muted-row")}
            ${tableRow("GST on convenience fee (18%)", null, bCfGst ? inr(bCfGst) : null, "stmt-muted-row")}
            ${tableRow("Gateway charge", null, bPg ? inr(bPg) : null, "stmt-muted-row")}
            ${tableRow("GST on gateway charge (18%)", null, bPgGst ? inr(bPgGst) : null, "stmt-muted-row stmt-divider-after")}
            ${tableRow("Total paid", inr(totalPaidPer), inr(totalPaid), "stmt-paid-row")}
            <tr class="stmt-section-row"><td colspan="3">Deductions at ${esc(hrsDisplay)} before departure</td></tr>
            ${tableRow("Cancellation charge", cancelPer ? `-${inr(cancelPer)}` : null, cancelTotal ? `-${inr(cancelTotal)}` : null, "stmt-deduction-row")}
            ${tableRow("GST on cancellation (5%)", cancelGstPer ? `-${inr(cancelGstPer)}` : null, cancelGstTotal ? `-${inr(cancelGstTotal)}` : null, "stmt-deduction-row")}
            ${tableRow("Non-refundable fees", null, nonRefund ? `-${inr(nonRefund)}` : null, "stmt-deduction-row")}
            ${tableRow("Forfeited Tatkal charges", forfeitedPer ? `-${inr(forfeitedPer)}` : null, forfeitedTotal ? `-${inr(forfeitedTotal)}` : null, "stmt-deduction-row stmt-divider-after")}
            ${tableRow("Total deducted", totalDeductedPer ? `-${inr(totalDeductedPer)}` : inr(0), totalDeducted ? `-${inr(totalDeducted)}` : inr(0), "stmt-deducted-total-row stmt-divider-after")}
            ${tableRow("Net refund", inr(netPer), inr(netTotal), "stmt-net-refund-row")}
          </tbody>
        </table>
      </div>
      <div class="statement-foot">Estimate only. The final amount is set by IRCTC at cancellation.</div>
    </article>`;
  }

  /* Payment options: same tiers and rules as the full app in live_server's web folder.
     Gateway availability and rates come from the server's surcharges.json via /api/catalog. */
  const PAY_TYPES = [["upi","BHIM / UPI"],["upi_cc","UPI via RuPay credit card"],["upi_cl","UPI credit line"],["credit","Credit card"],["debit","Debit card"],["rupay","RuPay debit card"],["net_banking","Net banking"],["wallet","Mobile wallet"],["autopay","IRCTC iPay AutoPay"],["international","International card"],["irctc_ewallet","IRCTC eWallet"]];
  const TIER_METHODS = {
    2: ["upi", "upi_cc", "upi_cl"],
    1: ["credit", "debit", "rupay", "net_banking", "wallet", "autopay", "international", "irctc_ewallet"]
  };
  const CHARGE_KEY = {upi:"upi",upi_cc:"upi_cc",upi_cl:"upi_cl",debit:"domestic_debit_up_to_2000",credit:"domestic_credit",rupay:"rupay_debit",net_banking:"net_banking",wallet:"wallets",autopay:"autopay",international:"international_cards",irctc_ewallet:"irctc_ewallet"};
  const MODE_GW = {
    1:["irctc_ipay","plural","payu","phonepe","paytm","razorpay","hdfc","kotak","ntt_data","amex","amazon_pay","mobikwik","irctc_ewallet"],
    2:["irctc_ipay","razorpay","payu","phonepe","paytm"]
  };
  const GWL = {irctc_ipay:"IRCTC iPay",plural:"Plural",payu:"PayU",phonepe:"PhonePe",paytm:"Paytm",razorpay:"Razorpay",hdfc:"HDFC Bank",kotak:"Kotak Bank",ntt_data:"NTT Data",amex:"American Express",amazon_pay:"Amazon Pay",mobikwik:"MobiKwik",irctc_ewallet:"IRCTC eWallet"};
  const rateLabel = (v) => (v && typeof v === "object" && v.type === "flat" ? `₹${v.amount} flat + GST` : typeof v === "number" ? (v === 0 ? "No charge" : `${v}% + GST`) : "");
  const gatewaysData = () => state.surcharges?.payment_gateway_charges?._gateways || {};

  function syncPay(kind) {
    const mode = Number($(`${kind}-pmode`).value || 2);
    const typeSel = $(`${kind}-payment`);
    const gwSel = $(`${kind}-gateway`);
    const data = gatewaysData();
    const known = Object.keys(data).length > 0;
    const modeGws = MODE_GW[mode] || MODE_GW[1];
    const types = PAY_TYPES.filter(([code]) => TIER_METHODS[mode].includes(code) && (!known || modeGws.some((g) => CHARGE_KEY[code] in (data[g] || {}))));
    const cur = typeSel.value;
    typeSel.innerHTML = types.map(([c, l]) => `<option value="${c}">${l}</option>`).join("");
    typeSel.value = types.some(([c]) => c === cur) ? cur : (types[0] || ["upi"])[0];

    const method = typeSel.value;
    const prevGw = gwSel.value;
    if (method === "irctc_ewallet") {
      gwSel.innerHTML = `<option value="irctc_ewallet" data-sub="${rateLabel(data.irctc_ewallet?.irctc_ewallet) || "₹10 flat + GST"}">IRCTC eWallet</option>`;
      gwSel.value = "irctc_ewallet";
      return;
    }
    const key = CHARGE_KEY[method] || "upi";
    let gws = known ? modeGws.filter((g) => key in (data[g] || {})) : [];
    if (!gws.length) gws = ["irctc_ipay"];
    gwSel.innerHTML = gws.map((g) => `<option value="${g}" data-sub="${rateLabel(data[g]?.[key])}">${GWL[g] || g}</option>`).join("");
    gwSel.value = gws.includes(prevGw) ? prevGw : gws[0];
  }

  async function calculateFare(event) {
    event.preventDefault();
    const train = extractTrainNumber($("fare-train").value);
    const result = $("fare-result");
    if (!train || !$("fare-from").value || !$("fare-to").value || !$("fare-class").value) {
      result.innerHTML = `<div class="result-card error">Choose train, from station, to station, and class.</div>`;
      return;
    }

    const adults = Math.max(1, parseInt($("fare-adults").value, 10) || 1);
    const children = Math.max(0, parseInt($("fare-children").value, 10) || 0);
    const paymentSelect = $("fare-payment");

    result.innerHTML = `<div class="result-card loading">Calculating fare…</div>`;
    try {
      const data = await api("/api/fare", {
        train,
        from: $("fare-from").value,
        to: $("fare-to").value,
        class: $("fare-class").value,
        quota: $("fare-quota").value,
        payment_method: paymentSelect.value,
        pmode: $("fare-pmode").value,
        gateway: $("fare-gateway").value,
        date: $("fare-date").value,
        adults,
        children
      });
      renderFareStatement(result, data, train, adults, children, selectedOptionLabel(paymentSelect));
    } catch (error) {
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  async function calculateRefund(event) {
    event.preventDefault();
    const train = extractTrainNumber($("refund-train").value);
    const result = $("refund-result");
    if (!train || !$("refund-from").value || !$("refund-to").value || !$("refund-class").value) {
      result.innerHTML = `<div class="result-card error">Choose train, route, and class.</div>`;
      return;
    }

    const hrs = Math.max(0, parseFloat($("refund-hours").value) || 0);
    const pax = Math.max(1, parseInt($("refund-pax").value, 10) || 1);
    const paymentMethod = $("refund-payment")?.value || "upi";

    result.innerHTML = `<div class="result-card loading">Calculating refund…</div>`;
    try {
      const data = await api("/api/refund", {
        train,
        from: $("refund-from").value,
        to: $("refund-to").value,
        class: $("refund-class").value,
        quota: $("refund-quota").value,
        status: $("refund-status").value,
        hours: hrs,
        pax,
        payment_method: paymentMethod,
        pmode: $("refund-pmode").value,
        gateway: $("refund-gateway").value
      });
      renderRefundStatement(result, data, train, hrs, pax);
    } catch (error) {
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  function getPnrSlots() {
    return [...document.querySelectorAll(".pnr-slot")];
  }

  function getPnrValue() {
    return getPnrSlots().map((slot) => slot.value.trim()).join("");
  }

  function setPnrValue(pnr) {
    const digits = String(pnr || "").replace(/\D/g, "").slice(0, 10);
    getPnrSlots().forEach((slot, index) => {
      slot.value = digits[index] || "";
      slot.classList.toggle("filled", Boolean(slot.value));
    });
  }

  function initPnrSlots() {
    const slots = getPnrSlots();
    slots.forEach((slot, index) => {
      slot.addEventListener("focus", () => slot.select());
      slot.addEventListener("input", () => {
        const digits = slot.value.replace(/\D/g, "");
        if (!digits) {
          slot.value = "";
          slot.classList.remove("filled");
          return;
        }
        if (digits.length > 1) {
          for (let offset = 0; offset < digits.length && index + offset < slots.length; offset++) {
            slots[index + offset].value = digits[offset];
            slots[index + offset].classList.add("filled");
          }
          slots[Math.min(slots.length - 1, index + digits.length)].focus();
          return;
        }
        slot.value = digits;
        slot.classList.add("filled");
        if (index < slots.length - 1) slots[index + 1].focus();
      });
      slot.addEventListener("keydown", (event) => {
        if (event.key === "Backspace") {
          if (slot.value) {
            slot.value = "";
            slot.classList.remove("filled");
          } else if (index > 0) {
            slots[index - 1].value = "";
            slots[index - 1].classList.remove("filled");
            slots[index - 1].focus();
          }
          event.preventDefault();
        } else if (event.key === "ArrowLeft" && index > 0) {
          slots[index - 1].focus();
          event.preventDefault();
        } else if (event.key === "ArrowRight" && index < slots.length - 1) {
          slots[index + 1].focus();
          event.preventDefault();
        }
      });
      slot.addEventListener("paste", (event) => {
        const digits = (event.clipboardData || window.clipboardData)?.getData("text").replace(/\D/g, "") || "";
        if (!digits) return;
        event.preventDefault();
        const start = digits.length === 10 ? 0 : index;
        for (let offset = 0; offset < digits.length && start + offset < slots.length; offset++) {
          slots[start + offset].value = digits[offset];
          slots[start + offset].classList.add("filled");
        }
        slots[Math.min(slots.length - 1, start + digits.length - 1)].focus();
      });
    });

    $("pnr-clear").addEventListener("click", () => {
      setPnrValue("");
      slots[0]?.focus();
    });
    renderRecentPnrChips();
  }

  function readRecentPnrs() {
    try {
      const parsed = JSON.parse(localStorage.getItem("railtools_recent_pnrs") || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function saveRecentPnr(pnr) {
    if (!/^\d{10}$/.test(pnr)) return;
    try {
      const previous = readRecentPnrs().filter((item) => item !== pnr);
      localStorage.setItem("railtools_recent_pnrs", JSON.stringify([pnr, ...previous].slice(0, 6)));
    } catch {
      // Ignore storage errors in restricted environments
    }
    renderRecentPnrChips();
  }

  function renderRecentPnrChips() {
    const wrap = $("recentPnrChips");
    const list = readRecentPnrs();
    wrap.innerHTML = list.length
      ? `<span class="chip-label">Recent PNRs:</span>${list
          .map((pnr) => `<button type="button" class="chip-btn" data-recent-pnr="${esc(pnr)}">${esc(pnr)}</button>`)
          .join("")}`
      : "";
    wrap.querySelectorAll("[data-recent-pnr]").forEach((button) => {
      button.addEventListener("click", () => {
        setPnrValue(button.dataset.recentPnr);
        $("pnr-form").requestSubmit();
      });
    });
  }

  function pnrStatusBadge(status) {
    const text = String(status || "-").toUpperCase();
    if (/\b(WL|WAIT|CAN|CANCEL)/.test(text)) return "badge-wl";
    if (/\bRAC\b/.test(text)) return "badge-rac";
    if (/\b(CNF|CONF)/.test(text)) return "badge-cnf";
    return "badge-info";
  }

  function stationCodeFromPnr(value) {
    const text = String(value || "").trim().toUpperCase();
    const match = text.match(/^([A-Z]{2,6})\b/);
    return match ? match[1] : text;
  }

  async function checkPnr(event) {
    event.preventDefault();
    const pnr = getPnrValue();
    const result = $("pnr-result");
    if (!/^\d{10}$/.test(pnr)) {
      const firstEmpty = getPnrSlots().find((slot) => !/^\d$/.test(slot.value));
      firstEmpty?.focus();
      result.innerHTML = `<div class="result-card error">Enter all 10 digits of the PNR number.</div>`;
      return;
    }

    result.innerHTML = `<div class="result-card loading">Fetching PNR status…</div>`;
    try {
      const data = await api("/api/pnr", { pnr });
      if (!data.found) throw new Error(data.error || "PNR not found or flushed.");
      saveRecentPnr(pnr);

      const passengers = data.passengers || [];
      const chartBadge =
        data.chart_prepared === true
          ? `<span class="status-badge badge-cnf">Chart Prepared</span>`
          : data.chart_prepared === false
          ? `<span class="status-badge badge-rac">Chart Not Prepared</span>`
          : `<span class="status-badge badge-info">Chart Unknown</span>`;

      const passengerRows = passengers.length
        ? `<div class="table-scroll"><table class="data-table"><thead><tr><th>Passenger</th><th>Booking Status</th><th>Current Status</th><th>Coach</th><th>Berth</th></tr></thead><tbody>${passengers
            .map(
              (passenger) => `<tr>
                <td><strong>Pax ${esc(passenger.number)}</strong></td>
                <td>${esc(passenger.booking_status || "-")}</td>
                <td><span class="status-badge ${pnrStatusBadge(passenger.current_status || passenger.kind)}">${esc(passenger.current_status || "-")}</span></td>
                <td><strong>${esc(passenger.coach || "-")}</strong></td>
                <td><strong>${esc(passenger.berth || "-")}</strong></td>
              </tr>`
            )
            .join("")}</tbody></table></div>`
        : `<div class="metric"><small>Statuses</small><strong>${esc((data.statuses || []).join(", ") || "N/A")}</strong></div>`;

      result.innerHTML = `<div class="boarding-card">
        <div class="boarding-head">
          <div>
            <div class="boarding-title">
              <span class="train-no-pill">PNR ${esc(data.pnr)}</span>
              <span>${esc(data.train_number || "-")} ${esc(data.train_name || "")}</span>
              ${chartBadge}
            </div>
            <div class="meta-badges">
              <span class="meta-pill">${esc(data.source_station || "?")} → ${esc(data.destination_station || "?")}</span>
              ${data.journey_date ? `<span class="meta-pill">Date: ${esc(data.journey_date)}</span>` : ""}
              ${data.travel_class ? `<span class="meta-pill">Class: ${esc(data.travel_class)}</span>` : ""}
              ${data.quota ? `<span class="meta-pill">Quota: ${esc(data.quota)}</span>` : ""}
            </div>
          </div>
        </div>
        <div class="boarding-body">
          ${passengerRows}
          <div class="pnr-actions">
            <button type="button" class="pnr-action" id="pnr-jump-fare">Exact Fare</button>
            <button type="button" class="pnr-action" id="pnr-jump-refund">Refund Estimate</button>
          </div>
        </div>
      </div>`;

      $("pnr-jump-fare")?.addEventListener("click", async () => {
        const train = extractTrainNumber(data.train_number || "");
        $("fare-train").value = train;
        setTab("fare");
        const loaded = await loadTrainRoute("fare", { force: true });
        if (!loaded) return;
        $("fare-from").value = stationCodeFromPnr(data.source_station);
        populateTo("fare", $("fare-from").value);
        $("fare-to").value = stationCodeFromPnr(data.destination_station);
        $("fare-class").value = String(data.travel_class || "").trim().toUpperCase();
        $("fare-quota").value = normalizeQuotaValue(data.quota);
        $("fare-adults").value = String(Math.max(1, passengers.length));
        $("fare-children").value = "0";
        if ($("fare-from").value && $("fare-to").value && $("fare-class").value) {
          $("fare-form").requestSubmit();
        }
      });

      $("pnr-jump-refund")?.addEventListener("click", async () => {
        const train = extractTrainNumber(data.train_number || "");
        $("refund-train").value = train;
        setTab("refund");
        const loaded = await loadTrainRoute("refund", { force: true });
        if (!loaded) return;
        $("refund-from").value = stationCodeFromPnr(data.source_station);
        populateTo("refund", $("refund-from").value);
        $("refund-to").value = stationCodeFromPnr(data.destination_station);
        $("refund-class").value = String(data.travel_class || "").trim().toUpperCase();
        $("refund-quota").value = normalizeQuotaValue(data.quota);
        $("refund-pax").value = String(Math.max(1, passengers.length));
        if ($("refund-from").value && $("refund-to").value && $("refund-class").value) {
          $("refund-form").requestSubmit();
        }
      });
    } catch (error) {
      result.innerHTML = `<div class="result-card error">${esc(error.message)}</div>`;
    }
  }

  document.querySelectorAll(".tab").forEach((button) => {
    button.addEventListener("click", () => setTab(button.dataset.tab));
  });
  window.addEventListener("hashchange", () => setTab(location.hash.slice(1) || "fare", false));

  $("fare-train").addEventListener("change", () => loadTrainRoute("fare"));
  $("refund-train").addEventListener("change", () => loadTrainRoute("refund"));
  $("fare-from").addEventListener("change", (event) => populateTo("fare", event.target.value));
  $("refund-from").addEventListener("change", (event) => populateTo("refund", event.target.value));
  ["fare", "refund"].forEach((k) => {
    $(`${k}-pmode`).addEventListener("change", () => syncPay(k));
    $(`${k}-payment`).addEventListener("change", () => syncPay(k));
    syncPay(k);
  });
  $("fare-form").addEventListener("submit", calculateFare);
  $("refund-form").addEventListener("submit", calculateRefund);
  $("pnr-form").addEventListener("submit", checkPnr);

  initTrainAutocomplete("fare");
  initTrainAutocomplete("refund");
  loadCatalog();
  setTab(location.hash.slice(1) || "fare", false);
  initPnrSlots();
})();