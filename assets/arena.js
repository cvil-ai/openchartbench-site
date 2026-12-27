/* OpenChartBench — 20-Chart Free Batch Tester & Multi-Provider Blind Arena */
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const EXTRACT_API_URL = "https://api.cvil.ai/v1/extract";
  const DAILY_FREE_LIMIT = 20;
  const RAW_IMG_BASE = "https://raw.githubusercontent.com/cvil-ai/chart-eval-harness/main/data/of190/images/";

  const SERIES_COLORS = [
    "#059669", "#4f46e5", "#d97706", "#e11d48", "#0891b2", "#7c3aed", "#65a30d", "#0f172a"
  ];

  const PROVIDER_LABELS = {
    deepchart: "DeepChart",
    reducto: "Reducto (r-1 + Adv. Chart)",
    llamaparse: "LlamaParse (Agentic Plus v2)",
    extend: "Extend 2.5 (Perf + Adv. Chart)",
    pulse: "Pulse (Ultra-2 + /charts)"
  };

  const SAMPLE_UPLOAD_IDS = [
    "style--ai-serving-03--r001--b",
    "style--econ-yields-03--r001--a",
    "style--bio-growth-03--r006--b"
  ];

  function escHtml(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sanitizeFilename(name) {
    const cleaned = String(name || "download")
      .replace(/[^A-Za-z0-9._-]/g, "_")
      .replace(/^\.+/, "");
    return cleaned || "download";
  }

  function csvSafeCell(value) {
    if (typeof value === "number" && Number.isFinite(value)) return String(value);
    const s = String(value === null || value === undefined ? "" : value);
    const isNumeric = /^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(s);
    const safe = /^[=+\-@\t\r]/.test(s) && !isNumeric ? "'" + s : s;
    return `"${safe.replace(/"/g, '""')}"`;
  }

  function svgEl(tag, attrs, text) {
    const n = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    }
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function todayKey() {
    const d = new Date();
    const y = d.getUTCFullYear();
    const m = String(d.getUTCMonth() + 1).padStart(2, "0");
    const day = String(d.getUTCDate()).padStart(2, "0");
    return `ocb_daily_quota_${y}-${m}-${day}`;
  }

  function getUsedToday() {
    try {
      return Math.max(0, parseInt(localStorage.getItem(todayKey()) || "0", 10) || 0);
    } catch (_) {
      return 0;
    }
  }

  function setUsedToday(n) {
    try {
      localStorage.setItem(todayKey(), String(Math.max(0, Math.min(DAILY_FREE_LIMIT, n))));
    } catch (_) { /* ignore storage restrictions */ }
  }

  function parseXValue(raw) {
    if (typeof raw === "number" && Number.isFinite(raw)) return { num: raw, isDate: false, raw };
    if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (!trimmed) return null;
      const asNum = Number(trimmed);
      if (Number.isFinite(asNum)) return { num: asNum, isDate: false, raw: asNum };
      const parsedDate = Date.parse(trimmed);
      if (Number.isFinite(parsedDate)) return { num: parsedDate / 1000, isDate: true, raw: trimmed };
    }
    return null;
  }

  /* Normalize live API responses, harness JSON, or pasted CSV into [{label, points:[{x, y, rawX, isDate}]}] */
  function parseFlexibleSeries(input) {
    let data = input;
    if (typeof input === "string") {
      const trimmed = input.trim();
      if (!trimmed) return [];
      if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
        data = JSON.parse(trimmed);
      } else {
        return parseCsvText(trimmed);
      }
    }
    if (!data) return [];

    const rawSeries = Array.isArray(data)
      ? data
      : (Array.isArray(data.series) ? data.series : (Array.isArray(data.curves) ? data.curves : []));

    const out = [];
    rawSeries.forEach((s, idx) => {
      if (!s || typeof s !== "object") return;
      const label = String(s.label || s.name || `Series ${idx + 1}`);
      let rawPts = [];
      if (Array.isArray(s.points)) {
        rawPts = s.points;
      } else if (Array.isArray(s.segments)) {
        s.segments.forEach((seg) => {
          if (Array.isArray(seg)) rawPts = rawPts.concat(seg);
        });
      } else if (Array.isArray(s.data)) {
        rawPts = s.data;
      }

      const pts = [];
      rawPts.forEach((pt) => {
        let rx, ry;
        if (Array.isArray(pt) && pt.length >= 2) {
          rx = pt[0]; ry = pt[1];
        } else if (pt && typeof pt === "object") {
          rx = pt.x !== undefined ? pt.x : pt[0];
          ry = pt.y !== undefined ? pt.y : pt[1];
        }
        const px = parseXValue(rx);
        const py = Number(ry);
        if (px && Number.isFinite(py)) {
          pts.push({ x: px.num, y: py, rawX: px.raw, isDate: px.isDate });
        }
      });
      if (pts.length) {
        out.push({ label, points: pts, rawPoints: s.raw_points || pts.length });
      }
    });
    return out;
  }

  function parseCsvText(text) {
    const lines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    if (lines.length < 2) return [];
    const sep = lines[0].includes("\t") ? "\t" : ",";
    const header = lines[0].split(sep).map((h) => h.trim().replace(/^"|"$/g, ""));
    const cols = header.length;
    if (cols < 2) return [];

    // Detect tidy format (series, x, y) vs wide format (x, y1, y2, ...)
    const h0 = header[0].toLowerCase();
    if (cols >= 3 && (h0 === "series" || h0 === "label" || h0 === "curve" || h0 === "name")) {
      const byName = {};
      for (let i = 1; i < lines.length; i++) {
        const parts = lines[i].split(sep).map((c) => c.trim().replace(/^"|"$/g, ""));
        if (parts.length < 3) continue;
        const name = parts[0] || "Series 1";
        const px = parseXValue(parts[1]);
        const py = Number(parts[2]);
        if (px && Number.isFinite(py)) {
          if (!byName[name]) byName[name] = [];
          byName[name].push({ x: px.num, y: py, rawX: px.raw, isDate: px.isDate });
        }
      }
      return Object.entries(byName).map(([label, points]) => ({ label, points, rawPoints: points.length }));
    }

    // Wide CSV: col 0 is X, cols 1..k are series
    const series = [];
    for (let c = 1; c < cols; c++) {
      series.push({ label: header[c] || `Series ${c}`, points: [] });
    }
    for (let i = 1; i < lines.length; i++) {
      const parts = lines[i].split(sep).map((c) => c.trim().replace(/^"|"$/g, ""));
      const px = parseXValue(parts[0]);
      if (!px) continue;
      for (let c = 1; c < cols; c++) {
        const py = Number(parts[c]);
        if (Number.isFinite(py)) {
          series[c - 1].points.push({ x: px.num, y: py, rawX: px.raw, isDate: px.isDate });
        }
      }
    }
    return series
      .filter((s) => s.points.length > 0)
      .map((s) => ({ label: s.label, points: s.points, rawPoints: s.points.length }));
  }

  function seriesToCsv(seriesList) {
    const rows = ["series,x,y"];
    seriesList.forEach((s) => {
      const name = csvSafeCell(s.label);
      s.points.forEach((p) => {
        const xv = csvSafeCell(p.rawX !== undefined ? p.rawX : p.x);
        const yv = csvSafeCell(p.y);
        rows.push(`${name},${xv},${yv}`);
      });
    });
    return rows.join("\n") + "\n";
  }

  function triggerDownload(filename, content, mime) {
    const blob = new Blob([content], { type: mime || "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = sanitizeFilename(filename);
    document.body.appendChild(a);
    a.click();
    setTimeout(() => {
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    }, 100);
  }

  function fmtTick(v, isDate) {
    if (isDate) {
      const d = new Date(v * 1000);
      if (!Number.isNaN(d.getTime())) {
        return d.toISOString().slice(0, 10);
      }
    }
    const av = Math.abs(v);
    if (av === 0) return "0";
    if (av >= 1e5 || (av > 0 && av < 1e-3)) return v.toExponential(1);
    if (av >= 100) return v.toFixed(0);
    if (av >= 1) return v.toFixed(2).replace(/\.?0+$/, "");
    return v.toPrecision(3);
  }

  /* Interactive crisp SVG re-plot of extracted curves */
  function buildCurveSvg(seriesList, opts) {
    const W = 500;
    const H = 290;
    const pad = { top: 20, right: 20, bottom: 38, left: 56 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "replot-svg" });
    svg.appendChild(svgEl("rect", {
      x: pad.left, y: pad.top, width: plotW, height: plotH,
      fill: "#fafbfc", stroke: "#e2e8f0"
    }));

    const allPts = [];
    seriesList.forEach((s) => s.points.forEach((p) => allPts.push(p)));

    if (!allPts.length) {
      svg.appendChild(svgEl("text", {
        x: pad.left + plotW / 2,
        y: pad.top + plotH / 2,
        "text-anchor": "middle",
        fill: "#be123c",
        "font-size": 13,
        "font-weight": 600
      }, "No extractable curve coordinates returned"));
      return svg;
    }

    const wantLogX = opts && opts.xScale === "log" && allPts.every((p) => p.x > 0);
    const wantLogY = opts && opts.yScale === "log" && allPts.every((p) => p.y > 0);
    const isDate = allPts.some((p) => p.isDate) || (allPts[0].x > 1e8 && allPts[0].x < 2e10);

    const tx = (v) => (wantLogX ? Math.log10(v) : v);
    const ty = (v) => (wantLogY ? Math.log10(v) : v);

    let xMin = Math.min(...allPts.map((p) => tx(p.x)));
    let xMax = Math.max(...allPts.map((p) => tx(p.x)));
    let yMin = Math.min(...allPts.map((p) => ty(p.y)));
    let yMax = Math.max(...allPts.map((p) => ty(p.y)));

    if (Math.abs(xMax - xMin) < 1e-12) { xMin -= 1; xMax += 1; }
    if (Math.abs(yMax - yMin) < 1e-12) { yMin -= 1; yMax += 1; }
    const yPad = (yMax - yMin) * 0.06;
    yMin -= yPad;
    yMax += yPad;

    const sx = (v) => pad.left + ((tx(v) - xMin) / (xMax - xMin)) * plotW;
    const sy = (v) => pad.top + ((yMax - ty(v)) / (yMax - yMin)) * plotH;

    // Grid & ticks
    for (let i = 0; i <= 4; i++) {
      const frac = i / 4;
      const yv = yMin + frac * (yMax - yMin);
      const yy = pad.top + (1 - frac) * plotH;
      svg.appendChild(svgEl("line", {
        x1: pad.left, x2: pad.left + plotW, y1: yy, y2: yy,
        stroke: "#e2e8f0", "stroke-dasharray": "3,3"
      }));
      const dispY = wantLogY ? Math.pow(10, yv) : yv;
      svg.appendChild(svgEl("text", {
        x: pad.left - 7, y: yy + 3.5, "text-anchor": "end",
        fill: "#64748b", "font-size": 10, "font-family": "var(--font-mono)"
      }, fmtTick(dispY, false)));

      const xv = xMin + frac * (xMax - xMin);
      const xx = pad.left + frac * plotW;
      svg.appendChild(svgEl("line", {
        x1: xx, x2: xx, y1: pad.top, y2: pad.top + plotH,
        stroke: "#e2e8f0", "stroke-dasharray": "3,3"
      }));
      const dispX = wantLogX ? Math.pow(10, xv) : xv;
      svg.appendChild(svgEl("text", {
        x: xx, y: pad.top + plotH + 16, "text-anchor": "middle",
        fill: "#64748b", "font-size": 10, "font-family": "var(--font-mono)"
      }, fmtTick(dispX, isDate && !wantLogX)));
    }

    // Curves
    seriesList.forEach((s, idx) => {
      const color = SERIES_COLORS[idx % SERIES_COLORS.length];
      const sorted = s.points.slice().sort((a, b) => a.x - b.x);
      if (sorted.length >= 2) {
        const d = sorted.map((p, i) => `${i === 0 ? "M" : "L"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(" ");
        svg.appendChild(svgEl("path", {
          d, fill: "none", stroke: color, "stroke-width": 2.1, "stroke-linejoin": "round", "stroke-linecap": "round"
        }));
      }
      // Show explicit point markers on sparse extractions (<= 28 pts) so granularity is visually obvious
      if (sorted.length <= 28) {
        sorted.forEach((p) => {
          svg.appendChild(svgEl("circle", {
            cx: sx(p.x).toFixed(1), cy: sy(p.y).toFixed(1), r: 3,
            fill: color, stroke: "#ffffff", "stroke-width": 1
          }));
        });
      }
    });

    if (wantLogX || wantLogY) {
      const tag = [wantLogX ? "log-X" : "", wantLogY ? "log-Y" : ""].filter(Boolean).join(" · ");
      svg.appendChild(svgEl("text", {
        x: pad.left + plotW - 6, y: pad.top + 14, "text-anchor": "end",
        fill: "#4f46e5", "font-size": 10, "font-family": "var(--font-mono)", "font-weight": 600
      }, tag));
    }

    return svg;
  }

  /* =========================================================================
     PART 1: Custom 20-Chart Free Uploader & Live Extraction
     ========================================================================= */
  function initUploader() {
    const dropzone = document.getElementById("upload-dropzone");
    const fileInput = document.getElementById("upload-file-input");
    const btnRun = document.getElementById("btn-run-batch");
    const btnSamples = document.getElementById("btn-load-samples");
    const btnClear = document.getElementById("btn-clear-queue");
    const queueHost = document.getElementById("upload-queue");
    const quotaText = document.getElementById("quota-text");
    const quotaFill = document.getElementById("quota-fill");
    const uploadBanner = document.getElementById("upload-winner-summary");
    if (!dropzone || !fileInput || !queueHost) return;

    const queue = [];
    let isRunning = false;
    let nextId = 1;

    function renderQuota() {
      const used = getUsedToday();
      const rem = Math.max(0, DAILY_FREE_LIMIT - used);
      if (quotaText) {
        quotaText.innerHTML = `<strong>${used} / ${DAILY_FREE_LIMIT}</strong> free charts used today · <span>${rem} remaining (no login required)</span>`;
      }
      if (quotaFill) {
        quotaFill.style.width = `${Math.min(100, (used / DAILY_FREE_LIMIT) * 100)}%`;
        quotaFill.classList.remove("near-cap", "at-cap");
        if (used >= DAILY_FREE_LIMIT) quotaFill.classList.add("at-cap");
        else if (used >= 15) quotaFill.classList.add("near-cap");
      }
      if (btnRun) {
        const pending = queue.filter((q) => q.status === "queued" || q.status === "error").length;
        btnRun.disabled = isRunning || pending === 0;
        btnRun.textContent = isRunning ? "Extracting…" : `Run Batch (${pending} queued)`;
      }
    }

    function renderUploadWinnerBanner() {
      if (!uploadBanner) return;
      const voted = queue.filter((q) => q.vote);
      if (!voted.length) {
        uploadBanner.style.display = "none";
        return;
      }
      uploadBanner.style.display = "flex";
      const counts = { a: 0, b: 0, tie: 0, miss: 0 };
      const bLabels = new Set();
      voted.forEach((q) => {
        counts[q.vote] = (counts[q.vote] || 0) + 1;
        if (q.compLabel) bLabels.add(q.compLabel);
      });
      const bName = bLabels.size === 1 ? Array.from(bLabels)[0] : "Solution B";
      const total = voted.length;
      let winnerStr = "Tie";
      if (counts.a > counts.b) winnerStr = "DeepChart";
      else if (counts.b > counts.a) winnerStr = bName;

      const textEl = uploadBanner.querySelector(".winner-summary-text");
      if (textEl) {
        textEl.innerHTML = `
          <div>Across <strong>${total}</strong> rated custom chart${total > 1 ? "s" : ""}:
          <strong>DeepChart</strong> won ${counts.a} (${((counts.a / total) * 100).toFixed(0)}%),
          <strong>${escHtml(bName)}</strong> won ${counts.b} (${((counts.b / total) * 100).toFixed(0)}%),
          ${counts.tie} tie${counts.tie === 1 ? "" : "s"}, ${counts.miss} both missed.
          &nbsp;→&nbsp; Your perceived winner: <strong>${escHtml(winnerStr)}</strong></div>
        `;
      }
    }

    function addFiles(fileList) {
      const incoming = Array.from(fileList || []).filter((f) => /^image\/(png|jpeg|webp)$/i.test(f.type) || /\.(png|jpe?g|webp)$/i.test(f.name));
      const slotsLeft = DAILY_FREE_LIMIT - queue.length;
      if (slotsLeft <= 0) {
        alert(`Maximum ${DAILY_FREE_LIMIT} charts per batch.`);
        return;
      }
      incoming.slice(0, slotsLeft).forEach((file) => {
        const previewUrl = URL.createObjectURL(file);
        queue.push({
          id: nextId++,
          file,
          name: file.name,
          sizeKb: Math.round(file.size / 1024),
          previewUrl,
          status: "queued",
          errorMsg: "",
          latencyS: null,
          series: [],
          rawJson: null,
          expanded: false,
          showCompare: false,
          compLabel: "Competitor",
          compSeries: null,
          compRawText: "",
          vote: null
        });
      });
      renderQueue();
      renderQuota();
    }

    function renderQueue() {
      if (!queue.length) {
        queueHost.innerHTML = "";
        renderUploadWinnerBanner();
        return;
      }
      queueHost.innerHTML = "";
      queue.forEach((item) => {
        const wrap = document.createElement("div");
        wrap.className = "queue-item";

        let badgeHtml = `<span class="badge">Queued</span>`;
        if (item.status === "running") badgeHtml = `<span class="badge badge-indigo">Extracting…</span>`;
        else if (item.status === "done") {
          const pts = item.series.reduce((acc, s) => acc + s.points.length, 0);
          badgeHtml = `<span class="badge badge-emerald">Done · ${item.latencyS.toFixed(2)} s · ${item.series.length} series (${pts} pts)</span>`;
        } else if (item.status === "rate_limited") {
          badgeHtml = `<span class="badge badge-amber">Daily cap reached (429)</span>`;
        } else if (item.status === "error") {
          badgeHtml = `<span class="badge badge-crimson">Error</span>`;
        }

        const row = document.createElement("div");
        row.className = "queue-row";
        row.innerHTML = `
          <img class="queue-thumb" src="${item.previewUrl}" alt="${escHtml(item.name)}" />
          <div class="queue-meta">
            <div class="queue-name">${escHtml(item.name)}</div>
            <div style="font-size:11.8px;color:var(--ink-muted);">${item.sizeKb} KB ${item.errorMsg ? "· " + escHtml(item.errorMsg) : ""}</div>
          </div>
          <div>${badgeHtml}</div>
          <div style="display:flex;gap:6px;">
            ${item.status === "done" ? `<button class="btn btn-sm" data-act="toggle">${item.expanded ? "Hide Plot" : "Inspect & Verify"}</button>` : ""}
            <button class="btn btn-sm" data-act="remove" title="Remove">✕</button>
          </div>
        `;
        row.querySelector('[data-act="remove"]').addEventListener("click", () => {
          const idx = queue.indexOf(item);
          if (idx >= 0) {
            URL.revokeObjectURL(item.previewUrl);
            queue.splice(idx, 1);
            renderQueue();
            renderQuota();
          }
        });
        const toggleBtn = row.querySelector('[data-act="toggle"]');
        if (toggleBtn) {
          toggleBtn.addEventListener("click", () => {
            item.expanded = !item.expanded;
            renderQueue();
          });
        }
        wrap.appendChild(row);

        if (item.status === "done" && item.expanded) {
          const detail = document.createElement("div");
          detail.className = "queue-detail";

          const grid = document.createElement("div");
          grid.className = "verify-grid";

          // Left pane: Original PNG
          const leftPane = document.createElement("div");
          leftPane.className = "verify-pane";
          leftPane.innerHTML = `<div class="verify-pane-head"><span>Original Uploaded Chart</span><span class="mono">${escHtml(item.name)}</span></div>
            <img src="${item.previewUrl}" alt="${escHtml(item.name)}" />`;
          grid.appendChild(leftPane);

          // Right pane: DeepChart extracted SVG re-plot
          const rightPane = document.createElement("div");
          rightPane.className = "verify-pane";
          const totalPts = item.series.reduce((a, s) => a + s.points.length, 0);
          rightPane.innerHTML = `<div class="verify-pane-head">
            <span>DeepChart Extraction (${item.series.length} series · ${totalPts} pts · ${item.latencyS.toFixed(2)} s)</span>
            <span style="display:flex;gap:6px;">
              <button class="btn btn-sm" data-dl="csv">CSV</button>
              <button class="btn btn-sm" data-dl="json">JSON</button>
            </span>
          </div>`;
          rightPane.appendChild(buildCurveSvg(item.series, {}));
          rightPane.querySelector('[data-dl="csv"]').addEventListener("click", () => {
            triggerDownload(item.name.replace(/\.[^.]+$/, "") + "_deepchart.csv", seriesToCsv(item.series), "text/csv;charset=utf-8");
          });
          rightPane.querySelector('[data-dl="json"]').addEventListener("click", () => {
            triggerDownload(item.name.replace(/\.[^.]+$/, "") + "_deepchart.json", JSON.stringify(item.rawJson, null, 2), "application/json");
          });
          grid.appendChild(rightPane);
          detail.appendChild(grid);

          // Optional Solution B comparison & voting drawer
          const cmpWrap = document.createElement("div");
          cmpWrap.style.marginTop = "14px";
          if (!item.showCompare && !item.compSeries) {
            const btnAdd = document.createElement("button");
            btnAdd.className = "btn btn-sm";
            btnAdd.textContent = "+ Compare Another Solution (Paste Competitor JSON / CSV)";
            btnAdd.addEventListener("click", () => { item.showCompare = true; renderQueue(); });
            cmpWrap.appendChild(btnAdd);
          } else {
            cmpWrap.innerHTML = `
              <div class="card" style="padding:14px;">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px;">
                  <strong>Compare Solution B (Reducto, LlamaParse, Extend, GPT, etc.)</strong>
                  <input type="text" class="select-input" data-comp-name value="${escHtml(item.compLabel)}" placeholder="Solution B name (e.g. Reducto)" style="width:200px;" />
                </div>
                <textarea class="text-area" data-comp-text placeholder="Paste CSV (x,series1,series2 or series,x,y) or JSON ({series:[{points:[{x,y}]}]}) output for this chart…">${escHtml(item.compRawText)}</textarea>
                <div style="display:flex;gap:8px;margin-top:8px;align-items:center;flex-wrap:wrap;">
                  <button class="btn btn-sm btn-indigo" data-comp-plot>Plot Solution B &amp; Enable Voting</button>
                  <span data-comp-err style="font-size:12px;color:var(--crimson);"></span>
                </div>
              </div>
            `;
            const nameIn = cmpWrap.querySelector("[data-comp-name]");
            const textIn = cmpWrap.querySelector("[data-comp-text]");
            const errSpan = cmpWrap.querySelector("[data-comp-err]");
            cmpWrap.querySelector("[data-comp-plot]").addEventListener("click", () => {
              item.compLabel = nameIn.value.trim() || "Solution B";
              item.compRawText = textIn.value;
              try {
                const parsed = parseFlexibleSeries(textIn.value);
                if (!parsed.length) {
                  errSpan.textContent = "Could not find numeric (x, y) series in pasted text.";
                  return;
                }
                item.compSeries = parsed;
                renderQueue();
              } catch (e) {
                errSpan.textContent = "Parse error: " + e.message;
              }
            });

            if (item.compSeries && item.compSeries.length) {
              const cmpPane = document.createElement("div");
              cmpPane.className = "verify-pane";
              cmpPane.style.marginTop = "12px";
              const cPts = item.compSeries.reduce((a, s) => a + s.points.length, 0);
              cmpPane.innerHTML = `<div class="verify-pane-head"><span>${escHtml(item.compLabel)} (${item.compSeries.length} series · ${cPts} pts)</span></div>`;
              cmpPane.appendChild(buildCurveSvg(item.compSeries, {}));

              const voteBar = document.createElement("div");
              voteBar.className = "arena-vote-bar";
              voteBar.style.marginTop = "12px";
              const opts = [
                { k: "a", lbl: "DeepChart Wins", cls: "vote-a" },
                { k: "b", lbl: `${item.compLabel} Wins`, cls: "vote-b" },
                { k: "tie", lbl: "Tie", cls: "" },
                { k: "miss", lbl: "Both Missed", cls: "" }
              ];
              opts.forEach((o) => {
                const b = document.createElement("button");
                b.className = `vote-btn ${o.cls} ${item.vote === o.k ? "selected" : ""}`;
                b.textContent = o.lbl;
                b.addEventListener("click", () => {
                  item.vote = o.k;
                  renderQueue();
                  renderUploadWinnerBanner();
                });
                voteBar.appendChild(b);
              });
              cmpPane.appendChild(voteBar);
              cmpWrap.appendChild(cmpPane);
            }
          }
          detail.appendChild(cmpWrap);
          wrap.appendChild(detail);
        }

        queueHost.appendChild(wrap);
      });
      renderUploadWinnerBanner();
    }

    async function extractOne(item) {
      if (getUsedToday() >= DAILY_FREE_LIMIT) {
        item.status = "rate_limited";
        item.errorMsg = "Local daily limit (20/20) reached.";
        return;
      }
      item.status = "running";
      item.errorMsg = "";
      renderQueue();

      const fd = new FormData();
      fd.append("file", item.file, item.name);
      fd.append("formats", "json");

      const t0 = performance.now();
      try {
        const resp = await fetch(EXTRACT_API_URL, { method: "POST", body: fd });
        const elapsed = (performance.now() - t0) / 1000;
        if (resp.status === 429) {
          setUsedToday(DAILY_FREE_LIMIT);
          item.status = "rate_limited";
          item.errorMsg = "Daily free keyless quota (20 charts/day) reached on API.";
          return;
        }
        if (!resp.ok) {
          item.status = "error";
          item.errorMsg = `HTTP ${resp.status} from extraction API.`;
          return;
        }
        const payload = await resp.json();
        item.rawJson = payload;
        item.series = parseFlexibleSeries(payload);
        item.latencyS = elapsed;
        item.status = "done";
        item.expanded = true;
        setUsedToday(getUsedToday() + 1);
      } catch (err) {
        item.status = "error";
        item.errorMsg = `Network/CORS error (${err.message}).`;
      }
    }

    async function runBatch() {
      const pending = queue.filter((q) => q.status === "queued" || q.status === "error");
      if (!pending.length || isRunning) return;
      isRunning = true;
      renderQuota();

      // Concurrency = 2 worker pool
      let cursor = 0;
      async function worker() {
        while (cursor < pending.length) {
          const item = pending[cursor++];
          await extractOne(item);
          renderQueue();
          renderQuota();
        }
      }
      await Promise.all([worker(), worker()]);

      isRunning = false;
      renderQueue();
      renderQuota();
    }

    dropzone.addEventListener("click", () => fileInput.click());
    dropzone.addEventListener("dragover", (e) => { e.preventDefault(); dropzone.classList.add("dragover"); });
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
    dropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      dropzone.classList.remove("dragover");
      if (e.dataTransfer && e.dataTransfer.files) addFiles(e.dataTransfer.files);
    });
    fileInput.addEventListener("change", () => {
      if (fileInput.files && fileInput.files.length) {
        addFiles(fileInput.files);
        fileInput.value = "";
      }
    });

    if (btnRun) btnRun.addEventListener("click", runBatch);
    if (btnClear) {
      btnClear.addEventListener("click", () => {
        queue.forEach((q) => URL.revokeObjectURL(q.previewUrl));
        queue.length = 0;
        renderQueue();
        renderQuota();
      });
    }
    if (btnSamples) {
      btnSamples.addEventListener("click", async () => {
        btnSamples.disabled = true;
        const orig = btnSamples.textContent;
        btnSamples.textContent = "Loading 3 samples…";
        try {
          const fetched = [];
          for (const cid of SAMPLE_UPLOAD_IDS) {
            const resp = await fetch(RAW_IMG_BASE + cid + ".png");
            if (!resp.ok) throw new Error("HTTP " + resp.status);
            const blob = await resp.blob();
            fetched.push(new File([blob], cid + ".png", { type: "image/png" }));
          }
          addFiles(fetched);
        } catch (err) {
          alert("Could not fetch sample PNGs from GitHub (" + err.message + "). You can drag-and-drop any local PNG/JPG chart instead.");
        } finally {
          btnSamples.disabled = false;
          btnSamples.textContent = orig;
        }
      });
    }

    const expUploadBtn = document.getElementById("btn-export-upload-report");
    if (expUploadBtn) {
      expUploadBtn.addEventListener("click", () => {
        const report = queue.map((q) => ({
          filename: q.name,
          status: q.status,
          latency_s: q.latencyS,
          deepchart_series: q.series.length,
          competitor_label: q.compSeries ? q.compLabel : null,
          vote: q.vote
        }));
        triggerDownload("openchartbench_custom_session.json", JSON.stringify(report, null, 2), "application/json");
      });
    }

    renderQuota();
  }

  /* =========================================================================
     PART 2: Blind Multi-Provider Head-to-Head Arena (12 real of190 battles)
     ========================================================================= */
  async function initArena() {
    const stage = document.getElementById("arena-stage");
    if (!stage) return;

    const dataUrl = stage.getAttribute("data-samples-url") || "../data/arena_samples.json";
    let dataset;
    try {
      const resp = await fetch(dataUrl);
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      dataset = await resp.json();
    } catch (err) {
      stage.innerHTML = `<div class="callout callout-crimson">Failed to load Arena sample battles (${escHtml(err.message)}).</div>`;
      return;
    }

    const charts = dataset.charts || [];
    let matchupMode = "dc_vs_reducto";
    let blindMode = true;
    let revealed = false;
    let battleIdx = 0;
    let battles = [];

    const matchupSelect = document.getElementById("arena-matchup");
    const blindToggle = document.getElementById("arena-blind-toggle");
    const summaryEl = document.getElementById("arena-winner-summary");

    function buildBattles() {
      const pairsMap = {
        dc_vs_reducto: [["deepchart", "reducto"]],
        dc_vs_llamaparse: [["deepchart", "llamaparse"]],
        dc_vs_extend: [["deepchart", "extend"]],
        dc_vs_pulse: [["deepchart", "pulse"]],
        reducto_vs_llamaparse: [["reducto", "llamaparse"]],
        random_all: [
          ["deepchart", "reducto"],
          ["deepchart", "llamaparse"],
          ["deepchart", "extend"],
          ["deepchart", "pulse"],
          ["reducto", "llamaparse"],
          ["reducto", "extend"]
        ]
      };
      const pool = pairsMap[matchupMode] || pairsMap.dc_vs_reducto;
      battles = charts.map((c, i) => {
        const basePair = pool[i % pool.length];
        const swap = Math.random() < 0.5;
        return {
          chart: c,
          leftKey: swap ? basePair[1] : basePair[0],
          rightKey: swap ? basePair[0] : basePair[1],
          vote: null // "left" | "right" | "tie" | "miss"
        };
      });
      battleIdx = 0;
      revealed = !blindMode;
      renderAll();
    }

    function computeTally() {
      const voted = battles.filter((b) => b.vote !== null);
      const wins = {};
      let ties = 0;
      let misses = 0;
      voted.forEach((b) => {
        if (b.vote === "left") wins[b.leftKey] = (wins[b.leftKey] || 0) + 1;
        else if (b.vote === "right") wins[b.rightKey] = (wins[b.rightKey] || 0) + 1;
        else if (b.vote === "tie") ties += 1;
        else if (b.vote === "miss") misses += 1;
      });
      const ranked = Object.entries(wins).sort((a, b) => b[1] - a[1]);
      return { total: voted.length, wins, ranked, ties, misses };
    }

    function renderSummary() {
      if (!summaryEl) return;
      const t = computeTally();
      const textDiv = summaryEl.querySelector(".winner-summary-text");
      const revealBtn = document.getElementById("btn-arena-reveal");

      if (t.total === 0) {
        textDiv.innerHTML = `
          <div><strong>Blind Head-to-Head Arena Ready</strong> (${battles.length} diverse scientific charts)</div>
          <div class="winner-summary-sub">Compare Solution A vs. Solution B against the original PNG and vote for which extraction looks more accurate. Reveal names anytime to see your perceived winner.</div>
        `;
      } else if (blindMode && !revealed) {
        textDiv.innerHTML = `
          <div>Rated <strong>${t.total} / ${battles.length}</strong> battles in Blind Mode</div>
          <div class="winner-summary-sub">Votes are being tracked anonymously. Click <strong>Reveal Names &amp; Scores</strong> whenever you want to see which solution won your session.</div>
        `;
      } else {
        const breakdown = t.ranked
          .map(([k, w]) => `<strong>${escHtml(PROVIDER_LABELS[k] || k)}</strong>: ${w} (${((w / t.total) * 100).toFixed(0)}%)`)
          .join(" · ");
        const leader = t.ranked.length
          ? (t.ranked.length > 1 && t.ranked[0][1] === t.ranked[1][1] ? "Tie" : (PROVIDER_LABELS[t.ranked[0][0]] || t.ranked[0][0]))
          : "No winner";
        textDiv.innerHTML = `
          <div>Across <strong>${t.total} / ${battles.length}</strong> rated charts → Your perceived winner: <strong>${escHtml(leader)}</strong></div>
          <div class="winner-summary-sub">${breakdown || "No wins cast"}${t.ties ? ` · Ties: ${t.ties}` : ""}${t.misses ? ` · Both missed: ${t.misses}` : ""}</div>
        `;
      }

      if (revealBtn) {
        revealBtn.textContent = revealed ? "Hide Names (Blind Mode)" : "Reveal Names & Scores";
      }
    }

    function renderBattle() {
      const b = battles[battleIdx];
      if (!b) return;
      const c = b.chart;
      const imgUrl = RAW_IMG_BASE + encodeURIComponent(c.chart_id) + ".png";

      const leftName = revealed ? (PROVIDER_LABELS[b.leftKey] || b.leftKey) : "Solution A (Hidden)";
      const rightName = revealed ? (PROVIDER_LABELS[b.rightKey] || b.rightKey) : "Solution B (Hidden)";
      const leftData = c.providers[b.leftKey] || { series: [], score: {} };
      const rightData = c.providers[b.rightKey] || { series: [], score: {} };

      const leftSeries = parseFlexibleSeries({ series: leftData.series });
      const rightSeries = parseFlexibleSeries({ series: rightData.series });
      const leftRawPts = leftData.raw_points || leftSeries.reduce((a, s) => a + s.points.length, 0);
      const rightRawPts = rightData.raw_points || rightSeries.reduce((a, s) => a + s.points.length, 0);

      const leftScoreHtml = revealed && leftData.score
        ? `<span class="badge badge-emerald">CI 6b ${leftData.score.ci.toFixed(1)}% · F1@5 ${leftData.score.f1.toFixed(1)}%</span>`
        : `<span class="badge">${leftSeries.length} series · ${leftRawPts} pts</span>`;
      const rightScoreHtml = revealed && rightData.score
        ? `<span class="badge badge-indigo">CI 6b ${rightData.score.ci.toFixed(1)}% · F1@5 ${rightData.score.f1.toFixed(1)}%</span>`
        : `<span class="badge">${rightSeries.length} series · ${rightRawPts} pts</span>`;

      stage.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="badge badge-indigo">Battle ${battleIdx + 1} / ${battles.length}</span>
            <span class="badge">${escHtml(c.family)}</span>
            <span class="badge">${c.series_count} series</span>
            ${c.x_scale === "log" ? `<span class="badge badge-amber">log-X</span>` : ""}
            ${c.y_scale === "log" ? `<span class="badge badge-amber">log-Y</span>` : ""}
          </div>
          <div style="display:flex;gap:6px;">
            <button class="btn btn-sm" id="arena-prev" ${battleIdx === 0 ? "disabled" : ""}>← Prev</button>
            <button class="btn btn-sm" id="arena-next" ${battleIdx === battles.length - 1 ? "disabled" : ""}>Next →</button>
          </div>
        </div>

        <div class="arena-original-box">
          <div style="font-size:12px;color:var(--ink-muted);margin-bottom:6px;font-weight:600;">Original Reference Chart (Native PNG)</div>
          <img src="${imgUrl}" alt="${escHtml(c.chart_id)}" />
        </div>

        <div class="verify-grid">
          <div class="verify-pane" id="pane-left">
            <div class="verify-pane-head">
              <span>${escHtml(leftName)}</span>
              ${leftScoreHtml}
            </div>
          </div>
          <div class="verify-pane" id="pane-right">
            <div class="verify-pane-head">
              <span>${escHtml(rightName)}</span>
              ${rightScoreHtml}
            </div>
          </div>
        </div>

        <div class="arena-vote-bar">
          <button class="vote-btn vote-a ${b.vote === "left" ? "selected" : ""}" data-vote="left">${revealed ? escHtml(leftName) + " Wins" : "Solution A Wins"} (A)</button>
          <button class="vote-btn vote-b ${b.vote === "right" ? "selected" : ""}" data-vote="right">${revealed ? escHtml(rightName) + " Wins" : "Solution B Wins"} (B)</button>
          <button class="vote-btn ${b.vote === "tie" ? "selected" : ""}" data-vote="tie">Tie (T)</button>
          <button class="vote-btn ${b.vote === "miss" ? "selected" : ""}" data-vote="miss">Both Missed (M)</button>
        </div>
      `;

      const plotOpts = { xScale: c.x_scale, yScale: c.y_scale };
      stage.querySelector("#pane-left").appendChild(buildCurveSvg(leftSeries, plotOpts));
      stage.querySelector("#pane-right").appendChild(buildCurveSvg(rightSeries, plotOpts));

      stage.querySelector("#arena-prev").addEventListener("click", () => { if (battleIdx > 0) { battleIdx--; renderAll(); } });
      stage.querySelector("#arena-next").addEventListener("click", () => { if (battleIdx < battles.length - 1) { battleIdx++; renderAll(); } });
      stage.querySelectorAll("[data-vote]").forEach((btn) => {
        btn.addEventListener("click", () => {
          b.vote = btn.getAttribute("data-vote");
          renderSummary();
          if (battleIdx < battles.length - 1) {
            battleIdx++;
          }
          renderAll();
        });
      });
    }

    function renderAll() {
      renderSummary();
      renderBattle();
    }

    if (matchupSelect) {
      matchupSelect.addEventListener("change", () => {
        matchupMode = matchupSelect.value;
        buildBattles();
      });
    }
    if (blindToggle) {
      blindToggle.addEventListener("change", () => {
        blindMode = blindToggle.checked;
        revealed = !blindMode;
        renderAll();
      });
    }

    const revealBtn = document.getElementById("btn-arena-reveal");
    if (revealBtn) {
      revealBtn.addEventListener("click", () => {
        revealed = !revealed;
        renderAll();
      });
    }
    const resetBtn = document.getElementById("btn-arena-reset");
    if (resetBtn) {
      resetBtn.addEventListener("click", () => buildBattles());
    }
    const exportJsonBtn = document.getElementById("btn-arena-export-json");
    if (exportJsonBtn) {
      exportJsonBtn.addEventListener("click", () => {
        const out = {
          benchmark: "OpenChartBench Blind Arena",
          matchup: matchupMode,
          tally: computeTally(),
          battles: battles.map((b) => ({
            chart_id: b.chart.chart_id,
            solution_a: b.leftKey,
            solution_b: b.rightKey,
            vote: b.vote,
            winner_provider: b.vote === "left" ? b.leftKey : b.vote === "right" ? b.rightKey : b.vote
          }))
        };
        triggerDownload("openchartbench_arena_session.json", JSON.stringify(out, null, 2), "application/json");
      });
    }
    const exportCsvBtn = document.getElementById("btn-arena-export-csv");
    if (exportCsvBtn) {
      exportCsvBtn.addEventListener("click", () => {
        const lines = ["chart_id,solution_a,solution_b,vote,winner_provider"];
        battles.forEach((b) => {
          const w = b.vote === "left" ? b.leftKey : b.vote === "right" ? b.rightKey : (b.vote || "");
          lines.push([b.chart.chart_id, b.leftKey, b.rightKey, b.vote || "", w].map(csvSafeCell).join(","));
        });
        triggerDownload("openchartbench_arena_session.csv", lines.join("\n") + "\n", "text/csv;charset=utf-8");
      });
    }

    document.addEventListener("keydown", (ev) => {
      const panel = document.querySelector('[data-tab-panel="arena"]');
      if (!panel || !panel.classList.contains("active")) return;
      if (ev.target && /INPUT|TEXTAREA|SELECT/.test(ev.target.tagName)) return;
      const k = ev.key.toLowerCase();
      const map = { a: "left", b: "right", t: "tie", m: "miss" };
      if (map[k] && battles[battleIdx]) {
        battles[battleIdx].vote = map[k];
        if (battleIdx < battles.length - 1) battleIdx++;
        renderAll();
      } else if (ev.key === "ArrowLeft" && battleIdx > 0) {
        battleIdx--; renderAll();
      } else if (ev.key === "ArrowRight" && battleIdx < battles.length - 1) {
        battleIdx++; renderAll();
      }
    });

    buildBattles();
  }

  document.addEventListener("DOMContentLoaded", () => {
    initUploader();
    initArena();
  });
})();
