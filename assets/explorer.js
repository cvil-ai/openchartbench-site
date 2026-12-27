/* OpenChartBench — Interactive 190-Chart Audit Explorer */
(function () {
  "use strict";

  const SYSTEMS = [
    { key: "deepchart", label: "DeepChart", short: "DC" },
    { key: "reducto", label: "Reducto (r-1 + Adv. Chart)", short: "Red" },
    { key: "llamaparse", label: "LlamaParse (Agentic Plus v2)", short: "LP" },
    { key: "extend", label: "Extend 2.5 (Perf + Adv. Chart)", short: "Ext" },
    { key: "pulse", label: "Pulse (Ultra-2 + /charts)", short: "Pls" }
  ];

  const RAW_IMG_BASE = "https://raw.githubusercontent.com/cvil-ai/chart-eval-harness/main/data/of190/images/";
  const GH_GT_BASE = "https://github.com/cvil-ai/chart-eval-harness/blob/main/data/of190/ground_truth/";

  function escHtml(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtPct(v, d) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    return Number(v).toFixed(d === undefined ? 2 : d) + "%";
  }

  function fmtDelta(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
    const n = Number(v);
    return (n > 0 ? "+" : "") + n.toFixed(2) + " pp";
  }

  function mean(arr) {
    return arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : 0;
  }

  async function initExplorer() {
    const root = document.getElementById("explorer-root");
    if (!root) return;

    const dataUrl = root.getAttribute("data-json-url") || "../data/per_chart_190.json";
    let dataset;
    try {
      const resp = await fetch(dataUrl);
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      dataset = await resp.json();
    } catch (err) {
      root.innerHTML = `<div class="callout callout-crimson">Failed to load per-chart benchmark JSON (${escHtml(err.message)}). Serve the site over HTTP(S).</div>`;
      return;
    }

    const charts = dataset.charts || [];
    let activeChip = "all";
    let activeFamily = "all";
    let searchTerm = "";
    let sortMode = "dc_loss_desc";
    let viewMode = "table";
    let filteredCharts = charts.slice();
    let modalIdx = -1;

    const familySelect = document.getElementById("exp-family");
    if (familySelect) {
      const famCounts = {};
      charts.forEach((c) => { famCounts[c.family] = (famCounts[c.family] || 0) + 1; });
      Object.keys(famCounts).sort().forEach((fam) => {
        const opt = document.createElement("option");
        opt.value = fam;
        opt.textContent = `${fam} (${famCounts[fam]})`;
        familySelect.appendChild(opt);
      });
    }

    const chipPredicates = {
      all: () => true,
      dc_loses: (c) => c.dc_loss_pp > 0.5,
      dc_loses_strict: (c) => c.dc_loss_pp > 0.0,
      reducto_wins: (c) => (c.scores.reducto.ci - c.scores.deepchart.ci) > 0.5,
      llamaparse_wins: (c) => (c.scores.llamaparse.ci - c.scores.deepchart.ci) > 0.5,
      extend_wins: (c) => (c.scores.extend.ci - c.scores.deepchart.ci) > 0.5,
      pulse_wins: (c) => (c.scores.pulse.ci - c.scores.deepchart.ci) > 0.5,
      log_axis: (c) => c.tags.log_x || c.tags.log_y,
      calendar: (c) => c.tags.calendar,
      dual_y: (c) => c.tags.dual_y,
      multi3: (c) => c.series_count >= 3,
      series12: (c) => c.series_count <= 2
    };

    document.querySelectorAll("[data-exp-chip]").forEach((btn) => {
      const k = btn.getAttribute("data-exp-chip");
      const pred = chipPredicates[k];
      if (pred) {
        const cntSpan = btn.querySelector(".chip-n");
        if (cntSpan) cntSpan.textContent = ` (${charts.filter(pred).length})`;
      }
      btn.addEventListener("click", () => {
        activeChip = k;
        document.querySelectorAll("[data-exp-chip]").forEach((b) => b.classList.toggle("active", b === btn));
        updateUrlParam("filter", k === "all" ? null : k);
        render();
      });
    });

    function updateUrlParam(key, val) {
      if (!history.replaceState) return;
      const url = new URL(window.location.href);
      if (val === null || val === "") url.searchParams.delete(key);
      else url.searchParams.set(key, val);
      history.replaceState(null, "", url.toString());
    }

    function applyFiltersAndSort() {
      const pred = chipPredicates[activeChip] || chipPredicates.all;
      const q = searchTerm.trim().toLowerCase();

      filteredCharts = charts.filter((c) => {
        if (!pred(c)) return false;
        if (activeFamily !== "all" && c.family !== activeFamily) return false;
        if (q) {
          const hay = (c.chart_id + " " + c.family + " " + (c.x_label || "") + " " + (c.y_label || "")).toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      filteredCharts.sort((a, b) => {
        switch (sortMode) {
          case "dc_loss_desc":
            return (b.dc_loss_pp - a.dc_loss_pp) || (a.scores.deepchart.ci - b.scores.deepchart.ci);
          case "dc_ci_asc":
            return a.scores.deepchart.ci - b.scores.deepchart.ci;
          case "dc_f1_asc":
            return a.scores.deepchart.f1 - b.scores.deepchart.f1;
          case "series_desc":
            return (b.series_count - a.series_count) || a.chart_id.localeCompare(b.chart_id);
          case "id_asc":
          default:
            return a.chart_id.localeCompare(b.chart_id);
        }
      });
    }

    function renderLiveSummary() {
      const summaryEl = document.getElementById("exp-live-summary");
      const countEl = document.getElementById("exp-count");
      if (countEl) countEl.textContent = `Showing ${filteredCharts.length} of ${charts.length} charts`;
      if (!summaryEl) return;
      if (!filteredCharts.length) { summaryEl.innerHTML = ""; return; }
      summaryEl.innerHTML = SYSTEMS.map((sys) => {
        const ciAvg = mean(filteredCharts.map((c) => c.scores[sys.key].ci));
        const f1Avg = mean(filteredCharts.map((c) => c.scores[sys.key].f1));
        return `<div class="live-sys-card ${sys.key === "deepchart" ? "is-dc" : ""}">
          <div class="live-sys-name">${escHtml(sys.label)}</div>
          <div class="live-sys-nums">
            <span class="live-sys-ci">${fmtPct(ciAvg)}</span>
            <span class="live-sys-f1">F1@5 ${fmtPct(f1Avg, 1)}</span>
          </div>
        </div>`;
      }).join("");
    }

    function tagBadges(c) {
      const out = [`<span class="badge">${c.series_count}s</span>`];
      if (c.tags.log_x) out.push(`<span class="badge badge-indigo">log-X</span>`);
      if (c.tags.log_y) out.push(`<span class="badge badge-indigo">log-Y</span>`);
      if (c.tags.calendar) out.push(`<span class="badge badge-amber">cal</span>`);
      if (c.tags.dual_y) out.push(`<span class="badge badge-crimson">dual-Y</span>`);
      return out.join(" ");
    }

    function renderTable() {
      const host = document.getElementById("exp-results");
      if (!filteredCharts.length) {
        host.innerHTML = `<div class="callout">No charts match this filter.</div>`;
        return;
      }
      const rowsHtml = filteredCharts.map((c, idx) => {
        const isLoss = c.dc_loss_pp > 0.5;
        const dc = c.scores.deepchart;
        const red = c.scores.reducto;
        const lp = c.scores.llamaparse;
        const ext = c.scores.extend;
        const pls = c.scores.pulse;
        const winBadge = isLoss
          ? `<span class="badge badge-crimson">${escHtml(c.best_comp)} ${fmtDelta(c.dc_loss_pp)}</span>`
          : `<span class="badge badge-emerald">DeepChart +${(-c.dc_loss_pp).toFixed(1)} pp</span>`;

        return `<tr class="${isLoss ? "row-loss" : ""}" data-open-idx="${idx}" style="cursor:pointer;">
          <td>
            <div style="font-family:var(--font-mono);font-size:12px;font-weight:600;">${escHtml(c.chart_id)}</div>
            <div style="margin-top:3px;display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              <span style="font-size:11.4px;color:var(--ink-muted);margin-right:4px;">${escHtml(c.family)}</span>
              ${tagBadges(c)}
            </div>
          </td>
          <td class="num"><strong class="${dc.ci >= 95 ? "val-best" : dc.ci < 75 ? "val-bad" : ""}">${fmtPct(dc.ci)}</strong><span class="sys-sub">F1@5 ${fmtPct(dc.f1, 1)}</span></td>
          <td class="num"><strong class="${red.ci > dc.ci + 0.5 ? "val-bad" : ""}">${fmtPct(red.ci)}</strong><span class="sys-sub">F1@5 ${fmtPct(red.f1, 1)}</span></td>
          <td class="num"><strong class="${lp.ci > dc.ci + 0.5 ? "val-bad" : ""}">${fmtPct(lp.ci)}</strong><span class="sys-sub">F1@5 ${fmtPct(lp.f1, 1)}</span></td>
          <td class="num"><strong class="${ext.ci > dc.ci + 0.5 ? "val-bad" : ""}">${fmtPct(ext.ci)}</strong><span class="sys-sub">F1@5 ${fmtPct(ext.f1, 1)}</span></td>
          <td class="num"><strong class="${pls.ci > dc.ci + 0.5 ? "val-bad" : ""}">${fmtPct(pls.ci)}</strong><span class="sys-sub">F1@5 ${fmtPct(pls.f1, 1)}</span></td>
          <td>${winBadge}</td>
        </tr>`;
      }).join("");

      host.innerHTML = `<div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>Chart ID &amp; Properties</th>
              <th class="num">DeepChart</th>
              <th class="num">Reducto Adv.</th>
              <th class="num">LlamaParse v2</th>
              <th class="num">Extend 2.5</th>
              <th class="num">Pulse Ultra-2</th>
              <th>Margin</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>`;

      host.querySelectorAll("tr[data-open-idx]").forEach((tr) => {
        tr.addEventListener("click", () => openModal(Number(tr.getAttribute("data-open-idx"))));
      });
    }

    function renderGrid() {
      const host = document.getElementById("exp-results");
      if (!filteredCharts.length) {
        host.innerHTML = `<div class="callout">No charts match this filter.</div>`;
        return;
      }
      const cardsHtml = filteredCharts.map((c, idx) => {
        const isLoss = c.dc_loss_pp > 0.5;
        const imgUrl = RAW_IMG_BASE + encodeURIComponent(c.chart_id) + ".png";
        const scoreCells = SYSTEMS.map((sys) => `<div class="mini-score"><span>${sys.short}</span><strong>${c.scores[sys.key].ci.toFixed(0)}%</strong></div>`).join("");
        return `<article class="chart-card ${isLoss ? "card-loss" : ""}" data-open-idx="${idx}">
          <div class="chart-thumb-wrap"><img src="${imgUrl}" alt="${escHtml(c.chart_id)}" loading="lazy" /></div>
          <div class="chart-card-body">
            <div class="chart-card-id">${escHtml(c.chart_id)}</div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center;">
              <span style="font-size:11.2px;color:var(--ink-muted);">${escHtml(c.family)}</span>
              ${tagBadges(c)}
            </div>
            <div class="chart-card-scores">${scoreCells}</div>
          </div>
        </article>`;
      }).join("");
      host.innerHTML = `<div class="explorer-grid">${cardsHtml}</div>`;
      host.querySelectorAll("[data-open-idx]").forEach((card) => {
        card.addEventListener("click", () => openModal(Number(card.getAttribute("data-open-idx"))));
      });
    }

    function render() {
      applyFiltersAndSort();
      renderLiveSummary();
      if (viewMode === "grid") renderGrid();
      else renderTable();
    }

    const backdrop = document.getElementById("chart-modal-backdrop");
    const modalTitle = document.getElementById("modal-chart-id");
    const modalBody = document.getElementById("modal-body");
    const modalPos = document.getElementById("modal-pos");

    function openModal(idx) {
      if (idx < 0 || idx >= filteredCharts.length) return;
      modalIdx = idx;
      const c = filteredCharts[idx];
      const imgUrl = RAW_IMG_BASE + encodeURIComponent(c.chart_id) + ".png";
      const gtUrl = GH_GT_BASE + encodeURIComponent(c.chart_id) + ".json";
      const dcCi = c.scores.deepchart.ci;

      if (modalTitle) modalTitle.textContent = c.chart_id;
      if (modalPos) modalPos.textContent = `${idx + 1} / ${filteredCharts.length}`;

      const rows = SYSTEMS.map((sys) => {
        const s = c.scores[sys.key];
        const delta = sys.key === "deepchart" ? null : s.ci - dcCi;
        const deltaHtml = delta === null
          ? `<span style="color:var(--ink-muted)">Baseline</span>`
          : `<span class="${delta > 0.5 ? "val-bad" : delta < -0.5 ? "val-best" : ""}">${fmtDelta(delta)}</span>`;
        return `<tr class="${sys.key === "deepchart" ? "row-highlight" : (delta !== null && delta > 0.5 ? "row-loss" : "")}">
          <td><span class="sys-name">${escHtml(sys.label)}</span></td>
          <td class="num"><strong>${fmtPct(s.ci)}</strong></td>
          <td class="num">${fmtPct(s.f1)}</td>
          <td class="num">${fmtPct(s.nmae, 2)}</td>
          <td class="num">${deltaHtml}</td>
        </tr>`;
      }).join("");

      const barsHtml = SYSTEMS.map((sys) => {
        const s = c.scores[sys.key];
        return `<div style="margin-bottom:9px;">
          <div style="display:flex;justify-content:space-between;font-size:11.8px;margin-bottom:3px;">
            <span style="font-weight:600;">${escHtml(sys.label)}</span>
            <span class="mono">CI ${fmtPct(s.ci)} · F1@5 ${fmtPct(s.f1)}</span>
          </div>
          <div class="bar-track" style="margin-bottom:3px;"><div class="bar-fill ci" style="width:${Math.max(1, s.ci)}%"></div></div>
          <div class="bar-track"><div class="bar-fill ${s.f1 >= 90 ? "f1-hi" : s.f1 >= 65 ? "f1-mid" : "f1-lo"}" style="width:${Math.max(1, s.f1)}%"></div></div>
        </div>`;
      }).join("");

      modalBody.innerHTML = `
        <div class="modal-img-box">
          <img src="${imgUrl}" alt="${escHtml(c.chart_id)}" />
          <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;">
            <a class="btn btn-sm" href="${imgUrl}" target="_blank" rel="noopener">Open Native PNG ↗</a>
            <a class="btn btn-sm" href="${gtUrl}" target="_blank" rel="noopener">Ground-Truth JSON ↗</a>
          </div>
          <div style="width:100%;font-size:12px;color:var(--ink-secondary);border-top:1px solid var(--border);padding-top:10px;display:grid;grid-template-columns:1fr 1fr;gap:5px 12px;">
            <div><strong>Family:</strong> ${escHtml(c.family)}</div>
            <div><strong>Series:</strong> ${c.series_count}</div>
            <div><strong>X Axis:</strong> ${escHtml(c.x_scale)}${c.tags.calendar ? " (" + escHtml(c.x_time_format) + ")" : ""}</div>
            <div><strong>Y Axis:</strong> ${escHtml(c.y_scale)}${c.tags.dual_y ? " + dual Y2" : ""}</div>
          </div>
        </div>
        <div>
          <div style="font-size:11.6px;font-weight:650;text-transform:uppercase;letter-spacing:0.04em;color:var(--ink-muted);margin-bottom:8px;">
            ChartInfo 6b (gray) vs Tight F1@5 (colored)
          </div>
          ${barsHtml}
          <div class="table-wrap" style="margin-top:12px;">
            <table class="data-table" style="font-size:12.4px;">
              <thead>
                <tr><th>System</th><th class="num">CI 6b</th><th class="num">F1@5</th><th class="num">NMAE</th><th class="num">vs DC</th></tr>
              </thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        </div>
      `;

      backdrop.classList.add("open");
      updateUrlParam("chart", c.chart_id);
    }

    function closeModal() {
      if (backdrop) backdrop.classList.remove("open");
      modalIdx = -1;
      updateUrlParam("chart", null);
    }

    const closeBtn = document.getElementById("modal-close");
    const prevBtn = document.getElementById("modal-prev");
    const nextBtn = document.getElementById("modal-next");
    if (closeBtn) closeBtn.addEventListener("click", closeModal);
    if (prevBtn) prevBtn.addEventListener("click", () => { if (modalIdx > 0) openModal(modalIdx - 1); });
    if (nextBtn) nextBtn.addEventListener("click", () => { if (modalIdx >= 0 && modalIdx < filteredCharts.length - 1) openModal(modalIdx + 1); });
    if (backdrop) backdrop.addEventListener("click", (ev) => { if (ev.target === backdrop) closeModal(); });
    document.addEventListener("keydown", (ev) => {
      if (!backdrop || !backdrop.classList.contains("open")) return;
      if (ev.key === "Escape") closeModal();
      else if (ev.key === "ArrowLeft" && modalIdx > 0) openModal(modalIdx - 1);
      else if (ev.key === "ArrowRight" && modalIdx < filteredCharts.length - 1) openModal(modalIdx + 1);
    });

    const searchInput = document.getElementById("exp-search");
    const sortSelect = document.getElementById("exp-sort");
    if (searchInput) searchInput.addEventListener("input", () => { searchTerm = searchInput.value; render(); });
    if (familySelect) familySelect.addEventListener("change", () => { activeFamily = familySelect.value; render(); });
    if (sortSelect) sortSelect.addEventListener("change", () => { sortMode = sortSelect.value; render(); });
    document.querySelectorAll("[data-exp-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        viewMode = btn.getAttribute("data-exp-view");
        document.querySelectorAll("[data-exp-view]").forEach((b) => b.classList.toggle("active", b === btn));
        render();
      });
    });

    const params = new URLSearchParams(window.location.search);
    const initFilter = params.get("filter");
    if (initFilter && chipPredicates[initFilter]) {
      activeChip = initFilter;
      document.querySelectorAll("[data-exp-chip]").forEach((b) => {
        b.classList.toggle("active", b.getAttribute("data-exp-chip") === initFilter);
      });
    }

    render();

    const initChart = params.get("chart");
    if (initChart) {
      const idx = filteredCharts.findIndex((c) => c.chart_id === initChart);
      if (idx >= 0) openModal(idx);
    }
  }

  document.addEventListener("DOMContentLoaded", initExplorer);
})();
