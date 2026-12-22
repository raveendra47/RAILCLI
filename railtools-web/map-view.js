(() => {
  "use strict";

  // Schematic India network map drawn from local lat/lng data
  // (data/map-nodes.json + data/map-edges.json, generated at build time).
  // No external tiles: works offline and on GitHub Pages as-is.

  const ZONE_ORDER = ["CR", "ER", "ECR", "ECOR", "KR", "NCR", "NER", "NFR", "NR", "NWR", "SCR", "SECR", "SER", "SR", "SWR", "WCR", "WR", "Unknown"];
  const ZONE_LABELS = {
    CR: "Central", ER: "Eastern", ECR: "East Central", ECOR: "East Coast", KR: "Konkan",
    NCR: "North Central", NER: "North Eastern", NFR: "Northeast Frontier", NR: "Northern",
    NWR: "North Western", SCR: "South Central", SECR: "South East Central", SER: "South Eastern",
    SR: "Southern", SWR: "South Western", WCR: "West Central", WR: "Western", Unknown: "Unknown"
  };
  const ZONE_COLORS = [
    "#38bdf8", "#f87171", "#fb923c", "#facc15", "#a3e635", "#34d399", "#2dd4bf", "#22d3ee",
    "#818cf8", "#c084fc", "#e879f9", "#f472b6", "#fb7185", "#fbbf24", "#a78bfa", "#60a5fa",
    "#4ade80", "#94a3b8"
  ];
  const LON_SCALE = 0.9135; // cos(24°): equirectangular aspect correction for India

  // Pastel state tints (poster-style), assigned deterministically by name hash.
  const STATE_PASTELS = [
    "#f4d8a7", "#bfe3c0", "#f6c6c6", "#bcd7f2", "#e4cff0", "#f9e7ae", "#bfe8dd", "#f8cda9",
    "#d3e5b8", "#f3b8d8", "#b8e0ef", "#e8d9b0", "#c3d4f5", "#f5c6a5", "#cdeac0", "#f2d3e0",
    "#bcd8c9", "#e9e3b8", "#d8c8ee", "#f7ddc4", "#b8ddd3", "#eec9c9", "#c8dcf0", "#d9ecc8",
    "#f4e3b2", "#c9e7f2", "#eed3f0", "#bfe3c0", "#f6d8b8", "#d0e4f7",
  ];
  function stateTint(name) {
    let h = 0;
    for (let i = 0; i < (name || "").length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
    return STATE_PASTELS[h % STATE_PASTELS.length];
  }

  // Minimum view scale (px per world unit) at which a station grade gets labelled.
  const GRADE_MIN_SCALE = { "A+": 60, "A": 160, "B": 400, "C": 1000, "D": 2500, "E": 5000, "O": 10000 };
  function gradeMinScale(grade) {
    return GRADE_MIN_SCALE[grade] ?? GRADE_MIN_SCALE.O;
  }

  function graticuleLines(minLon, maxLon, minLat, maxLat, step = 2) {
    const lons = [];
    for (let lon = Math.ceil(minLon / step) * step; lon <= maxLon; lon += step) lons.push(lon);
    const lats = [];
    for (let lat = Math.ceil(minLat / step) * step; lat <= maxLat; lat += step) lats.push(lat);
    return { lons, lats };
  }

  // Nice scale-bar length: largest candidate km whose bar fits ~180px.
  function scaleBarKm(scale, centreLat) {
    const candidates = [10, 20, 50, 100, 200, 250, 500, 1000, 2000];
    const pxPerKm = (scale * LON_SCALE) / (111.32 * Math.max(0.2, Math.cos((centreLat * Math.PI) / 180)));
    let km = candidates[0];
    for (const c of candidates) {
      if (c * pxPerKm <= 180) km = c;
    }
    return { km, px: km * pxPerKm };
  }

  function titleCase(s) {
    return (s || "").toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function zoneColor(zone) {
    const i = ZONE_ORDER.indexOf(String(zone || "Unknown"));
    return ZONE_COLORS[(i >= 0 ? i : ZONE_ORDER.length - 1) % ZONE_COLORS.length];
  }

  // World projection: [lon, lat] -> planar [x, y] (y grows downward).
  function project(lon, lat) {
    return [lon * LON_SCALE, -lat];
  }

  function interpolate(a, b, frac) {
    const f = Math.max(0, Math.min(1, Number(frac) || 0));
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
  }

  // Point at arc-length fraction `frac` along a world-space polyline.
  function pointAlongPolyline(pts, frac) {
    if (!pts || !pts.length) return null;
    const f = Math.max(0, Math.min(1, Number(frac) || 0));
    if (pts.length === 1 || f === 0) return pts[0];
    if (f === 1) return pts[pts.length - 1];
    let total = 0;
    const lens = [];
    for (let i = 1; i < pts.length; i++) {
      const d = Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
      lens.push(d);
      total += d;
    }
    if (!total) return pts[0];
    let target = f * total;
    for (let i = 0; i < lens.length; i++) {
      if (target <= lens[i] || i === lens.length - 1) {
        const t = lens[i] ? target / lens[i] : 0;
        return [pts[i][0] + (pts[i + 1][0] - pts[i][0]) * t,
                pts[i][1] + (pts[i + 1][1] - pts[i][1]) * t];
      }
      target -= lens[i];
    }
    return pts[pts.length - 1];
  }

  // Geometry for one travel segment start->end (node indices, world pts):
  // direct matched edge if present, else Dijkstra composition through
  // intermediate network edges (their geometries concatenated). Returns
  // {pts, length, composed} oriented start->end, or null if unreachable.
  function composeSegmentGeom(edges, geomList, nodePts, start, end) {
    if (start === end || !nodePts?.length) return null;
    const adj = new Map();
    const addAdj = (u, v, pts, w) => {
      if (!adj.has(u)) adj.set(u, []);
      adj.get(u).push({ to: v, pts, w });
    };
    let direct = null;
    (edges || []).forEach((e, i) => {
      const a = e[0], b = e[1];
      const g = geomList?.[i];
      let ptsAB, ptsBA, w;
      if (g && g.length > 1) {
        ptsAB = g;
        ptsBA = [...g].reverse();
        w = 0;
        for (let j = 1; j < g.length; j++) w += Math.hypot(g[j][0] - g[j - 1][0], g[j][1] - g[j - 1][1]);
      } else {
        ptsAB = [nodePts[a], nodePts[b]];
        ptsBA = [nodePts[b], nodePts[a]];
        w = Math.hypot(ptsAB[1][0] - ptsAB[0][0], ptsAB[1][1] - ptsAB[0][1]);
      }
      // Penalize geometry-less (straight synthetic) edges in pathfinding so
      // real track geometry composed via intermediates wins over a chord.
      const wEff = g && g.length > 1 ? w : w * 2.5;
      addAdj(a, b, ptsAB, wEff);
      addAdj(b, a, ptsBA, wEff);
      if ((g && g.length > 1) && ((a === start && b === end) || (a === end && b === start))) {
        direct = { pts: a === start ? ptsAB : ptsBA, length: w, composed: false };
      }
    });
    if (direct) return direct;
    const dist = new Array(nodePts.length).fill(Infinity);
    const prev = new Array(nodePts.length).fill(null);
    dist[start] = 0;
    const heap = [[0, start]];
    const hpush = (d, u) => {
      heap.push([d, u]);
      let i = heap.length - 1;
      while (i > 0) {
        const par = (i - 1) >> 1;
        if (heap[par][0] <= heap[i][0]) break;
        [heap[par], heap[i]] = [heap[i], heap[par]];
        i = par;
      }
    };
    const hpop = () => {
      const top = heap[0], last = heap.pop();
      if (heap.length) {
        heap[0] = last;
        let i = 0;
        for (;;) {
          const l = 2 * i + 1, r = l + 1;
          let m = i;
          if (l < heap.length && heap[l][0] < heap[m][0]) m = l;
          if (r < heap.length && heap[r][0] < heap[m][0]) m = r;
          if (m === i) break;
          [heap[m], heap[i]] = [heap[i], heap[m]];
          i = m;
        }
      }
      return top;
    };
    const seen = new Set();
    while (heap.length) {
      const [d, u] = hpop();
      if (seen.has(u)) continue;
      seen.add(u);
      if (u === end) break;
      for (const e of adj.get(u) || []) {
        const nd = d + e.w;
        if (nd < dist[e.to]) {
          dist[e.to] = nd;
          prev[e.to] = { from: u, pts: e.pts };
          hpush(nd, e.to);
        }
      }
    }
    if (!prev[end]) return null;
    const chain = [];
    let node = end;
    while (node !== start) {
      chain.push(prev[node].pts);
      node = prev[node].from;
    }
    chain.reverse();
    const pts = [];
    for (const segPts of chain) {
      for (const p of segPts) {
        if (!pts.length || pts[pts.length - 1][0] !== p[0] || pts[pts.length - 1][1] !== p[1]) pts.push(p);
      }
    }
    let length = 0;
    for (let i = 1; i < pts.length; i++) length += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
    return { pts, length, composed: true };
  }

  function dataBase() {
    if (typeof document === "undefined") return "data/";
    const meta = document.querySelector('meta[name="rail-data-base"]')?.content || "data/";
    return new URL(meta, document.baseURI).href;
  }

  // GeoJSON FeatureCollection -> [{name, lat, lng, polygons: [[ring, ...holes], ...]}]
  // Rings are [lon, lat] pairs; lat/lng is the label point (property or centroid).
  function normalizeBoundaries(geojson) {
    const features = geojson?.features || [];
    return features.map((f) => {
      const geom = f.geometry || {};
      const rawPolys = geom.type === "Polygon" ? [geom.coordinates]
        : geom.type === "MultiPolygon" ? geom.coordinates : [];
      const polygons = (rawPolys || []).filter((p) => Array.isArray(p) && p.length);
      let lat = Number(f.properties?.latitude);
      let lng = Number(f.properties?.longitude);
      if (!isFinite(lat) || !isFinite(lng)) {
        const ring = polygons[0]?.[0] || [];
        if (ring.length) {
          lat = ring.reduce((s, p) => s + p[1], 0) / ring.length;
          lng = ring.reduce((s, p) => s + p[0], 0) / ring.length;
        }
      }
      return { name: String(f.properties?.name || "Unknown"), lat, lng, polygons };
    }).filter((b) => b.polygons.length);
  }

  let dataPromise = null;
  function loadData() {
    if (!dataPromise) {
      dataPromise = (async () => {
        const base = dataBase();
        const [nodesRes, edgesRes] = await Promise.all([
          fetch(new URL("map-nodes.json", base), { headers: { Accept: "application/json" } }),
          fetch(new URL("map-edges.json", base), { headers: { Accept: "application/json" } })
        ]);
        if (!nodesRes.ok) throw new Error(`Map nodes HTTP ${nodesRes.status}`);
        if (!edgesRes.ok) throw new Error(`Map edges HTTP ${edgesRes.status}`);
        const [nodesJson, edgesJson] = await Promise.all([nodesRes.json(), edgesRes.json()]);
        const nodes = (nodesJson.stations || []).map((s, i) => ({
          idx: i, code: s[0], name: s[1], lat: s[2], lng: s[3], zone: s[4] || "Unknown", grade: s[5] || "O"
        }));
        let boundaries = [];
        try {
          const bRes = await fetch(new URL("india-states.json", base), { headers: { Accept: "application/json" } });
          if (bRes.ok) boundaries = normalizeBoundaries(await bRes.json());
        } catch { /* borders are decorative; network still draws */ }
        return { nodes, edges: edgesJson.edges || [], edgeGeom: edgesJson.edgeGeom || [], boundaries };
      })();
    }
    return dataPromise;
  }

  class MapView {
    constructor(canvas, opts = {}) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.onStationClick = opts.onStationClick || null;
      this.nodes = [];
      this.edges = [];
      this.byCode = new Map();
      this.routeIdx = [];
      this.routeCodes = [];
      this.live = null; // {prevIdx, nextIdx, frac, label}
      this.edgeGeom = null; // per-edge world-space polylines (HOTOSM-matched) or null
      this.geomByPair = new Map();
      this.nodePts = [];
      this.segmentCache = new Map();
      this.zoneMode = true;
      this.boundaries = [];
      this.stateBorders = true;
      this.selectedIdx = null;
      this.view = { scale: 1, tx: 0, ty: 0 };
      this._bounds = null;
      this._drag = null;

      this._pointers = new Map();
      canvas.addEventListener("pointerdown", (e) => {
        canvas.setPointerCapture(e.pointerId);
        this._pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (this._pointers.size === 1) {
          this._drag = { x: e.clientX, y: e.clientY, tx: this.view.tx, ty: this.view.ty, moved: false };
        } else if (this._pointers.size === 2) {
          const rect = canvas.getBoundingClientRect();
          const [a, b] = [...this._pointers.values()];
          this._pinch = {
            dist: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
            cx: (a.x + b.x) / 2 - rect.left,
            cy: (a.y + b.y) / 2 - rect.top,
            scale: this.view.scale, tx: this.view.tx, ty: this.view.ty
          };
          this._drag = null;
        }
      });
      canvas.addEventListener("pointermove", (e) => {
        if (!this._pointers.has(e.pointerId)) return;
        this._pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (this._pinch && this._pointers.size === 2) {
          const rect = canvas.getBoundingClientRect();
          const [a, b] = [...this._pointers.values()];
          const dist = Math.max(1, Math.hypot(a.x - b.x, a.y - b.y));
          const cx = (a.x + b.x) / 2 - rect.left;
          const cy = (a.y + b.y) / 2 - rect.top;
          const scale = Math.min(400, Math.max(0.05, this._pinch.scale * (dist / this._pinch.dist)));
          const wx = (this._pinch.cx - this._pinch.tx) / this._pinch.scale;
          const wy = (this._pinch.cy - this._pinch.ty) / this._pinch.scale;
          this.view.scale = scale;
          this.view.tx = cx - wx * scale;
          this.view.ty = cy - wy * scale;
          this.draw();
          return;
        }
        if (!this._drag) return;
        const dx = e.clientX - this._drag.x, dy = e.clientY - this._drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 4) this._drag.moved = true;
        if (this._drag.moved) {
          this.view.tx = this._drag.tx + dx;
          this.view.ty = this._drag.ty + dy;
          this.draw();
        }
      });
      const endPointer = (e) => {
        this._pointers.delete(e.pointerId);
        if (this._pinch) {
          if (this._pointers.size < 2) {
            this._pinch = null;
            if (this._pointers.size === 1) {
              const [p] = [...this._pointers.values()];
              this._drag = { x: p.x, y: p.y, tx: this.view.tx, ty: this.view.ty, moved: true };
            }
          }
          if (!this._pointers.size) this._pinched = false;
          return;
        }
        if (!this._drag) return;
        const wasDrag = this._drag.moved;
        this._drag = null;
        if (this._pinched) { this._pinched = false; return; }
        if (!wasDrag) this._pick(e);
      };
      canvas.addEventListener("pointerup", endPointer);
      canvas.addEventListener("pointercancel", endPointer);
      canvas.addEventListener("wheel", (e) => {
        e.preventDefault();
        const rect = canvas.getBoundingClientRect();
        this._zoomAt(e.clientX - rect.left, e.clientY - rect.top, Math.exp(-e.deltaY * 0.0012));
      }, { passive: false });
      if (typeof ResizeObserver !== "undefined") {
        this._ro = new ResizeObserver(() => { this._resize(); this.draw(); });
        this._ro.observe(canvas);
      }
      this._resize();
    }

    setData(nodes, edges, edgeGeom) {
      this.nodes = nodes;
      this.edges = edges;
      // Pre-project HOTOSM track geometries once; key by unordered node pair.
      this.edgeGeom = (edgeGeom || []).map((g) => (g && g.length > 1 ? g.map(([lon, lat]) => project(lon, lat)) : null));
      this.geomByPair = new Map();
      this.nodePts = nodes.map((n) => project(n.lng, n.lat));
      this.segmentCache = new Map();
      this.edges.forEach((e, i) => {
        const g = this.edgeGeom[i];
        if (g) this.geomByPair.set(e[0] < e[1] ? `${e[0]},${e[1]}` : `${e[1]},${e[0]}`, g);
      });
      this.byCode = new Map(nodes.map((n) => [n.code, n.idx]));
      this._bounds = this._computeBounds(nodes.map((n) => n.idx));
      this.fit(null);
    }

    _computeBounds(idxs) {
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      const list = idxs && idxs.length ? idxs.map((i) => this.nodes[i]).filter(Boolean) : this.nodes;
      for (const n of list) {
        const [x, y] = project(n.lng, n.lat);
        if (x < minX) minX = x; if (x > maxX) maxX = x;
        if (y < minY) minY = y; if (y > maxY) maxY = y;
      }
      return { minX, minY, maxX, maxY };
    }

    fit(codes) {
      const cw = this.canvas.clientWidth || 600, ch = this.canvas.clientHeight || 340;
      let bounds = this._bounds;
      if (codes && codes.length) {
        const idxs = codes.map((c) => this.byCode.get(String(c).toUpperCase())).filter((v) => v !== undefined);
        if (idxs.length >= 2) bounds = this._computeBounds(idxs);
        else if (idxs.length === 1) bounds = this._computeBounds(idxs);
      }
      if (!bounds || !isFinite(bounds.minX)) return;
      const pad = 16;
      // Single-station fits need a sensible minimum span (~1.8°) or the
      // scale explodes and the network radiates off-screen.
      let { minX, minY, maxX, maxY } = bounds;
      const rawBw = maxX - minX, rawBh = maxY - minY;
      if (rawBw < 1.8 || rawBh < 1.8) {
        const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
        const wdt = Math.max(rawBw, 1.8), hgt = Math.max(rawBh, 1.8);
        minX = cx - wdt / 2; maxX = cx + wdt / 2;
        minY = cy - hgt / 2; maxY = cy + hgt / 2;
      }
      bounds = { minX, minY, maxX, maxY };
      const bw = Math.max(0.01, bounds.maxX - bounds.minX);
      const bh = Math.max(0.01, bounds.maxY - bounds.minY);
      const scale = Math.min((cw - pad * 2) / bw, (ch - pad * 2) / bh);
      this.view.scale = Math.max(scale, 0.01);
      this.view.tx = (cw - bw * scale) / 2 - bounds.minX * scale;
      this.view.ty = (ch - bh * scale) / 2 - bounds.minY * scale;
      this.draw();
    }

    zoomBy(factor) {
      this._zoomAt(this.canvas.clientWidth / 2, this.canvas.clientHeight / 2, factor);
    }

    _zoomAt(px, py, factor) {
      const { scale, tx, ty } = this.view;
      const next = Math.min(400, Math.max(0.05, scale * factor));
      const wx = (px - tx) / scale, wy = (py - ty) / scale;
      this.view.scale = next;
      this.view.tx = px - wx * next;
      this.view.ty = py - wy * next;
      this.draw();
    }

    highlightRoute(codes) {
      this.routeCodes = (codes || []).map((c) => String(c).toUpperCase());
      this.routeIdx = this.routeCodes
        .map((c) => this.byCode.get(c))
        .filter((v) => v !== undefined);
      this.draw();
    }

    setLive(live) {
      if (!live || !live.prev || !live.next) { this.live = null; this.draw(); return; }
      const prevIdx = this.byCode.get(String(live.prev).toUpperCase());
      const nextIdx = this.byCode.get(String(live.next).toUpperCase());
      if (prevIdx === undefined) { this.live = null; return; }
      this.live = {
        prevIdx,
        nextIdx: nextIdx === undefined ? prevIdx : nextIdx,
        frac: Number(live.frac ?? 0.5),
        label: String(live.label || "")
      };
      this.draw();
    }

    getLive() { return this.live; }

    setZoneMode(on) { this.zoneMode = !!on; this.draw(); }

    _includeBounds(list) {
      if (!list?.length || !this._bounds) return;
      let { minX, minY, maxX, maxY } = this._bounds;
      for (const b of list) {
        for (const poly of b.polygons) for (const ring of poly) {
          for (const [lon, lat] of ring) {
            const [x, y] = project(lon, lat);
            if (x < minX) minX = x; if (x > maxX) maxX = x;
            if (y < minY) minY = y; if (y > maxY) maxY = y;
          }
        }
      }
      this._bounds = { minX, minY, maxX, maxY };
    }

    setBoundaries(list) {
      this.boundaries = list || [];
      this._includeBounds(this.boundaries);
      this.draw();
    }

    setStateBorders(on) { this.stateBorders = !!on; this.draw(); }

    selectStation(code) {
      const idx = this.byCode.get(String(code || "").toUpperCase());
      this.selectedIdx = idx === undefined ? null : idx;
      this.draw();
      return idx === undefined ? null : this.nodes[idx];
    }

    destroy() {
      this._ro?.disconnect();
    }

    getState() {
      return {
        nodes: this.nodes.length, edges: this.edges.length,
        routeStops: this.routeIdx.length, routeCodes: [...this.routeCodes],
        edgeGeoms: this.edgeGeom ? this.edgeGeom.filter(Boolean).length : 0,
        composedSegments: [...this.segmentCache.values()].filter((s) => s?.composed).length,
        live: !!this.live, zoneMode: this.zoneMode,
        boundaries: this.boundaries.length, stateBorders: this.stateBorders,
        selected: this.selectedIdx !== null ? this.nodes[this.selectedIdx]?.code : null
      };
    }

    _resize() {
      const dpr = (typeof window !== "undefined" ? window.devicePixelRatio : 1) || 1;
      const w = this.canvas.clientWidth || 600, h = this.canvas.clientHeight || 340;
      this.canvas.width = Math.round(w * dpr);
      this.canvas.height = Math.round(h * dpr);
      this._dpr = dpr;
      this._cw = w; this._ch = h;
    }

    _screen(node) {
      const [x, y] = project(node.lng, node.lat);
      return [x * this.view.scale + this.view.tx, y * this.view.scale + this.view.ty];
    }

    _tracePolygons(ctx, polygons) {
      for (const poly of polygons) {
        for (const ring of poly) {
          ring.forEach(([lon, lat], i) => {
            const [wx, wy] = project(lon, lat);
            const sx = wx * this.view.scale + this.view.tx;
            const sy = wy * this.view.scale + this.view.ty;
            if (i === 0) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
          });
          ctx.closePath();
        }
      }
    }

    _geomFor(aIdx, bIdx) {
      return this.geomByPair.get(aIdx < bIdx ? `${aIdx},${bIdx}` : `${bIdx},${aIdx}`) || null;
    }

    // Segment geometry between two nodes (min->max oriented, cached):
    // direct matched edge, else composed through intermediate edges.
    _segmentGeom(aIdx, bIdx) {
      if (aIdx === bIdx) return null;
      const lo = Math.min(aIdx, bIdx), hi = Math.max(aIdx, bIdx);
      const key = `${lo},${hi}`;
      if (this.segmentCache.has(key)) return this.segmentCache.get(key);
      const seg = composeSegmentGeom(this.edges, this.edgeGeom, this.nodePts, lo, hi);
      this.segmentCache.set(key, seg);
      return seg;
    }

    _worldToScreen([wx, wy]) {
      return [wx * this.view.scale + this.view.tx, wy * this.view.scale + this.view.ty];
    }

    // Append one edge to the current path: real track polyline if matched, else straight.
    _strokeEdge(ctx, aIdx, bIdx, pa, pb) {
      const geom = this._geomFor(aIdx, bIdx);
      if (!geom) {
        ctx.moveTo(pa[0], pa[1]);
        ctx.lineTo(pb[0], pb[1]);
        return;
      }
      geom.forEach((w, i) => {
        const [sx, sy] = this._worldToScreen(w);
        if (i === 0) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
      });
    }

    _pick(event) {
      if (!this.onStationClick || !this.nodes.length) return;
      const rect = this.canvas.getBoundingClientRect();
      const px = event.clientX - rect.left, py = event.clientY - rect.top;
      let best = null, bestD = 12;
      for (const n of this.nodes) {
        const [sx, sy] = this._screen(n);
        const d = Math.hypot(sx - px, sy - py);
        if (d < bestD) { bestD = d; best = n; }
      }
      if (best) {
        this.selectedIdx = best.idx;
        this.draw();
        this.onStationClick(best.code);
      }
    }

    _themeColors() {
      let accent = "#f59e0b", line = "#475569", ink = "#e5e7eb", muted = "#94a3b8", inset = "#1a2233";
      if (typeof document !== "undefined") {
        const cs = getComputedStyle(document.documentElement);
        accent = cs.getPropertyValue("--accent").trim() || accent;
        line = cs.getPropertyValue("--line-strong").trim() || line;
        ink = cs.getPropertyValue("--ink").trim() || ink;
        muted = cs.getPropertyValue("--muted").trim() || muted;
        inset = cs.getPropertyValue("--inset").trim() || inset;
      }
      return { accent, line, ink, muted, inset };
    }

    draw() {
      const ctx = this.ctx;
      if (!ctx || !this.nodes.length) return;
      if (!this._cw) this._resize();
      const { accent, line, ink, muted, inset } = this._themeColors();
      ctx.setTransform(this._dpr || 1, 0, 0, this._dpr || 1, 0, 0);
      ctx.clearRect(0, 0, this._cw, this._ch);

      const pts = this.nodes.map((n) => this._screen(n));

      // State/UT borders: pastel poster tints (deterministic per state name)
      if (this.stateBorders && this.boundaries.length) {
        ctx.lineWidth = 1;
        for (const b of this.boundaries) {
          ctx.beginPath();
          this._tracePolygons(ctx, b.polygons);
          ctx.fillStyle = stateTint(b.name);
          ctx.fill("evenodd");
        }
        ctx.strokeStyle = "rgba(20,26,32,0.55)";
        ctx.beginPath();
        for (const b of this.boundaries) this._tracePolygons(ctx, b.polygons);
        ctx.stroke();
      }

      // Graticule (every 2 degrees) with edge labels
      {
        const wx0 = (0 - this.view.tx) / this.view.scale, wx1 = (this._cw - this.view.tx) / this.view.scale;
        const wy0 = (0 - this.view.ty) / this.view.scale, wy1 = (this._ch - this.view.ty) / this.view.scale;
        const { lons, lats } = graticuleLines(
          Math.min(wx0, wx1) / LON_SCALE, Math.max(wx0, wx1) / LON_SCALE,
          -Math.max(wy0, wy1), -Math.min(wy0, wy1), 2);
        ctx.strokeStyle = "rgba(140,170,200,0.30)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (const lon of lons) { const x = lon * LON_SCALE * this.view.scale + this.view.tx; ctx.moveTo(x, 0); ctx.lineTo(x, this._ch); }
        for (const lat of lats) { const y = -lat * this.view.scale + this.view.ty; ctx.moveTo(0, y); ctx.lineTo(this._cw, y); }
        ctx.stroke();
        if (this.view.scale < 400) {
          ctx.font = "9px system-ui, sans-serif";
          ctx.fillStyle = "rgba(190,210,230,0.85)";
          ctx.textAlign = "center";
          lons.forEach((lon, i) => {
            if (this.view.scale < 25 && i % 2) return; // thin labels at wide zoom
            const x = lon * LON_SCALE * this.view.scale + this.view.tx;
            if (x > 24 && x < this._cw - 24) ctx.fillText(lon >= 0 ? `${lon}°E` : `${-lon}°W`, x, 12);
          });
          ctx.textAlign = "right";
          for (const lat of lats) {
            const y = -lat * this.view.scale + this.view.ty;
            if (y > 12 && y < this._ch - 6) ctx.fillText(lat >= 0 ? `${lat}°N` : `${-lat}°S`, this._cw - 6, y - 3);
          }
          ctx.textAlign = "left";
        }
      }

      // Network edges
      ctx.lineWidth = 1;
      if (this.zoneMode) {
        const byZone = new Map();
        for (const [a, b] of this.edges) {
          const zone = this.nodes[a]?.zone || "Unknown";
          if (!byZone.has(zone)) byZone.set(zone, []);
          byZone.get(zone).push([a, b]);
        }
        for (const [zone, list] of byZone) {
          ctx.strokeStyle = zoneColor(zone);
          ctx.globalAlpha = 0.55;
          ctx.beginPath();
          for (const [a, b] of list) {
            const pa = pts[a], pb = pts[b];
            if (!pa || !pb) continue;
            this._strokeEdge(ctx, a, b, pa, pb);
          }
          ctx.stroke();
        }
        ctx.globalAlpha = 1;
      } else {
        ctx.strokeStyle = line;
        ctx.globalAlpha = 0.5;
        ctx.beginPath();
        for (const [a, b] of this.edges) {
          const pa = pts[a], pb = pts[b];
          if (!pa || !pb) continue;
          this._strokeEdge(ctx, a, b, pa, pb);
        }
        ctx.stroke();
        ctx.globalAlpha = 1;
      }

      // Country + state labels only at full-country zoom (hidden when fitted to a route/region)
      if (this.view.scale < 90) {
        ctx.font = "600 10px system-ui, sans-serif";
        ctx.textAlign = "center";
        if (this.stateBorders && this.boundaries.length) {
          ctx.fillStyle = "#2b3440";
          for (const b of this.boundaries) {
            if (!isFinite(b.lat) || !isFinite(b.lng)) continue;
            const [wx, wy] = project(b.lng, b.lat);
            ctx.fillText(b.name.toUpperCase(), wx * this.view.scale + this.view.tx, wy * this.view.scale + this.view.ty);
          }
        }
        ctx.textAlign = "left";
      }

      const drawnLabels = [];

      // Route highlight
      if (this.routeIdx.length >= 2) {
        ctx.strokeStyle = accent;
        ctx.lineWidth = 2.6;
        ctx.lineJoin = "round"; ctx.lineCap = "round";
        ctx.beginPath();
        let started = false;
        const pushPt = (p) => {
          if (!started) { ctx.moveTo(p[0], p[1]); started = true; } else ctx.lineTo(p[0], p[1]);
        };
        this.routeIdx.forEach((idx, i) => {
          const p = pts[idx];
          if (!p) return;
          if (i === 0) { pushPt(p); return; }
          const prevIdx = this.routeIdx[i - 1];
          const seg = this._segmentGeom(prevIdx, idx);
          if (seg) {
            const seq = prevIdx < idx ? seg.pts : [...seg.pts].reverse();
            seq.forEach((w) => pushPt(this._worldToScreen(w)));
          } else {
            pushPt(p);
          }
        });
        ctx.stroke();
        ctx.font = "600 10px system-ui, sans-serif";
        // drawnLabels hoisted above (shared with grade labels)
        this.routeIdx.forEach((idx, i) => {
          const p = pts[idx]; if (!p) return;
          const node = this.nodes[idx];
          ctx.fillStyle = accent;
          ctx.beginPath(); ctx.arc(p[0], p[1], 3.4, 0, Math.PI * 2); ctx.fill();
          if (this.view.scale <= 1.2) return;
          const lx = p[0] + 5, ly = p[1] + (i % 2 === 0 ? -8 : 14);
          if (drawnLabels.some(([x, y]) => Math.abs(x - lx) < 36 && Math.abs(y - ly) < 12)) return;
          drawnLabels.push([lx, ly]);
          ctx.fillStyle = ink;
          ctx.fillText(node.code, lx, ly);
        });
      }

      // Major-station name labels by grade (zoom-tiered, collision-avoided)
      if (this.view.scale >= 60) {
        ctx.font = "600 10px system-ui, sans-serif";
        const graded = this.nodes
          .filter((n) => this.view.scale >= gradeMinScale(n.grade))
          .sort((a, b) => gradeMinScale(a.grade) - gradeMinScale(b.grade) || a.name.localeCompare(b.name));
        let drawn = 0;
        for (const node of graded) {
          if (drawn >= 90) break;
          const p = pts[node.idx];
          if (!p) continue;
          const lx = p[0] + 5, ly = p[1] - 6;
          if (drawnLabels.some(([x, y]) => Math.abs(x - lx) < 64 && Math.abs(y - ly) < 14)) continue;
          drawnLabels.push([lx, ly]);
          drawn += 1;
          ctx.fillStyle = this.boundaries.length ? "#263238" : ink;
          ctx.fillText(titleCase(node.name), lx, ly);
        }
      }

      // Station dots (skip dense rendering when zoomed far out past route)
      if (this.view.scale < 1.2) {
        ctx.fillStyle = this.zoneMode ? muted : line;
        for (const p of pts) ctx.fillRect(p[0] - 0.7, p[1] - 0.7, 1.4, 1.4);
      }

      // Selected station ring
      if (this.selectedIdx !== null && pts[this.selectedIdx]) {
        const p = pts[this.selectedIdx];
        ctx.strokeStyle = ink; ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.arc(p[0], p[1], 7, 0, Math.PI * 2); ctx.stroke();
      }

      // Scale bar (bottom-left, centre-latitude accurate)
      {
        const wyTop = (0 - this.view.ty) / this.view.scale;
        const wyBot = (this._ch - this.view.ty) / this.view.scale;
        const centreLat = -(wyTop + wyBot) / 2;
        const { km, px } = scaleBarKm(this.view.scale, centreLat);
        const x0 = 12, y0 = this._ch - 24;
        ctx.font = "600 10px system-ui, sans-serif";
        ctx.fillStyle = ink;
        ctx.fillText(`${km} km`, x0, y0 - 6);
        ctx.fillStyle = "#e5e7eb";
        ctx.fillRect(x0, y0, px / 2, 6);
        ctx.fillStyle = "#111827";
        ctx.fillRect(x0 + px / 2, y0, px / 2, 6);
        ctx.strokeStyle = ink;
        ctx.lineWidth = 1;
        ctx.strokeRect(x0, y0, px, 6);
      }

      // Live marker (interpolated along track geometry when matched, else lon/lat straight)
      if (this.live) {
        const a = this.nodes[this.live.prevIdx], b = this.nodes[this.live.nextIdx];
        if (a && b) {
          const seg = this._segmentGeom(this.live.prevIdx, this.live.nextIdx);
          const [x, y] = seg
            ? pointAlongPolyline(seg.pts, this.live.prevIdx < this.live.nextIdx ? this.live.frac : 1 - this.live.frac)
            : project(...interpolate([a.lng, a.lat], [b.lng, b.lat], this.live.frac));
          const sx = x * this.view.scale + this.view.tx;
          const sy = y * this.view.scale + this.view.ty;
          ctx.fillStyle = accent;
          ctx.globalAlpha = 0.35;
          ctx.beginPath(); ctx.arc(sx, sy, 10, 0, Math.PI * 2); ctx.fill();
          ctx.globalAlpha = 1;
          ctx.beginPath(); ctx.arc(sx, sy, 4.6, 0, Math.PI * 2); ctx.fill();
          ctx.strokeStyle = "#ffffff"; ctx.lineWidth = 1.6;
          ctx.beginPath(); ctx.arc(sx, sy, 4.6, 0, Math.PI * 2); ctx.stroke();
          if (this.live.label) {
            ctx.font = "700 11px system-ui, sans-serif";
            ctx.fillStyle = this.boundaries.length ? "#263238" : ink;
            ctx.fillText(this.live.label, sx + 8, sy - 8);
          }
        }
      }
    }
  }

  const root = typeof window !== "undefined" ? window : globalThis;
  const api = {
    MapView, loadData,
    _test: { project, interpolate, pointAlongPolyline, composeSegmentGeom, zoneColor, normalizeBoundaries, stateTint, scaleBarKm, graticuleLines, gradeMinScale, zoneIndex: (z) => ZONE_ORDER.indexOf(z), ZONE_ORDER, ZONE_LABELS, LON_SCALE }
  };
  root.RailMapView = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();
