#!/usr/bin/env python3
"""Evidence-linked scientific figures from CSV or read-only SQLite sources."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import sqlite3
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.ft2font import FT2Font
import numpy as np
import pandas as pd
import scipy
from PIL import Image, __version__ as pillow_version
from scipy import stats

VERSION = "1.0.0"
ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PANEL_RE = re.compile(r"^[A-Z][A-Z0-9]?$")
ROOT_OUTPUTS = {"analysis_data.csv", "data_issues.csv", "row_audit.csv", "data_quality.json",
                "visualization_results.json", "captions.md", "rules_resolved.json", "raw_rules.json",
                "validation.json", "run_manifest.json"}
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442", "#000000"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "h"]
LINESTYLES = ["-", "--", "-.", ":", (0, (5, 1)), (0, (3, 1, 1, 1)), (0, (1, 1)), (0, (4, 2, 1, 2))]
HATCHES = ["", "//", "..", "xx", "\\\\", "--", "++", "oo"]


class VisualError(ValueError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def native(value):
    if isinstance(value, dict):
        return {str(key): native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [native(item) for item in value]
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        if not math.isfinite(number):
            raise VisualError(f"Non-finite output needs explicit null handling: {value}")
        return number
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(native(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def scalar(value):
    return value.item() if isinstance(value, np.generic) else value


def group_token(value):
    value = scalar(value)
    return type(value).__name__, repr(value)


def ordered_groups(frame: pd.DataFrame, column: str, requested=None):
    observed = {}
    for value, group in frame.groupby(column, sort=False, observed=True):
        value = scalar(value)
        observed[group_token(value)] = (value, str(value), group)
    if requested is None:
        observed_values = [entry[0] for entry in observed.values()]
        numeric = all(isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, (bool, np.bool_)) for value in observed_values)
        tokens = sorted(observed, key=lambda token: float(observed[token][0])) if numeric else sorted(observed)
    else:
        if not isinstance(requested, list):
            raise VisualError("group_order must be an array")
        tokens = [group_token(value) for value in requested]
        if len(tokens) != len(set(tokens)) or set(tokens) != set(observed):
            raise VisualError("group_order must contain every plotted group exactly once")
    labels = [observed[token][1] for token in tokens]
    if len(labels) != len(set(labels)):
        raise VisualError("Distinct typed categories have identical display labels; recode explicitly before plotting")
    return [(observed[token][1], observed[token][2]) for token in tokens]


def load_source(source: dict, rules_path: Path):
    path = Path(source["path"])
    if not path.is_absolute():
        path = (rules_path.parent / path).resolve()
    raw = path.read_bytes()
    fmt = source.get("format", "csv")
    if fmt == "csv":
        frame = pd.read_csv(path, encoding=source.get("encoding", "utf-8-sig"),
                            delimiter=source.get("delimiter", ","), keep_default_na=False)
        return frame, raw, str(path), path
    if fmt == "sqlite":
        query, table = source.get("query"), source.get("table")
        if bool(query) == bool(table):
            raise VisualError("SQLite requires exactly one of query or table")
        if table:
            query = f'SELECT * FROM "{str(table).replace(chr(34), chr(34) * 2)}"'
        if not re.match(r"^\s*(SELECT|WITH)\b", query, re.IGNORECASE) or ";" in query.rstrip().rstrip(";"):
            raise VisualError("Only one read-only SELECT/WITH query is allowed")
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            frame = pd.read_sql_query(query, connection)
        finally:
            connection.close()
        return frame, raw, f"{path} :: {query}", path
    raise VisualError("source.format must be csv or sqlite")


def prepare_data(frame: pd.DataFrame, rules: dict, source_kind: str):
    columns = rules.get("columns", {})
    missing = {str(x) for x in rules.get("missing_tokens", [""])}
    start = 2 if source_kind == "csv" else 1
    frame.insert(0, "__source_record__", np.arange(start, len(frame) + start))
    raw_frame = frame.copy()
    issues = []
    for name, spec in columns.items():
        if name not in frame:
            raise VisualError(f"Declared column {name!r} is absent")
        tokens = missing | {str(x) for x in spec.get("missing_tokens", [])}
        mask = frame[name].isna() | frame[name].astype(str).isin(tokens)
        for idx in frame.index[mask]:
            issues.append({"source_record": frame.at[idx, "__source_record__"], "column": name,
                           "code": "MISSING", "value": raw_frame.at[idx, name], "action": "exclude only from mappings requiring this field"})
        frame.loc[mask, name] = np.nan
        if spec.get("type") == "numeric":
            converted = pd.to_numeric(frame[name], errors="coerce")
            invalid = frame[name].notna() & converted.isna()
            for idx in frame.index[invalid]:
                issues.append({"source_record": frame.at[idx, "__source_record__"], "column": name,
                               "code": "INVALID_NUMERIC", "value": raw_frame.at[idx, name], "action": "set missing; no imputation"})
            frame[name] = converted
            nonfinite = frame[name].notna() & ~np.isfinite(frame[name])
            for idx in frame.index[nonfinite]:
                issues.append({"source_record": frame.at[idx, "__source_record__"], "column": name,
                               "code": "NONFINITE_NUMERIC", "value": raw_frame.at[idx, name], "action": "set missing; no imputation"})
            frame.loc[nonfinite, name] = np.nan

    duplicate_action = rules.get("exact_duplicate_action", "flag")
    if duplicate_action not in {"flag", "drop"}:
        raise VisualError("exact_duplicate_action must be flag or drop")
    data_columns = [column for column in raw_frame.columns if column != "__source_record__"]
    duplicate_mask = raw_frame.duplicated(subset=data_columns, keep=False)
    for idx in raw_frame.index[duplicate_mask]:
        issues.append({"source_record": frame.at[idx, "__source_record__"], "column": "__row__",
                       "code": "EXACT_DUPLICATE", "value": "full raw row", "action": duplicate_action})
    drop_indices = set(frame.index[raw_frame.duplicated(subset=data_columns, keep="first")]) if duplicate_action == "drop" else set()
    for name, spec in columns.items():
        if spec.get("type") != "numeric":
            continue
        analysis_mask = ~frame.index.isin(drop_indices)
        values = frame.loc[analysis_mask, name].dropna()
        if len(values) < 4:
            continue
        q1, q3 = np.quantile(values, [0.25, 0.75], method="linear")
        iqr = q3 - q1
        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        for idx in frame.index[analysis_mask & frame[name].notna() & ((frame[name] < low) | (frame[name] > high))]:
            issues.append({"source_record": frame.at[idx, "__source_record__"], "column": name,
                           "code": "OUTLIER_IQR", "value": frame.at[idx, name],
                           "action": f"flag only; no outlier-driven removal; post-deduplication fence=[{low},{high}]"})
    row_audit = [{"source_record": row["__source_record__"],
                  "action": "dropped_exact_duplicate" if idx in drop_indices else "retained",
                  "reason": "explicit raw exact-duplicate rule" if idx in drop_indices else "no outlier/missing-driven row deletion"}
                 for idx, row in frame.iterrows()]
    quality = {"input_rows": len(frame), "analysis_rows_after_exact_deduplication": len(frame) - len(drop_indices),
               "exact_duplicate_rows": int(duplicate_mask.sum()), "dropped_exact_duplicate_rows": len(drop_indices),
               "issue_total": len(issues), "issue_counts": dict(Counter(issue["code"] for issue in issues)),
               "imputation": "none", "outlier_policy": "IQR flags only; no automatic removal"}
    return frame.drop(index=list(drop_indices)).copy(), issues, row_audit, quality


def validate_plot_spec(spec: dict):
    plot_id = spec.get("id")
    if not isinstance(plot_id, str) or not ID_RE.fullmatch(plot_id):
        raise VisualError("Every plot id must match ^[A-Za-z_][A-Za-z0-9_]*$")
    if spec.get("type") not in {"scatter", "boxplot", "histogram", "bar", "line", "correlation_heatmap"}:
        raise VisualError(f"Unsupported plot type {spec.get('type')}")
    panel = spec.get("panel")
    if panel is not None and (not isinstance(panel, str) or not PANEL_RE.fullmatch(panel)):
        raise VisualError("panel must be A-Z or A0-Z9 style label")


def axis_label(spec: dict, column: str, axis: str, columns: dict):
    explicit = spec.get(f"{axis}_label")
    if explicit:
        return str(explicit)
    unit = columns.get(column, {}).get("unit", "")
    return f"{column} ({unit})" if unit else column


def apply_scale(ax: plt.Axes, spec: dict, x_values, y_values, warnings: list[str]):
    for axis, values in (("x", x_values), ("y", y_values)):
        if axis == "x" and spec.get("type") in {"boxplot", "bar"}:
            continue
        scale = spec.get(f"{axis}_scale", "linear")
        if scale not in {"linear", "log"}:
            raise VisualError(f"{axis}_scale must be linear or log")
        if values is not None and scale == "log":
            numeric = pd.to_numeric(pd.Series(values), errors="coerce").dropna().to_numpy(dtype=float)
            if len(numeric) == 0 or np.any(numeric <= 0):
                raise VisualError(f"Cannot use {axis} log scale with empty or nonpositive values")
        getattr(ax, f"set_{axis}scale")(scale)
        low, high = spec.get(f"{axis}_min"), spec.get(f"{axis}_max")
        if low is not None or high is not None:
            getattr(ax, f"set_{axis}lim")(left=low, right=high) if axis == "x" else getattr(ax, "set_ylim")(bottom=low, top=high)
            if values is not None and scale == "linear":
                numeric = pd.to_numeric(pd.Series(values), errors="coerce").dropna().to_numpy(dtype=float)
                outside = int(np.sum((numeric < low) if low is not None and high is None else
                                     (numeric > high) if high is not None and low is None else
                                     ((numeric < low) | (numeric > high)) if low is not None and high is not None else False))
                if outside:
                    warnings.append(f"{outside} observations lie outside the explicit {axis}-axis view limits")


def setup_font(export: dict):
    font_path = export.get("font_path")
    if font_path:
        path = Path(font_path)
        if not path.is_file():
            raise VisualError(f"Declared font_path does not exist: {path}")
        font_manager.fontManager.addfont(str(path))
        resolved = path
    else:
        family = export.get("font_family", "DejaVu Sans")
        try:
            resolved = Path(font_manager.findfont(family, fallback_to_default=False))
        except ValueError as exc:
            raise VisualError(f"Requested font family is unavailable: {family}") from exc
    name = font_manager.FontProperties(fname=str(resolved)).get_name()
    plt.rcParams.update({"font.family": name, "font.size": float(export.get("font_size", 9)),
                         "axes.unicode_minus": False, "pdf.fonttype": 42, "ps.fonttype": 42,
                         "svg.fonttype": "none", "svg.hashsalt": "publication-figures-v1", "axes.linewidth": 0.8})
    return FT2Font(str(resolved)), name, str(resolved)


def validate_glyphs(font: FT2Font, texts: list[str], plot_id: str):
    missing = sorted({char for text in texts if text for char in str(text)
                      if ord(char) >= 32 and char not in {"\t", "\n"} and font.get_char_index(ord(char)) == 0})
    if missing:
        raise VisualError(f"Font lacks glyphs required by {plot_id}: {missing}; configure a real compatible font_path")


def figure_sizes(export: dict, spec: dict):
    width = float(spec.get("width_mm", export.get("width_mm", 85)))
    height = float(spec.get("height_mm", export.get("height_mm", 65)))
    dpi = int(spec.get("dpi", export.get("dpi", 300)))
    if width <= 0 or height <= 0 or dpi < 300:
        raise VisualError("Figure dimensions must be positive and dpi must be >=300")
    font_size = float(spec.get("font_size", export.get("font_size", 9)))
    if font_size < 7:
        raise VisualError("Minimum figure font size is 7 pt; 8 pt or larger is recommended")
    return width, height, dpi, font_size


def export_figure(fig: plt.Figure, output: Path, plot_id: str, formats: list[str], width: float, height: float, dpi: int):
    records = []
    for fmt in formats:
        if fmt not in {"png", "pdf", "svg"}:
            raise VisualError("Export formats must be png, pdf, and/or svg")
        path = output / f"{plot_id}.{fmt}"
        metadata = {"Date": None} if fmt == "svg" else ({"CreationDate": None, "ModDate": None} if fmt == "pdf" else {"Software": "publication_figures.py 1.0.0"})
        fig.savefig(path, format=fmt, dpi=dpi, facecolor="white", metadata=metadata)
        record = {"path": path.name, "format": fmt, "sha256": sha256_file(path)}
        if fmt == "png":
            with Image.open(path) as check_image:
                check_image.verify()
            with Image.open(path) as image:
                image.load()
                expected = (round(width / 25.4 * dpi), round(height / 25.4 * dpi))
                record.update({"pixels": list(image.size), "expected_canvas_pixels": list(expected),
                               "dpi_metadata": list(image.info.get("dpi", (0, 0)))})
                if any(abs(actual - target) > 2 for actual, target in zip(image.size, expected)):
                    raise VisualError(f"PNG canvas size mismatch for {path.name}: {image.size} vs {expected}")
                if not image.info.get("dpi") or any(abs(actual - dpi) > 1 for actual in image.info["dpi"]):
                    raise VisualError(f"PNG DPI metadata mismatch for {path.name}")
        elif fmt == "pdf":
            if path.read_bytes()[:4] != b"%PDF":
                raise VisualError(f"Invalid PDF export: {path.name}")
            pdffonts = shutil.which("pdffonts")
            if pdffonts:
                result = subprocess.run([pdffonts, str(path)], capture_output=True, text=True, check=False)
                if result.returncode != 0:
                    raise VisualError(f"pdffonts failed for {path.name}: {result.stderr.strip()}")
                record["pdffonts"] = result.stdout
                data_lines = [line for line in result.stdout.splitlines()[2:] if line.strip()]
                embedding = [re.search(r"\s+(yes|no)\s+(yes|no)\s+(yes|no)\s+\d+\s+\d+\s*$", line) for line in data_lines]
                record["fonts_embedded"] = bool(embedding) and all(match and match.group(1) == "yes" for match in embedding)
            else:
                record["fonts_embedded"] = None
        else:
            text = path.read_text(encoding="utf-8")
            root = ET.fromstring(text)
            if not root.tag.endswith("svg"):
                raise VisualError(f"Invalid SVG export: {path.name}")
        records.append(record)
    return records


def plot_frame(frame: pd.DataFrame, required: list[str]):
    subset = frame[["__source_record__"] + required].dropna(subset=required).copy()
    excluded = len(frame) - len(subset)
    return subset, excluded


def summarize_error(values: np.ndarray, error: str):
    n = len(values)
    result = {"n": n, "error": 0.0 if error == "none" else None}
    if error == "none":
        return result
    if n < 2:
        return result
    sd = float(np.std(values, ddof=1))
    if error == "sd":
        result["error"] = sd
    elif error == "se":
        result["error"] = sd / math.sqrt(n)
    elif error == "ci95":
        result["error"] = float(stats.t.ppf(0.975, n - 1) * sd / math.sqrt(n))
    return result


def run_plot(spec: dict, frame: pd.DataFrame, columns: dict, output: Path, font: FT2Font, export: dict):
    kind = spec["type"]
    group_by = spec.get("group_by")
    if kind == "correlation_heatmap":
        variables = spec["variables"]
        required = variables
    elif kind == "histogram":
        required = [spec["x"]] + ([group_by] if group_by else [])
    elif kind == "boxplot":
        required = [spec["x"], spec["y"]]
    elif kind == "bar" and spec.get("aggregate", "mean") == "count":
        required = [spec["x"]]
    else:
        required = [spec["x"], spec["y"]] + ([group_by] if group_by else [])
    if kind == "correlation_heatmap":
        data = frame[["__source_record__"] + required].copy()
        excluded = len(data) - len(data.dropna())
    else:
        data, excluded = plot_frame(frame, required)
    if kind == "line" and spec.get("x_type") == "datetime":
        converted = pd.to_datetime(data[spec["x"]], format=spec.get("datetime_format"), errors="coerce")
        invalid = data[spec["x"]].notna() & converted.isna()
        if invalid.any():
            raise VisualError(f"Datetime parsing failed for {int(invalid.sum())} values in {spec['x']}")
        data[spec["x"]] = converted
    if data.empty and kind != "correlation_heatmap":
        raise VisualError(f"No complete observations available for {spec['id']}")
    warnings = []
    if excluded:
        warnings.append((f"{excluded} rows have at least one missing heatmap variable; pairwise cells use their own complete n"
                         if kind == "correlation_heatmap" else
                         f"{excluded} source rows excluded from this figure because required mapping fields are missing"))
    group_count = data[group_by].nunique() if group_by else (data[spec["x"]].nunique() if kind in {"boxplot", "bar"} else 0)
    if group_count > 6:
        warnings.append(f"{group_count} categories exceed six; colors alone are insufficient, consider faceting/filtering")
    if group_count > len(PALETTE) and not spec.get("allow_many_categories", False):
        raise VisualError(f"{group_count} categories exceed the eight unique color/marker/hatch mappings; use faceting/filtering or explicitly accept repeated mappings")
    if group_count > len(PALETTE):
        warnings.append("Visual color/marker/hatch mappings repeat beyond eight categories; interpret with labels and consider a redesign")

    width, height, dpi, font_size = figure_sizes(export, spec)
    texts = [spec.get("title", ""), spec.get("x_label", ""), spec.get("y_label", "")]
    for column in required:
        texts.extend([str(column), str(columns.get(column, {}).get("unit", ""))])
    if group_by:
        texts.extend([group_by] + [str(value) for value in data[group_by].drop_duplicates()])
    if kind in {"boxplot", "bar"}:
        texts.extend([str(value) for value in data[spec["x"]].drop_duplicates()])
    if kind == "correlation_heatmap":
        texts.append("ρ" if spec.get("method", "pearson") == "spearman" else "r")
    validate_glyphs(font, texts, spec["id"])
    fig, ax = plt.subplots(figsize=(width / 25.4, height / 25.4), constrained_layout=True)
    fig.set_constrained_layout_pads(w_pad=0.18, h_pad=0.10, wspace=0.04, hspace=0.04)
    ax.tick_params(labelsize=max(font_size - 1, 7), width=0.8)
    caption_parts = []
    source_data_path = output / "figure_data" / f"{spec['id']}_source.csv"
    summary_path = output / "figure_data" / f"{spec['id']}_summary.csv"
    summary_rows = []
    visual_groups = []

    if kind in {"scatter", "line"}:
        x, y = spec["x"], spec["y"]
        groups = ordered_groups(data, group_by, spec.get("group_order")) if group_by else [(None, data)]
        for index, (label, group) in enumerate(groups):
            group = group.sort_values([x, "__source_record__"], kind="stable") if kind == "line" else group
            color = PALETTE[index % len(PALETTE)]
            if kind == "scatter":
                ax.scatter(group[x], group[y], s=float(spec.get("point_size", 24)), alpha=0.8,
                           marker=MARKERS[index % len(MARKERS)], color=color,
                           edgecolors="black" if spec.get("point_edge", False) else "none",
                           linewidths=0.4, label=str(label) if label is not None else None)
            else:
                ax.plot(group[x], group[y], marker=MARKERS[index % len(MARKERS)],
                        linestyle=LINESTYLES[index % len(LINESTYLES)], color=color,
                        linewidth=1.2, markersize=4, label=str(label) if label is not None else None)
            visual_groups.append({"group": label, "n": len(group), "color": color,
                                  "marker": MARKERS[index % len(MARKERS)],
                                  "linestyle": str(LINESTYLES[index % len(LINESTYLES)])})
            caption_parts.append(f"{label or 'all observations'}: n={len(group)}")
        if group_by:
            ax.legend(title=group_by, frameon=False)
        if kind == "scatter" and spec.get("fit_line", False):
            xv = data[x].to_numpy(dtype=float)
            yv = data[y].to_numpy(dtype=float)
            if len(data) < 3 or np.var(xv) == 0:
                warnings.append("Overall fit line is undefined for n<3 or zero x variance")
            else:
                slope, intercept = np.polyfit(xv, yv, 1)
                grid = np.linspace(np.min(xv), np.max(xv), 200)
                fitted = intercept + slope * xv
                r2 = 1 - np.sum((yv - fitted) ** 2) / np.sum((yv - np.mean(yv)) ** 2) if np.var(yv) > 0 else None
                if r2 is None:
                    warnings.append("In-sample R² is undefined because y has zero variance; slope and intercept are still reported")
                r2_text = "NA (zero y variance)" if r2 is None else f"{r2:.6g}"
                ax.plot(grid, intercept + slope * grid, color="black", linewidth=1.0, linestyle="--", label="OLS fit")
                ax.legend(frameon=False)
                summary_rows = [{"term": "intercept", "estimate": intercept}, {"term": "slope", "estimate": slope},
                                {"term": "r_squared_in_sample", "estimate": r2}]
                caption_parts.append(f"Dashed line: overall OLS y={intercept:.6g}+({slope:.6g})x, in-sample R²={r2_text}; association only")
        ax.set_xlabel(axis_label(spec, x, "x", columns))
        ax.set_ylabel(axis_label(spec, y, "y", columns))
        apply_scale(ax, spec, data[x], data[y], warnings)
        ax.grid(True, alpha=0.2, linewidth=0.5)

    elif kind == "boxplot":
        x, y = spec["x"], spec["y"]
        groups = ordered_groups(data, x, spec.get("group_order"))
        arrays = []
        for index, (label, group) in enumerate(groups):
            values = group[y].to_numpy(dtype=float)
            arrays.append(values)
            q1, median, q3 = np.quantile(values, [0.25, 0.5, 0.75], method="linear")
            summary_rows.append({"group": label, "n": len(values), "q1": q1, "median": median, "q3": q3,
                                 "min": np.min(values), "max": np.max(values)})
            visual_groups.append({"group": label, "n": len(values), "color": PALETTE[index % len(PALETTE)],
                                  "hatch": HATCHES[index % len(HATCHES)]})
            caption_parts.append(f"{label}: n={len(values)}")
        boxes = ax.boxplot(arrays, showfliers=bool(spec.get("showfliers", True)), patch_artist=True)
        for index, box in enumerate(boxes["boxes"]):
            box.set_facecolor(PALETTE[index % len(PALETTE)])
            box.set_alpha(0.55)
            box.set_hatch(HATCHES[index % len(HATCHES)])
        ax.set_xticks(range(1, len(arrays) + 1))
        ax.set_xticklabels([label for label, _ in groups], rotation=float(spec.get("x_tick_rotation", 0)))
        ax.set_xlabel(axis_label(spec, x, "x", columns))
        ax.set_ylabel(axis_label(spec, y, "y", columns))
        apply_scale(ax, spec, None, data[y], warnings)
        ax.grid(True, axis="y", alpha=0.2, linewidth=0.5)
        caption_parts.append("Box: Q1/median/Q3; whiskers/outliers use Matplotlib boxplot defaults; no IQR observations removed")

    elif kind == "histogram":
        x = spec["x"]
        bins = spec.get("bins", 10)
        groups = ordered_groups(data, group_by, spec.get("group_order")) if group_by else [(None, data)]
        all_values = data[x].to_numpy(dtype=float)
        edges = np.histogram_bin_edges(all_values, bins=bins)
        for index, (label, group) in enumerate(groups):
            values = group[x].to_numpy(dtype=float)
            counts, _ = np.histogram(values, bins=edges, density=bool(spec.get("density", False)))
            ax.hist(values, bins=edges, density=bool(spec.get("density", False)), alpha=0.55,
                    color=PALETTE[index % len(PALETTE)], edgecolor="black", linewidth=0.4,
                    label=str(label) if label is not None else None)
            for left, right, count in zip(edges[:-1], edges[1:], counts):
                summary_rows.append({"group": label or "all", "bin_left": left, "bin_right": right,
                                     "density" if spec.get("density", False) else "count": count})
            visual_groups.append({"group": label, "n": len(values), "color": PALETTE[index % len(PALETTE)]})
            caption_parts.append(f"{label or 'all observations'}: n={len(values)}")
        if group_by:
            ax.legend(title=group_by, frameon=False)
        ax.set_xlabel(axis_label(spec, x, "x", columns))
        ax.set_ylabel("Density" if spec.get("density", False) else "Count")
        apply_scale(ax, spec, data[x], None, warnings)
        ax.grid(True, axis="y", alpha=0.2, linewidth=0.5)
        caption_parts.append(f"Shared bin edges: {len(edges)-1} bins from {edges[0]:.6g} to {edges[-1]:.6g}; density={bool(spec.get('density', False))}")

    elif kind == "bar":
        x, y = spec["x"], spec["y"]
        aggregate, error = spec.get("aggregate", "mean"), spec.get("error", "none")
        if spec.get("y_scale", "linear") == "log":
            raise VisualError("Bar charts with a zero baseline cannot use a log y scale; use a dot plot or transform the estimand explicitly")
        if error not in {"none", "sd", "se", "ci95"}:
            raise VisualError("Bar error must be none, sd, se, or ci95")
        if error != "none" and aggregate != "mean":
            raise VisualError("SD/SE/t-based 95% CI error bars are implemented only for the arithmetic mean")
        groups = ordered_groups(data, x, spec.get("group_order"))
        labels, heights, errors = [], [], []
        for index, (label, group) in enumerate(groups):
            values = np.ones(len(group), dtype=float) if aggregate == "count" else group[y].to_numpy(dtype=float)
            if aggregate == "none":
                if len(values) != 1:
                    raise VisualError("aggregate=none requires exactly one observation per category")
                bar_height = values[0]
            elif aggregate == "count":
                bar_height = len(values)
            else:
                if aggregate not in {"mean", "median", "sum"}:
                    raise VisualError("Bar aggregate must be mean, median, sum, count, or none")
                bar_height = float(getattr(np, aggregate)(values))
            error_info = summarize_error(values, error)
            if error != "none" and error_info["error"] is None:
                warnings.append(f"{error} error bar undefined for {label} with n={len(values)}")
            labels.append(label)
            heights.append(bar_height)
            errors.append(error_info["error"] or 0.0)
            summary_rows.append({"group": label, "n": len(values), "aggregate": aggregate,
                                 "estimate": bar_height, "error_definition": error, "error": error_info["error"]})
            visual_groups.append({"group": label, "n": len(values), "color": PALETTE[index % len(PALETTE)],
                                  "hatch": HATCHES[index % len(HATCHES)]})
            caption_parts.append(f"{label}: n={len(values)}")
        bars = ax.bar(np.arange(len(labels)), heights, yerr=errors if error != "none" else None,
                      capsize=3 if error != "none" else 0)
        for index, bar in enumerate(bars):
            bar.set_facecolor(PALETTE[index % len(PALETTE)])
            bar.set_alpha(0.65)
            bar.set_hatch(HATCHES[index % len(HATCHES)])
            bar.set_edgecolor("black")
            bar.set_linewidth(0.6)
        ax.axhline(0, color="black", linewidth=0.7)
        if spec.get("y_min") not in {None, 0}:
            warnings.append("Bar chart has a nonzero explicit y-axis baseline; this can exaggerate magnitude comparisons")
        ax.set_xticks(np.arange(len(labels)))
        ax.set_xticklabels(labels, rotation=float(spec.get("x_tick_rotation", 0)))
        ax.set_xlabel(axis_label(spec, x, "x", columns))
        y_title = "Count of rows" if aggregate == "count" else axis_label(spec, y, "y", columns) + (f" ({aggregate})" if aggregate != "none" else "")
        ax.set_ylabel(y_title)
        apply_scale(ax, spec, None, None if aggregate == "count" else data[y], warnings)
        ax.grid(True, axis="y", alpha=0.2, linewidth=0.5)
        caption_parts.append(f"Bars encode {aggregate}; error bars={error}; bar lengths originate at zero")

    else:  # correlation_heatmap
        variables = spec["variables"]
        method = spec.get("method", "pearson")
        if method not in {"pearson", "spearman"}:
            raise VisualError("Heatmap method must be pearson or spearman")
        matrix = pd.DataFrame(index=variables, columns=variables, dtype=float)
        pair_n = pd.DataFrame(index=variables, columns=variables, dtype=int)
        for first, second in __import__("itertools").product(variables, repeat=2):
            pair = data[[first, second]].dropna()
            pair_n.loc[first, second] = len(pair)
            matrix.loc[first, second] = pair.iloc[:, 0].corr(pair.iloc[:, 1], method=method) if len(pair) >= 3 else np.nan
            summary_rows.append({"x": first, "y": second, "n": len(pair),
                                 "estimate": matrix.loc[first, second]})
        image = ax.imshow(matrix.to_numpy(dtype=float), vmin=-1, vmax=1, cmap="RdBu_r")
        ax.set_xticks(range(len(variables)))
        ax.set_yticks(range(len(variables)))
        ax.set_xticklabels(variables, rotation=float(spec.get("x_tick_rotation", 45)), ha="right")
        ax.set_yticklabels(variables)
        for i, first in enumerate(variables):
            for j, second in enumerate(variables):
                value = matrix.loc[first, second]
                text_color = "white" if pd.notna(value) and abs(value) >= 0.55 else "black"
                ax.text(j, i, "NA" if pd.isna(value) else f"{value:.2f}", ha="center", va="center",
                        color=text_color, fontsize=max(font_size - 1, 7))
        colorbar = fig.colorbar(image, ax=ax, shrink=0.8, pad=0.02)
        colorbar.set_label(f"{method} {'ρ' if method == 'spearman' else 'r'}", size=max(font_size - 1, 7))
        caption_parts.append(f"Color scale fixed at [-1,1]; NA denotes <3 complete pairs or zero variance; pairwise n is in {summary_path.name}")
        visual_groups = [{"variable": variable, "unit": columns.get(variable, {}).get("unit", "")} for variable in variables]

    ax.title.set_fontsize(font_size)
    ax.xaxis.label.set_fontsize(font_size)
    ax.yaxis.label.set_fontsize(font_size)
    legend = ax.get_legend()
    if legend is not None:
        legend.get_title().set_fontsize(font_size)
        for text in legend.get_texts():
            text.set_fontsize(font_size)
    if spec.get("title"):
        ax.set_title(spec["title"])
    if spec.get("panel"):
        ax.text(-0.15, 1.05, spec["panel"], transform=ax.transAxes, fontsize=font_size + 3,
                fontweight="bold", va="top")
    ax.tick_params(axis="x", rotation=float(spec.get("x_tick_rotation", 0)) if kind not in {"boxplot", "bar", "correlation_heatmap"} else 0)
    data_export = data.copy()
    data_export["__source_record__"] = data_export["__source_record__"].astype(int)
    data_export.to_csv(source_data_path, index=False)
    if not summary_rows:
        summary_rows = [{"group": group["group"], "n": group["n"]} for group in visual_groups]
    pd.DataFrame(summary_rows).to_csv(summary_path, index=False)
    formats = spec.get("formats", export.get("formats", ["png", "pdf", "svg"]))
    exports = export_figure(fig, output, spec["id"], formats, width, height, dpi)
    if any(record["format"] == "pdf" and record.get("fonts_embedded") is None for record in exports):
        warnings.append("pdffonts is unavailable; PDF font embedding could not be independently checked")
    plt.close(fig)
    data_description = "source rows; pairwise complete n is reported per cell" if kind == "correlation_heatmap" else "complete mapped observations"
    missing_description = (f"Rows with at least one missing heatmap variable: {excluded}; exclusions are cell-specific"
                           if kind == "correlation_heatmap" else f"Missing required-field rows excluded: {excluded}")
    caption = (f"**{spec.get('panel', '')} {spec.get('title', spec['id'])}**. {kind} using {len(data)} {data_description}. "
               + "; ".join(caption_parts)
               + f". {missing_description}; no imputation. Source SHA-256: {{source_hash}}. "
               + f"Source rows: {source_data_path.name}; summary: {summary_path.name}.")
    return {"id": spec["id"], "type": kind, "panel": spec.get("panel"), "status": "completed_with_review_items" if warnings else "completed",
            "data_rows": len(data), "excluded_rows": excluded, "warnings": warnings,
            "source_data": str(source_data_path.relative_to(output)), "summary_data": str(summary_path.relative_to(output)),
            "exports": exports, "visual_mappings": visual_groups, "caption": caption,
            "encoding": {"x": spec.get("x"), "y": spec.get("y"), "group_by": group_by,
                         "x_scale": spec.get("x_scale", "linear"), "y_scale": spec.get("y_scale", "linear"),
                         "aggregate": spec.get("aggregate"), "error": spec.get("error"),
                         "width_mm": width, "height_mm": height, "dpi": dpi, "font_size_pt": font_size}}


def run(rules_path: Path, output: Path, force: bool):
    rules_bytes = rules_path.read_bytes()
    rules = json.loads(rules_bytes.decode("utf-8"))
    if rules.get("schema_version") != "1.0":
        raise VisualError("schema_version must be '1.0'")
    specs = rules.get("plots", [])
    if not specs:
        raise VisualError("At least one plot specification is required")
    for spec in specs:
        validate_plot_spec(spec)
    if len({spec["id"] for spec in specs}) != len(specs):
        raise VisualError("Plot ids must be unique")
    source = rules["source"]
    source_path = Path(source["path"])
    if not source_path.is_absolute():
        source_path = (rules_path.parent / source_path).resolve()
    raw_snapshot = output / f"raw_source{source_path.suffix or '.bin'}"
    output.mkdir(parents=True, exist_ok=True)
    generated_names = set(ROOT_OUTPUTS) | {raw_snapshot.name} | {f"{spec['id']}.{fmt}" for spec in specs for fmt in spec.get("formats", rules.get("export", {}).get("formats", ["png", "pdf", "svg"]))}
    generated_names |= {"result_validation.json"}
    if source_path.resolve().is_relative_to(output.resolve()) or rules_path.resolve().is_relative_to(output.resolve()):
        raise VisualError("Source and rules must be outside output_dir so force cleanup cannot delete inputs")
    planned_relative = set(generated_names) | {f"figure_data/{spec['id']}_{suffix}.csv" for spec in specs for suffix in ("source", "summary")}
    protected = {str((output / name).resolve()) for name in planned_relative}
    if str(source_path.resolve()) in protected or str(rules_path.resolve()) in protected:
        raise VisualError("Source and rules paths must not coincide with generated outputs")
    if force:
        previous = output / "run_manifest.json"
        if previous.is_file():
            try:
                old = json.loads(previous.read_text(encoding="utf-8"))
                for name in old.get("artifacts", {}):
                    allowed = (name in ROOT_OUTPUTS or re.fullmatch(r"raw_source\.[A-Za-z0-9]+", name)
                               or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.(png|pdf|svg)", name)
                               or re.fullmatch(r"figure_data/[A-Za-z_][A-Za-z0-9_]*_(source|summary)\.csv", name))
                    if not allowed:
                        continue
                    candidate = output / name
                    if candidate.is_file() and candidate.resolve().is_relative_to(output.resolve()):
                        candidate.unlink()
            except (json.JSONDecodeError, OSError, AttributeError):
                pass
        for name in planned_relative:
            candidate = output / name
            if candidate.is_file():
                candidate.unlink()
    collisions = [name for name in generated_names if (output / name).exists()]
    if collisions:
        raise VisualError(f"Refusing to overwrite generated files without --force: {sorted(collisions)}")
    (output / "figure_data").mkdir(exist_ok=True)
    if any((output / "figure_data" / f"{spec['id']}_{suffix}.csv").exists() for spec in specs for suffix in ("source", "summary")) and not force:
        raise VisualError("Figure-data outputs already exist; use a fresh directory or --force")

    frame, source_bytes, locator, actual_source = load_source(source, rules_path)
    observed_hash = sha256_bytes(source_bytes)
    if source.get("sha256") and source["sha256"].lower() != observed_hash:
        raise VisualError("Source SHA-256 mismatch")
    analysis_frame, issues, row_audit, quality = prepare_data(frame, rules, source.get("format", "csv"))
    quality.update({"case_id": rules.get("case_id"), "source_sha256": observed_hash, "source_locator": locator})
    font, font_name, font_path = setup_font(rules.get("export", {}))
    figures = []
    for spec in specs:
        try:
            figures.append(run_plot(spec, analysis_frame, rules.get("columns", {}), output, font, rules.get("export", {})))
        except Exception as exc:
            cleanup = [output / f"{spec['id']}.{fmt}" for fmt in ("png", "pdf", "svg")]
            cleanup += [output / "figure_data" / f"{spec['id']}_{suffix}.csv" for suffix in ("source", "summary")]
            for candidate in cleanup:
                if candidate.is_file():
                    candidate.unlink()
            figures.append({"id": spec["id"], "type": spec["type"], "panel": spec.get("panel"), "status": "failed",
                            "error": f"{type(exc).__name__}: {exc}", "warnings": [], "data_rows": 0,
                            "excluded_rows": 0, "source_data": None, "summary_data": None, "exports": [],
                            "visual_mappings": [], "caption": f"**{spec.get('panel', '')} {spec.get('title', spec['id'])}**. FAILED: {type(exc).__name__}: {exc}" + ". Source SHA-256: {source_hash}.",
                            "encoding": {"x": spec.get("x"), "y": spec.get("y"), "group_by": spec.get("group_by")}})
    for figure in figures:
        figure["caption"] = figure["caption"].format(source_hash=observed_hash)
    successful = [figure for figure in figures if figure["status"] != "failed"]
    failed = [figure for figure in figures if figure["status"] == "failed"]
    if not successful:
        status = "failed"
    elif failed:
        status = "partial"
    elif issues or any(figure["warnings"] for figure in figures):
        status = "completed_with_review_items"
    else:
        status = "completed"
    shutil.copyfile(actual_source, raw_snapshot)
    (output / "raw_rules.json").write_bytes(rules_bytes)
    export = analysis_frame.copy()
    export.to_csv(output / "analysis_data.csv", index=False)
    pd.DataFrame(row_audit, columns=["source_record", "action", "reason"]).to_csv(output / "row_audit.csv", index=False)
    pd.DataFrame(issues, columns=["source_record", "column", "code", "value", "action"]).to_csv(output / "data_issues.csv", index=False)
    write_json(output / "data_quality.json", quality)
    write_json(output / "rules_resolved.json", rules)
    results = {"case_id": rules.get("case_id"), "status": status,
               "source": {"locator": locator, "sha256": observed_hash},
               "quality": quality, "font": {"family": font_name, "path": font_path},
               "figures": figures, "uncertainty": rules.get("uncertainty", []) + [f"{figure['id']}: {warning}" for figure in figures for warning in figure["warnings"]] + [f"{figure['id']}: {figure['error']}" for figure in failed],
               "interpretation_guardrails": ["Visual encodings do not establish causation.", "Axis limits, log scales, aggregation, and error definitions must be read with the figure.", "IQR outliers are flagged and retained unless a separate explicit sensitivity rule is provided."]}
    write_json(output / "visualization_results.json", results)
    (output / "captions.md").write_text("# Figure captions\n\n" + "\n\n".join(figure["caption"] for figure in figures) + "\n", encoding="utf-8")

    checks = {"source_hash_matches": observed_hash == sha256_file(actual_source),
              "analysis_rows_match_quality": len(export) == quality["analysis_rows_after_exact_deduplication"],
              "issue_rows_match_quality": len(issues) == quality["issue_total"],
              "all_figures_have_source_and_summary": all((output / figure["source_data"]).is_file() and (output / figure["summary_data"]).is_file() for figure in successful),
              "all_figures_have_caption": all(figure["caption"].strip() for figure in figures),
              "all_exports_exist": all((output / record["path"]).is_file() for figure in successful for record in figure["exports"]),
              "all_png_have_300dpi_or_more": all(all(value >= 299 for value in record.get("dpi_metadata", [300])) for figure in successful for record in figure["exports"] if record["format"] == "png"),
              "figure_status_consistent": len(figures) == len(specs) and ((not successful and status == "failed") or (successful and failed and status == "partial") or (successful and not failed and status in {"completed", "completed_with_review_items"})),
              "no_imputation": quality["imputation"] == "none"}
    validation = {"all_checks_passed": all(checks.values()), "checks": checks,
                  "counts": {"figures": len(figures), "exports": sum(len(figure["exports"]) for figure in figures),
                             "issues": len(issues), "analysis_rows": len(export)}}
    write_json(output / "validation.json", validation)
    if not validation["all_checks_passed"]:
        raise VisualError(f"Internal validation failed: {validation}")
    artifacts = [raw_snapshot]
    artifacts += [output / name for name in ROOT_OUTPUTS if name != "run_manifest.json" and (output / name).is_file()]
    artifacts += [output / figure["source_data"] for figure in successful]
    artifacts += [output / figure["summary_data"] for figure in successful]
    artifacts += [output / record["path"] for figure in successful for record in figure["exports"]]
    manifest = {"tool": "publication_figures.py", "version": VERSION,
                "run_utc": datetime.now(timezone.utc).isoformat(), "python": sys.version.split()[0],
                "numpy": np.__version__, "pandas": pd.__version__, "matplotlib": matplotlib.__version__,
                "scipy": scipy.__version__, "pillow": pillow_version,
                "script_sha256": sha256_file(Path(__file__).resolve()),
                "font_path": font_path, "font_sha256": sha256_file(Path(font_path)),
                "source_path": str(actual_source), "source_sha256": observed_hash,
                "rules_sha256": sha256_bytes(rules_bytes), "raw_rules_snapshot": "raw_rules.json", "randomness": "none",
                "artifacts": {str(path.relative_to(output)): sha256_file(path) for path in artifacts}}
    write_json(output / "run_manifest.json", manifest)
    print(json.dumps({"status": status, "output_dir": str(output), "figures": len(figures),
                      "exports": validation["counts"]["exports"], "all_checks_passed": True}, ensure_ascii=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        run(args.rules.resolve(), args.output_dir.resolve(), args.force)
    except (VisualError, OSError, KeyError, ValueError, TypeError, sqlite3.Error, pd.errors.ParserError) as exc:
        output = args.output_dir.resolve()
        try:
            output.mkdir(parents=True, exist_ok=True)
            case_id = None
            try:
                case_id = json.loads(args.rules.read_text(encoding="utf-8")).get("case_id")
            except Exception:
                pass
            failure = {"case_id": case_id, "status": "failed", "error": f"{type(exc).__name__}: {exc}",
                       "figures": [], "uncertainty": ["The visualization run did not complete; no missing figure or value is implied."]}
            write_json(output / "run_failure.json", failure)
            if not (output / "visualization_results.json").exists():
                write_json(output / "visualization_results.json", failure)
            if not (output / "captions.md").exists():
                (output / "captions.md").write_text("# Figure captions\n\nNo figure completed; see run_failure.json.\n", encoding="utf-8")
        except OSError as write_exc:
            print(f"ERROR: {exc}; additionally failed to write structured failure: {write_exc}", file=sys.stderr)
            return 2
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
