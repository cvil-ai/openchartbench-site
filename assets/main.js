/* OpenChartBench — Clean Visual Pareto Chart, Headline & Collapsible Tables, Tabs & Copy Utilities */
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  const PROVIDER_STYLE = {
    deepchart: { label: "DeepChart", color: "#059669", shape: "star" },
    parser: { label: "Document Parsers", color: "#d97706", shape: "square" },
    openai: { label: "OpenAI", color: "#0f172a", shape: "circle" },
    anthropic: { label: "Anthropic", color: "#7c3aed", shape: "circle" },
    google: { label: "Google", color: "#2563eb", shape: "circle" },
    moonshot: { label: "Moonshot", color: "#0891b2", shape: "circle" },
    qwen: { label: "Qwen", color: "#db2777", shape: "circle" },
    meta: { label: "Meta", color: "#65a30d", shape: "circle" },
    deepseek: { label: "DeepSeek", color: "#64748b", shape: "circle" }
  };

  function el(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        node.setAttribute(k, String(v));
      }
    }
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function escHtml(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtPct(v, d) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return Number(v).toFixed(d === undefined ? 2 : d) + "%";
  }

  function fmtCost(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    if (n < 0.01) return "$" + n.toFixed(3);
    if (n < 0.1) return "$" + n.toFixed(3);
    return "$" + n.toFixed(2);
  }

  function fmtSec(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    return (n >= 100 ? n.toFixed(0) : n.toFixed(1)) + " s";
  }

  function initCopyButtons() {
    document.querySelectorAll(".copy-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetId = btn.getAttribute("data-copy-target");
        const target = targetId ? document.getElementById(targetId) : btn.parentElement.querySelector("code");
        if (!target) return;
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(target.textContent || "").then(() => {
            const orig = btn.textContent;
            btn.textContent = "Copied";
            setTimeout(() => { btn.textContent = orig; }, 1500);
          });
        }
      });
    });
  }

  function buildPlotPoints(data) {
    const pts = [];
    const parsers = data.parsers.systems;
    const vlms = data.vlm.models;

    const dc = parsers.find((s) => s.id === "deepchart");
    if (dc) {
      pts.push({
        id: "deepchart",
        name: "DeepChart",
        category: "deepchart",
        chartinfo: dc.chartinfo_pct_mean,
        f1_h5: dc.f1_h5_pct_mean,
        nmae: dc.nmae_penalized_pct_mean,
        latency: dc.mean_latency_s,
        cost: dc.list_usd_per_image,
        isParser: true,
        lowerBound: false
      });
    }

    parsers.forEach((s) => {
      if (s.id === "deepchart") return;
      pts.push({
        id: s.id,
        name: s.label,
        category: "parser",
        chartinfo: s.chartinfo_pct_mean,
        f1_h5: s.f1_h5_pct_mean,
        nmae: s.nmae_penalized_pct_mean,
        latency: s.mean_latency_s,
        cost: s.list_usd_per_image,
        isParser: true,
        lowerBound: false
      });
    });

    vlms.forEach((m) => {
      if (m.id === "deepchart") return;
      const display = m.effort ? `${m.label} (${m.effort})` : m.label;
      pts.push({
        id: m.id,
        name: display,
        category: m.provider,
        chartinfo: m.chartinfo_pct,
        f1_h5: m.f1_h5_pct,
        nmae: m.nmae_penalized_pct,
        latency: m.mean_seconds,
        cost: m.price_usd,
        isParser: false,
        lowerBound: Boolean(m.cost_is_lower_bound)
      });
    });

    return pts;
  }

  function computePareto(points, xKey, yKey) {
    const valid = points.filter((p) => p[xKey] > 0 && p[yKey] !== null && p[yKey] !== undefined);
    const sorted = valid.slice().sort((a, b) => a[xKey] - b[xKey] || b[yKey] - a[yKey]);
    const frontier = [];
    let bestY = -Infinity;
    for (const p of sorted) {
      if (p[yKey] > bestY + 1e-9) {
        frontier.push(p);
        bestY = p[yKey];
      }
    }
    return frontier;
  }

  function starPath(cx, cy, outerR, innerR) {
    const coords = [];
    for (let i = 0; i < 10; i++) {
      const ang = (Math.PI / 5) * i - Math.PI / 2;
      const r = i % 2 === 0 ? outerR : innerR;
      coords.push(`${(cx + r * Math.cos(ang)).toFixed(1)},${(cy + r * Math.sin(ang)).toFixed(1)}`);
    }
    return coords.join(" ");
  }

  function renderUnifiedPareto(container, points, mode) {
    container.innerHTML = "";
    const W = 1040;
    const H = 400;
    const pad = { top: 28, right: 36, bottom: 52, left: 64 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const cfgMap = {
      f1_cost: {
        xKey: "cost",
        yKey: "f1_h5",
        minY: 20,
        xTicks: [0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 2.0],
        xTickFmt: (v) => (v < 0.01 ? "$" + v.toFixed(3) : v < 1 ? "$" + v : "$" + v.toFixed(0)),
        xLabel: "Public API Cost per Chart (USD, log scale)",
        yLabel: "Curve Fidelity · Tight F1@5 (%)",
        landmarks: {
          deepchart: { text: "DeepChart ($0.003 · 2.5s)", dx: 14, dy: 4, anchor: "start" },
          reducto_r1_chart_agent: { text: "Reducto ($0.071 · 220s)", dx: 10, dy: 4, anchor: "start" },
          llamaparse_v2_agentic_plus: { text: "LlamaParse v2", dx: 10, dy: 4, anchor: "start" },
          extend_2_5_perf_chart: { text: "Extend 2.5", dx: 10, dy: 4, anchor: "start" },
          "gpt-6.2-sol--max": { text: "GPT 6.2 Sol max ($0.19 · 208s)", dx: -10, dy: -9, anchor: "end" },
          "gpt-6.2-astra--max": { text: "GPT 6.2 Astra max ($0.79 · 333s)", dx: -10, dy: 16, anchor: "end" }
        }
      },
      f1_latency: {
        xKey: "latency",
        yKey: "f1_h5",
        minY: 20,
        xTicks: [2, 5, 10, 20, 50, 100, 200, 500],
        xTickFmt: (v) => v + "s",
        xLabel: "Average Speed per Chart (seconds, log scale)",
        yLabel: "Curve Fidelity · Tight F1@5 (%)",
        landmarks: {
          deepchart: { text: "DeepChart (2.5s · $0.003)", dx: 14, dy: 4, anchor: "start" },
          reducto_r1_chart_agent: { text: "Reducto (220s · $0.071)", dx: -10, dy: 14, anchor: "end" },
          llamaparse_v2_agentic_plus: { text: "LlamaParse v2 (22s)", dx: 10, dy: 4, anchor: "start" },
          extend_2_5_perf_chart: { text: "Extend 2.5 (5.7s)", dx: 10, dy: 4, anchor: "start" },
          "gpt-6.2-sol--max": { text: "GPT 6.2 Sol max (208s)", dx: -10, dy: -9, anchor: "end" },
          "gpt-6.2-astra--max": { text: "GPT 6.2 Astra max (333s)", dx: -10, dy: 16, anchor: "end" }
        }
      },
      ci_cost: {
        xKey: "cost",
        yKey: "chartinfo",
        minY: 35,
        xTicks: [0.003, 0.01, 0.03, 0.1, 0.3, 1.0, 2.0],
        xTickFmt: (v) => (v < 0.01 ? "$" + v.toFixed(3) : v < 1 ? "$" + v : "$" + v.toFixed(0)),
        xLabel: "Public API Cost per Chart (USD, log scale)",
        yLabel: "Macro Accuracy · ChartInfo 6b (%)",
        landmarks: {
          deepchart: { text: "DeepChart ($0.003 · 96.4%)", dx: 14, dy: 4, anchor: "start" },
          reducto_r1_chart_agent: { text: "Reducto ($0.071)", dx: -10, dy: 15, anchor: "end" },
          llamaparse_v2_agentic_plus: { text: "LlamaParse v2", dx: 10, dy: 12, anchor: "start" },
          extend_2_5_perf_chart: { text: "Extend 2.5", dx: 10, dy: 4, anchor: "start" },
          "gpt-6.2-sol--max": { text: "GPT 6.2 Sol max ($0.19)", dx: -10, dy: 16, anchor: "end" },
          "gpt-6.2-astra--max": { text: "GPT 6.2 Astra max ($0.79)", dx: -10, dy: -8, anchor: "end" }
        }
      }
    };

    const cfg = cfgMap[mode] || cfgMap.f1_cost;
    const xs = points.map((p) => p[cfg.xKey]).filter((v) => v > 0);
    const logMin = Math.floor(Math.log10(Math.min(...xs)) * 2) / 2 - 0.14;
    const logMax = Math.ceil(Math.log10(Math.max(...xs)) * 2) / 2 + 0.16;
    const minY = cfg.minY;
    const maxY = 100;

    const sx = (v) => pad.left + ((Math.log10(v) - logMin) / (logMax - logMin)) * plotW;
    const sy = (v) => pad.top + ((maxY - v) / (maxY - minY)) * plotH;

    const svg = el("svg", {
      viewBox: `0 0 ${W} ${H}`,
      class: "plot-svg",
      role: "img",
      "aria-label": `${cfg.yLabel} versus ${cfg.xLabel}`
    });

    svg.appendChild(el("rect", {
      x: pad.left, y: pad.top, width: plotW, height: plotH,
      fill: "#fafbfc", stroke: "#e2e8f0", "stroke-width": 1
    }));

    svg.appendChild(el("text", {
      x: pad.left + 12, y: pad.top + 17,
      fill: "#047857", "font-size": 11, "font-family": "var(--font-mono)", "font-weight": 600
    }, "↖ Better: higher accuracy & " + (cfg.xKey === "cost" ? "lower cost" : "faster")));

    const yStep = (maxY - minY) <= 40 ? 10 : 20;
    for (let yv = Math.ceil(minY / yStep) * yStep; yv <= maxY; yv += yStep) {
      const yy = sy(yv);
      svg.appendChild(el("line", {
        x1: pad.left, x2: pad.left + plotW, y1: yy, y2: yy,
        stroke: "#e2e8f0", "stroke-dasharray": yv === 100 ? "" : "3,3"
      }));
      svg.appendChild(el("text", {
        x: pad.left - 10, y: yy + 3.5, "text-anchor": "end",
        fill: "#64748b", "font-size": 11, "font-family": "var(--font-mono)"
      }, yv + "%"));
    }

    cfg.xTicks.forEach((xv) => {
      const lx = Math.log10(xv);
      if (lx < logMin - 0.01 || lx > logMax + 0.01) return;
      const xx = sx(xv);
      svg.appendChild(el("line", {
        x1: xx, x2: xx, y1: pad.top, y2: pad.top + plotH,
        stroke: "#e2e8f0", "stroke-dasharray": "3,3"
      }));
      svg.appendChild(el("text", {
        x: xx, y: pad.top + plotH + 19, "text-anchor": "middle",
        fill: "#64748b", "font-size": 11, "font-family": "var(--font-mono)"
      }, cfg.xTickFmt(xv)));
    });

    svg.appendChild(el("text", {
      x: pad.left + plotW / 2, y: H - 10, "text-anchor": "middle",
      fill: "#334155", "font-size": 12.2, "font-weight": 600
    }, cfg.xLabel));

    svg.appendChild(el("text", {
      x: 18, y: pad.top + plotH / 2, "text-anchor": "middle",
      fill: "#334155", "font-size": 12.2, "font-weight": 600,
      transform: `rotate(-90 18 ${pad.top + plotH / 2})`
    }, cfg.yLabel));

    const frontier = computePareto(points, cfg.xKey, cfg.yKey);
    const frontierIds = new Set(frontier.map((p) => p.id));

    if (frontier.length >= 2) {
      const d = frontier.map((p, i) => `${i === 0 ? "M" : "L"}${sx(p[cfg.xKey]).toFixed(1)},${sy(p[cfg.yKey]).toFixed(1)}`).join(" ");
      svg.appendChild(el("path", {
        d, fill: "none", stroke: "#4f46e5", "stroke-width": 2, "stroke-dasharray": "5,4", opacity: 0.72
      }));
    }

    const ordered = points.slice().sort((a, b) => {
      const rank = (p) => (p.id === "deepchart" ? 4 : cfg.landmarks[p.id] ? 3 : p.isParser ? 2 : frontierIds.has(p.id) ? 1 : 0);
      return rank(a) - rank(b);
    });

    const tooltip = document.getElementById("plot-tooltip");

    ordered.forEach((p) => {
      const cx = sx(p[cfg.xKey]);
      const cy = sy(p[cfg.yKey]);
      const st = PROVIDER_STYLE[p.category] || { color: "#475569", shape: "circle" };
      const isFrontier = frontierIds.has(p.id);
      const isDc = p.id === "deepchart";
      const isLandmark = Boolean(cfg.landmarks[p.id]);

      const g = el("g", { style: "cursor:pointer" });

      if (isFrontier) {
        g.appendChild(el("circle", {
          cx, cy, r: isDc ? 13 : 9,
          fill: isDc ? "rgba(5,150,105,0.14)" : "rgba(79,70,229,0.08)",
          stroke: isDc ? "#059669" : "#4f46e5",
          "stroke-width": isDc ? 1.5 : 1.1,
          "stroke-dasharray": isDc ? "" : "2,2"
        }));
      }

      if (st.shape === "star") {
        g.appendChild(el("polygon", {
          points: starPath(cx, cy, 9.2, 4.2),
          fill: st.color, stroke: "#064e3b", "stroke-width": 1.3
        }));
      } else if (st.shape === "square") {
        const r = 5.8;
        g.appendChild(el("rect", {
          x: cx - r, y: cy - r, width: r * 2, height: r * 2, rx: 1.5,
          fill: st.color, stroke: "#78350f", "stroke-width": 1.3
        }));
      } else {
        g.appendChild(el("circle", {
          cx, cy, r: isLandmark ? 5.6 : 4.2,
          fill: st.color, stroke: "#ffffff", "stroke-width": 1.2,
          opacity: isLandmark || isFrontier ? 0.96 : 0.58
        }));
      }

      if (isLandmark) {
        const lm = cfg.landmarks[p.id];
        const lx = Math.max(pad.left + 6, Math.min(pad.left + plotW - 6, cx + lm.dx));
        const ly = Math.max(pad.top + 14, Math.min(pad.top + plotH - 6, cy + lm.dy));
        g.appendChild(el("text", {
          x: lx, y: ly, "text-anchor": lm.anchor || "start",
          fill: isDc ? "#047857" : p.isParser ? "#92400e" : "#0f172a",
          "font-size": isDc ? 12.2 : 11,
          "font-weight": isDc || p.isParser ? 700 : 650,
          "font-family": "var(--font-sans)"
        }, lm.text));
      }

      const showTip = (ev) => {
        if (!tooltip) return;
        const badge = isFrontier ? `<span class="tt-badge">Pareto Frontier</span>` : "";
        tooltip.innerHTML = `
          <div class="tt-title"><span>${escHtml(p.name)}</span>${badge}</div>
          <div class="tt-grid">
            <span class="tt-k">Macro Accuracy (CI 6b)</span><span class="tt-v">${fmtPct(p.chartinfo, 1)}</span>
            <span class="tt-k">Curve Fidelity (F1@5)</span><span class="tt-v">${fmtPct(p.f1_h5, 1)}</span>
            <span class="tt-k">Numerical Error (NMAE)</span><span class="tt-v">${fmtPct(p.nmae, 2)}</span>
            <span class="tt-k">Avg Speed</span><span class="tt-v">${fmtSec(p.latency)}</span>
            <span class="tt-k">Cost / Chart</span><span class="tt-v">${fmtCost(p.cost)}${p.lowerBound ? "*" : ""}</span>
          </div>
        `;
        tooltip.classList.add("visible");
        moveTip(ev);
      };
      const moveTip = (ev) => {
        if (!tooltip) return;
        let left = ev.clientX + 14;
        let top = ev.clientY + 14;
        const rect = tooltip.getBoundingClientRect();
        if (left + rect.width > window.innerWidth - 10) left = ev.clientX - rect.width - 14;
        if (top + rect.height > window.innerHeight - 10) top = ev.clientY - rect.height - 14;
        tooltip.style.left = Math.max(8, left) + "px";
        tooltip.style.top = Math.max(8, top) + "px";
      };
      const hideTip = () => { if (tooltip) tooltip.classList.remove("visible"); };

      g.addEventListener("mouseenter", showTip);
      g.addEventListener("mousemove", moveTip);
      g.addEventListener("mouseleave", hideTip);

      svg.appendChild(g);
    });

    container.appendChild(svg);
  }

  function initPareto(data) {
    const plotEl = document.getElementById("plot-unified");
    if (!plotEl) return;
    let mode = "f1_cost";
    const pts = buildPlotPoints(data);

    function redraw() {
      renderUnifiedPareto(plotEl, pts, mode);
    }

    document.querySelectorAll("[data-pareto-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-pareto-mode]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        mode = btn.getAttribute("data-pareto-mode");
        redraw();
      });
    });

    redraw();
  }

  function attachTableSort(tableId, rows, renderRow, defaultKey, defaultDir) {
    const table = document.getElementById(tableId);
    if (!table) return null;
    const tbody = table.querySelector("tbody");
    const ths = Array.from(table.querySelectorAll("thead th[data-sort-key]"));
    let sortKey = defaultKey;
    let sortDir = defaultDir || "desc";
    let currentRows = rows.slice();

    function apply(nextRows) {
      if (nextRows) currentRows = nextRows.slice();
      const sorted = currentRows.slice().sort((a, b) => {
        const va = a[sortKey];
        const vb = b[sortKey];
        if (va === null || va === undefined) return 1;
        if (vb === null || vb === undefined) return -1;
        if (typeof va === "string" && typeof vb === "string") {
          return sortDir === "asc" ? va.localeCompare(vb) : vb.localeCompare(va);
        }
        return sortDir === "asc" ? va - vb : vb - va;
      });
      tbody.innerHTML = sorted.map((r, i) => renderRow(r, i + 1)).join("");
      ths.forEach((th) => {
        th.classList.remove("sorted-asc", "sorted-desc");
        const ind = th.querySelector(".sort-ind");
        if (th.getAttribute("data-sort-key") === sortKey) {
          th.classList.add(sortDir === "asc" ? "sorted-asc" : "sorted-desc");
          if (ind) ind.textContent = sortDir === "asc" ? "▲" : "▼";
        } else if (ind) {
          ind.textContent = "⇅";
        }
      });
    }

    ths.forEach((th) => {
      th.classList.add("sortable");
      th.addEventListener("click", () => {
        const k = th.getAttribute("data-sort-key");
        const pref = th.getAttribute("data-default-dir") || "desc";
        if (sortKey === k) sortDir = sortDir === "desc" ? "asc" : "desc";
        else { sortKey = k; sortDir = pref; }
        apply();
      });
    });

    apply(rows);
    return { update: apply };
  }

  function initCollapsibleTables(data) {
    // Deep-dive drawer 1: All 34 Frontier VLMs + DeepChart
    const vlmRows = data.vlm.models.map((m) => ({
      id: m.id,
      label: m.label,
      provider: m.provider,
      effort: m.effort || "—",
      chartinfo: m.chartinfo_pct,
      f1_h5: m.f1_h5_pct,
      nmae: m.nmae_penalized_pct,
      latency: m.mean_seconds,
      price: m.price_usd,
      lower_bound: Boolean(m.cost_is_lower_bound)
    }));

    const vlmCtrl = attachTableSort("table-vlm", vlmRows, (r, rank) => {
      const isDc = r.id === "deepchart";
      return `<tr class="${isDc ? "row-highlight" : ""}">
        <td class="num">${rank}</td>
        <td><span class="sys-name">${escHtml(r.label)}</span> <span class="badge" style="margin-left:6px;">${escHtml(r.provider)}</span></td>
        <td>${escHtml(r.effort)}</td>
        <td class="num ${isDc ? "val-best" : ""}">${fmtPct(r.chartinfo)}</td>
        <td class="num ${r.f1_h5 >= 94 ? "val-best" : ""}">${fmtPct(r.f1_h5)}</td>
        <td class="num ${r.nmae <= 0.7 ? "val-best" : r.nmae >= 5 ? "val-bad" : ""}">${fmtPct(r.nmae, 2)}</td>
        <td class="num">${fmtSec(r.latency)}</td>
        <td class="num">${fmtCost(r.price)}${r.lower_bound ? "*" : ""}</td>
      </tr>`;
    }, "chartinfo", "desc");

    const vlmSearch = document.getElementById("vlm-search");
    const vlmProv = document.getElementById("vlm-provider");
    const vlmCount = document.getElementById("vlm-count");
    function filterVlm() {
      const q = (vlmSearch ? vlmSearch.value : "").trim().toLowerCase();
      const prov = vlmProv ? vlmProv.value : "all";
      const out = vlmRows.filter((r) => {
        if (prov !== "all" && r.provider !== prov) return false;
        if (q && !(r.label.toLowerCase().includes(q) || r.provider.toLowerCase().includes(q))) return false;
        return true;
      });
      if (vlmCtrl) vlmCtrl.update(out);
      if (vlmCount) vlmCount.textContent = `Showing ${out.length} of ${vlmRows.length} systems`;
    }
    if (vlmSearch) vlmSearch.addEventListener("input", filterVlm);
    if (vlmProv) vlmProv.addEventListener("change", filterVlm);

    // Deep-dive drawer 2: ParseBench 2 PDFs (10 systems)
    attachTableSort("table-pb2", data.parsebench2.systems, (r, rank) => {
      return `<tr class="${r.is_deepchart ? "row-highlight" : ""}">
        <td class="num">${rank}</td>
        <td><span class="sys-name">${escHtml(r.label)}</span>${r.note ? `<span class="sys-sub">${escHtml(r.note)}</span>` : ""}</td>
        <td class="num ${rank === 1 || r.is_deepchart ? "val-best" : ""}">${r.pure_line_121.toFixed(2)}</td>
        <td class="num">${r.single_line_71.toFixed(2)}</td>
        <td class="num">${r.multi_line_50.toFixed(2)}</td>
        <td class="num">${fmtSec(r.median_latency_s)}</td>
        <td class="num">${fmtCost(r.cost_per_page_usd)}</td>
      </tr>`;
    }, "pure_line_121", "desc");
  }

  function initTabs() {
    const btns = Array.from(document.querySelectorAll(".tab-btn[data-tab]"));
    const panels = Array.from(document.querySelectorAll(".tab-panel[data-tab-panel]"));
    if (!btns.length) return;

    function activate(id) {
      btns.forEach((b) => b.classList.toggle("active", b.getAttribute("data-tab") === id));
      panels.forEach((p) => p.classList.toggle("active", p.getAttribute("data-tab-panel") === id));
    }

    btns.forEach((b) => {
      b.addEventListener("click", () => {
        const id = b.getAttribute("data-tab");
        activate(id);
        if (history.replaceState) history.replaceState(null, "", "#tab-" + id);
      });
    });

    const hash = window.location.hash || "";
    if (hash.startsWith("#tab-")) {
      const target = hash.slice(5);
      if (btns.some((b) => b.getAttribute("data-tab") === target)) activate(target);
    }
  }

  function initHeroCanvas() {
    const canvas = document.getElementById("ocb-hero-canvas");
    if (!canvas || !canvas.getContext) return;
    const ctx = canvas.getContext("2d", { alpha: true });
    const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let w = 0, h = 0, dpr = 1;
    const mouse = { x: -9999, y: -9999 };
    const target = { x: -9999, y: -9999 };
    const curves = [
      { rgb: [79, 70, 229], a: 0.13, base: 0.30, amp: 28, phase: 0.2 },
      { rgb: [5, 150, 105], a: 0.14, base: 0.56, amp: 34, phase: 1.7 },
      { rgb: [217, 119, 6], a: 0.10, base: 0.78, amp: 22, phase: 3.1 }
    ];

    function resize() {
      const rect = canvas.parentElement ? canvas.parentElement.getBoundingClientRect() : { width: window.innerWidth, height: 420 };
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = Math.max(320, Math.floor(rect.width));
      h = Math.max(260, Math.floor(rect.height));
      canvas.width = Math.floor(w * dpr);
      canvas.height = Math.floor(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    window.addEventListener("resize", resize, { passive: true });
    if (canvas.parentElement) {
      canvas.parentElement.addEventListener("mousemove", (e) => {
        if (reduced) return;
        const r = canvas.getBoundingClientRect();
        target.x = e.clientX - r.left;
        target.y = e.clientY - r.top;
      }, { passive: true });
      canvas.parentElement.addEventListener("mouseleave", () => {
        target.x = -9999;
        target.y = -9999;
      }, { passive: true });
    }

    resize();
    let t = 0;

    function wave(x, z) {
      return Math.sin(x * 0.65 + z) + Math.sin(x * 1.55 + z * 1.4) * 0.45 + Math.sin(x * 3.0 + z * 0.5) * 0.16;
    }

    function draw() {
      ctx.clearRect(0, 0, w, h);
      mouse.x += (target.x - mouse.x) * 0.07;
      mouse.y += (target.y - mouse.y) * 0.07;

      const segs = 100;
      ctx.lineWidth = 1.35;
      for (let c = 0; c < curves.length; c++) {
        const cv = curves[c];
        ctx.beginPath();
        ctx.strokeStyle = `rgba(${cv.rgb[0]},${cv.rgb[1]},${cv.rgb[2]},${cv.a})`;
        const by = h * cv.base;
        for (let i = 0; i <= segs; i++) {
          const nx = i / segs;
          const px = nx * w;
          const taper = Math.sin(nx * Math.PI);
          let py = by + wave(nx * 5.0, t * 0.45 + cv.phase) * (cv.amp * taper);
          if (!reduced && mouse.x > -500) {
            const dist = Math.hypot(px - mouse.x, py - mouse.y);
            if (dist < 180) {
              py += (1 - dist / 180) * 14 * Math.sin(dist * 0.05 - t * 2.0);
            }
          }
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.stroke();

        // Subtle calibrated sample tick dots along each curve
        ctx.fillStyle = `rgba(${cv.rgb[0]},${cv.rgb[1]},${cv.rgb[2]},${(cv.a * 1.9).toFixed(3)})`;
        for (let k = 1; k <= 5; k++) {
          const nx = k / 6;
          const px = nx * w;
          const py = by + wave(nx * 5.0, t * 0.45 + cv.phase) * (cv.amp * Math.sin(nx * Math.PI));
          ctx.beginPath();
          ctx.arc(px, py, 2.1, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      if (!reduced && mouse.x > 0 && mouse.x < w && mouse.y > 0 && mouse.y < h) {
        ctx.strokeStyle = "rgba(79, 70, 229, 0.16)";
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 4]);
        ctx.beginPath();
        ctx.moveTo(mouse.x, 0);
        ctx.lineTo(mouse.x, h);
        ctx.stroke();
        ctx.setLineDash([]);
      }

      if (!reduced) {
        t += 0.009;
        requestAnimationFrame(draw);
      }
    }

    draw();
  }

  document.addEventListener("DOMContentLoaded", () => {
    initCopyButtons();
    initTabs();
    initHeroCanvas();
    if (window.OCB_DATA) {
      initPareto(window.OCB_DATA);
      initCollapsibleTables(window.OCB_DATA);
    }
  });
})();
