# OpenChartBench Website (`openchartbench.org`)

Dedicated static benchmark website and interactive chart-extraction arena for **OpenChartBench** — an open scientific benchmark for objective numerical data recovery from 2D scientific and financial line charts.

- **Canonical domain:** `https://openchartbench.org` (`openchartbench.com` and `openchartbench.ai` redirect to `openchartbench.org`)
- **Maintainer:** CVIL Research Team ([cvil.ai](https://cvil.ai))
- **Evaluation Harness & CC BY 4.0 Data:** [`cvil-ai/chart-eval-harness`](https://github.com/cvil-ai/chart-eval-harness)

## Pages & Capabilities

- **`/` (`index.html`, `index.md`):** Simplified executive benchmark overview, 1 unified interactive Pareto card (`Tight F1@5 vs Cost`, `ChartInfo 6b vs Cost`, `ChartInfo 6b vs Latency`), and 3-tab sortable leaderboards (`Document Parsers Live · 5`, `Frontier VLMs + DeepChart · 34`, `Cross-Suite: ParseBench 2 · 10`).
- **`/try/` (`try/index.html`, `try/index.md`):**
  - **20-Chart Free Batch Uploader:** Drag-and-drop up to 20 PNG/JPG/WebP charts per day (no login required), extract curves live via `POST https://api.cvil.ai/v1/extract`, inspect interactive SVG curve re-plots, download CSV/JSON, and optionally attach competitor JSON/CSV outputs for side-by-side voting.
  - **Blind Head-to-Head Arena:** Instant multi-provider side-by-side battles across 12 real `of190` charts (`DeepChart`, `Reducto`, `LlamaParse v2`, `Extend 2.5`, `Pulse Ultra-2`) with blind voting, live aggregate perceived-winner summary, name/score reveal, and JSON/CSV report export.
- **`/explorer/` (`explorer/index.html`, `explorer/index.md`):** Interactive 190-chart audit inspector with live slice averages, native PNG previews, and **"Where DeepChart Loses"** filters.
- **`/methodology/` (`methodology/index.html`, `methodology/index.md`):** Benchmark design, synthetic corpus generation, formal metric equations, subgroup breakdown, live vendor API specs, and zero-GT-leakage fairness audit.
- **`/paper/` (`paper/index.html`, `paper/index.md`):** Abstract, key findings, and BibTeX citation.
- **`/submit/` (`submit/index.html`, `submit/index.md`):** 1-command reproduction CLI, PR submission format, and `#sponsor` guide for vendors wishing to sponsor a live 20-chart/day Arena slot.

## Build & Verify Locally

```bash
# Standalone build + strict integrity, confidentiality & leak checks
python3 build.py --verify

# Preview locally
python3 -m http.server --directory dist 8080
```

Retarget domain with a single constant (`SITE_DOMAIN` in `build.py`) or CLI flag:

```bash
python3 build.py --domain custom.example.org --verify
```

## Licenses

- **Benchmark Data (`of190` PNGs & ground truth):** CC BY 4.0
- **Site Generator & Frontend Code:** MIT
