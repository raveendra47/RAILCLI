(() => {
  "use strict";

  const MIN_LON = 67.2;
  const MAX_LON = 97.8;
  const MIN_LAT = 6.2;
  const MAX_LAT = 37.5;
  const ASPECT = 1.07;

  const GRADE_ORDER = ["A+", "A", "B", "C", "D", "E", "O"];
  const GRADE_RANK = { "A+": 0, A: 1, B: 2, C: 3, D: 4, E: 5, O: 6, "": 7 };

  const ZONE_COLORS_DARK = {
    NR: "#3B82F6", NCR: "#60A5FA", NER: "#38BDF8", NWR: "#22D3EE", NFR: "#06B6D4",
    ER: "#10B981", ECR: "#34D399", ECOR: "#14B8A6", SER: "#2DD4BF", SECR: "#059669",
    WR: "#F59E0B", WCR: "#FBBF24", CR: "#F97316",
    SR: "#A855F7", SWR: "#C084FC", SCR: "#EC4899", KR: "#F43F5E", Unknown: "#64748B"
  };
  const ZONE_COLORS_LIGHT = {
    NR: "#1D4ED8", NCR: "#2563EB", NER: "#0284C7", NWR: "#0E7490", NFR: "#0891B2",
    ER: "#047857", ECR: "#059669", ECOR: "#0F766E", SER: "#0D9488", SECR: "#065F46",
    WR: "#B45309", WCR: "#D97706", CR: "#C2410C",
    SR: "#7E22CE", SWR: "#9333EA", SCR: "#BE185D", KR: "#BE123C", Unknown: "#64748B"
  };

  const GRADE_COLORS_DARK = {
    "A+": "#F59E0B", A: "#3B82F6", B: "#10B981", C: "#06B6D4", D: "#94A3B8", E: "#64748B", O: "#475569"
  };
  const GRADE_COLORS_LIGHT = {
    "A+": "#B45309", A: "#1D4ED8", B: "#047857", C: "#0E7490", D: "#475569", E: "#64748B", O: "#94A3B8"
  };

  const CAT_COLORS_DARK = {
    passenger: "#38BDF8", signaling: "#F59E0B", yard_technical: "#A855F7", industrial_siding: "#FB923C",
    freight_terminal: "#F43F5E", departmental_depot: "#EAB308", legacy_closed_gc: "#94A3B8",
    loco_shed: "#EF4444", border_interchange: "#10B981", defense_railhead: "#DC2626",
    invalid_unmatched: "#64748B", technical_unmatched: "#F97316", foreign: "#22C55E"
  };
  const CAT_COLORS_LIGHT = {
    passenger: "#0284C7", signaling: "#B45309", yard_technical: "#7E22CE", industrial_siding: "#C2410C",
    freight_terminal: "#BE123C", departmental_depot: "#A16207", legacy_closed_gc: "#475569",
    loco_shed: "#B91C1C", border_interchange: "#047857", defense_railhead: "#991B1B",
    invalid_unmatched: "#64748B", technical_unmatched: "#EA580C", foreign: "#15803D"
  };

  function isLightTheme() {
    if (typeof document === "undefined") return false;
    return document.documentElement.getAttribute("data-theme") === "light";
  }

  function getPalette(light = isLightTheme()) {
    return light ? {
      bg: "#EDEAE0",
      border: "rgba(22, 24, 29, 0.24)",
      grid: "rgba(22, 24, 29, 0.06)",
      edgeBase: "rgba(55, 65, 81, 0.26)",
      edgeDim: "rgba(55, 65, 81, 0.08)",
      label: "#1F2937",
      labelBg: "rgba(250, 247, 240, 0.88)",
      mono: "#B45309",
      accent: "#B45309",
      neighbor: "#0284C7",
      ring: "#111827",
      zones: ZONE_COLORS_LIGHT,
      grades: GRADE_COLORS_LIGHT,
      cats: CAT_COLORS_LIGHT
    } : {
      bg: "#0B0D11",
      border: "rgba(148, 163, 184, 0.22)",
      grid: "rgba(148, 163, 184, 0.07)",
      edgeBase: "rgba(100, 116, 139, 0.34)",
      edgeDim: "rgba(100, 116, 139, 0.08)",
      label: "#E2E8F0",
      labelBg: "rgba(11, 13, 17, 0.84)",
      mono: "#F59E0B",
      accent: "#F59E0B",
      neighbor: "#38BDF8",
      ring: "#FFFFFF",
      zones: ZONE_COLORS_DARK,
      grades: GRADE_COLORS_DARK,
      cats: CAT_COLORS_DARK
    };
  }

  function project(lat, lon) {
    return [(lon - MIN_LON) / (MAX_LON - MIN_LON), 1 - (lat - MIN_LAT) / (MAX_LAT - MIN_LAT)];
  }

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => (
      ch === "&" ? "&amp;"
        : ch === "<" ? "&lt;"
          : ch === ">" ? "&gt;"
            : ch === "\"" ? "&quot;"
              : "&#39;"
    ));
  }

  function formatCategory(cat) {
    return String(cat || "passenger").replace(/_/g, " ");
  }

  function matchesFilters(node, state) {
    if (!node) return false;
    const opCat = node.opCat || "passenger";
    if (state.preset === "hubs" && node.grade !== "A+" && node.grade !== "A") return false;
    if (state.preset === "ops" && (opCat === "passenger" || opCat === "foreign")) return false;
    if (state.preset === "new166" && !node.isNew) return false;
    if (state.activeZone && node.zone !== state.activeZone) return false;
    if (state.activeGrade && node.grade !== state.activeGrade) return false;
    if (state.query) {
      const q = state.query;
      const code = String(node.code || "").toLowerCase();
      const name = String(node.name || "").toLowerCase();
      const stateName = String(node.state || "").toLowerCase();
      const district = String(node.district || "").toLowerCase();
      if (!code.includes(q) && !name.includes(q) && !stateName.includes(q) && !district.includes(q)) return false;
    }
    return true;
  }

  function normalizeBoundaryRings(boundaries) {
    const rings = [];
    for (const feature of boundaries || []) {
      for (const poly of feature?.polygons || []) {
        for (const ring of poly || []) {
          if (Array.isArray(ring) && ring.length >= 2) rings.push(ring);
        }
      }
    }
    return rings;
  }

  class MapExplorer {
    constructor(rootEl, opts = {}) {
      this.root = rootEl;
      this.loadData = opts.loadData;
      this.onOpenInfo = opts.onOpenInfo || (() => {});
      this.onOpenDepartures = opts.onOpenDepartures || (() => {});
      this.onOpenTrainsFrom = opts.onOpenTrainsFrom || (() => {});

      this.nodes = [];
      this.edges = [];
      this.edgeGeom = [];
      this.rings = [];
      this.adj = [];
      this.zones = [];

      this.state = {
        colorMode: "zone",
        preset: "all",
        activeZone: "",
        activeGrade: "",
        query: "",
        hoveredIdx: -1,
        selectedIdx: -1
      };
      this.filteredSet = new Set();
      this.filteredList = [];

      this.W = 0;
      this.H = 0;
      this.scale = 1;
      this.tx = 0;
      this.ty = 0;
      this.fittedOnce = false;
      this.pointers = new Map();
      this.dragging = false;
      this.moved = false;
      this.lx = 0;
      this.ly = 0;
      this.pinchDist = 0;
      this.loaded = false;
      this.destroyed = false;

      this._bindElements();
      this._bindEvents();
    }

    _bindElements() {
      const q = (id) => this.root.querySelector(`#${id}`);
      this.canvas = q("mex-canvas");
      this.ctx = this.canvas ? this.canvas.getContext("2d") : null;
      this.sidebar = q("mex-sidebar");
      this.backdrop = q("mex-backdrop");
      this.headerStats = q("mex-header-stats");
      this.listCount = q("mex-list-count");
      this.stationList = q("mex-station-list");
      this.zoneChips = q("mex-zone-chips");
      this.clearZone = q("mex-clear-zone");
      this.gradeChips = q("mex-grade-chips");
      this.clearGrade = q("mex-clear-grade");
      this.searchInput = q("mex-search");
      this.legend = q("mex-legend");
      this.tooltip = q("mex-tooltip");
      this.detailCard = q("mex-detail-card");
      this.loadingOverlay = q("mex-loading");
      this.togRoutes = q("mex-tog-routes");
      this.togBorders = q("mex-tog-borders");
      this.togGrid = q("mex-tog-grid");
      this.togLabels = q("mex-tog-labels");
    }

    _bindEvents() {
      this._onThemeChange = () => {
        this.renderLegend();
        this.renderList();
        if (this.state.selectedIdx >= 0) this._renderDetail(this.state.selectedIdx);
        this.draw();
      };
      this._onResize = () => this.resize();
      window.addEventListener("railtools:themechange", this._onThemeChange);
      window.addEventListener("resize", this._onResize);

      if (typeof ResizeObserver !== "undefined" && this.canvas?.parentElement) {
        this._ro = new ResizeObserver(() => this.resize());
        this._ro.observe(this.canvas.parentElement);
      }

      this.root.querySelector("#mex-toggle-sidebar")?.addEventListener("click", () => this._toggleSidebar());
      this.backdrop?.addEventListener("click", () => this._closeSidebar());
      this.root.querySelector("#mex-sidebar-close")?.addEventListener("click", () => this._closeSidebar());

      this.root.querySelector("#mex-zoom-in")?.addEventListener("click", () => this.zoomAt(this.W / 2, this.H / 2, 1.35));
      this.root.querySelector("#mex-zoom-out")?.addEventListener("click", () => this.zoomAt(this.W / 2, this.H / 2, 0.74));
      this.root.querySelector("#mex-zoom-fit")?.addEventListener("click", () => {
        this.state.selectedIdx = -1;
        if (this.detailCard) this.detailCard.hidden = true;
        this.fit();
        this.renderList();
        this.draw();
      });
      this.root.querySelector("#mex-detail-close")?.addEventListener("click", () => {
        this.state.selectedIdx = -1;
        if (this.detailCard) this.detailCard.hidden = true;
        this.renderList();
        this.draw();
      });

      [this.togRoutes, this.togBorders, this.togGrid, this.togLabels].forEach((el) => {
        el?.addEventListener("change", () => this.draw());
      });

      this.root.querySelectorAll("[data-mex-color]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.state.colorMode = btn.dataset.mexColor;
          this.root.querySelectorAll("[data-mex-color]").forEach((b) => {
            b.classList.toggle("active", b.dataset.mexColor === this.state.colorMode);
          });
          this.renderLegend();
          this.renderList();
          this.draw();
        });
      });

      this.root.querySelectorAll("[data-mex-preset]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.state.preset = btn.dataset.mexPreset;
          this.root.querySelectorAll("[data-mex-preset]").forEach((b) => {
            b.classList.toggle("active", b.dataset.mexPreset === this.state.preset);
          });
          this.recomputeFilter();
        });
      });

      this.searchInput?.addEventListener("input", (e) => {
        this.state.query = e.target.value.trim().toLowerCase();
        this.recomputeFilter();
      });
      this.searchInput?.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && this.filteredList.length) {
          e.preventDefault();
          this.focusStation(this.filteredList[0]);
        }
      });

      this.clearZone?.addEventListener("click", () => {
        this.state.activeZone = "";
        this._syncZoneChips();
        this.recomputeFilter();
      });
      this.clearGrade?.addEventListener("click", () => {
        this.state.activeGrade = "";
        this._syncGradeChips();
        this.recomputeFilter();
      });

      this.root.querySelector("#mex-action-info")?.addEventListener("click", () => {
        const node = this.nodes[this.state.selectedIdx];
        if (node) this.onOpenInfo(node.code);
      });
      this.root.querySelector("#mex-action-departures")?.addEventListener("click", () => {
        const node = this.nodes[this.state.selectedIdx];
        if (node) this.onOpenDepartures(node.code, node.name);
      });
      this.root.querySelector("#mex-action-trains")?.addEventListener("click", () => {
        const node = this.nodes[this.state.selectedIdx];
        if (node) this.onOpenTrainsFrom(node.code, node.name);
      });

      if (this.canvas) this._bindCanvasEvents();
    }

    _bindCanvasEvents() {
      const c = this.canvas;
      c.addEventListener("wheel", (e) => {
        e.preventDefault();
        const r = c.getBoundingClientRect();
        this.zoomAt(e.clientX - r.left, e.clientY - r.top, e.deltaY < 0 ? 1.22 : 0.82);
      }, { passive: false });

      c.addEventListener("pointerdown", (e) => {
        c.setPointerCapture(e.pointerId);
        this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (this.pointers.size === 1) {
          this.dragging = true;
          this.moved = false;
          this.lx = e.clientX;
          this.ly = e.clientY;
        } else if (this.pointers.size === 2) {
          const [p1, p2] = [...this.pointers.values()];
          this.pinchDist = Math.hypot(p2.x - p1.x, p2.y - p1.y);
          this.moved = true;
        }
      });

      c.addEventListener("pointermove", (e) => {
        if (this.pointers.has(e.pointerId)) {
          this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        }
        if (this.pointers.size === 2) {
          const [p1, p2] = [...this.pointers.values()];
          const dist = Math.hypot(p2.x - p1.x, p2.y - p1.y);
          if (this.pinchDist > 0 && dist > 0) {
            const r = c.getBoundingClientRect();
            const cx = (p1.x + p2.x) / 2 - r.left;
            const cy = (p1.y + p2.y) / 2 - r.top;
            this.zoomAt(cx, cy, dist / this.pinchDist);
          }
          this.pinchDist = dist;
          return;
        }
        if (this.dragging) {
          const dx = e.clientX - this.lx;
          const dy = e.clientY - this.ly;
          if (Math.abs(dx) + Math.abs(dy) > 3) this.moved = true;
          this.tx += dx;
          this.ty += dy;
          this.lx = e.clientX;
          this.ly = e.clientY;
          this.draw();
          return;
        }
        if (e.pointerType === "touch") return;
        const r = c.getBoundingClientRect();
        const mx = e.clientX - r.left;
        const my = e.clientY - r.top;
        const best = this._pickStation(mx, my, 121);
        if (best !== this.state.hoveredIdx) {
          this.state.hoveredIdx = best;
          this.draw();
        }
        if (this.tooltip) {
          if (best >= 0) {
            const n = this.nodes[best];
            this.tooltip.innerHTML = `<div class="mex-tt-head"><strong>${esc(n.code)}</strong>${n.grade ? ` <span>· ${esc(n.grade)}</span>` : ""}${n.isNew ? ` <span class="mex-new-text">NEW</span>` : ""}</div><div class="mex-tt-name">${esc(n.name)}</div><div class="mex-tt-meta">${esc(n.zone || "—")} · ${this.adj[best].length} links</div>`;
            this.tooltip.style.left = `${Math.min(this.W - 236, Math.max(8, mx + 14))}px`;
            this.tooltip.style.top = `${Math.max(8, my - 12)}px`;
            this.tooltip.hidden = false;
          } else {
            this.tooltip.hidden = true;
          }
        }
      });

      const endPointer = (e) => {
        this.pointers.delete(e.pointerId);
        if (this.pointers.size < 2) this.pinchDist = 0;
        if (this.pointers.size === 0) {
          const wasMoved = this.moved;
          this.dragging = false;
          if (!wasMoved && e.type === "pointerup") {
            const r = c.getBoundingClientRect();
            const best = this._pickStation(e.clientX - r.left, e.clientY - r.top, 225);
            if (best >= 0) this.showDetail(best);
          }
        }
      };
      c.addEventListener("pointerup", endPointer);
      c.addEventListener("pointercancel", endPointer);
      c.addEventListener("pointerleave", () => {
        if (this.tooltip) this.tooltip.hidden = true;
        if (this.state.hoveredIdx !== -1) {
          this.state.hoveredIdx = -1;
          this.draw();
        }
      });
    }

    _toggleSidebar() {
      const open = this.sidebar?.classList.toggle("is-open");
      if (this.backdrop) this.backdrop.hidden = !open;
    }

    _closeSidebar() {
      this.sidebar?.classList.remove("is-open");
      if (this.backdrop) this.backdrop.hidden = true;
    }

    async init() {
      if (this.loaded) {
        this.refreshLayout();
        return;
      }
      if (this.loadingOverlay) this.loadingOverlay.hidden = false;
      try {
        const data = await this.loadData();
        if (this.destroyed) return;
        this.nodes = data.nodes || [];
        this.edges = data.edges || [];
        this.edgeGeom = data.edgeGeom || [];
        this.rings = normalizeBoundaryRings(data.boundaries || []);
        this.adj = Array.from({ length: this.nodes.length }, () => []);
        for (let i = 0; i < this.edges.length; i++) {
          const [a, b] = this.edges[i];
          if (this.adj[a] && this.adj[b]) {
            this.adj[a].push([b, i]);
            this.adj[b].push([a, i]);
          }
        }
        const zCounts = new Map();
        for (const n of this.nodes) {
          if (n.zone && n.zone !== "Unknown") zCounts.set(n.zone, (zCounts.get(n.zone) || 0) + 1);
        }
        this.zones = [...zCounts.entries()].sort((a, b) => b[1] - a[1]).map(([z]) => z);
        this._buildFilterChips();
        this.loaded = true;
        if (this.loadingOverlay) this.loadingOverlay.hidden = true;
        this.resize();
        this.recomputeFilter();
      } catch (err) {
        if (this.headerStats) this.headerStats.textContent = `Map unavailable: ${err.message}`;
        if (this.loadingOverlay) {
          this.loadingOverlay.innerHTML = `<div class="mex-error">Map data could not be loaded: ${esc(err.message)}</div>`;
        }
      }
    }

    _buildFilterChips() {
      if (this.zoneChips) {
        this.zoneChips.innerHTML = this.zones
          .map((z) => `<button type="button" class="mex-chip mex-mono" data-mex-zone="${esc(z)}">${esc(z)}</button>`)
          .join("");
        this.zoneChips.querySelectorAll("[data-mex-zone]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const z = btn.dataset.mexZone;
            this.state.activeZone = this.state.activeZone === z ? "" : z;
            this._syncZoneChips();
            this.recomputeFilter();
          });
        });
      }
      if (this.gradeChips) {
        this.gradeChips.innerHTML = GRADE_ORDER
          .map((g) => `<button type="button" class="mex-chip mex-mono" data-mex-grade="${esc(g)}">${esc(g)}</button>`)
          .join("");
        this.gradeChips.querySelectorAll("[data-mex-grade]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const g = btn.dataset.mexGrade;
            this.state.activeGrade = this.state.activeGrade === g ? "" : g;
            this._syncGradeChips();
            this.recomputeFilter();
          });
        });
      }
    }

    _syncZoneChips() {
      this.zoneChips?.querySelectorAll("[data-mex-zone]").forEach((b) => {
        b.classList.toggle("active", b.dataset.mexZone === this.state.activeZone);
      });
      if (this.clearZone) this.clearZone.hidden = !this.state.activeZone;
    }

    _syncGradeChips() {
      this.gradeChips?.querySelectorAll("[data-mex-grade]").forEach((b) => {
        b.classList.toggle("active", b.dataset.mexGrade === this.state.activeGrade);
      });
      if (this.clearGrade) this.clearGrade.hidden = !this.state.activeGrade;
    }

    _nodeColor(node, pal) {
      if (this.state.colorMode === "zone") return pal.zones[node.zone] || pal.zones.Unknown;
      if (this.state.colorMode === "grade") return pal.grades[node.grade] || pal.grades.O;
      if (this.state.colorMode === "cat") return pal.cats[node.opCat || "passenger"] || "#64748B";
      return pal.mono;
    }

    _toXY(lat, lon) {
      const [mx, my] = project(lat, lon);
      return [this.tx + mx * this.scale, this.ty + my * this.scale * ASPECT];
    }

    _pickStation(mx, my, maxD2) {
      let best = -1;
      let bd = maxD2;
      for (const i of this.filteredList) {
        const n = this.nodes[i];
        const [x, y] = this._toXY(n.lat, n.lng);
        const d2 = (x - mx) ** 2 + (y - my) ** 2;
        if (d2 < bd) {
          bd = d2;
          best = i;
        }
      }
      return best;
    }

    fit() {
      if (!this.W || !this.H) return;
      const pad = 26;
      this.scale = Math.max(220, Math.min(this.W - pad * 2, (this.H - pad * 2) / ASPECT));
      this.tx = (this.W - this.scale) / 2;
      this.ty = (this.H - this.scale * ASPECT) / 2;
      this.fittedOnce = true;
    }

    refreshLayout() {
      requestAnimationFrame(() => {
        this.resize();
        if (!this.fittedOnce && this.W && this.H) {
          this.fit();
          this.draw();
        }
      });
    }

    resize() {
      if (!this.canvas || !this.ctx || !this.canvas.parentElement) return;
      const r = this.canvas.parentElement.getBoundingClientRect();
      if (r.width < 10 || r.height < 10) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.W = r.width;
      this.H = r.height;
      this.canvas.width = Math.round(this.W * dpr);
      this.canvas.height = Math.round(this.H * dpr);
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (!this.fittedOnce) this.fit();
      this.draw();
    }

    zoomAt(cx, cy, f) {
      const ns = Math.max(240, Math.min(28000, this.scale * f));
      const k = ns / this.scale;
      this.tx = cx - (cx - this.tx) * k;
      this.ty = cy - (cy - this.ty) * k;
      this.scale = ns;
      this.draw();
    }

    recomputeFilter() {
      if (!this.loaded) return;
      this.filteredSet = new Set();
      this.filteredList = [];
      for (let i = 0; i < this.nodes.length; i++) {
        if (matchesFilters(this.nodes[i], this.state)) {
          this.filteredSet.add(i);
          this.filteredList.push(i);
        }
      }
      this.filteredList.sort((a, b) => {
        const na = this.nodes[a];
        const nb = this.nodes[b];
        const ga = GRADE_RANK[na.grade] ?? 7;
        const gb = GRADE_RANK[nb.grade] ?? 7;
        if (ga !== gb) return ga - gb;
        return this.adj[b].length - this.adj[a].length;
      });
      if (this.listCount) {
        const count = this.filteredList.length;
        this.listCount.textContent = `${count.toLocaleString("en-IN")} ${count === 1 ? "station" : "stations"}`;
      }
      if (this.headerStats) {
        this.headerStats.textContent = `${this.nodes.length.toLocaleString("en-IN")} mapped stations · ${this.edges.length.toLocaleString("en-IN")} track segments · ${this.zones.length} zones · showing ${this.filteredList.length.toLocaleString("en-IN")}`;
      }
      this.renderList();
      this.renderLegend();
      this.draw();
    }

    renderList() {
      if (!this.stationList || !this.loaded) return;
      const pal = getPalette();
      const slice = this.filteredList.slice(0, 60);
      if (!slice.length) {
        this.stationList.innerHTML = `<div class="mex-list-empty">No matching stations.</div>`;
        return;
      }
      const rows = slice.map((i) => {
        const n = this.nodes[i];
        const sel = i === this.state.selectedIdx ? " is-selected" : "";
        const col = this._nodeColor(n, pal);
        return `<button type="button" class="mex-list-row${sel}" data-mex-idx="${i}">
          <span class="mex-dot" style="background:${col}"></span>
          <span class="mex-row-body">
            <span class="mex-row-top">
              <strong class="mex-mono">${esc(n.code)}</strong>
              ${n.grade ? `<span class="mex-mini-badge">${esc(n.grade)}</span>` : ""}
              ${n.isNew ? `<span class="mex-new-text">NEW</span>` : ""}
            </span>
            <span class="mex-row-name">${esc(n.name)}</span>
          </span>
          <span class="mex-row-zone mex-mono">${esc(n.zone === "Unknown" ? "—" : n.zone)}</span>
        </button>`;
      }).join("");
      const more = this.filteredList.length > 60
        ? `<div class="mex-list-more">Showing top 60 of ${this.filteredList.length.toLocaleString("en-IN")} — refine search to narrow</div>`
        : "";
      this.stationList.innerHTML = rows + more;
      this.stationList.querySelectorAll("[data-mex-idx]").forEach((btn) => {
        btn.addEventListener("click", () => {
          this.focusStation(Number(btn.dataset.mexIdx));
          if (window.matchMedia("(max-width: 820px)").matches) this._closeSidebar();
        });
      });
    }

    renderLegend() {
      if (!this.legend || !this.loaded) return;
      const pal = getPalette();
      const m = this.state.colorMode;
      if (m === "grade") {
        this.legend.innerHTML = `<div class="mex-legend-title">Station Grade</div><div class="mex-legend-grid mex-cols-2">${
          GRADE_ORDER.map((g) => `<span class="mex-legend-item"><i style="background:${pal.grades[g]}"></i>${esc(g)}</span>`).join("")
        }</div>`;
      } else if (m === "cat") {
        const counts = new Map();
        for (const n of this.nodes) {
          const k = n.opCat || "passenger";
          counts.set(k, (counts.get(k) || 0) + 1);
        }
        const top = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8).map(([k]) => k);
        this.legend.innerHTML = `<div class="mex-legend-title">Operational Category</div><div class="mex-legend-list">${
          top.map((k) => `<span class="mex-legend-item"><i style="background:${pal.cats[k] || "#64748B"}"></i>${esc(formatCategory(k))}</span>`).join("")
        }</div>`;
      } else if (m === "zone") {
        const top = this.zones.slice(0, 12);
        this.legend.innerHTML = `<div class="mex-legend-title">Railway Zones (top 12)</div><div class="mex-legend-grid mex-cols-3">${
          top.map((z) => `<span class="mex-legend-item"><i style="background:${pal.zones[z] || pal.zones.Unknown}"></i>${esc(z)}</span>`).join("")
        }</div>`;
      } else {
        this.legend.innerHTML = `<div class="mex-legend-title">Single-color Schematic</div><div class="mex-legend-sub">Click any station to highlight connected lines.</div>`;
      }
    }

    _strokeEdge(ctx, i) {
      const [a, b] = this.edges[i];
      const na = this.nodes[a];
      const nb = this.nodes[b];
      if (!na || !nb) return;
      const [x1, y1] = this._toXY(na.lat, na.lng);
      ctx.moveTo(x1, y1);
      const geom = this.edgeGeom[i];
      if (geom && geom.length) {
        for (let k = 0; k < geom.length; k++) {
          const pt = geom[k];
          // map-edges.json stores [lng, lat] pairs
          const [xk, yk] = this._toXY(pt[1], pt[0]);
          ctx.lineTo(xk, yk);
        }
      }
      const [x2, y2] = this._toXY(nb.lat, nb.lng);
      ctx.lineTo(x2, y2);
    }

    draw() {
      if (!this.ctx || !this.W || !this.H || !this.loaded) return;
      const ctx = this.ctx;
      const pal = getPalette();
      const { selectedIdx, hoveredIdx } = this.state;

      ctx.fillStyle = pal.bg;
      ctx.fillRect(0, 0, this.W, this.H);

      if (this.togGrid?.checked) {
        ctx.strokeStyle = pal.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (let lon = 70; lon <= 95; lon += 5) {
          const [x, y0] = this._toXY(MIN_LAT, lon);
          const [, y1] = this._toXY(MAX_LAT, lon);
          ctx.moveTo(x, y0);
          ctx.lineTo(x, y1);
        }
        for (let lat = 10; lat <= 35; lat += 5) {
          const [x0, y] = this._toXY(lat, MIN_LON);
          const [x1] = this._toXY(lat, MAX_LON);
          ctx.moveTo(x0, y);
          ctx.lineTo(x1, y);
        }
        ctx.stroke();
      }

      if (this.togBorders?.checked && this.rings.length) {
        ctx.strokeStyle = pal.border;
        ctx.lineWidth = 1;
        ctx.beginPath();
        for (const ring of this.rings) {
          for (let k = 0; k < ring.length; k++) {
            const [x, y] = this._toXY(ring[k][1], ring[k][0]);
            if (k === 0) ctx.moveTo(x, y);
            else ctx.lineTo(x, y);
          }
        }
        ctx.stroke();
      }

      const hasFilter = this.state.preset !== "all"
        || Boolean(this.state.activeZone)
        || Boolean(this.state.activeGrade)
        || Boolean(this.state.query);

      if (this.togRoutes?.checked) {
        ctx.lineWidth = Math.max(0.65, Math.min(1.6, this.scale / 950));
        ctx.strokeStyle = hasFilter || selectedIdx >= 0 ? pal.edgeDim : pal.edgeBase;
        ctx.beginPath();
        for (let i = 0; i < this.edges.length; i++) this._strokeEdge(ctx, i);
        ctx.stroke();

        if (hasFilter && this.state.activeZone) {
          ctx.strokeStyle = pal.zones[this.state.activeZone] || pal.accent;
          ctx.lineWidth = Math.max(1.1, Math.min(2.2, this.scale / 650));
          ctx.beginPath();
          for (let i = 0; i < this.edges.length; i++) {
            const [a, b] = this.edges[i];
            if (this.filteredSet.has(a) && this.filteredSet.has(b)) this._strokeEdge(ctx, i);
          }
          ctx.stroke();
        }

        if (selectedIdx >= 0) {
          ctx.strokeStyle = pal.accent;
          ctx.lineWidth = Math.max(2, Math.min(3.4, this.scale / 450));
          ctx.beginPath();
          for (const [, ei] of this.adj[selectedIdx]) this._strokeEdge(ctx, ei);
          ctx.stroke();
        }
      }

      const neighborSet = selectedIdx >= 0 ? new Set(this.adj[selectedIdx].map(([nb]) => nb)) : null;
      const baseR = Math.max(1.1, Math.min(3.0, this.scale / 620));
      for (let i = 0; i < this.nodes.length; i++) {
        if (hasFilter && !this.filteredSet.has(i)) continue;
        const n = this.nodes[i];
        const [x, y] = this._toXY(n.lat, n.lng);
        if (x < -8 || x > this.W + 8 || y < -8 || y > this.H + 8) continue;
        const isHub = n.grade === "A+" || n.grade === "A";
        const r = (this.state.preset === "new166" || (n.isNew && this.scale > 1200))
          ? Math.max(2.6, baseR + 1.2)
          : isHub ? Math.max(1.8, baseR + 0.9) : baseR;
        ctx.fillStyle = this._nodeColor(n, pal);
        if (selectedIdx >= 0 && i !== selectedIdx && !neighborSet.has(i)) {
          ctx.globalAlpha = 0.24;
        } else {
          ctx.globalAlpha = isHub || hasFilter ? 0.95 : 0.74;
        }
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.globalAlpha = 1;

      if (selectedIdx >= 0) {
        for (const [nb] of this.adj[selectedIdx]) {
          const n = this.nodes[nb];
          const [x, y] = this._toXY(n.lat, n.lng);
          ctx.beginPath();
          ctx.arc(x, y, 4.5, 0, Math.PI * 2);
          ctx.fillStyle = pal.neighbor;
          ctx.fill();
          ctx.lineWidth = 1.5;
          ctx.strokeStyle = pal.bg;
          ctx.stroke();
        }
      }

      if (this.togLabels?.checked) {
        ctx.font = '600 11.5px "Inter", system-ui, sans-serif';
        const placed = [];
        const maxLabels = this.scale > 2400 ? 45 : 18;
        let count = 0;
        const candidates = selectedIdx >= 0
          ? [selectedIdx, ...this.adj[selectedIdx].map(([nb]) => nb)]
          : this.filteredList.filter((i) => this.nodes[i].grade === "A+" || (this.scale > 1800 && this.nodes[i].grade === "A"));
        for (const i of candidates) {
          if (count >= maxLabels && i !== selectedIdx) break;
          const n = this.nodes[i];
          const [x, y] = this._toXY(n.lat, n.lng);
          if (x < 12 || x > this.W - 60 || y < 14 || y > this.H - 14) continue;
          if (i !== selectedIdx && placed.some(([px, py]) => Math.abs(px - x) < 52 && Math.abs(py - y) < 18)) continue;
          const text = n.code;
          const tw = ctx.measureText(text).width;
          ctx.fillStyle = pal.labelBg;
          ctx.fillRect(x + 6, y - 8, tw + 6, 15);
          ctx.fillStyle = i === selectedIdx ? pal.accent : pal.label;
          ctx.fillText(text, x + 9, y + 3);
          placed.push([x, y]);
          count++;
        }
      }

      for (const hi of [hoveredIdx, selectedIdx]) {
        if (hi < 0 || !this.nodes[hi]) continue;
        const n = this.nodes[hi];
        const [x, y] = this._toXY(n.lat, n.lng);
        ctx.beginPath();
        ctx.arc(x, y, hi === selectedIdx ? 7.5 : 6, 0, Math.PI * 2);
        ctx.strokeStyle = hi === selectedIdx ? pal.accent : pal.ring;
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    }

    _renderDetail(idx) {
      const n = this.nodes[idx];
      if (!n || !this.detailCard) return;
      this.detailCard.hidden = false;
      const setText = (id, txt) => {
        const el = this.root.querySelector(`#${id}`);
        if (el) el.textContent = txt;
      };
      setText("mex-d-code", n.code);
      setText("mex-d-name", n.name);
      setText("mex-d-grade", n.grade ? `Grade ${n.grade}` : "Ungraded");
      const newBadge = this.root.querySelector("#mex-d-new");
      if (newBadge) newBadge.hidden = !n.isNew;

      const meta = this.root.querySelector("#mex-d-meta");
      if (meta) {
        const zoneDiv = `${n.zone === "Unknown" ? "—" : n.zone}${n.division ? ` / ${n.division}` : ""}`;
        const loc = [n.district, n.state].filter(Boolean).join(", ") || "—";
        meta.innerHTML = `
          <div><span>Zone/Div:</span> <strong>${esc(zoneDiv)}</strong></div>
          <div><span>Category:</span> <strong class="mex-cap">${esc(formatCategory(n.opCat))}</strong></div>
          <div><span>Location:</span> <strong>${esc(loc)}</strong></div>
          <div><span>Coords:</span> <strong class="mex-mono">${Number(n.lat).toFixed(3)}, ${Number(n.lng).toFixed(3)}</strong></div>
        `;
      }

      const conns = this.adj[idx].map(([nb]) => nb);
      setText("mex-d-conn-label", `Connected Stations (${conns.length})`);
      const connsEl = this.root.querySelector("#mex-d-conns");
      if (connsEl) {
        connsEl.innerHTML = conns.length
          ? conns.map((nb) => `<button type="button" class="mex-conn-btn mex-mono" data-mex-jump="${nb}">${esc(this.nodes[nb].code)}</button>`).join("")
          : `<span class="mex-conn-empty">No edges in map graph</span>`;
        connsEl.querySelectorAll("[data-mex-jump]").forEach((btn) => {
          btn.addEventListener("click", () => this.focusStation(Number(btn.dataset.mexJump)));
        });
      }
    }

    showDetail(idx) {
      this.state.selectedIdx = idx;
      this._renderDetail(idx);
      this.renderList();
      this.draw();
    }

    focusStation(idx) {
      const n = this.nodes[idx];
      if (!n) return;
      const [mx, my] = project(n.lat, n.lng);
      this.scale = Math.max(this.scale, 3600);
      this.tx = this.W / 2 - mx * this.scale;
      this.ty = this.H / 2 - my * this.scale * ASPECT;
      this.showDetail(idx);
    }

    destroy() {
      this.destroyed = true;
      window.removeEventListener("railtools:themechange", this._onThemeChange);
      window.removeEventListener("resize", this._onResize);
      this._ro?.disconnect();
    }
  }

  const root = typeof window !== "undefined" ? window : globalThis;
  const api = {
    MapExplorer,
    _test: { project, getPalette, matchesFilters, normalizeBoundaryRings, formatCategory, GRADE_ORDER }
  };
  root.RailMapExplorer = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})();
