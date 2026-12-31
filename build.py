#!/usr/bin/env python3
"""OpenChartBench — Zero-dependency static benchmark & interactive arena generator.

Configure `SITE_DOMAIN` below (or via `--domain`) to retarget every canonical URL,
CNAME, Schema.org JSON-LD entry, sitemap.xml, robots.txt, llms.txt, and .md mirror.

Usage:
    # Standalone build from sanitized data_sources/ (CI / GitHub Actions):
    python3 build.py --verify

    # Sync from local evaluation directories and rebuild:
    python3 build.py \\
      --sync-harness <path-to-chart-eval-harness> \\
      --sync-phase2 <path-to-phase2-parsers-of190> \\
      --sync-holdouts <path-to-holdout-eval-dir> \\
      --sync-pb2-score <path-to-pb2-official_score.json> \\
      --verify
"""
from __future__ import annotations

import argparse
import gzip
import html
import json
import math
from pathlib import Path
import re
import shutil
import statistics
from typing import Any

# =============================================================================
# Single-point site configuration
# =============================================================================
SITE_DOMAIN = "openchartbench.org"
REDIRECT_DOMAINS = ("openchartbench.com", "openchartbench.ai")
SITE_NAME = "OpenChartBench"
SITE_TAGLINE = "Open Scientific Benchmark for Objective Chart-to-Data Recovery"
MAINTAINER_NAME = "CVIL Research Team"
MAINTAINER_ORG = "Cambridge Visual Intelligence Labs (CVIL)"
MAINTAINER_URL = "https://cvil.ai"
GITHUB_HARNESS_URL = "https://github.com/cvil-ai/chart-eval-harness"
RAW_GITHUB_IMG_BASE = "https://raw.githubusercontent.com/cvil-ai/chart-eval-harness/main/data/of190/images"
ARXIV_ID = "2612.XXXXX"
LAST_UPDATED = "2026-12-21"
INDEXNOW_KEY = "7c3e9a1f4b8d42e6a50f1d8c3e7b2a91"

ROOT = Path(__file__).resolve().parent
DATA_SOURCES_DIR = ROOT / "data_sources"
ASSETS_DIR = ROOT / "assets"
DIST_DIR = ROOT / "dist"

EXPECTED_OF190_CI = {
    "deepchart": 96.40,
    "reducto": 90.51,
    "llamaparse": 83.10,
    "extend": 81.80,
    "pulse": 38.88,
}

# 12 diverse real of190 charts for the Blind Head-to-Head Arena on /try/
# (Intentionally balanced across domains, log/calendar axes, and cases where Reducto/LlamaParse/Extend win.)
ARENA_SAMPLE_IDS = [
    "style--ai-serving-03--r001--b",
    "style--econ-yields-03--r001--a",
    "style--bio-growth-03--r006--b",
    "style--chem-adsorption-01--r003--b",
    "style--audit-reactive-transport-front--r015--a",
    "style--phy-frequency-02--r004--b",
    "style--audit-bistable-tipping--r004--a",
    "style--audit-gini-uncertainty--r003--b",
    "style--audit-selective-accuracy--r005--b",
    "style--soc-adoption-01--r001--b",
    "style--earth-soil-04--r001--b",
    "style--bio-epidemic-02--r003--b",
]


def infer_family(chart_id: str) -> str:
    parts = chart_id.split("--")
    recipe = parts[1] if len(parts) >= 2 else chart_id
    prefix = recipe.split("-")[0]
    mapping = {
        "ai": "AI & Systems",
        "04": "AI & Systems",
        "05": "AI & Systems",
        "bio": "Biology & Medicine",
        "06": "Biology & Medicine",
        "chem": "Chemistry & Materials",
        "07": "Chemistry & Materials",
        "earth": "Earth & Climate",
        "11": "Earth & Climate",
        "12": "Earth & Climate",
        "econ": "Economics & Finance",
        "09": "Economics & Finance",
        "10": "Economics & Finance",
        "mat": "Mathematics & Numerical",
        "01": "Mathematics & Numerical",
        "phy": "Physics & Signal",
        "02": "Physics & Signal",
        "soc": "Social & Demographics",
        "audit": "Cross-Domain Audit",
    }
    return mapping.get(prefix, "Scientific")


def clean_axis_label(raw: Any) -> str:
    if not raw:
        return ""
    return re.sub(r"\s+", " ", str(raw)).strip()[:120]


def r2(v: Any, digits: int = 2) -> float | None:
    if v is None:
        return None
    f = float(v)
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, digits)


def downsample_points(pts: list[dict[str, Any]], max_pts: int = 56) -> list[list[Any]]:
    """Compact [[x, y], ...] representation preserving endpoints and shape."""
    cleaned: list[list[Any]] = []
    for p in pts:
        x = p.get("x")
        y = p.get("y")
        if x is None or y is None:
            continue
        try:
            yf = float(y)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(yf):
            continue
        if isinstance(x, (int, float)):
            if not math.isfinite(float(x)):
                continue
            xv: Any = round(float(x), 4)
        else:
            xv = str(x)
        yf_clean = float(f"{yf:.4g}") if yf != 0 else 0.0
        cleaned.append([xv, yf_clean])
    n = len(cleaned)
    if n <= max_pts:
        return cleaned
    idxs = [round(i * (n - 1) / (max_pts - 1)) for i in range(max_pts)]
    seen: set[int] = set()
    out: list[list[Any]] = []
    for idx in idxs:
        if idx not in seen:
            seen.add(idx)
            out.append(cleaned[idx])
    return out


# =============================================================================
# Sync & Strict Sanitization from ground-truth evaluation directories
# =============================================================================
def sync_data_sources(
    harness_dir: Path,
    phase2_dir: Path,
    holdouts_dir: Path | None = None,
    pb2_score_path: Path | None = None,
) -> None:
    DATA_SOURCES_DIR.mkdir(parents=True, exist_ok=True)
    of190_dir = harness_dir / "data" / "of190"
    pb2_dir = harness_dir / "data" / "parsebench2"

    # 1. Compute exact pts/series density from archived predictions & sanitize parsers_leaderboard.json
    pred_files_for_stats = {
        "deepchart": of190_dir / "predictions" / "deepchart.json.gz",
        "reducto": of190_dir / "predictions" / "reducto_r1_chart_agent.json.gz",
        "llamaparse": of190_dir / "predictions" / "llamaparse_v2_agentic_plus.json.gz",
        "extend": of190_dir / "predictions" / "extend_2_5_perf_chart.json.gz",
        "pulse": of190_dir / "predictions" / "pulse_ultra2_charts.json.gz",
    }
    density_stats: dict[str, tuple[float, float]] = {}
    for sk, ppath in pred_files_for_stats.items():
        with gzip.open(ppath, "rt", encoding="utf-8") as f:
            doc = json.load(f)
        pmap = doc.get("predictions", doc)
        counts: list[int] = []
        for pred in pmap.values():
            for s in (pred.get("series") or []):
                n = sum(len(seg) for seg in (s.get("segments") or []))
                if not n and isinstance(s.get("points"), list):
                    n = len(s["points"])
                if n > 0:
                    counts.append(n)
        density_stats[sk] = (
            round(float(statistics.median(counts)), 1) if counts else 0.0,
            round(float(statistics.mean(counts)), 1) if counts else 0.0,
        )

    raw_parsers = json.loads((of190_dir / "parsers_leaderboard.json").read_text(encoding="utf-8"))
    clean_systems: list[dict[str, Any]] = []
    for s in raw_parsers["systems"]:
        is_dc = s["provider"] == "deepchart"
        med_pts, mean_pts = density_stats.get(s["provider"], (0.0, 0.0))
        item = {
            "id": "deepchart" if is_dc else s["id"],
            "provider": s["provider"],
            "label": "DeepChart" if is_dc else s["label"],
            "request_spec": (
                "POST https://api.cvil.ai/v1/extract (multipart PNG upload)"
                if is_dc else s["request_spec"]
            ),
            "run_date": s["run_date"],
            "n_charts": int(s["n_charts"]),
            "valid": int(s["valid"]),
            "n_errors": int(s["n_errors"]),
            "n_empty_series": int(s["n_empty_series"]),
            "chartinfo_pct_mean": round(float(s["chartinfo_pct_mean"]), 2),
            "chartinfo_pct_median": round(float(s["chartinfo_pct_median"]), 2),
            "f1_h5_pct_mean": round(float(s["f1_h5_pct_mean"]), 2),
            "f1_h10_pct_mean": round(float(s["f1_h10_pct_mean"]), 2),
            "nmae_penalized_pct_mean": round(float(s["nmae_penalized_pct_mean"]), 3),
            "coverage_pct_mean": round(float(s["coverage_pct_mean"]), 2),
            "median_pts_per_series": med_pts,
            "mean_pts_per_series": mean_pts,
            "mean_latency_s": round(float(s["mean_latency_s"]), 2),
            "median_latency_s": round(float(s["median_latency_s"]), 2),
            "p95_latency_s": round(float(s["p95_latency_s"]), 2),
            "list_usd_per_image": 0.003 if is_dc else float(s["list_usd_per_image"]),
            "pricing_note": (
                "$0.0030/chart ($0 on failures; 20 free/day)"
                if is_dc else s["pricing_note"]
            ),
            "subgroups": s["subgroups"],
        }
        if "head_to_head_vs_deepchart" in s:
            item["head_to_head_vs_deepchart"] = s["head_to_head_vs_deepchart"]
        clean_systems.append(item)

    parsers_doc = {
        "benchmark": "openchartbench-of190",
        "license": "CC-BY-4.0",
        "run_date": raw_parsers["run_date"],
        "methodology": raw_parsers["methodology"],
        "systems": clean_systems,
    }

    # 2. Sanitize leaderboard_vlm.json (34 systems = 33 frontier VLMs + 1 single "DeepChart")
    raw_lb38 = json.loads((of190_dir / "leaderboard_38.json").read_text(encoding="utf-8"))
    vlm_models: list[dict[str, Any]] = []
    for m in raw_lb38["models"]:
        if m["provider"] == "deepchart" and m["id"] not in {"deepchart", "deepchart-20261209"}:
            continue  # Exclude internal historical checkpoints
        is_dc = m["provider"] == "deepchart"
        price = 0.003 if is_dc else float(m["list_price_usd"] if m["list_price_usd"] is not None else m["measured_cost_usd"])
        vlm_models.append({
            "id": "deepchart" if is_dc else m["id"],
            "label": "DeepChart" if is_dc else m["label"],
            "provider": m["provider"],
            "effort": None if is_dc else m["effort"],
            "chartinfo_pct": round(float(m["chartinfo_pct"]), 2),
            "chartinfo_median_pct": round(float(m["chartinfo_median_pct"]), 2),
            "f1_h5_pct": round(float(m["f1_h5_pct"]), 2),
            "f1_h10_pct": round(float(m["f1_h10_pct"]), 2),
            "nmae_penalized_pct": round(float(m["nmae_penalized_pct"]), 3),
            "mean_seconds": round(float(m["mean_seconds"]), 2),
            "median_seconds": round(float(m["median_seconds"]), 2),
            "price_usd": round(price, 6),
            "cost_is_lower_bound": bool(m.get("cost_is_lower_bound", False)),
        })

    vlm_doc = {
        "benchmark": "openchartbench-of190",
        "run_date": raw_lb38["run_date"],
        "count": len(vlm_models),
        "models": vlm_models,
    }

    # 3. Build compact per_chart_190.json
    manifest = json.loads((of190_dir / "manifest.json").read_text(encoding="utf-8"))
    score_files = {
        "deepchart": phase2_dir / "deepchart_7978a05_of190_score.json",
        "reducto": phase2_dir / "reducto_of190_v2_score.json",
        "llamaparse": phase2_dir / "llamaparse_of190_v2_score.json",
        "extend": phase2_dir / "extend_of190_v2_score.json",
        "pulse": phase2_dir / "pulse_of190_v2_score.json",
    }
    raw_scores: dict[str, dict[str, Any]] = {}
    score_summaries: dict[str, dict[str, Any]] = {}
    for k, p in score_files.items():
        doc = json.loads(p.read_text(encoding="utf-8"))
        score_summaries[k] = doc["summary"]
        raw_scores[k] = {row["chart_id"]: row for row in doc["per_chart"]}

    charts_out: list[dict[str, Any]] = []
    by_id_meta: dict[str, dict[str, Any]] = {}
    for entry in manifest["charts"]:
        cid = entry["chart_id"]
        gt = json.loads((of190_dir / entry["ground_truth_file"]).read_text(encoding="utf-8"))
        pres = gt.get("presentation") or {}
        axes = gt.get("axes") or {}
        x_tf = pres.get("x_time_format") or "numeric"
        is_cal = x_tf != "numeric"

        sys_scores: dict[str, dict[str, Any]] = {}
        for sk in ("deepchart", "reducto", "llamaparse", "extend", "pulse"):
            r = raw_scores[sk][cid]
            sys_scores[sk] = {
                "ci": r2(r["chartinfo_pct"], 2),
                "f1": r2(r["f1_h5_pct"], 2),
                "f1_10": r2(r["f1_h10_pct"], 2),
                "nmae": r2(r["nmae_penalized_pct"], 3),
                "cov": r2(r["coverage_pct"], 2),
                "valid": bool(r["valid"]),
            }

        dc_ci = raw_scores["deepchart"][cid]["chartinfo_pct"]
        comp_labels = {"reducto": "Reducto", "llamaparse": "LlamaParse", "extend": "Extend", "pulse": "Pulse"}
        best_comp_name, best_comp_ci = "", -1.0
        for sk, lbl in comp_labels.items():
            v = raw_scores[sk][cid]["chartinfo_pct"]
            if v > best_comp_ci:
                best_comp_ci, best_comp_name = v, lbl

        row = {
            "chart_id": cid,
            "family": infer_family(cid),
            "series_count": int(entry["series_count"]),
            "x_scale": entry["x_scale"],
            "y_scale": entry["y_scale"],
            "x_time_format": x_tf,
            "renderer": pres.get("renderer", "unknown"),
            "panel_background": pres.get("panel_background", "white"),
            "width": int(gt.get("width", 0)),
            "height": int(gt.get("height", 0)),
            "x_label": clean_axis_label((axes.get("x") or {}).get("label")),
            "y_label": clean_axis_label((axes.get("y") or {}).get("label")),
            "tags": {
                "log_x": entry["x_scale"] == "log",
                "log_y": entry["y_scale"] == "log",
                "calendar": is_cal,
                "dual_y": bool(entry["dual_y"]),
            },
            "best_comp": best_comp_name,
            "dc_loss_pp": round(best_comp_ci - dc_ci, 2),
            "scores": sys_scores,
        }
        charts_out.append(row)
        by_id_meta[cid] = row

    per_chart_doc = {
        "benchmark": "openchartbench-of190",
        "license": "CC-BY-4.0",
        "count": len(charts_out),
        "raw_image_base": RAW_GITHUB_IMG_BASE,
        "summary_means": {
            sk: {
                "chartinfo_pct_mean": round(score_summaries[sk]["chartinfo_pct_mean"], 2),
                "f1_h5_pct_mean": round(score_summaries[sk]["f1_h5_pct_mean"], 2),
                "f1_h10_pct_mean": round(score_summaries[sk]["f1_h10_pct_mean"], 2),
                "nmae_penalized_pct_mean": round(score_summaries[sk]["nmae_penalized_pct_mean"], 3),
                "coverage_pct_mean": round(score_summaries[sk]["coverage_pct_mean"], 2),
            }
            for sk in ("deepchart", "reducto", "llamaparse", "extend", "pulse")
        },
        "charts": charts_out,
    }

    # 4. Build lightweight arena_samples.json (12 diverse of190 charts with real 5-provider downsampled curves)
    pred_files = {
        "deepchart": of190_dir / "predictions" / "deepchart.json.gz",
        "reducto": of190_dir / "predictions" / "reducto_r1_chart_agent.json.gz",
        "llamaparse": of190_dir / "predictions" / "llamaparse_v2_agentic_plus.json.gz",
        "extend": of190_dir / "predictions" / "extend_2_5_perf_chart.json.gz",
        "pulse": of190_dir / "predictions" / "pulse_ultra2_charts.json.gz",
    }
    pred_maps: dict[str, dict[str, Any]] = {}
    for sk, ppath in pred_files.items():
        with gzip.open(ppath, "rt", encoding="utf-8") as f:
            doc = json.load(f)
        pred_maps[sk] = doc.get("predictions", doc)

    arena_charts: list[dict[str, Any]] = []
    for cid in ARENA_SAMPLE_IDS:
        meta = by_id_meta[cid]
        providers_payload: dict[str, Any] = {}
        for sk in ("deepchart", "reducto", "llamaparse", "extend", "pulse"):
            raw_pred = pred_maps[sk].get(cid) or {}
            series_compact: list[dict[str, Any]] = []
            raw_total_pts = 0
            for idx_s, s in enumerate(raw_pred.get("series") or []):
                all_seg_pts: list[dict[str, Any]] = []
                for seg in (s.get("segments") or []):
                    if isinstance(seg, list):
                        all_seg_pts.extend(seg)
                if not all_seg_pts and isinstance(s.get("points"), list):
                    all_seg_pts = s["points"]
                raw_total_pts += len(all_seg_pts)
                ds = downsample_points(all_seg_pts, max_pts=56)
                if ds:
                    series_compact.append({
                        "label": str(s.get("label") or f"Series {idx_s + 1}")[:60],
                        "points": ds,
                        "raw_points": len(all_seg_pts),
                    })
            providers_payload[sk] = {
                "raw_points": raw_total_pts,
                "score": {
                    "ci": meta["scores"][sk]["ci"],
                    "f1": meta["scores"][sk]["f1"],
                    "nmae": meta["scores"][sk]["nmae"],
                },
                "series": series_compact,
            }
        arena_charts.append({
            "chart_id": cid,
            "family": meta["family"],
            "series_count": meta["series_count"],
            "x_scale": meta["x_scale"],
            "y_scale": meta["y_scale"],
            "x_time_format": meta["x_time_format"],
            "providers": providers_payload,
        })

    arena_doc = {
        "benchmark": "openchartbench-arena-samples",
        "license": "CC-BY-4.0",
        "count": len(arena_charts),
        "raw_image_base": RAW_GITHUB_IMG_BASE,
        "charts": arena_charts,
    }

    # 5. Sanitize parsebench2_121.json (10 systems, clean single "DeepChart", zero internal architecture leaks)
    pb2_comp = json.loads((pb2_dir / "competitors_baseline_121.json").read_text(encoding="utf-8"))
    pb2_dc_run = json.loads((pb2_dir / "deepchart_run_summary.json").read_text(encoding="utf-8"))
    if not (pb2_score_path and pb2_score_path.is_file()):
        raise ValueError("--sync-pb2-score is required when syncing")
    pb2_dc_score = json.loads(pb2_score_path.read_text(encoding="utf-8"))

    pb2_systems = [
        {
            "label": "DeepChart",
            "note": "Dedicated 2D line-chart extractor",
            "is_deepchart": True,
            "pure_line_121": round(pb2_dc_score["scores"]["pure_line_121"]["mean"], 2),
            "single_line_71": round(pb2_dc_score["scores"]["single_line_71"]["mean"], 2),
            "single_unlab_63": round(pb2_dc_score["scores"]["single_unlab_line_63"]["mean"], 2),
            "multi_line_50": round(pb2_dc_score["scores"]["multi_line_50"]["mean"], 2),
            "median_latency_s": round(pb2_dc_run["page_latency_s"]["median"], 2),
            "cost_per_page_usd": round(float(pb2_dc_run.get("list_price_usd_per_chart", 0.003)), 5),
        }
    ]
    for name, c in pb2_comp["competitors"].items():
        note = "Highest overall ParseBench 2 score" if name == "LlamaParse (Agentic Plus)" else ""
        pb2_systems.append({
            "label": name,
            "note": note,
            "is_deepchart": False,
            "pure_line_121": round(c["scores"]["pure_line_121"]["mean"], 2),
            "single_line_71": round(c["scores"]["single_line_71"]["mean"], 2),
            "single_unlab_63": round(c["scores"]["single_unlab_line_63"]["mean"], 2),
            "multi_line_50": round(c["scores"]["multi_line_50"]["mean"], 2),
            "median_latency_s": round(c["latency_s"]["median"], 2),
            "cost_per_page_usd": round(c["cost_usd"]["mean"], 5),
        })
    pb2_systems.sort(key=lambda x: -x["pure_line_121"])

    pb2_doc = {
        "benchmark": "parsebench2-pure-line-121",
        "data_revision": pb2_comp["data_revision"],
        "scorer_commit": pb2_comp["scorer_commit"],
        "n_pages": 121,
        "n_charts": 254,
        "n_gt_values": 9625,
        "scope_note": "Isolates the 121 pure-line PDF pages from ParseBench 2's 568-page charts split and scores all 10 systems using the unmodified upstream chart_next.py.",
        "systems": pb2_systems,
    }

    # 6. Sanitize multi_suite_holdouts.json (NO COGS, NO internal commit/hardware names!)
    holdouts: list[dict[str, Any]] = []
    if holdouts_dir and holdouts_dir.is_dir():
        res_main = json.loads((holdouts_dir / "resultados.json").read_text(encoding="utf-8"))
        res_2000 = json.loads((holdouts_dir / "resultados-official2000.json").read_text(encoding="utf-8"))
        res_icdar = json.loads((holdouts_dir / "resultados-icdar1540.json").read_text(encoding="utf-8"))
        res_blind = json.loads((holdouts_dir / "hf_scoring" / "resultados-blind.json").read_text(encoding="utf-8"))

        o2k = res_2000["official_2000"]
        f128 = res_main["fresh128"]
        bl = res_blind["overall"]
        bl_h = res_blind["domains"]["health_50"]
        bl_f = res_blind["domains"]["finance_50"]
        ic280 = res_icdar["cohorts"]["test_280"]

        holdouts = [
            {
                "suite": "Full Scientific Suite (n=2,000)",
                "n": o2k["images"],
                "valid": o2k["valid_outputs"],
                "primary_metric": f"ChartInfo 6b: {o2k['chartinfo_pct_mean']:.2f}%",
                "f1_h5_pct": round(o2k["f1_h5_pct_mean"], 2),
                "nmae_pen_pct": round(o2k["nmae_pen_pct_mean"], 2),
                "mean_latency_s": round(o2k["mean_image_seconds"], 2),
                "notes": "1,912 functional + 88 non-functional curves. Reference: GPT 6.2 Astra (Max) 96.23% CI / 93.34% F1@5 at 491.0 s & $0.992/chart.",
            },
            {
                "suite": "Unseen Fresh Holdout (n=128)",
                "n": f128["images"],
                "valid": f128["valid_outputs"],
                "primary_metric": f"ChartInfo 6b: {f128['chartinfo_pct_mean']:.2f}%",
                "f1_h5_pct": round(f128["f1_h5_pct_mean"], 2),
                "nmae_pen_pct": round(f128["nmae_penalized_pct_mean"], 2),
                "mean_latency_s": round(f128["mean_image_seconds"], 2),
                "notes": "Out-of-sample scientific recipes evaluated strictly blind.",
            },
            {
                "suite": "Health & Finance Blind Split (n=100)",
                "n": bl["n"],
                "valid": bl["valid_outputs"],
                "primary_metric": f"HF-Sim b1: {bl['hf_sim_b1_mean']:.2f}%",
                "f1_h5_pct": None,
                "nmae_pen_pct": round(bl["nmae_pen_pct_mean"], 2),
                "mean_latency_s": round(bl["mean_seconds"], 2),
                "notes": f"Health {bl_h['hf_sim_b1_mean']:.2f}% · Finance {bl_f['hf_sim_b1_mean']:.2f}%. Reference: GPT 6.2 Astra (Max) 85.73% overall.",
            },
            {
                "suite": "ICDAR / ICPR 2022 Blind Test (n=280)",
                "n": ic280["n"],
                "valid": ic280["valid_outputs"],
                "primary_metric": f"ChartInfo 6b: {ic280['chartinfo_b1_pct_mean']:.2f}%",
                "f1_h5_pct": round(ic280["f1_h5_pct_mean"], 2),
                "nmae_pen_pct": round(ic280["nmae_pen_pct_mean"], 2),
                "mean_latency_s": round(ic280["mean_image_seconds"], 2),
                "notes": "Legacy low-resolution publication plots.",
            },
        ]

    (DATA_SOURCES_DIR / "parsers_leaderboard.json").write_text(
        json.dumps(parsers_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (DATA_SOURCES_DIR / "leaderboard_vlm.json").write_text(
        json.dumps(vlm_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (DATA_SOURCES_DIR / "per_chart_190.json").write_text(
        json.dumps(per_chart_doc, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (DATA_SOURCES_DIR / "arena_samples.json").write_text(
        json.dumps(arena_doc, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (DATA_SOURCES_DIR / "parsebench2_121.json").write_text(
        json.dumps(pb2_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if holdouts:
        (DATA_SOURCES_DIR / "multi_suite_holdouts.json").write_text(
            json.dumps({"system": "DeepChart", "suites": holdouts}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


# =============================================================================
# Data loading & mathematical parity checks
# =============================================================================
def load_data() -> dict[str, Any]:
    required = [
        "parsers_leaderboard.json",
        "leaderboard_vlm.json",
        "per_chart_190.json",
        "arena_samples.json",
        "parsebench2_121.json",
        "multi_suite_holdouts.json",
    ]
    missing = [f for f in required if not (DATA_SOURCES_DIR / f).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing data_sources files: {missing}")
    return {
        "parsers": json.loads((DATA_SOURCES_DIR / "parsers_leaderboard.json").read_text(encoding="utf-8")),
        "vlm": json.loads((DATA_SOURCES_DIR / "leaderboard_vlm.json").read_text(encoding="utf-8")),
        "per_chart": json.loads((DATA_SOURCES_DIR / "per_chart_190.json").read_text(encoding="utf-8")),
        "arena": json.loads((DATA_SOURCES_DIR / "arena_samples.json").read_text(encoding="utf-8")),
        "parsebench2": json.loads((DATA_SOURCES_DIR / "parsebench2_121.json").read_text(encoding="utf-8")),
        "holdouts": json.loads((DATA_SOURCES_DIR / "multi_suite_holdouts.json").read_text(encoding="utf-8")),
    }


def verify_numbers(data: dict[str, Any]) -> None:
    charts = data["per_chart"]["charts"]
    assert len(charts) == 190, f"Expected 190 charts, got {len(charts)}"
    for sk, expected in EXPECTED_OF190_CI.items():
        actual = sum(c["scores"][sk]["ci"] for c in charts) / len(charts)
        assert abs(actual - expected) < 0.015, f"{sk} mean mismatch: {actual:.4f} vs {expected:.2f}"
        declared = data["per_chart"]["summary_means"][sk]["chartinfo_pct_mean"]
        assert abs(declared - expected) < 0.005, f"{sk} summary mismatch: {declared} vs {expected}"

    assert len(data["parsers"]["systems"]) == 5, "Expected 5 systems in parsers_leaderboard.json"
    assert len(data["vlm"]["models"]) == 34, "Expected 34 systems (33 VLMs + 1 DeepChart) in leaderboard_vlm.json"
    dc_vlm = [m for m in data["vlm"]["models"] if m["provider"] == "deepchart"]
    assert len(dc_vlm) == 1 and dc_vlm[0]["label"] == "DeepChart", "Expected single clean DeepChart entry"
    assert len(data["parsebench2"]["systems"]) == 10, "Expected 10 systems in parsebench2_121.json"
    assert len(data["arena"]["charts"]) == 12, "Expected 12 Arena sample charts"


# =============================================================================
# Shared Shell
# =============================================================================
def esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def render_page_shell(
    *,
    domain: str,
    title: str,
    description: str,
    canonical_path: str,
    md_path: str,
    active_nav: str,
    rel_root: str,
    body_html: str,
    extra_head: str = "",
    extra_scripts: str = "",
) -> str:
    site_url = f"https://{domain}"
    canonical_url = f"{site_url}{canonical_path}"
    md_url = f"{site_url}{md_path}"
    home_href = rel_root if rel_root else "./"

    nav_items = [
        ("home", "Overview", home_href, ""),
        ("try", "Try 20 Charts Free", f"{rel_root}try/", "nav-try"),
        ("explorer", "Explorer (190)", f"{rel_root}explorer/", ""),
        ("paper", "Paper", f"{rel_root}paper/", ""),
    ]
    nav_html = "".join(
        f'<a href="{href}" class="{(extra_cls + " " if extra_cls else "")}{"active" if key == active_nav else ""}">{label}</a>'
        for key, label, href, extra_cls in nav_items
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}" />
  <link rel="canonical" href="{esc(canonical_url)}" />
  <link rel="alternate" type="text/markdown" href="{esc(md_url)}" title="Markdown mirror" />
  <link rel="icon" href="{rel_root}favicon.ico?v=2" sizes="any" />
  <link rel="icon" type="image/svg+xml" href="{rel_root}favicon.svg?v=2" />
  <link rel="apple-touch-icon" href="{rel_root}apple-touch-icon.png" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="{esc(SITE_NAME)}" />
  <meta property="og:title" content="{esc(title)}" />
  <meta property="og:description" content="{esc(description)}" />
  <meta property="og:url" content="{esc(canonical_url)}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{esc(title)}" />
  <meta name="twitter:description" content="{esc(description)}" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap" />
  <link rel="stylesheet" href="{rel_root}assets/style.css?v=4" />
  {extra_head}
</head>
<body>
  <header class="site-header">
    <div class="container header-inner">
      <div class="brand-lockup">
        <a href="{home_href}" class="brand">
          <span class="brand-mark" aria-hidden="true">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
              <path d="M2 13V3M2 13H14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
              <path d="M3.8 10.6L6.9 7.2L9.7 8.7L13.2 4.1" stroke="#34d399" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
              <circle cx="13.2" cy="4.1" r="1.5" fill="#34d399"/>
            </svg>
          </span>
          <span>{esc(SITE_NAME)}</span>
        </a>
        <a href="{esc(MAINTAINER_URL)}" class="brand-by" target="_blank" rel="noopener" title="Created &amp; maintained by CVIL (Cambridge Visual Intelligence Labs)">by <strong>CVIL</strong> ↗</a>
      </div>
      <nav class="nav" aria-label="Primary">
        {nav_html}
        <a href="{esc(GITHUB_HARNESS_URL)}" class="nav-ext" target="_blank" rel="noopener">GitHub Repo ↗</a>
      </nav>
    </div>
  </header>

  <main>
    {body_html}
  </main>

  <section class="governance-band" aria-label="Maintainers and open governance">
    <div class="container governance-inner">
      <span><strong>Open Governance:</strong> OpenChartBench is created &amp; maintained by <a href="{esc(MAINTAINER_URL)}" target="_blank" rel="noopener"><strong>CVIL</strong> (Cambridge Visual Intelligence Labs)</a>, the research lab behind <a href="https://cvil.ai/deepchart" target="_blank" rel="noopener">DeepChart</a>. Every chart, ground-truth curve, and evaluation script is open-source.</span>
      <span class="governance-links">
        <a href="{rel_root}explorer/?filter=dc_loses">Where DeepChart loses →</a>
        <a href="{rel_root}submit/#sponsor">Sponsor a live vendor slot →</a>
      </span>
    </div>
  </section>

  <footer class="site-footer">
    <div class="container">
      <div class="footer-grid">
        <div>
          <p class="footer-title">{esc(SITE_NAME)}</p>
          <p style="margin:0 0 8px;">Objective numerical data recovery benchmark for 2D scientific and financial line charts.</p>
          <p style="margin:0;">Canonical domain: <code>{esc(domain)}</code> (<code>openchartbench.com</code> &amp; <code>openchartbench.ai</code> redirect here).</p>
        </div>
        <div>
          <p class="footer-title">Benchmark</p>
          <ul class="footer-links">
            <li><a href="{home_href}">Leaderboard</a></li>
            <li><a href="{rel_root}try/">Test 20 Charts &amp; Arena</a></li>
            <li><a href="{rel_root}explorer/">Per-Chart Explorer (190)</a></li>
            <li><a href="{rel_root}methodology/">Methodology &amp; Subgroups</a></li>
          </ul>
        </div>
        <div>
          <p class="footer-title">Contribute</p>
          <ul class="footer-links">
            <li><a href="{rel_root}paper/">Paper &amp; BibTeX</a></li>
            <li><a href="{rel_root}submit/">Submit a Run (PR)</a></li>
            <li><a href="{rel_root}submit/#sponsor">Sponsor a Live Slot</a></li>
            <li><a href="{esc(GITHUB_HARNESS_URL)}" target="_blank" rel="noopener">GitHub Harness ↗</a></li>
          </ul>
        </div>
        <div>
          <p class="footer-title">Open Data</p>
          <ul class="footer-links">
            <li><a href="{rel_root}data/parsers_leaderboard.json">parsers_leaderboard.json</a></li>
            <li><a href="{rel_root}data/leaderboard_vlm.json">leaderboard_vlm.json</a></li>
            <li><a href="{rel_root}data/per_chart_190.json">per_chart_190.json</a></li>
            <li><a href="{rel_root}llms.txt">llms.txt</a> · <a href="{esc(md_path)}">.md mirror</a></li>
          </ul>
        </div>
      </div>
      <div class="footer-bottom">
        <span>Created &amp; maintained by <a href="{esc(MAINTAINER_URL)}" target="_blank" rel="noopener"><strong>CVIL</strong> (Cambridge Visual Intelligence Labs)</a> · Data: <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noopener">CC BY 4.0</a> · Code: MIT</span>
        <span class="mono">Updated {esc(LAST_UPDATED)}</span>
      </div>
    </div>
  </footer>

  <script src="{rel_root}assets/main.js?v=4"></script>
  {extra_scripts}
</body>
</html>
"""


# =============================================================================
# Page 1: Visual Executive Summary of the Paper (/)
# =============================================================================
def render_metric_illusion_dumbbell_svg(parsers: list[dict[str, Any]], astra: dict[str, Any]) -> str:
    """Crisp inline SVG dumbbell figure (inspired by Paper Fig. 3): Macro Accuracy vs Curve Fidelity."""
    rows = [
        {
            "label": "GPT 6.2 Astra (Max)",
            "sub": "Frontier VLM ceiling",
            "ci": float(astra["chartinfo_pct"]),
            "f1": float(astra["f1_h5_pct"]),
            "nmae": float(astra["nmae_penalized_pct"]),
            "density": "$0.79 · 333s",
            "kind": "vlm",
        }
    ]
    short_map = {
        "deepchart": ("DeepChart", "Specialized extractor"),
        "reducto_r1_chart_agent": ("Reducto (Adv. Chart)", "Document parser · r-1"),
        "llamaparse_v2_agentic_plus": ("LlamaParse v2 Plus", "Document parser · agentic"),
        "extend_2_5_perf_chart": ("Extend 2.5 Perf", "Document parser · adv."),
        "pulse_ultra2_charts": ("Pulse Ultra-2", "Document parser · /charts"),
    }
    for s in parsers:
        lbl, sub = short_map.get(s["id"], (s["label"], "Document parser"))
        med_pts = int(round(float(s.get("median_pts_per_series", 0))))
        rows.append({
            "label": lbl,
            "sub": sub,
            "ci": float(s["chartinfo_pct_mean"]),
            "f1": float(s["f1_h5_pct_mean"]),
            "nmae": float(s["nmae_penalized_pct_mean"]),
            "density": f"{med_pts} pts/series",
            "kind": "dc" if s["id"] == "deepchart" else "parser",
        })

    W = 1000
    H = 382
    x0 = 236.0
    x1 = 686.0
    span = x1 - x0

    def px(v: float) -> float:
        return x0 + (max(0.0, min(100.0, v)) / 100.0) * span

    parts = [
        f'<svg viewBox="0 0 {W} {H}" class="plot-svg" role="img" aria-label="Dumbbell chart showing Macro Accuracy versus Tight Curve Fidelity across 5 document parsers and GPT 6.2 Astra Max">',
        # Top Legend
        '<g font-family="var(--font-sans)" font-size="11.5" fill="#334155">',
        '<circle cx="244" cy="20" r="5" fill="#475569"/>',
        '<text x="255" y="24" font-weight="600">Macro Accuracy (ChartInfo 6b)</text>',
        '<polygon points="456,14 462,20 456,26 450,20" fill="#e11d48"/>',
        '<text x="468" y="24" font-weight="600">Curve Fidelity (Tight F1@5)</text>',
        '<line x1="642" y1="20" x2="666" y2="20" stroke="#fda4af" stroke-width="6" stroke-linecap="round"/>',
        '<text x="674" y="24" fill="#be123c" font-weight="600">Metric Illusion Drop</text>',
        '</g>',
        # Column headers
        '<g font-family="var(--font-mono)" font-size="10.5" font-weight="600" fill="#64748b">',
        '<text x="222" y="50" text-anchor="end">SYSTEM</text>',
        '<text x="768" y="50" text-anchor="start">NUM. ERROR</text>',
        '<text x="874" y="50" text-anchor="start">MEDIAN DENSITY</text>',
        '</g>',
        '<line x1="16" y1="58" x2="984" y2="58" stroke="#e2e8f0" stroke-width="1"/>',
    ]

    # Vertical gridlines
    for tick in (0, 25, 50, 75, 100):
        tx = px(tick)
        parts.append(f'<line x1="{tx:.1f}" y1="62" x2="{tx:.1f}" y2="346" stroke="#e2e8f0" stroke-dasharray="3,3" stroke-width="1"/>')
        parts.append(f'<text x="{tx:.1f}" y="366" text-anchor="middle" font-family="var(--font-mono)" font-size="10.5" fill="#64748b">{tick}%</text>')

    y_start = 88
    y_step = 48
    for idx, r in enumerate(rows):
        y = y_start + idx * y_step
        x_ci = px(r["ci"])
        x_f1 = px(r["f1"])
        delta = r["f1"] - r["ci"]
        is_dc = r["kind"] == "dc"
        is_vlm = r["kind"] == "vlm"
        big_drop = delta <= -10.0

        if is_dc:
            parts.append(f'<rect x="12" y="{y - 22}" width="976" height="44" rx="8" fill="#ecfdf5" stroke="#a7f3d0" stroke-width="1"/>')
        elif is_vlm:
            parts.append(f'<rect x="12" y="{y - 22}" width="976" height="44" rx="8" fill="#f8fafc"/>')
            parts.append(f'<line x1="16" y1="{y + 25}" x2="984" y2="{y + 25}" stroke="#cbd5e1" stroke-dasharray="4,3" stroke-width="1"/>')

        # System label
        lbl_color = "#047857" if is_dc else "#0f172a"
        parts.append(f'<text x="222" y="{y - 2}" text-anchor="end" font-family="var(--font-sans)" font-size="13" font-weight="{700 if is_dc else 600}" fill="{lbl_color}">{esc(r["label"])}</text>')
        parts.append(f'<text x="222" y="{y + 13}" text-anchor="end" font-family="var(--font-sans)" font-size="10.5" fill="#64748b">{esc(r["sub"])}</text>')

        # Connecting bar
        bar_color = "#6ee7b7" if is_dc else ("#c7d2fe" if is_vlm else ("#fda4af" if big_drop else "#cbd5e1"))
        parts.append(f'<line x1="{min(x_ci, x_f1):.1f}" y1="{y}" x2="{max(x_ci, x_f1):.1f}" y2="{y}" stroke="{bar_color}" stroke-width="7" stroke-linecap="round"/>')

        # Gap label above bar (for notable drops)
        if big_drop:
            mid = (x_ci + x_f1) / 2.0
            parts.append(f'<text x="{mid:.1f}" y="{y - 9}" text-anchor="middle" font-family="var(--font-mono)" font-size="10.5" font-weight="700" fill="#be123c">{delta:.1f} pp</text>')

        # Macro Accuracy dot (circle)
        parts.append(f'<circle cx="{x_ci:.1f}" cy="{y}" r="5.5" fill="#475569" stroke="#ffffff" stroke-width="1.5"/>')

        # Curve Fidelity diamond
        f1_fill = "#059669" if is_dc else ("#4f46e5" if is_vlm else "#e11d48")
        d_pts = f"{x_f1:.1f},{y - 6.8} {x_f1 + 6.8:.1f},{y} {x_f1:.1f},{y + 6.8} {x_f1 - 6.8:.1f},{y}"
        parts.append(f'<polygon points="{d_pts}" fill="{f1_fill}" stroke="#ffffff" stroke-width="1.3"/>')

        # Value labels outside endpoints (clean non-overlapping positioning)
        if x_f1 <= x_ci:
            parts.append(f'<text x="{x_f1 - 11:.1f}" y="{y + 4}" text-anchor="end" font-family="var(--font-mono)" font-size="11" font-weight="700" fill="{f1_fill}">{r["f1"]:.1f}%</text>')
            parts.append(f'<text x="{x_ci + 10:.1f}" y="{y + 4}" text-anchor="start" font-family="var(--font-mono)" font-size="10.8" fill="#475569">{r["ci"]:.1f}%</text>')
        else:
            parts.append(f'<text x="{x_ci - 10:.1f}" y="{y + 4}" text-anchor="end" font-family="var(--font-mono)" font-size="10.8" fill="#475569">{r["ci"]:.1f}%</text>')
            parts.append(f'<text x="{x_f1 + 11:.1f}" y="{y + 4}" text-anchor="start" font-family="var(--font-mono)" font-size="11" font-weight="700" fill="{f1_fill}">{r["f1"]:.1f}%</text>')

        # Right stats: Numerical Error (NMAE) & Density
        nmae_color = "#047857" if r["nmae"] < 1.0 else ("#b45309" if r["nmae"] < 5.0 else "#be123c")
        parts.append(f'<text x="768" y="{y + 4}" text-anchor="start" font-family="var(--font-mono)" font-size="12" font-weight="700" fill="{nmae_color}">{r["nmae"]:.2f}%</text>')
        parts.append(f'<text x="874" y="{y + 4}" text-anchor="start" font-family="var(--font-mono)" font-size="11.5" fill="#475569">{esc(r["density"])}</text>')

    parts.append("</svg>")
    return "\n".join(parts)


def build_home(domain: str, data: dict[str, Any]) -> tuple[str, str]:
    site_url = f"https://{domain}"
    parsers = data["parsers"]["systems"]
    vlms = data["vlm"]["models"]
    pb2 = data["parsebench2"]
    astra = next(m for m in vlms if m["id"] == "gpt-6.2-astra--max")

    json_ld = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": "OpenChartBench — Objective Chart-to-Data Extraction Benchmark",
        "alternateName": "OpenChartBench",
        "description": (
            "Open scientific benchmark evaluating exact numerical data recovery from 2D line charts across "
            "38 AI models and document parsers on 190 CC BY 4.0 charts (from a 2,000-chart corpus) and ParseBench 2."
        ),
        "url": f"{site_url}/",
        "version": "1.0",
        "datePublished": "2026-12-18",
        "dateModified": LAST_UPDATED,
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "isAccessibleForFree": True,
        "creator": {"@type": "Organization", "name": MAINTAINER_NAME, "url": MAINTAINER_URL},
        "distribution": [
            {"@type": "DataDownload", "name": "Document Parsers Live (of190)", "encodingFormat": "application/json", "contentUrl": f"{site_url}/data/parsers_leaderboard.json"},
            {"@type": "DataDownload", "name": "Frontier VLMs + DeepChart (of190)", "encodingFormat": "application/json", "contentUrl": f"{site_url}/data/leaderboard_vlm.json"},
            {"@type": "DataDownload", "name": "Per-Chart 190 Audit JSON", "encodingFormat": "application/json", "contentUrl": f"{site_url}/data/per_chart_190.json"},
            {"@type": "DataDownload", "name": "ParseBench 2 Pure-Line 121 JSON", "encodingFormat": "application/json", "contentUrl": f"{site_url}/data/parsebench2_121.json"},
        ],
    }

    dumbbell_svg = render_metric_illusion_dumbbell_svg(parsers, astra)

    # Headline 6-row static table (5 live parsers + GPT 6.2 Astra max frontier reference)
    headline_rows_html = []
    for s in parsers:
        is_dc = s["id"] == "deepchart"
        f1 = s["f1_h5_pct_mean"]
        nm = s["nmae_penalized_pct_mean"]
        f1_cls = "val-best" if f1 >= 90 else ("val-warn" if f1 >= 70 else "val-bad")
        nm_cls = "val-best" if nm < 1.0 else ("val-warn" if nm < 5.0 else "val-bad")
        med_pts = int(round(float(s.get("median_pts_per_series", 0))))
        headline_rows_html.append(f"""
        <tr class="{"row-highlight" if is_dc else ""}">
          <td>
            <span class="sys-name">{esc(s["label"])}</span>
            <span class="sys-sub">{s["valid"]}/{s["n_charts"]} valid · {med_pts} median pts/curve</span>
          </td>
          <td class="num {"val-best" if is_dc else ""}">{s["chartinfo_pct_mean"]:.1f}%</td>
          <td class="num {f1_cls}">{f1:.1f}%</td>
          <td class="num {nm_cls}">{nm:.2f}%</td>
          <td class="num">{s["mean_latency_s"]:.1f} s · ${s["list_usd_per_image"]:.3f}</td>
        </tr>""")

    headline_rows_html.append(f"""
        <tr style="background:#f8fafc;">
          <td>
            <span class="sys-name">GPT 6.2 Astra (Max)</span> <span class="badge" style="margin-left:6px;">Frontier VLM Ref</span>
            <span class="sys-sub">Highest tight-fidelity ceiling (unconstrained cost &amp; time)</span>
          </td>
          <td class="num">{astra["chartinfo_pct"]:.1f}%</td>
          <td class="num val-best">{astra["f1_h5_pct"]:.1f}%</td>
          <td class="num val-best">{astra["nmae_penalized_pct"]:.2f}%</td>
          <td class="num">{astra["mean_seconds"]:.0f} s · ${astra["price_usd"]:.2f}</td>
        </tr>""")

    providers = sorted({m["provider"] for m in vlms})
    prov_opts = "".join(f'<option value="{esc(p)}">{esc(p)}</option>' for p in providers)

    embedded_data = json.dumps(
        {"parsers": data["parsers"], "vlm": data["vlm"], "parsebench2": data["parsebench2"]},
        separators=(",", ":"),
        ensure_ascii=False,
    ).replace("</", "<\\/")

    body_html = f"""
    <!-- HERO -->
    <section class="hero hero-home">
      <canvas id="ocb-hero-canvas" class="hero-canvas" aria-hidden="true"></canvas>
      <div class="container hero-grid">
        <div class="hero-copy">
          <div class="eyebrow"><span class="eyebrow-dot"></span>Open Benchmark · Scientific &amp; Financial Charts</div>
          <h1>Can AI actually read the numbers inside a chart?</h1>
          <p class="hero-lead">
            OpenChartBench tests <strong>38 AI models and document parsers</strong> on recovering exact numerical data from
            <strong>190 real-style scientific &amp; financial line charts</strong> (sampled from a 2,000-chart corpus built from 112 scientific recipes across 8 disciplines).
          </p>
          <div class="hero-actions">
            <a href="try/" class="btn btn-emerald">Test on Your Own 20 Charts (Free) →</a>
            <a href="paper/" class="btn btn-primary">Read the Paper (arXiv)</a>
            <a href="{esc(GITHUB_HARNESS_URL)}" class="btn" target="_blank" rel="noopener">Open-Source Repo &amp; Data ↗</a>
          </div>
        </div>

        <div class="hero-viz-card" aria-hidden="true">
          <div class="hero-viz-head">
            <span class="hero-viz-title">GROUND TRUTH vs. EXTRACTED CURVES</span>
            <span class="hero-viz-badge">±0.5% Tolerance</span>
          </div>
          <svg class="hero-viz-svg" viewBox="0 0 420 220" fill="none" xmlns="http://www.w3.org/2000/svg">
            <defs>
              <linearGradient id="ocbAreaEm" x1="0%" y1="0%" x2="0%" y2="100%">
                <stop offset="0%" stop-color="#059669" stop-opacity="0.16" />
                <stop offset="100%" stop-color="#059669" stop-opacity="0" />
              </linearGradient>
              <linearGradient id="ocbScanFill" x1="0%" y1="0%" x2="100%" y2="0%">
                <stop offset="0%" stop-color="#4f46e5" stop-opacity="0" />
                <stop offset="100%" stop-color="#4f46e5" stop-opacity="0.11" />
              </linearGradient>
            </defs>
            <!-- Calibrated scientific grid -->
            <g stroke="#e2e8f0" stroke-width="1">
              <line x1="42" y1="24" x2="396" y2="24" />
              <line x1="42" y1="68" x2="396" y2="68" stroke-dasharray="3 4" />
              <line x1="42" y1="112" x2="396" y2="112" stroke-dasharray="3 4" />
              <line x1="42" y1="156" x2="396" y2="156" stroke-dasharray="3 4" />
              <line x1="42" y1="194" x2="396" y2="194" stroke="#cbd5e1" />
              <line x1="42" y1="20" x2="42" y2="194" stroke="#cbd5e1" />
              <line x1="130" y1="24" x2="130" y2="194" stroke-dasharray="3 5" />
              <line x1="218" y1="24" x2="218" y2="194" stroke-dasharray="3 5" />
              <line x1="306" y1="24" x2="306" y2="194" stroke-dasharray="3 5" />
              <line x1="396" y1="24" x2="396" y2="194" stroke-dasharray="3 5" />
            </g>
            <!-- Axis ticks -->
            <g font-family="JetBrains Mono, monospace" font-size="9" fill="#64748b">
              <text x="34" y="28" text-anchor="end">1.0</text>
              <text x="34" y="116" text-anchor="end">0.5</text>
              <text x="34" y="196" text-anchor="end">0.0</text>
              <text x="42" y="210">0</text>
              <text x="124" y="210">25</text>
              <text x="212" y="210">50</text>
              <text x="300" y="210">75</text>
              <text x="382" y="210">100</text>
            </g>
            <!-- Tight tolerance band around Ground Truth -->
            <path d="M46 168 C82 160, 108 82, 146 66 C182 50, 206 128, 248 118 C288 108, 316 38, 356 44 C374 47, 386 64, 394 74" stroke="#059669" stroke-opacity="0.14" stroke-width="11" stroke-linecap="round" />
            <path d="M46 168 C82 160, 108 82, 146 66 C182 50, 206 128, 248 118 C288 108, 316 38, 356 44 C374 47, 386 64, 394 74 L394 194 L46 194 Z" fill="url(#ocbAreaEm)" />
            <!-- Ground Truth reference curve -->
            <path d="M46 168 C82 160, 108 82, 146 66 C182 50, 206 128, 248 118 C288 108, 316 38, 356 44 C374 47, 386 64, 394 74" stroke="#0f172a" stroke-opacity="0.28" stroke-width="3.2" stroke-linecap="round" />
            <!-- Sparse parser chord guess (cuts across peaks!) -->
            <polyline points="46,168 116,104 176,94 252,120 330,78 394,74" stroke="#d97706" stroke-width="2" stroke-dasharray="5 4" stroke-linejoin="round" />
            <g fill="#ffffff" stroke="#d97706" stroke-width="1.8">
              <circle cx="116" cy="104" r="3.2" />
              <circle cx="176" cy="94" r="3.2" />
              <circle cx="252" cy="120" r="3.2" />
              <circle cx="330" cy="78" r="3.2" />
            </g>
            <!-- High-fidelity extracted curve hugging ground truth -->
            <path d="M46 168 C82 160, 108 82, 146 66 C182 50, 206 128, 248 118 C288 108, 316 38, 356 44 C374 47, 386 64, 394 74" stroke="#059669" stroke-width="2.2" stroke-linecap="round" />
            <g fill="#059669" stroke="#ffffff" stroke-width="1.2">
              <circle cx="88" cy="134" r="2.8" />
              <circle class="ocb-pulse" cx="146" cy="66" r="3.8" />
              <circle cx="196" cy="96" r="2.8" />
              <circle cx="248" cy="118" r="3.2" />
              <circle cx="300" cy="74" r="2.8" />
              <circle class="ocb-pulse-2" cx="356" cy="44" r="3.8" />
            </g>
            <!-- Residual error callout on missed peak -->
            <line x1="146" y1="68" x2="146" y2="99" stroke="#e11d48" stroke-width="1.4" stroke-dasharray="2 2" />
            <rect x="152" y="128" width="110" height="20" rx="5" fill="#fffbeb" stroke="#fde68a" />
            <text x="160" y="141" font-family="JetBrains Mono, monospace" font-size="9" font-weight="600" fill="#b45309">Sparse: 6–11 pts</text>
            <rect x="242" y="16" width="144" height="20" rx="5" fill="#ecfdf5" stroke="#a7f3d0" />
            <text x="250" y="29" font-family="JetBrains Mono, monospace" font-size="9" font-weight="600" fill="#047857">Tight F1@5 · 94.7%</text>
            <!-- Sweeping evaluation caliper bar -->
            <g class="ocb-scan-x">
              <rect x="74" y="22" width="28" height="172" fill="url(#ocbScanFill)" />
              <line x1="102" y1="22" x2="102" y2="194" stroke="#4f46e5" stroke-opacity="0.6" stroke-width="1.3" stroke-dasharray="3 3" />
            </g>
          </svg>
          <div class="hero-viz-foot">
            <span><strong>38</strong> systems</span>
            <span><strong>190</strong> charts</span>
            <span><strong>8</strong> disciplines</span>
            <span><strong>CC BY 4.0</strong></span>
          </div>
        </div>
      </div>
    </section>

    <!-- CHAPTER 1: HOW WE SCORE (IN PLAIN ENGLISH) -->
    <section class="section" id="metrics">
      <div class="container">
        <div class="chapter-eyebrow">01 · How We Score (In Plain English)</div>
        <h2>Three questions we ask about every extracted chart</h2>
        <p class="section-desc">
          Every system sees only the raw chart image. Before looking at any scores, here is what each metric actually means.
        </p>

        <div class="metric-cards">
          <div class="metric-card metric-card-slate">
            <div class="metric-card-top">
              <span class="metric-icon" aria-hidden="true">
                <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
                  <path d="M3 18C7 10 12 6 21 9" stroke="#94a3b8" stroke-width="2" stroke-dasharray="3 3" stroke-linecap="round"/>
                  <path d="M3 17C7 11 12 8 21 10" stroke="#0f172a" stroke-width="2.2" stroke-linecap="round"/>
                </svg>
              </span>
              <span class="badge">ChartInfo 6b · ICPR Standard</span>
            </div>
            <h3>Macro Accuracy</h3>
            <p class="metric-q">Did the model find the right curves and roughly the right overall shape?</p>
            <p class="metric-hint">The standard benchmark score—useful as a baseline, but forgiving even if a system only guesses a few sparse points.</p>
          </div>

          <div class="metric-card metric-card-emerald">
            <div class="metric-card-top">
              <span class="metric-icon" aria-hidden="true">
                <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
                  <path d="M3 17C7 7 13 6 16 12C18 16 20 9 21 7" stroke="#cbd5e1" stroke-width="6" stroke-linecap="round"/>
                  <path d="M3 17C7 7 13 6 16 12C18 16 20 9 21 7" stroke="#059669" stroke-width="2" stroke-linecap="round"/>
                </svg>
              </span>
              <span class="badge badge-indigo">Tight F1@5</span>
            </div>
            <h3>Curve Fidelity</h3>
            <p class="metric-q">Do the extracted points actually hug the real curve closely (0.5% plot-width tolerance)?</p>
            <p class="metric-hint">Catches models that guess only 6–13 sparse points, cut corners across log axes, or clip sharp peaks.</p>
          </div>

          <div class="metric-card metric-card-crimson">
            <div class="metric-card-top">
              <span class="metric-icon" aria-hidden="true">
                <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
                  <path d="M4 18H20" stroke="#94a3b8" stroke-width="1.6" stroke-linecap="round"/>
                  <path d="M7 18V10M12 18V7M17 18V13" stroke="#e11d48" stroke-width="2.4" stroke-linecap="round"/>
                </svg>
              </span>
              <span class="badge badge-crimson">Penalized NMAE ↓</span>
            </div>
            <h3>Numerical Error</h3>
            <p class="metric-q">If you compute spreads, averages, or regressions from the output, how far off are the numbers?</p>
            <p class="metric-hint">Lower is better. Any missing segment of a curve is penalized at 100% error so partial guesses cannot game the score.</p>
          </div>
        </div>

        <p style="font-size:13.2px;color:var(--ink-muted);margin:14px 0 0;">
          Why these 3 metrics? Full mathematical equations, synthetic corpus construction, and subgroup difficulty slices →
          <a href="paper/">Read the Paper</a> or <a href="methodology/">Methodology</a>.
        </p>
      </div>
    </section>

    <!-- CHAPTER 2: FINDING 1 — THE METRIC ILLUSION (DUMBBELL SVG) -->
    <section class="section section-tinted" id="finding-1">
      <div class="container">
        <div class="chapter-eyebrow">02 · Finding 1</div>
        <h2>The Metric Illusion: Coarse scores hide sparse, inaccurate curves</h2>
        <p class="section-desc" style="margin-bottom:18px;">
          Comparing each system's <strong>Macro Accuracy</strong> (gray circle) against its <strong>Tight Curve Fidelity</strong> (colored diamond) across all 190 charts.
        </p>

        <div class="figure-card">
          <div class="mobile-scroll-cue">&larr; Swipe figure horizontally to inspect &rarr;</div>
          <div class="figure-svg-scroll">{dumbbell_svg}</div>
          <p class="figure-takeaway">
            Commercial document parsers score <strong>82–91%</strong> on coarse metrics, then drop by <strong>16 to 37 percentage points</strong> when measured on tight curve fidelity—because table-based parsers emit only <strong>6–11 median guessed points per curve</strong>.
            <strong>DeepChart</strong> holds <strong>96.4% → 94.7%</strong> (<strong>0.68%</strong> numerical error) with <strong>677</strong> median points per curve.
          </p>
        </div>
      </div>
    </section>

    <!-- CHAPTER 3: FINDING 2 — ACCURACY VS. COST & SPEED -->
    <section class="section" id="finding-2">
      <div class="container">
        <div class="section-header">
          <div>
            <div class="chapter-eyebrow">03 · Finding 2</div>
            <h2>Accuracy vs. Cost &amp; Speed across all 38 systems</h2>
            <p class="section-desc">Hover or tap any dot to inspect exact scores, speed, and public API price for all 38 evaluated models and parsers.</p>
          </div>
          <div class="pill-group" role="group" aria-label="Pareto view">
            <button class="pill active" data-pareto-mode="f1_cost">Tight Fidelity vs. Cost</button>
            <button class="pill" data-pareto-mode="f1_latency">Tight Fidelity vs. Speed</button>
            <button class="pill" data-pareto-mode="ci_cost">Macro Accuracy</button>
          </div>
        </div>

        <div class="figure-card">
          <div class="mobile-scroll-cue">&larr; Swipe chart horizontally to inspect &rarr;</div>
          <div id="plot-unified" class="plot-svg-wrap"></div>
          <div class="plot-legend">
            <span class="legend-item"><span class="legend-dot diamond" style="background:#059669"></span>DeepChart</span>
            <span class="legend-item"><span class="legend-dot square" style="background:#d97706"></span>Commercial Document Parsers</span>
            <span class="legend-item"><span class="legend-dot" style="background:#0f172a"></span>OpenAI</span>
            <span class="legend-item"><span class="legend-dot" style="background:#7c3aed"></span>Anthropic</span>
            <span class="legend-item"><span class="legend-dot" style="background:#2563eb"></span>Google</span>
            <span class="legend-item"><span class="legend-dot" style="background:#0891b2"></span>Moonshot</span>
            <span class="legend-item"><span class="legend-dot" style="background:#db2777"></span>Qwen</span>
            <span class="legend-item"><span class="legend-dot" style="background:#65a30d"></span>Meta</span>
            <span class="legend-item"><span class="legend-dot" style="background:#64748b"></span>DeepSeek</span>
          </div>
          <p class="figure-takeaway">
            <strong>DeepChart</strong> matches frontier reasoning models at <strong>264× lower cost</strong> (<code>$0.003</code> vs. <code>$0.79</code>) and <strong>134× lower latency</strong> (<code>2.5 s</code> vs. <code>333 s</code>), while beating every commercial document parser by <strong>+20 pp</strong> on tight curve fidelity.
          </p>
        </div>
      </div>
    </section>

    <!-- CHAPTER 4: AT-A-GLANCE RESULTS + EXPANDABLE DEEP DIVES + ARENA CTA -->
    <section class="section section-tinted" id="results">
      <div class="container">
        <div class="section-header">
          <div>
            <div class="chapter-eyebrow">04 · At-a-Glance Results</div>
            <h2>Headline Summary (190 Charts)</h2>
            <p class="section-desc">Live document parsers evaluated Dec 2026 under each vendor's highest chart-extraction tier, plus the top frontier reasoning VLM for reference.</p>
          </div>
          <a href="explorer/?filter=dc_loses" class="btn btn-sm">Audit Where DeepChart Loses (20) →</a>
        </div>

        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>System</th>
                <th class="num">Macro Accuracy<span class="sys-sub" style="text-transform:none;font-weight:400;">ChartInfo 6b</span></th>
                <th class="num">Curve Fidelity<span class="sys-sub" style="text-transform:none;font-weight:400;">Tight F1@5</span></th>
                <th class="num">Numerical Error<span class="sys-sub" style="text-transform:none;font-weight:400;">Pen. NMAE ↓</span></th>
                <th class="num">Speed &amp; Cost<span class="sys-sub" style="text-transform:none;font-weight:400;">Avg latency · $/chart</span></th>
              </tr>
            </thead>
            <tbody>
              {"".join(headline_rows_html)}
            </tbody>
          </table>
        </div>

        <!-- Expandable Deep Dives (Collapsed by default to keep / calm and uncluttered) -->
        <div class="deep-dive-stack">
          <details class="deep-dive">
            <summary>
              <span><span class="summary-caret">▸</span>Show all 34 Frontier VLMs + DeepChart (searchable full table)</span>
              <span class="badge">34 systems</span>
            </summary>
            <div class="deep-dive-body">
              <div class="filter-row">
                <input type="search" id="vlm-search" class="search-input" placeholder="Search model or provider…" aria-label="Search models" />
                <select id="vlm-provider" class="select-input" aria-label="Filter provider">
                  <option value="all">All Providers (8)</option>
                  {prov_opts}
                </select>
                <span id="vlm-count" style="font-size:12.4px;color:var(--ink-muted);margin-left:auto;">Showing 34 of 34 systems</span>
              </div>
              <div class="table-wrap">
                <table class="data-table" id="table-vlm">
                  <thead>
                    <tr>
                      <th class="num">#</th>
                      <th data-sort-key="label" data-default-dir="asc">System <span class="sort-ind">⇅</span></th>
                      <th data-sort-key="effort" data-default-dir="asc">Effort <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="chartinfo">Macro Acc. <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="f1_h5">Fidelity F1@5 <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="nmae" data-default-dir="asc">Error NMAE ↓ <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="latency" data-default-dir="asc">Speed ↓ <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="price" data-default-dir="asc">Cost ↓ <span class="sort-ind">⇅</span></th>
                    </tr>
                  </thead>
                  <tbody></tbody>
                </table>
              </div>
              <p style="font-size:12px;color:var(--ink-muted);margin:8px 0 0;">* Gemini 4 Carbon (High) price is a verified lower bound.</p>
            </div>
          </details>

          <details class="deep-dive">
            <summary>
              <span><span class="summary-caret">▸</span>Show ParseBench 2 PDF Cross-Suite (121 PDFs — #1 LlamaParse 92.45 vs #2 DeepChart 88.23)</span>
              <span class="badge">10 systems</span>
            </summary>
            <div class="deep-dive-body">
              <p style="font-size:13.2px;color:var(--ink-secondary);margin:0 0 12px;">
                121 pure-line PDF pages (254 line charts) from ParseBench 2 scored with unmodified upstream <code>chart_next.py</code>.
                <strong>LlamaParse (Agentic Plus)</strong> leads overall (92.45) on multi-panel PDF pages; <strong>DeepChart</strong> ranks #2 (88.23) at 16× lower cost and 2.5× lower median latency.
              </p>
              <div class="table-wrap">
                <table class="data-table" id="table-pb2">
                  <thead>
                    <tr>
                      <th class="num">#</th>
                      <th data-sort-key="label" data-default-dir="asc">System <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="pure_line_121">All 121 PDFs <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="single_line_71">Single-Line (71) <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="multi_line_50">Multi-Line (50) <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="median_latency_s" data-default-dir="asc">Med Speed ↓ <span class="sort-ind">⇅</span></th>
                      <th class="num" data-sort-key="cost_per_page_usd" data-default-dir="asc">Cost / Page ↓ <span class="sort-ind">⇅</span></th>
                    </tr>
                  </thead>
                  <tbody></tbody>
                </table>
              </div>
            </div>
          </details>
        </div>

        <!-- Prominent Interactive Arena Banner -->
        <div class="arena-banner" style="margin-top:26px;">
          <svg class="arena-banner-fx" viewBox="0 0 420 200" fill="none" aria-hidden="true">
            <g stroke="#ffffff" stroke-opacity="0.08" stroke-width="1">
              <line x1="20" y1="40" x2="400" y2="40" />
              <line x1="20" y1="90" x2="400" y2="90" />
              <line x1="20" y1="140" x2="400" y2="140" />
              <line x1="110" y1="20" x2="110" y2="180" stroke-dasharray="3 5" />
              <line x1="220" y1="20" x2="220" y2="180" stroke-dasharray="3 5" />
              <line x1="330" y1="20" x2="330" y2="180" stroke-dasharray="3 5" />
            </g>
            <path d="M32 152 C92 140, 140 82, 204 70 C264 58, 316 96, 392 34" stroke="#34d399" stroke-opacity="0.65" stroke-width="2.4" />
            <path d="M32 162 C98 150, 152 118, 214 108 C274 98, 326 116, 392 78" stroke="#818cf8" stroke-opacity="0.5" stroke-width="1.8" stroke-dasharray="5 5" />
            <circle cx="204" cy="70" r="4" fill="#34d399" />
            <circle cx="392" cy="34" r="4.5" fill="#34d399" />
          </svg>
          <div class="arena-banner-copy">
            <div class="eyebrow arena-eyebrow" style="margin-bottom:8px;"><span class="eyebrow-dot"></span>Verify on Your Own Data · No Login Required</div>
            <h2>Don't take a table's word for it</h2>
            <p>
              Upload up to <strong>20 of your own charts free</strong> per day to inspect extracted curves visually, or vote blind Solution A vs. Solution B in our live multi-provider Arena to see which parser wins for your eye.
            </p>
          </div>
          <a href="try/" class="btn btn-emerald arena-cta-btn">Open 20-Chart Tester &amp; Arena →</a>
        </div>
      </div>
    </section>

    <!-- CHAPTER 5: GO DEEPER -->
    <section class="section" id="go-deeper">
      <div class="container">
        <div class="chapter-eyebrow">05 · Go Deeper</div>
        <h2 style="margin-bottom:16px;">Full Paper, Chart Explorer &amp; Open-Source Harness</h2>
        <div class="deeper-grid">
          <a href="paper/" class="deeper-card">
            <div>
              <h3>Read the Paper</h3>
              <p>How we built the 2,000-chart corpus from 112 scientific recipes across 8 disciplines, exact metric equations, subgroup slices (<span style="color:var(--indigo);">methodology</span>), and full error analysis.</p>
            </div>
            <span class="deeper-cta">Open Technical Report &amp; BibTeX →</span>
          </a>
          <a href="explorer/" class="deeper-card">
            <div>
              <h3>Inspect Every Chart (190)</h3>
              <p>Browse all 190 native CC BY 4.0 PNGs, per-chart scores for all 5 document parsers, and the exact 20 charts where DeepChart loses.</p>
            </div>
            <span class="deeper-cta">Launch Per-Chart Explorer →</span>
          </a>
          <a href="{esc(GITHUB_HARNESS_URL)}" class="deeper-card" target="_blank" rel="noopener">
            <div>
              <h3>Reproduce on GitHub</h3>
              <p>MIT evaluation code, CC BY 4.0 images, archived predictions for all 38 systems, 1-command reproduction CLI, and live Arena vendor sponsorship.</p>
            </div>
            <span class="deeper-cta">cvil-ai/chart-eval-harness ↗</span>
          </a>
        </div>
        <p style="font-size:13px;color:var(--ink-muted);margin:14px 0 0;">
          Building a parser or vision model? <a href="submit/">Submit a run via PR</a> or <a href="submit/#sponsor">sponsor a free 20-chart/day live slot on /try/</a> · <a href="methodology/">Full Methodology &amp; Subgroups</a>.
        </p>
      </div>
    </section>

    <div id="plot-tooltip" class="plot-tooltip" role="tooltip"></div>
    <script>window.OCB_DATA = {embedded_data};</script>
    """

    extra_head = f'<script type="application/ld+json">{json.dumps(json_ld, ensure_ascii=False).replace("</", "<\\/")}</script>'
    html_out = render_page_shell(
        domain=domain,
        title=f"{SITE_NAME} — Can AI Read the Numbers Inside a Chart?",
        description="OpenChartBench tests 38 AI models and document parsers on recovering exact numerical data from 190 real-style scientific and financial line charts. Test up to 20 of your own charts free.",
        canonical_path="/",
        md_path="/index.md",
        active_nav="home",
        rel_root="",
        body_html=body_html,
        extra_head=extra_head,
    )

    md_lines = [
        f"# {SITE_NAME} — Can AI actually read the numbers inside a chart?",
        "",
        f"Canonical URL: {site_url}/ (redirects: {', '.join(REDIRECT_DOMAINS)})",
        f"Paper: {site_url}/paper/ · GitHub Repo & Data: {GITHUB_HARNESS_URL} · Try 20 Charts Free: {site_url}/try/",
        "",
        "## 01. How We Score (In Plain English)",
        "- **Macro Accuracy (`ChartInfo 6b`, ICPR standard):** Did the model find the right curves and roughly the right overall shape? (Forgiving even if a system guesses a few sparse points.)",
        "- **Curve Fidelity (`Tight F1@5`):** Do the extracted points actually hug the real curve closely (0.5% plot-width tolerance)? (Catches models that emit 6–13 sparse points or clip peaks.)",
        "- **Numerical Error (`Penalized NMAE`, lower is better):** If you compute spreads, averages, or regressions from the output, how far off are the numbers? (Penalizes missing curve segments at 100% error.)",
        "",
        "## 02. Finding 1 — The Metric Illusion (190 Charts)",
        "Commercial document parsers score 82–91% on coarse Macro Accuracy, then drop by 16–37 pp on tight Curve Fidelity because table-based parsers emit only 6–11 median points per curve. DeepChart holds 96.4% → 94.7% (0.68% error, 677 median pts/curve).",
        "",
        "## 03. Finding 2 — Accuracy vs. Cost & Speed",
        "DeepChart matches frontier reasoning models at 264× lower cost ($0.003 vs. $0.79) and 134× lower latency (2.5 s vs. 333 s), while beating every commercial document parser by +20 pp on tight curve fidelity.",
        "",
        "## 04. At-a-Glance Headline Results (190 Charts)",
        "",
        "| System | Macro Accuracy (ChartInfo 6b) | Curve Fidelity (Tight F1@5) | Numerical Error (Pen. NMAE) | Avg Speed & Cost | Median pts/series |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for s in parsers:
        med_pts = int(round(float(s.get("median_pts_per_series", 0))))
        md_lines.append(
            f"| {s['label']} | {s['chartinfo_pct_mean']:.2f}% | {s['f1_h5_pct_mean']:.2f}% | "
            f"{s['nmae_penalized_pct_mean']:.3f}% | {s['mean_latency_s']:.2f} s · ${s['list_usd_per_image']:.4f} | {med_pts} |"
        )
    md_lines.append(
        f"| GPT 6.2 Astra (Max) [Frontier VLM Ref] | {astra['chartinfo_pct']:.2f}% | {astra['f1_h5_pct']:.2f}% | "
        f"{astra['nmae_penalized_pct']:.3f}% | {astra['mean_seconds']:.1f} s · ${astra['price_usd']:.3f} | — |"
    )

    md_lines += [
        "",
        "## 05. Cross-Suite & Go Deeper",
        f"- ParseBench 2 (`pure_line_121`, 121 PDFs): #1 LlamaParse (Agentic Plus) `92.45` vs #2 DeepChart `88.23` (JSON: {site_url}/data/parsebench2_121.json)",
        f"- All 34 Frontier VLMs + DeepChart JSON: {site_url}/data/leaderboard_vlm.json",
        f"- Test Your Own 20 Charts (Free) & Blind Arena: {site_url}/try/",
        f"- Per-Chart Explorer (all 190 charts + Where DeepChart Loses): {site_url}/explorer/",
        f"- Technical Paper & BibTeX: {site_url}/paper/",
        f"- Methodology & Subgroup Breakdown: {site_url}/methodology/",
        f"- Submit a Run or Sponsor a Live Vendor Slot: {site_url}/submit/",
    ]
    return html_out, "\n".join(md_lines) + "\n"


# =============================================================================
# Page 2: NEW Flagship /try/ — 20-Chart Free Batch Tester & Blind Arena
# =============================================================================
def build_try(domain: str, data: dict[str, Any]) -> tuple[str, str]:
    site_url = f"https://{domain}"

    body_html = """
    <section class="hero hero-compact">
      <div class="container">
        <div class="eyebrow">Live Chart Tester &amp; Head-to-Head Arena · No Login Required</div>
        <h1 style="font-size:clamp(24px,3.2vw,36px);">Test on Your Own 20 Charts (Free) or Run a Blind Arena</h1>
        <p class="hero-lead" style="margin-bottom:0;">
          Upload up to <strong>20 chart images per day for free</strong> to inspect live extracted curves, compare outputs side-by-side, and vote on which solution performs best on average for your charts.
        </p>
      </div>
    </section>

    <section class="section">
      <div class="container">
        <div class="tabs-nav" role="tablist">
          <button class="tab-btn active" data-tab="upload" role="tab">Your Charts (20 Free/Day)</button>
          <button class="tab-btn" data-tab="arena" role="tab">Blind Arena (5 Parsers) <span class="tab-count">12</span></button>
        </div>

        <!-- TAB A: Custom 20-Chart Batch Uploader -->
        <div class="tab-panel active" data-tab-panel="upload">
          <div class="solutions-bar" aria-label="Available live extraction providers">
            <span style="font-size:12px;font-weight:650;text-transform:uppercase;letter-spacing:0.04em;color:var(--ink-muted);margin-right:4px;">Solutions:</span>
            <label class="solution-slot live">
              <input type="checkbox" checked disabled />
              <span class="dot-live"></span>
              <strong>DeepChart</strong>
              <span class="slot-tag">Live · Free (20/day sponsored by CVIL)</span>
            </label>
            <div class="solution-slot" title="Open for Reducto to sponsor a free 20/day key">
              <span>Reducto (r-1 + Chart Agent)</span>
              <span class="slot-tag">Vendor slot open</span>
            </div>
            <div class="solution-slot" title="Open for LlamaIndex to sponsor a free 20/day key">
              <span>LlamaParse (Agentic Plus v2)</span>
              <span class="slot-tag">Vendor slot open</span>
            </div>
            <div class="solution-slot" title="Open for Extend to sponsor a free 20/day key">
              <span>Extend 2.5</span>
              <span class="slot-tag">Vendor slot open</span>
            </div>
            <div class="solution-slot" title="Open for Pulse to sponsor a free 20/day key">
              <span>Pulse (Ultra-2)</span>
              <span class="slot-tag">Vendor slot open</span>
            </div>
            <a href="../submit/#sponsor" style="font-size:12.2px;font-weight:600;margin-left:auto;">Sponsor a live slot →</a>
          </div>

          <div class="quota-bar-wrap">
            <div>
              <div id="quota-text" style="font-size:13.4px;color:var(--ink);"><strong>0 / 20</strong> free charts used today · 20 remaining (no login required)</div>
              <div style="font-size:11.8px;color:var(--ink-muted);">Images are sent directly from your browser to <code>POST https://api.cvil.ai/v1/extract</code>. No account needed.</div>
            </div>
            <div class="quota-track" aria-hidden="true"><div id="quota-fill" class="quota-fill" style="width:0%"></div></div>
          </div>

          <div id="upload-winner-summary" class="winner-summary" style="display:none;">
            <div class="winner-summary-text"></div>
            <button id="btn-export-upload-report" class="btn btn-sm">Export Session JSON</button>
          </div>

          <div id="upload-dropzone" class="dropzone" tabindex="0" role="button" aria-label="Upload chart images">
            <p class="dropzone-title">Drop up to 20 chart images here, or click to select files</p>
            <p class="dropzone-sub">Supports PNG, JPG, and WebP 2D line charts. Compare against any other tool by pasting its JSON or CSV after extraction.</p>
            <input id="upload-file-input" type="file" accept="image/png,image/jpeg,image/webp" multiple style="display:none;" />
            <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;" onclick="event.stopPropagation()">
              <button type="button" class="btn btn-primary btn-sm" onclick="document.getElementById('upload-file-input').click()">Choose Images</button>
              <button type="button" id="btn-load-samples" class="btn btn-sm">Load 3 Sample Charts</button>
              <button type="button" id="btn-run-batch" class="btn btn-emerald btn-sm" disabled>Run Batch (0 queued)</button>
              <button type="button" id="btn-clear-queue" class="btn btn-sm">Clear Queue</button>
            </div>
          </div>

          <div id="upload-queue" class="queue-list"></div>
        </div>

        <!-- TAB B: Blind Multi-Provider Head-to-Head Arena -->
        <div class="tab-panel" data-tab-panel="arena">
          <div class="controls-bar">
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
              <label for="arena-matchup" style="font-size:13px;font-weight:600;color:var(--ink-secondary);">Matchup:</label>
              <select id="arena-matchup" class="select-input">
                <option value="dc_vs_reducto">DeepChart vs. Reducto (Adv. Chart)</option>
                <option value="dc_vs_llamaparse">DeepChart vs. LlamaParse (Agentic Plus v2)</option>
                <option value="dc_vs_extend">DeepChart vs. Extend 2.5</option>
                <option value="dc_vs_pulse">DeepChart vs. Pulse (Ultra-2)</option>
                <option value="reducto_vs_llamaparse">Reducto vs. LlamaParse v2</option>
                <option value="random_all">Balanced Random Pairs (All 5 Providers)</option>
              </select>
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:13px;color:var(--ink-secondary);cursor:pointer;">
                <input type="checkbox" id="arena-blind-toggle" checked />
                Blind Mode (hide provider names until reveal)
              </label>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button id="btn-arena-reset" class="btn btn-sm">Reset Session</button>
              <button id="btn-arena-export-json" class="btn btn-sm">Export JSON</button>
              <button id="btn-arena-export-csv" class="btn btn-sm">Export CSV</button>
            </div>
          </div>

          <div id="arena-winner-summary" class="winner-summary">
            <div class="winner-summary-text">Loading Arena battles…</div>
            <button id="btn-arena-reveal" class="btn btn-sm btn-reveal">Reveal Names &amp; Scores</button>
          </div>

          <div id="arena-stage" class="arena-stage" data-samples-url="../data/arena_samples.json">
            Loading 12 real multi-provider battles…
          </div>
          <p style="font-size:12.4px;color:var(--ink-muted);margin-top:10px;">
            <span class="arena-shortcuts-line">Keyboard shortcuts: <code>A</code> Solution A wins · <code>B</code> Solution B wins · <code>T</code> Tie · <code>M</code> Both missed · <code>←</code>/<code>→</code> Navigate. </span>
            The 12-chart Arena pack includes real charts where Reducto, LlamaParse, and Extend outperform DeepChart.
          </p>
        </div>

        <!-- Vendor Sponsorship Callout -->
        <div class="callout callout-emerald" style="margin-top:28px;display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;">
          <div>
            <strong>Are you Reducto, LlamaIndex, Extend, Pulse, Kensho/S&amp;P, Unsiloed, or a model lab?</strong><br />
            Sponsor a free 20-chart/day API key so visitors can test your parser live head-to-head on their own charts at your cost and see which provider wins on average.
          </div>
          <a href="../submit/#sponsor" class="btn btn-emerald btn-sm">Sponsor a Vendor Slot →</a>
        </div>
      </div>
    </section>
    """

    html_out = render_page_shell(
        domain=domain,
        title=f"Test on Your Own 20 Charts & Blind Arena — {SITE_NAME}",
        description="Upload up to 20 chart images per day free without login to test live extraction, compare side-by-side in Blind Arena mode, and discover your perceived winner.",
        canonical_path="/try/",
        md_path="/try/index.md",
        active_nav="try",
        rel_root="../",
        body_html=body_html,
        extra_scripts='<script src="../assets/arena.js"></script>',
    )

    md_out = f"""# Test on Your Own 20 Charts (Free) & Blind Arena — {SITE_NAME}

Interactive URL: {site_url}/try/

## 1. Custom 20-Chart Free Batch Tester (No Login Required)
- Upload up to **20 PNG/JPG/WebP charts per day** directly from your browser.
- Live free quota currently sponsored by CVIL for **DeepChart** (`POST https://api.cvil.ai/v1/extract`).
- Visually verify extracted curves plotted side-by-side against your original PNG and export CSV or JSON.
- Paste or attach any other tool's CSV/JSON output on any chart to compare side-by-side and cast per-chart winner votes.

## 2. Blind Head-to-Head Arena (12 Real `of190` Battles)
- Instant multi-provider blind side-by-side comparison across **DeepChart**, **Reducto (r-1 + Adv. Chart Agent)**, **LlamaParse (Agentic Plus v2)**, **Extend 2.5**, and **Pulse (Ultra-2)** backed by `{site_url}/data/arena_samples.json`.
- Vote per chart (`Solution A`, `Solution B`, `Tie`, `Both Missed`), track your aggregate perceived winner across the session, reveal provider names and official metrics at any time, and export your session report as JSON or CSV.

## 3. Sponsor a Live Vendor Slot
Reducto, LlamaIndex, Extend, Pulse, Kensho/S&P, Unsiloed, and frontier model labs can sponsor a rate-limited 20-chart/day key to appear live beside DeepChart on `{site_url}/try/`. See `{site_url}/submit/#sponsor`.
"""
    return html_out, md_out


# =============================================================================
# Page 3: Per-Chart Explorer (/explorer/)
# =============================================================================
def build_explorer(domain: str, data: dict[str, Any]) -> tuple[str, str]:
    site_url = f"https://{domain}"
    charts = data["per_chart"]["charts"]
    losses_05 = sorted([c for c in charts if c["dc_loss_pp"] > 0.5], key=lambda c: -c["dc_loss_pp"])
    sm = data["per_chart"]["summary_means"]
    families = sorted({c["family"] for c in charts})
    log_n = sum(1 for c in charts if c.get("log_axis"))
    cal_n = sum(1 for c in charts if c.get("calendar"))
    dual_n = sum(1 for c in charts if c.get("dual_y"))
    multi3_n = sum(1 for c in charts if (c.get("series_count") or 0) >= 3)

    parser_summary_rows = "".join(
        f"""
              <tr class="{"row-highlight" if key == "deepchart" else ""}">
                <td><span class="sys-name">{esc(label)}</span></td>
                <td class="num"><strong>{sm[key]['chartinfo_pct_mean']:.2f}%</strong></td>
                <td class="num"><strong>{sm[key]['f1_h5_pct_mean']:.2f}%</strong></td>
                <td class="num">{sm[key]['nmae_penalized_pct_mean']:.3f}%</td>
              </tr>"""
        for key, label in [
            ("deepchart", "DeepChart"),
            ("reducto", "Reducto (r-1 + Adv. Chart Agent)"),
            ("llamaparse", "LlamaParse (Agentic Plus v2)"),
            ("extend", "Extend 2.5 (Perf + Adv. Chart)"),
            ("pulse", "Pulse (Ultra-2 + /charts)"),
        ]
    )
    loss_summary_rows = "".join(
        f"""
              <tr>
                <td class="mono">{esc(c['chart_id'])}</td>
                <td>{esc(c['family'])}</td>
                <td class="num">{c['scores']['deepchart']['ci']:.2f}%</td>
                <td>{esc(c['best_comp'])}</td>
                <td class="num">+{c['dc_loss_pp']:.2f} pp</td>
              </tr>"""
        for c in losses_05
    )

    body_html = f"""
    <section class="hero hero-compact">
      <div class="container">
        <div class="eyebrow">Per-Chart Audit · 190 Native PNG Charts (CC BY 4.0)</div>
        <h1 style="font-size:clamp(24px,3vw,34px);">Per-Chart Explorer</h1>
        <p class="hero-lead" style="margin-bottom:0;">
          Inspect every single chart across DeepChart, Reducto, LlamaParse v2, Extend 2.5, and Pulse Ultra-2.
          Click <strong>Where DeepChart Loses</strong> to audit all {len(losses_05)} charts where an external parser scores higher, or click any row to view the original PNG and ground-truth JSON.
        </p>
      </div>
    </section>

    <section class="section">
      <div class="container" id="explorer-root" data-json-url="../data/per_chart_190.json">
        <div class="chip-bar" role="group" aria-label="Quick audit filters">
          <button class="chip active" data-exp-chip="all">All Charts<span class="chip-n"> (190)</span></button>
          <button class="chip chip-loss" data-exp-chip="dc_loses">Where DeepChart Loses (&gt;0.5 pp)<span class="chip-n"></span></button>
          <button class="chip chip-loss" data-exp-chip="dc_loses_strict">Where DeepChart Loses (&gt;0 pp)<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="reducto_wins">Reducto Wins<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="llamaparse_wins">LlamaParse Wins<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="extend_wins">Extend Wins<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="pulse_wins">Pulse Wins<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="log_axis">Log Axis<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="calendar">Calendar X<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="dual_y">Dual-Y<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="multi3">3+ Series<span class="chip-n"></span></button>
          <button class="chip" data-exp-chip="series12">1–2 Series<span class="chip-n"></span></button>
        </div>

        <div class="filter-row">
          <input type="search" id="exp-search" class="search-input" placeholder="Search chart_id or family…" aria-label="Search charts" />
          <select id="exp-family" class="select-input" aria-label="Filter family">
            <option value="all">All Families</option>
          </select>
          <select id="exp-sort" class="select-input" aria-label="Sort charts">
            <option value="dc_loss_desc">Sort: Biggest DeepChart Loss</option>
            <option value="dc_ci_asc">Sort: DeepChart CI 6b (Low → High)</option>
            <option value="dc_f1_asc">Sort: DeepChart F1@5 (Low → High)</option>
            <option value="series_desc">Sort: Series Count (High → Low)</option>
            <option value="id_asc">Sort: Chart ID (A–Z)</option>
          </select>
          <div class="pill-group">
            <button class="pill active" data-exp-view="table">Table</button>
            <button class="pill" data-exp-view="grid">Grid</button>
          </div>
          <span id="exp-count" style="font-size:12.6px;color:var(--ink-muted);margin-left:auto;">Loading…</span>
        </div>

        <div id="exp-live-summary" class="live-summary" aria-live="polite"></div>
        <div id="exp-results"></div>
      </div>
    </section>

    <section class="section" style="padding-top:8px;">
      <div class="container">
        <div class="section-head">
          <h2>Corpus Summary &amp; Static Audit Snapshot (190 Charts)</h2>
          <p class="section-sub">
            The OpenChartBench Per-Chart Explorer spans 190 native PNG line charts across {len(families)} scientific, financial, and engineering chart families, including {multi3_n} multi-series (3+) figures, {log_n} logarithmic-axis charts, {cal_n} calendar time-series charts, and {dual_n} dual-y-axis plots. Every system is evaluated identically on PNG inputs only using calibrated ChartInfo 6b, tight F1@5, and penalized NMAE. See the <a href="../methodology/">evaluation methodology</a> or download the full dataset on the <a href="../paper/">paper &amp; artifacts page</a>.
          </p>
        </div>

        <div class="table-wrap" style="margin-bottom:28px;">
          <table>
            <thead>
              <tr>
                <th>System (190-Chart Head-to-Head)</th>
                <th class="num">ChartInfo 6b</th>
                <th class="num">Tight F1@5</th>
                <th class="num">Penalized NMAE</th>
              </tr>
            </thead>
            <tbody>{parser_summary_rows}
            </tbody>
          </table>
        </div>

        <div class="section-head">
          <h3>Where DeepChart Loses (&gt;0.50 pp ChartInfo — {len(losses_05)} / 190 Charts)</h3>
          <p class="section-sub">
            Every chart where an external commercial document parser outscores DeepChart by more than 0.50 percentage points on ChartInfo 6b, published openly so practitioners can inspect failure modes directly.
          </p>
        </div>

        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Chart ID</th>
                <th>Family</th>
                <th class="num">DeepChart CI</th>
                <th>Winning Parser</th>
                <th class="num">Margin</th>
              </tr>
            </thead>
            <tbody>{loss_summary_rows}
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <div id="chart-modal-backdrop" class="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="modal-chart-id">
      <div class="modal">
        <div class="modal-header">
          <div style="display:flex;align-items:center;gap:10px;min-width:0;">
            <span id="modal-chart-id" class="mono" style="font-weight:700;font-size:13.2px;overflow:hidden;text-overflow:ellipsis;"></span>
            <span id="modal-pos" class="badge"></span>
          </div>
          <div style="display:flex;gap:6px;">
            <button id="modal-prev" class="btn btn-sm">← Prev</button>
            <button id="modal-next" class="btn btn-sm">Next →</button>
            <button id="modal-close" class="btn btn-sm">✕ Close</button>
          </div>
        </div>
        <div id="modal-body" class="modal-body"></div>
      </div>
    </div>
    """

    html_out = render_page_shell(
        domain=domain,
        title=f"Per-Chart Explorer (190 Charts) — {SITE_NAME}",
        description="Audit all 190 scientific line charts in OpenChartBench across DeepChart, Reducto, LlamaParse v2, Extend 2.5, and Pulse Ultra-2, including every chart where DeepChart loses.",
        canonical_path="/explorer/",
        md_path="/explorer/index.md",
        active_nav="explorer",
        rel_root="../",
        body_html=body_html,
        extra_scripts='<script src="../assets/explorer.js"></script>',
    )

    md_lines = [
        f"# Per-Chart Explorer (190 Charts) — {SITE_NAME}",
        "",
        f"Interactive UI: {site_url}/explorer/ · JSON: {site_url}/data/per_chart_190.json",
        "",
        "| System | ChartInfo 6b | Tight F1@5 | Penalized NMAE |",
        "|---|---:|---:|---:|",
        f"| DeepChart | {sm['deepchart']['chartinfo_pct_mean']:.2f}% | {sm['deepchart']['f1_h5_pct_mean']:.2f}% | {sm['deepchart']['nmae_penalized_pct_mean']:.3f}% |",
        f"| Reducto (r-1 + Adv. Chart Agent) | {sm['reducto']['chartinfo_pct_mean']:.2f}% | {sm['reducto']['f1_h5_pct_mean']:.2f}% | {sm['reducto']['nmae_penalized_pct_mean']:.3f}% |",
        f"| LlamaParse (Agentic Plus v2) | {sm['llamaparse']['chartinfo_pct_mean']:.2f}% | {sm['llamaparse']['f1_h5_pct_mean']:.2f}% | {sm['llamaparse']['nmae_penalized_pct_mean']:.3f}% |",
        f"| Extend 2.5 (Perf + Adv. Chart) | {sm['extend']['chartinfo_pct_mean']:.2f}% | {sm['extend']['f1_h5_pct_mean']:.2f}% | {sm['extend']['nmae_penalized_pct_mean']:.3f}% |",
        f"| Pulse (Ultra-2 + /charts) | {sm['pulse']['chartinfo_pct_mean']:.2f}% | {sm['pulse']['f1_h5_pct_mean']:.2f}% | {sm['pulse']['nmae_penalized_pct_mean']:.3f}% |",
        "",
        f"## Where DeepChart Loses (>0.50 pp ChartInfo — {len(losses_05)} / 190 Charts)",
        "",
        "| Chart ID | Family | DeepChart CI | Winning Parser | Margin |",
        "|---|---|---:|---|---:|",
    ]
    for c in losses_05:
        md_lines.append(
            f"| `{c['chart_id']}` | {c['family']} | {c['scores']['deepchart']['ci']:.2f}% | {c['best_comp']} | +{c['dc_loss_pp']:.2f} pp |"
        )
    return html_out, "\n".join(md_lines) + "\n"


# =============================================================================
# Page 4: Simplified Methodology (/methodology/)
# =============================================================================
def build_methodology(domain: str, data: dict[str, Any]) -> tuple[str, str]:
    site_url = f"https://{domain}"
    parsers = data["parsers"]["systems"]
    holdouts = data["holdouts"]["suites"]

    # Subgroup Breakdown Table (moved cleanly here so / stays uncluttered)
    sg_rows = []
    for s in parsers:
        sg = s["subgroups"]
        is_dc = s["id"] == "deepchart"
        sg_rows.append(f"""
        <tr class="{"row-highlight" if is_dc else ""}">
          <td><span class="sys-name">{esc(s["label"])}</span></td>
          <td class="num"><strong>{sg["1_to_2_series"]["f1_h5_pct_mean"]:.2f}%</strong><span class="sys-sub">CI {sg["1_to_2_series"]["chartinfo_pct_mean"]:.2f}%</span></td>
          <td class="num"><strong>{sg["multi_series_3plus"]["f1_h5_pct_mean"]:.2f}%</strong><span class="sys-sub">CI {sg["multi_series_3plus"]["chartinfo_pct_mean"]:.2f}%</span></td>
          <td class="num"><strong>{sg["log_axis"]["f1_h5_pct_mean"]:.2f}%</strong><span class="sys-sub">CI {sg["log_axis"]["chartinfo_pct_mean"]:.2f}%</span></td>
          <td class="num"><strong>{sg["calendar_x"]["f1_h5_pct_mean"]:.2f}%</strong><span class="sys-sub">CI {sg["calendar_x"]["chartinfo_pct_mean"]:.2f}%</span></td>
          <td class="num"><strong>{sg["dual_y"]["f1_h5_pct_mean"]:.2f}%</strong><span class="sys-sub">CI {sg["dual_y"]["chartinfo_pct_mean"]:.2f}%</span></td>
        </tr>""")

    holdout_rows = []
    for h in holdouts:
        f1s = f"{h['f1_h5_pct']:.2f}%" if h["f1_h5_pct"] is not None else "—"
        holdout_rows.append(f"""
        <tr>
          <td><span class="sys-name">{esc(h["suite"])}</span><span class="sys-sub">{esc(h["notes"])}</span></td>
          <td class="num">{h["valid"]}/{h["n"]}</td>
          <td><span class="badge badge-emerald">{esc(h["primary_metric"])}</span></td>
          <td class="num">{f1s}</td>
          <td class="num">{h["nmae_pen_pct"]:.2f}%</td>
          <td class="num">{h["mean_latency_s"]:.2f} s</td>
        </tr>""")

    vendor_rows = []
    for s in parsers:
        vendor_rows.append(f"""
        <tr>
          <td><span class="sys-name">{esc(s["label"])}</span><span class="sys-sub">Run {esc(s["run_date"])} · {s["valid"]}/{s["n_charts"]} valid</span></td>
          <td><code style="font-size:11.6px;word-break:break-word;">{esc(s["request_spec"])}</code></td>
          <td class="num">{esc(s["pricing_note"])}</td>
        </tr>""")

    body_html = f"""
    <section class="hero hero-compact">
      <div class="container prose">
        <div class="eyebrow">Methodology · Zero-GT-Leakage · Open Audit</div>
        <h1 style="font-size:clamp(24px,3vw,34px);">How OpenChartBench Works</h1>
        <p class="hero-lead" style="margin-bottom:0;">
          Every system receives only the native chart image. No ground truth, axis calibration, or metadata is ever shared during inference or response parsing.
        </p>
      </div>
    </section>

    <section class="section">
      <div class="container prose">
        <h2>1. What We Measure &amp; How the Corpus Was Built</h2>
        <p>
          <strong>Goal:</strong> Measure whether an extractor recovers the exact numerical <code>(x, y)</code> data behind a 2D scientific or financial line chart—accurately enough to re-plot, compute slopes/peaks, or feed downstream analysis without hallucinated values.
        </p>
        <p>
          <strong>Scientific Synthetic Corpus (<code>of190</code> core &amp; 2,000-chart full suite):</strong> Real publication plots rarely ship exact machine-readable ground truth.
          Instead, we synthesize 109 scientific recipes across 8 domains (AI &amp; Systems, Biology, Chemistry, Earth &amp; Climate, Economics &amp; Finance, Mathematics, Physics, Social Science) plus cross-domain audit tests, rendering native PNGs across both <strong>Matplotlib (129)</strong> and <strong>Plotly (61)</strong> with diverse fonts, themes (white, gray, warm tint, dark), line styles, markers, 1–8 series, 58 log-axis plots, 47 calendar/clock X axes, and 2 dual-Y scales. Because each image is rendered programmatically from exact mathematical curves, ground-truth geometry is exact to machine precision—and every <code>of190</code> image and ground-truth JSON is published under <strong>CC BY 4.0</strong>.
        </p>
      </div>
    </section>

    <section class="section" id="metrics">
      <div class="container prose">
        <h2>2. Why Three Objective Metrics (ChartInfo 6b · Tight F1@5 · Penalized NMAE)</h2>
        <p>
          No single metric captures chart extraction quality alone. Sparse 5–10 row tables often score 81–83% on coarse ChartInfo while missing local curvature, peaks, and axis alignment. We report all three:
        </p>
        <ul>
          <li><strong>ChartInfo Task 6b (<code>beta1=1</code>):</strong> Standard literature metric integrating relative error with epsilon floor <code>max(ptp(y)/100, mean(|y|)/100)</code> and Hungarian series matching. Useful for comparability, forgiving of sparse sampling.</li>
          <li><strong>Tight Continuous F1@5 (Primary coordinate metric):</strong> Projects curves into normalized <code>1000×1000</code> plot space and computes arc-length-weighted bidirectional Cauchy F1 with half-credit distance <code>h = 5</code> (<strong>0.5% of plot width</strong>). Immediately exposes sparse tables and axis drift.</li>
          <li><strong>Fixed-X Penalized NMAE:</strong> Integrates Y error normalized by axis span via 4-point Gauss–Legendre quadrature over the union X support, assigning a <strong>100% penalty</strong> to missing, ambiguous, or extra X intervals so partial outputs cannot game the score.</li>
        </ul>
      </div>
    </section>

    <section class="section" id="subgroups">
      <div class="container">
        <h2>3. Subgroup Breakdown (<code>of190</code>, Tight F1@5 / ChartInfo 6b)</h2>
        <p class="section-desc" style="margin-bottom:14px;">
          Calendar X axes and Dual-Y scales trigger the sharpest F1@5 drop across sparse-table document parsers.
        </p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>System</th>
                <th class="num">1–2 Series (n=106)</th>
                <th class="num">3+ Series (n=84)</th>
                <th class="num">Log Axis (n=58)</th>
                <th class="num">Calendar X (n=47)</th>
                <th class="num">Dual-Y (n=2)</th>
              </tr>
            </thead>
            <tbody>{"".join(sg_rows)}</tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="section" id="vendor-specs">
      <div class="container">
        <h2>4. Live Vendor API Specs &amp; Zero-GT-Leakage Fairness Audit</h2>
        <p class="section-desc" style="margin-bottom:14px;">
          All four external document parsers were run live on <code>2026-12-17..18</code> using each vendor's highest chart-extraction tier and normalized by a single open-source deterministic adapter (<code>parser_adapters.py</code>) that resolves UTC calendar origins strictly from text printed inside the vendor's own response, supports dynamic JSON keys, wide/transposed/tidy tables, HTML <code>colspan</code>/<code>rowspan</code> headers, decimal commas, unit multipliers, and <code>y2</code> hints—yielding <strong>190/190 valid</strong> on DeepChart, Reducto, LlamaParse, and Extend.
        </p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>System</th>
                <th>Exact API Request Configuration</th>
                <th class="num">Public Pricing</th>
              </tr>
            </thead>
            <tbody>{"".join(vendor_rows)}</tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="section" id="holdouts">
      <div class="container">
        <h2>5. Multi-Suite Generalization Holdouts (DeepChart)</h2>
        <p class="section-desc" style="margin-bottom:14px;">
          Evaluated strictly blind across 2,508 additional holdout charts to verify generalization beyond <code>of190</code>.
        </p>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Suite &amp; Reference Notes</th>
                <th class="num">Valid / N</th>
                <th>Primary Score</th>
                <th class="num">Tight F1@5</th>
                <th class="num">Pen. NMAE</th>
                <th class="num">Avg Latency</th>
              </tr>
            </thead>
            <tbody>{"".join(holdout_rows)}</tbody>
          </table>
        </div>
      </div>
    </section>
    """

    html_out = render_page_shell(
        domain=domain,
        title=f"Methodology & Fairness Audit — {SITE_NAME}",
        description="How OpenChartBench generates exact synthetic scientific ground truth, defines ChartInfo 6b, Tight F1@5, and Penalized NMAE, and audits live document parsers fairly.",
        canonical_path="/methodology/",
        md_path="/methodology/index.md",
        active_nav="methodology",
        rel_root="../",
        body_html=body_html,
    )

    md_lines = [
        f"# Methodology & Fairness Audit — {SITE_NAME}",
        "",
        f"Canonical URL: {site_url}/methodology/",
        "",
        "## 1. Corpus & Blindness",
        "- Every system receives only the native chart PNG (or blind PDF page on ParseBench 2).",
        "- `of190` (CC BY 4.0) spans 109 scientific recipes across 8 domains (129 Matplotlib, 61 Plotly; 58 log-axis, 47 calendar-X, 84 multi-series 3+, 2 dual-Y), sampled from a 2,000-chart full suite with exact programmatic ground truth.",
        "",
        "## 2. Three Objective Metrics",
        "- **ChartInfo 6b (`beta1=1`):** Trapezoidal X-weighted relative-error F1 with Hungarian series matching.",
        "- **Tight Continuous F1@5:** Arc-length-weighted bidirectional Cauchy F1 (`h=5` = 0.5% plot-width tolerance in `1000×1000` normalized plot space).",
        "- **Fixed-X Penalized NMAE:** 4-point Gauss–Legendre quadrature over union X support with 100% penalty on uncovered or extra intervals.",
        "",
        "## 3. Subgroup Breakdown (`of190`, Tight F1@5 / ChartInfo 6b)",
        "",
        "| System | 1–2 Series (106) | 3+ Series (84) | Log Axis (58) | Calendar X (47) | Dual-Y (2) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for s in parsers:
        sg = s["subgroups"]
        md_lines.append(
            f"| {s['label']} | {sg['1_to_2_series']['f1_h5_pct_mean']:.2f}% ({sg['1_to_2_series']['chartinfo_pct_mean']:.2f}%) | "
            f"{sg['multi_series_3plus']['f1_h5_pct_mean']:.2f}% ({sg['multi_series_3plus']['chartinfo_pct_mean']:.2f}%) | "
            f"{sg['log_axis']['f1_h5_pct_mean']:.2f}% ({sg['log_axis']['chartinfo_pct_mean']:.2f}%) | "
            f"{sg['calendar_x']['f1_h5_pct_mean']:.2f}% ({sg['calendar_x']['chartinfo_pct_mean']:.2f}%) | "
            f"{sg['dual_y']['f1_h5_pct_mean']:.2f}% ({sg['dual_y']['chartinfo_pct_mean']:.2f}%) |"
        )
    md_lines += [
        "",
        "## 4. Live Vendor API Specs (2026-12-17..18)",
    ]
    for s in parsers:
        md_lines.append(f"- **{s['label']}** ({s['valid']}/{s['n_charts']} valid): `{s['request_spec']}` ({s['pricing_note']})")
    return html_out, "\n".join(md_lines) + "\n"


# =============================================================================
# Page 5: Paper (/paper/)
# =============================================================================
def build_paper(domain: str, data: dict[str, Any]) -> tuple[str, str]:
    site_url = f"https://{domain}"
    bibtex = f"""@misc{{cvil2026openchartbench,
  title         = {{OpenChartBench: Exposing the Metric Illusion in Scientific Chart-to-Data Extraction}},
  author        = {{CVIL Research Team}},
  year          = {{2026}},
  month         = {{December}},
  eprint        = {{{ARXIV_ID}}},
  archivePrefix = {{arXiv}},
  primaryClass  = {{cs.CV}},
  url           = {{{site_url}/}},
  note          = {{CC BY 4.0 benchmark data and open evaluation harness at {GITHUB_HARNESS_URL}}}
}}"""

    json_ld = {
        "@context": "https://schema.org",
        "@type": "ScholarlyArticle",
        "headline": "OpenChartBench: Exposing the Metric Illusion in Scientific Chart-to-Data Extraction",
        "author": {"@type": "Organization", "name": MAINTAINER_NAME, "url": MAINTAINER_URL},
        "datePublished": LAST_UPDATED,
        "url": f"{site_url}/paper/",
        "isAccessibleForFree": True,
        "license": "https://creativecommons.org/licenses/by/4.0/",
    }

    body_html = f"""
    <section class="hero hero-compact">
      <div class="container prose">
        <div class="eyebrow">Technical Report · December 2026 · arXiv:{esc(ARXIV_ID)}</div>
        <h1 style="font-size:clamp(24px,3.1vw,34px);">OpenChartBench: Exposing the Metric Illusion in Scientific Chart-to-Data Extraction</h1>
        <p style="font-size:15px;color:var(--ink-secondary);margin:0 0 18px;">
          <strong>{esc(MAINTAINER_NAME)}</strong> · {esc(MAINTAINER_ORG)}
        </p>
        <div class="hero-actions">
          <a href="{esc(GITHUB_HARNESS_URL)}" class="btn btn-primary" target="_blank" rel="noopener">Open Harness &amp; Data ↗</a>
          <a href="../try/" class="btn btn-emerald">Test 20 Charts &amp; Arena →</a>
        </div>
      </div>
    </section>

    <section class="section">
      <div class="container prose">
        <h2>Abstract</h2>
        <p>
          Recovering exact numerical coordinates from 2D scientific and financial line charts remains a critical bottleneck for document ingestion pipelines and AI agents.
          Across 190 diverse scientific line charts (<code>of190</code>, CC BY 4.0) evaluated across 38 systems, we show that coarse metrics hide severe coordinate errors:
          document parsers scoring <strong>81.80%–90.51%</strong> on ChartInfo 6b drop to <strong>44.49%–74.43%</strong> under tight coordinate tolerance (<code>Continuous F1@5</code>) with <strong>2.33%–16.22%</strong> Penalized NMAE.
        </p>
        <p>
          Maximum-effort frontier VLMs (GPT 6.2 Astra Max) achieve the tightest precision ceiling (<strong>97.06%</strong> F1@5, <strong>0.286%</strong> NMAE) at 333.1 s and $0.793/chart,
          whereas specialized chart extraction (DeepChart) reaches <strong>96.40%</strong> ChartInfo 6b and <strong>94.68%</strong> F1@5 in <strong>2.49 s</strong> at <strong>$0.0030/chart</strong>.
          On cross-suite ParseBench 2 <code>pure_line_121</code>, LlamaParse Agentic Plus ranks #1 overall (92.45) ahead of DeepChart (88.23) on multi-panel PDF pages.
          We release all images, ground truth, predictions, and a live 20-chart interactive test arena openly.
        </p>

        <h2>Key Findings</h2>
        <ul>
          <li><strong>16–37 pp Metric Illusion:</strong> Loose ChartInfo masks sparse sampling; switching to Tight F1@5 drops Reducto by −16.1 pp, LlamaParse v2 by −35.7 pp, and Extend 2.5 by −37.3 pp.</li>
          <li><strong>Strongest External Parser:</strong> Reducto (<code>r-1</code> + Advanced Chart Agent) leads external parsers at 90.51% ChartInfo / 74.43% F1@5, at 219.5 s mean latency and $0.0709/chart.</li>
          <li><strong>Calendar &amp; Dual-Y Bottlenecks:</strong> Even with zero-GT-leakage UTC origin alignment, calendar-X charts drop sparse-table parsers to 10.5%–31.4% F1@5.</li>
          <li><strong>Transparent Limitations:</strong> Frontier max-effort VLMs beat DeepChart on fine NMAE when cost/latency are unconstrained, and LlamaParse Agentic Plus leads ParseBench 2 multi-panel PDFs.</li>
        </ul>

        <h2 id="bibtex">BibTeX</h2>
        <div class="code-block-wrap">
          <button class="copy-btn" data-copy-target="bibtex-code">Copy BibTeX</button>
          <pre><code id="bibtex-code">{esc(bibtex)}</code></pre>
        </div>
      </div>
    </section>
    """

    extra_head = f'<script type="application/ld+json">{json.dumps(json_ld, ensure_ascii=False).replace("</", "<\\/")}</script>'
    html_out = render_page_shell(
        domain=domain,
        title=f"Technical Paper & BibTeX — {SITE_NAME}",
        description="Abstract, empirical findings, and BibTeX citation for OpenChartBench.",
        canonical_path="/paper/",
        md_path="/paper/index.md",
        active_nav="paper",
        rel_root="../",
        body_html=body_html,
        extra_head=extra_head,
    )

    md_out = f"""# OpenChartBench: Exposing the Metric Illusion in Scientific Chart-to-Data Extraction

Authors: {MAINTAINER_NAME} ({MAINTAINER_ORG}) · December 2026 · arXiv:{ARXIV_ID}
Site: {site_url}/ · Harness: {GITHUB_HARNESS_URL}

## Abstract
Across 190 diverse scientific line charts (`of190`, CC BY 4.0) evaluated across 38 systems, document parsers scoring 81.80%–90.51% on ChartInfo 6b drop to 44.49%–74.43% under Tight Continuous F1@5 with 2.33%–16.22% Penalized NMAE. GPT 6.2 Astra (Max) sets the tight-precision ceiling (97.06% F1@5, 0.286% NMAE at 333.1 s and $0.793/chart); DeepChart reaches 96.40% ChartInfo 6b and 94.68% F1@5 in 2.49 s at $0.0030/chart. On ParseBench 2 `pure_line_121`, LlamaParse Agentic Plus ranks #1 (92.45) ahead of DeepChart (88.23).

## BibTeX

```bibtex
{bibtex}
```
"""
    return html_out, md_out


# =============================================================================
# Page 6: Submit & Sponsor a Live Vendor Slot (/submit/)
# =============================================================================
def build_submit(domain: str, data: dict[str, Any]) -> tuple[str, str]:
    site_url = f"https://{domain}"
    cmd_repro = """git clone https://github.com/cvil-ai/chart-eval-harness.git
cd chart-eval-harness
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

chart-eval reproduce-parsers-of190 --workers 4 --assert-expected
chart-eval reproduce-pb2 --assert-expected"""

    cmd_submit = """# Score your own blind predictions JSON against all 190 CC BY 4.0 charts
chart-eval reproduce-of190 --predictions out/my_system_of190.json --workers 4"""

    body_html = f"""
    <section class="hero hero-compact">
      <div class="container prose">
        <div class="eyebrow">Open Submissions &amp; Live Arena Sponsorship</div>
        <h1 style="font-size:clamp(24px,3vw,34px);">Submit a System or Sponsor a Live Slot</h1>
        <p class="hero-lead" style="margin-bottom:0;">
          We invite Reducto, LlamaIndex, Extend, Pulse, Kensho/S&amp;P, Unsiloed, frontier model labs, and academic teams to audit our harness, submit new leaderboard runs via Pull Request, or plug into the live 20-chart Arena.
        </p>
      </div>
    </section>

    <section class="section">
      <div class="container prose">
        <h2>1. Reproduce Existing Scores in One Command</h2>
        <div class="code-block-wrap">
          <button class="copy-btn" data-copy-target="cmd-repro">Copy</button>
          <pre><code id="cmd-repro">{esc(cmd_repro)}</code></pre>
        </div>

        <h2>2. Submit a Leaderboard Run via Pull Request</h2>
        <p>
          Run your extractor strictly blind on the 190 native PNGs in <code>data/of190/images/</code>, score locally, and open a PR to <a href="{esc(GITHUB_HARNESS_URL)}" target="_blank" rel="noopener"><code>cvil-ai/chart-eval-harness</code></a> containing:
        </p>
        <div class="code-block-wrap">
          <button class="copy-btn" data-copy-target="cmd-submit">Copy</button>
          <pre><code id="cmd-submit">{esc(cmd_submit)}</code></pre>
        </div>
        <ul>
          <li><code>data/of190/predictions/&lt;system_id&gt;.json.gz</code> covering all 190 chart IDs</li>
          <li>Exact API endpoint, model/tier parameters, run date, latency telemetry, and public list price</li>
          <li>Strict blindness attestation (native PNG inputs only; zero ground-truth access)</li>
        </ul>

        <h2 id="sponsor">3. Sponsor a Live 20-Chart/Day Vendor Slot on <code>/try/</code></h2>
        <div class="callout callout-emerald">
          <strong>Let visitors test your parser live on their own charts head-to-head.</strong><br />
          DeepChart currently sponsors 20 free charts/day without login on <a href="../try/"><code>{esc(domain)}/try/</code></a>.
          We built the Solutions Bar and Head-to-Head Arena so any document-parser vendor or model lab can join on identical terms—at your own API cost—so users can compare multiple live solutions on their own charts and pick the winner they perceive as best on average.
        </div>
        <ul>
          <li><strong>What you provide:</strong> A dedicated, rate-limited API endpoint or proxy key capped at 20 free charts/day per visitor (plus standard JSON curve/table response format).</li>
          <li><strong>How it appears:</strong> Your solution flips from <code>Vendor slot open</code> to <code>● Live · Free (20/day sponsored by &lt;Vendor&gt;)</code> directly in the <code>/try/</code> Solutions Bar and Blind Head-to-Head Arena.</li>
          <li><strong>How to enroll:</strong> Open an issue titled <code>[Arena Sponsor] &lt;Vendor Name&gt;</code> in <a href="{esc(GITHUB_HARNESS_URL)}/issues" target="_blank" rel="noopener"><code>cvil-ai/chart-eval-harness</code></a>.</li>
        </ul>
      </div>
    </section>
    """

    html_out = render_page_shell(
        domain=domain,
        title=f"Submit a System or Sponsor a Live Slot — {SITE_NAME}",
        description="Reproduce OpenChartBench in one command, submit a leaderboard Pull Request, or sponsor a live 20-chart/day vendor slot in the Head-to-Head Arena.",
        canonical_path="/submit/",
        md_path="/submit/index.md",
        active_nav="submit",
        rel_root="../",
        body_html=body_html,
    )

    md_out = f"""# Submit a System or Sponsor a Live Arena Slot — {SITE_NAME}

Canonical URL: {site_url}/submit/ · Harness: {GITHUB_HARNESS_URL}

## 1. Reproduce in One Command
```bash
{cmd_repro}
```

## 2. Submit a Leaderboard Run (PR)
Run your extractor strictly blind on the 190 CC BY 4.0 PNGs, verify locally with `chart-eval reproduce-of190 --predictions out/my_system.json`, and open a Pull Request to `cvil-ai/chart-eval-harness` with predictions, exact API spec, latency/pricing telemetry, and blindness attestation.

## 3. Sponsor a Live 20-Chart/Day Vendor Slot (`#sponsor`)
Reducto, LlamaIndex, Extend, Pulse, Kensho/S&P, Unsiloed, and frontier model labs can sponsor a rate-limited 20-chart/day key to appear live beside DeepChart on `{site_url}/try/`. Open an issue titled `[Arena Sponsor] <Vendor Name>` in `{GITHUB_HARNESS_URL}/issues`.
"""
    return html_out, md_out


# =============================================================================
# SEO / GEO Files
# =============================================================================
def build_llms_txt(domain: str, data: dict[str, Any]) -> str:
    site_url = f"https://{domain}"
    parsers = data["parsers"]["systems"]
    pb2 = data["parsebench2"]["systems"]

    lines = [
        f"# {SITE_NAME}",
        "",
        f"> {SITE_TAGLINE}. Canonical domain: https://{domain} (redirects: {', '.join(REDIRECT_DOMAINS)}). Evaluates 38 systems (5 live document parsers + 33 frontier VLMs) on 190 CC BY 4.0 scientific line charts and ParseBench 2. Includes a free 20-chart/day live tester & blind head-to-head arena at {site_url}/try/.",
        "",
        "## Document Parsers Live (`of190`, n=190, Dec 2026)",
    ]
    for s in parsers:
        lines.append(
            f"- {s['label']}: ChartInfo 6b {s['chartinfo_pct_mean']:.2f}%, Tight F1@5 {s['f1_h5_pct_mean']:.2f}%, "
            f"Penalized NMAE {s['nmae_penalized_pct_mean']:.3f}%, Avg Latency {s['mean_latency_s']:.2f} s, Cost ${s['list_usd_per_image']:.4f}/chart"
        )
    lines += [
        "- Frontier VLM Tight-Precision Ceiling — GPT 6.2 Astra (Max): ChartInfo 6b 95.69%, Tight F1@5 97.06%, Penalized NMAE 0.286%, Avg Latency 333.09 s, Cost $0.793/chart",
        "",
        "## Cross-Suite: ParseBench 2 (`pure_line_121`, 121 PDFs)",
    ]
    for r in pb2[:5]:
        lines.append(f"- {r['label']}: {r['pure_line_121']:.2f} (single-line {r['single_line_71']:.2f}, multi-line {r['multi_line_50']:.2f}, med latency {r['median_latency_s']:.2f} s, cost ${r['cost_per_page_usd']:.4f}/page)")

    lines += [
        "",
        "## Pages & Markdown Mirrors",
        f"- [Leaderboard]({site_url}/index.md)",
        f"- [Test 20 Charts & Blind Arena]({site_url}/try/index.md)",
        f"- [Per-Chart Explorer (190)]({site_url}/explorer/index.md)",
        f"- [Methodology & Subgroups]({site_url}/methodology/index.md)",
        f"- [Paper & BibTeX]({site_url}/paper/index.md)",
        f"- [Submit or Sponsor a Slot]({site_url}/submit/index.md)",
        "",
        "## JSON Datasets",
        f"- {site_url}/data/parsers_leaderboard.json",
        f"- {site_url}/data/leaderboard_vlm.json",
        f"- {site_url}/data/per_chart_190.json",
        f"- {site_url}/data/arena_samples.json",
        f"- {site_url}/data/parsebench2_121.json",
    ]
    return "\n".join(lines) + "\n"


def build_robots_txt(domain: str) -> str:
    site_url = f"https://{domain}"
    search_bots = ["Googlebot", "Bingbot"]
    ai_and_other_bots = [
        "GPTBot", "OAI-SearchBot", "ChatGPT-User",
        "ClaudeBot", "Claude-SearchBot", "PerplexityBot", "Applebot", "*",
    ]
    blocks = [
        f"User-agent: {b}\nAllow: /\nDisallow: /*.md$\nDisallow: /index.md\n"
        for b in search_bots
    ]
    blocks.extend(f"User-agent: {b}\nAllow: /\n" for b in ai_and_other_bots)
    blocks.append(f"Sitemap: {site_url}/sitemap.xml\n")
    return "\n".join(blocks)


def build_sitemap_xml(domain: str) -> str:
    site_url = f"https://{domain}"
    # Include only canonical indexable HTML pages in Google/Bing sitemap.xml
    # (.md mirrors, llms.txt, and /data/*.json remain served publicly for agents and the frontend).
    urls = [
        ("/", "1.0", "weekly"),
        ("/try/", "0.95", "weekly"),
        ("/explorer/", "0.9", "weekly"),
        ("/methodology/", "0.85", "monthly"),
        ("/paper/", "0.85", "monthly"),
        ("/submit/", "0.85", "monthly"),
    ]
    entries = [
        f"  <url>\n    <loc>{esc(site_url + path)}</loc>\n    <lastmod>{LAST_UPDATED}</lastmod>\n    <changefreq>{freq}</changefreq>\n    <priority>{prio}</priority>\n  </url>"
        for path, prio, freq in urls
    ]
    return '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(entries) + "\n</urlset>\n"


# =============================================================================
# Ironclad Confidentiality, Integrity & Leak Audit
# =============================================================================
FORBIDDEN_PATTERNS = [
    (re.compile(r"chartxtractbench", re.I), "deprecated brand name"),
    (re.compile(r"pure[- ]cpu", re.I), "internal compute disclosure"),
    (re.compile(r"cpu-only", re.I), "internal compute disclosure"),
    (re.compile(r"\bno gpu\b|\b0 gpu\b", re.I), "internal compute disclosure"),
    (re.compile(r"system-1", re.I), "internal architecture disclosure"),
    (re.compile(r"stroke tracing", re.I), "internal architecture disclosure"),
    (re.compile(r"viterbi", re.I), "internal architecture disclosure"),
    (re.compile(r"pp-ocr", re.I), "internal architecture disclosure"),
    (re.compile(r"\bonnx\b", re.I), "internal architecture disclosure"),
    (re.compile(r"7978a05", re.I), "internal commit hash"),
    (re.compile(r"\bcogs\b", re.I), "internal COGS mention"),
    (re.compile(r"0\.000386|0\.00039|0\.000369|0\.000372|0\.000343|0\.000268"), "internal unit COGS number"),
    (re.compile(r"17/nov|24/nov|27/nov|3/dec|9/dec", re.I), "internal checkpoint date"),
    (re.compile(r"\bhaiku\b", re.I), "internal model name"),
    (re.compile(r"\bc4d\b", re.I), "internal GCP machine type"),
    (re.compile(r"gemini[- ]?2\.5[- ]?flash|gemini flash", re.I), "internal router name"),
    (re.compile(r"/Users/"), "local /Users/ path leak"),
    (re.compile(r"/home/deepchart/"), "remote VM path leak"),
    (re.compile(r"ANTHROPIC_API_KEY\s*="), "API key assignment"),
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}"), "Anthropic secret token"),
    (re.compile(r"sk-[A-Za-z0-9]{24,}"), "API secret token"),
    (re.compile(r"X-Amz-Signature="), "presigned S3 URL"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS access key"),
]


def audit_dist(dist_dir: Path) -> None:
    text_exts = {".html", ".md", ".json", ".xml", ".txt", ".css", ".js"}
    checked = 0
    for p in sorted(dist_dir.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() not in text_exts and p.name not in {"CNAME", ".nojekyll"}:
            continue
        content = p.read_text(encoding="utf-8")
        checked += 1
        for rx, desc in FORBIDDEN_PATTERNS:
            m = rx.search(content)
            if m:
                raise AssertionError(f"Forbidden pattern ({desc}: {m.group(0)!r}) found in dist/{p.relative_to(dist_dir)}")
        if p.suffix.lower() == ".json":
            parsed = json.loads(content)
            json.dumps(parsed, allow_nan=False)
            if re.search(r"\b(?:NaN|undefined)\b", content):
                raise AssertionError(f"NaN/undefined found in JSON dist/{p.relative_to(dist_dir)}")
        elif p.suffix.lower() in {".html", ".md"}:
            no_script = re.sub(r"<script\b[^>]*>.*?</script>", "", content, flags=re.S | re.I)
            if re.search(r"(?<![A-Za-z0-9_])(?:NaN|undefined)(?![A-Za-z0-9_])", no_script):
                raise AssertionError(f"Rendered NaN/undefined found in dist/{p.relative_to(dist_dir)}")

    required = [
        "index.html", "index.md",
        "try/index.html", "try/index.md",
        "explorer/index.html", "explorer/index.md",
        "methodology/index.html", "methodology/index.md",
        "paper/index.html", "paper/index.md",
        "submit/index.html", "submit/index.md",
        "data/parsers_leaderboard.json",
        "data/leaderboard_vlm.json",
        "data/per_chart_190.json",
        "data/arena_samples.json",
        "data/parsebench2_121.json",
        "assets/style.css",
        "assets/main.js",
        "assets/explorer.js",
        "assets/arena.js",
        "favicon.ico", "favicon.svg", "apple-touch-icon.png",
        "llms.txt", "robots.txt", "sitemap.xml", "CNAME", ".nojekyll", f"{INDEXNOW_KEY}.txt",
    ]
    for rel in required:
        if not (dist_dir / rel).is_file():
            raise AssertionError(f"Missing required dist file: dist/{rel}")

    print(f"[verify] Passed ALL integrity, confidentiality & leak checks across {checked} files in dist/.")


# =============================================================================
# Main Build
# =============================================================================
def build_site(domain: str, verify: bool = False) -> None:
    data = load_data()
    verify_numbers(data)

    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    (DIST_DIR / "assets").mkdir(parents=True, exist_ok=True)
    (DIST_DIR / "data").mkdir(parents=True, exist_ok=True)

    for asset_name in ("style.css", "main.js", "explorer.js", "arena.js"):
        shutil.copy2(ASSETS_DIR / asset_name, DIST_DIR / "assets" / asset_name)

    for icon_name in ("favicon.ico", "favicon.svg", "apple-touch-icon.png"):
        shutil.copy2(ASSETS_DIR / icon_name, DIST_DIR / icon_name)

    for fname in ("parsers_leaderboard.json", "leaderboard_vlm.json", "per_chart_190.json", "arena_samples.json", "parsebench2_121.json"):
        shutil.copy2(DATA_SOURCES_DIR / fname, DIST_DIR / "data" / fname)

    pages = [
        ("", build_home(domain, data)),
        ("try", build_try(domain, data)),
        ("explorer", build_explorer(domain, data)),
        ("methodology", build_methodology(domain, data)),
        ("paper", build_paper(domain, data)),
        ("submit", build_submit(domain, data)),
    ]
    for subdir, (html_content, md_content) in pages:
        out_dir = DIST_DIR / subdir if subdir else DIST_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.html").write_text(html_content, encoding="utf-8")
        (out_dir / "index.md").write_text(md_content, encoding="utf-8")

    (DIST_DIR / "llms.txt").write_text(build_llms_txt(domain, data), encoding="utf-8")
    (DIST_DIR / "robots.txt").write_text(build_robots_txt(domain), encoding="utf-8")
    (DIST_DIR / "sitemap.xml").write_text(build_sitemap_xml(domain), encoding="utf-8")
    (DIST_DIR / "CNAME").write_text(domain + "\n", encoding="utf-8")
    (ROOT / "CNAME").write_text(domain + "\n", encoding="utf-8")
    (DIST_DIR / ".nojekyll").write_text("", encoding="utf-8")
    (DIST_DIR / f"{INDEXNOW_KEY}.txt").write_text(INDEXNOW_KEY + "\n", encoding="utf-8")

    sm = data["per_chart"]["summary_means"]
    print(f"[build] Generated {SITE_NAME} for https://{domain} -> dist/")
    print(
        "[build] Verified of190 (n=190) ChartInfo 6b means: "
        f"DeepChart={sm['deepchart']['chartinfo_pct_mean']:.2f}%, "
        f"Reducto={sm['reducto']['chartinfo_pct_mean']:.2f}%, "
        f"LlamaParse={sm['llamaparse']['chartinfo_pct_mean']:.2f}%, "
        f"Extend={sm['extend']['chartinfo_pct_mean']:.2f}%, "
        f"Pulse={sm['pulse']['chartinfo_pct_mean']:.2f}%"
    )

    if verify:
        audit_dist(DIST_DIR)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build OpenChartBench static site.")
    parser.add_argument("--domain", default=SITE_DOMAIN, help=f"Target custom domain (default: {SITE_DOMAIN})")
    parser.add_argument("--sync-harness", type=Path, default=None, help="Path to chart-eval-harness checkout")
    parser.add_argument("--sync-phase2", type=Path, default=None, help="Path to phase2-parsers-of190 directory")
    parser.add_argument("--sync-holdouts", type=Path, default=None, help="Path to holdout eval directory")
    parser.add_argument("--sync-pb2-score", type=Path, default=None, help="Path to ParseBench 2 official_score.json")
    parser.add_argument("--verify", action="store_true", help="Run integrity, parity & confidentiality verification")
    args = parser.parse_args(argv)

    if args.sync_harness or args.sync_phase2:
        if not (args.sync_harness and args.sync_phase2):
            parser.error("--sync-harness and --sync-phase2 must be provided together.")
        sync_data_sources(
            harness_dir=args.sync_harness,
            phase2_dir=args.sync_phase2,
            holdouts_dir=args.sync_holdouts,
            pb2_score_path=args.sync_pb2_score,
        )

    build_site(domain=args.domain, verify=args.verify)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
