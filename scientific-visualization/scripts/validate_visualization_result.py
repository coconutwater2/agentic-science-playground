#!/usr/bin/env python3
"""Fail-closed validator for final visualization-case deliverables."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image
from scipy import stats

STATUS = {"completed", "completed_with_review_items", "partial", "failed"}


class CheckError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CheckError(message)


def digest(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path):
    require(path.is_file(), f"Missing JSON: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), f"Expected JSON object: {path}")
    return value


def reference(output: Path, value, label):
    require(isinstance(value, str) and value.strip(), f"{label} must be a relative file string")
    candidate = Path(value)
    require(not candidate.is_absolute(), f"{label} must be relative")
    resolved = (output / candidate).resolve()
    require(resolved.is_relative_to(output.resolve()) and resolved.is_file(), f"Missing or unsafe {label}: {value}")
    return resolved


def rows(path: Path):
    require(path.is_file(), f"Missing table {path}")
    return len(pd.read_csv(path))


def close(actual, expected, label):
    if expected is None or (isinstance(expected, float) and not np.isfinite(expected)):
        require(actual is None or pd.isna(actual), f"{label} should be null")
        return
    require(pd.notna(actual) and math.isclose(float(actual), float(expected), rel_tol=1e-9, abs_tol=1e-10), f"{label}: {actual} != {expected}")


def verify_figure_data(plot, figure, analysis, source_path, summary_path):
    kind = plot["type"]
    group_by = plot.get("group_by")
    if kind == "correlation_heatmap":
        required = plot["variables"]
    elif kind == "bar" and plot.get("aggregate", "mean") == "count":
        required = [plot["x"]]
    elif kind == "histogram":
        required = [plot["x"]] + ([group_by] if group_by else [])
    else:
        required = [plot["x"], plot["y"]] + ([group_by] if group_by and kind in {"scatter", "line"} else [])
    expected = analysis[["__source_record__"] + required].copy()
    if kind != "correlation_heatmap":
        expected = expected.dropna(subset=required)
    actual = pd.read_csv(source_path)
    require(list(actual.columns) == list(expected.columns), f"Source columns mismatch: {figure['id']}")
    expected = expected.reset_index(drop=True)
    if kind == "line" and plot.get("x_type") == "datetime":
        expected[plot["x"]] = pd.to_datetime(expected[plot["x"]], format=plot.get("datetime_format"))
        actual[plot["x"]] = pd.to_datetime(actual[plot["x"]])
    try:
        pd.testing.assert_frame_equal(actual, expected, check_dtype=False, check_exact=False, rtol=1e-10, atol=1e-12)
    except AssertionError as exc:
        raise CheckError(f"Figure source values differ from analysis data: {figure['id']}: {exc}")
    require(len(actual) == figure.get("data_rows"), f"Figure source rows mismatch: {figure['id']}")
    summary = pd.read_csv(summary_path)
    if kind == "bar":
        aggregate, error = plot.get("aggregate", "mean"), plot.get("error", "none")
        for row in summary.to_dict("records"):
            group = expected[expected[plot["x"]].astype(str) == str(row["group"])]
            values = np.ones(len(group)) if aggregate == "count" else group[plot["y"]].to_numpy(dtype=float)
            require(len(values) == row["n"], f"Bar n mismatch: {figure['id']}")
            estimate = len(values) if aggregate == "count" else (values[0] if aggregate == "none" else getattr(np, aggregate)(values))
            close(row["estimate"], estimate, f"Bar estimate {figure['id']}")
            if error == "none":
                close(row["error"], 0.0, f"Bar zero error {figure['id']}")
            elif len(values) >= 2:
                sd = np.std(values, ddof=1)
                target = sd if error == "sd" else sd / np.sqrt(len(values))
                if error == "ci95":
                    target = stats.t.ppf(0.975, len(values) - 1) * sd / np.sqrt(len(values))
                close(row["error"], target, f"Bar error {figure['id']}")
    elif kind == "correlation_heatmap":
        method = plot.get("method", "pearson")
        for row in summary.to_dict("records"):
            pair = expected[[row["x"], row["y"]]].dropna()
            require(len(pair) == row["n"], f"Heatmap pair n mismatch: {figure['id']}")
            estimate = pair.iloc[:, 0].corr(pair.iloc[:, 1], method=method) if len(pair) >= 3 else None
            close(row["estimate"], estimate, f"Heatmap estimate {figure['id']}")
    elif kind == "histogram":
        edges = np.histogram_bin_edges(expected[plot["x"]].to_numpy(dtype=float), bins=plot.get("bins", 10))
        for row in summary.to_dict("records"):
            group = expected if not group_by else expected[expected[group_by].astype(str) == str(row["group"])]
            values = group[plot["x"]].to_numpy(dtype=float)
            counts, _ = np.histogram(values, bins=edges, density=bool(plot.get("density", False)))
            index = int(np.flatnonzero(np.isclose(edges[:-1], row["bin_left"]) & np.isclose(edges[1:], row["bin_right"]))[0])
            close(row["density" if plot.get("density", False) else "count"], counts[index], f"Histogram bin {figure['id']}")
    elif kind == "boxplot":
        for row in summary.to_dict("records"):
            values = expected.loc[expected[plot["x"]].astype(str) == str(row["group"]), plot["y"]].to_numpy(dtype=float)
            require(len(values) == row["n"], f"Boxplot n mismatch: {figure['id']}")
            for label, value in zip(("q1", "median", "q3"), np.quantile(values, [0.25, 0.5, 0.75], method="linear")):
                close(row[label], value, f"Boxplot {label} {figure['id']}")
            close(row["min"], np.min(values), f"Boxplot min {figure['id']}")
            close(row["max"], np.max(values), f"Boxplot max {figure['id']}")
    elif kind == "scatter" and plot.get("fit_line", False) and len(expected) >= 3 and np.var(expected[plot["x"]].to_numpy(dtype=float)) > 0:
        xv, yv = expected[plot["x"]].to_numpy(dtype=float), expected[plot["y"]].to_numpy(dtype=float)
        slope, intercept = np.polyfit(xv, yv, 1)
        fitted = intercept + slope * xv
        r2 = 1 - np.sum((yv - fitted) ** 2) / np.sum((yv - np.mean(yv)) ** 2) if np.var(yv) > 0 else None
        records = {row["term"]: row["estimate"] for row in summary.to_dict("records")}
        close(records["intercept"], intercept, f"Fit intercept {figure['id']}")
        close(records["slope"], slope, f"Fit slope {figure['id']}")
        close(records["r_squared_in_sample"], r2, f"Fit R2 {figure['id']}")


def validate(output: Path):
    output = output.resolve()
    result_path = output / "result.json"
    result = load_json(result_path)
    case = load_json(output / "case.json")
    require(result.get("case_id") == case.get("case_id"), "case_id mismatch")
    require(result.get("status") in STATUS, "Invalid result status")
    contract = case.get("output_contract", {})
    fields = contract.get("required") or list(contract.get("properties", {}))
    resolved = {}
    for field in fields:
        require(field in result, f"Missing output_contract field {field}")
        resolved[field] = reference(output, result[field], field)

    visual_path = resolved.get("visualization_results")
    if visual_path is None:
        visual_path = reference(output, result.get("figures"), "figures")
    visual = load_json(visual_path)
    require(visual.get("case_id") == result["case_id"], "Visualization case mismatch")
    require(visual.get("status") == result["status"], "Visualization status mismatch")
    manifest_path = resolved.get("reproducibility_manifest", output / "run_manifest.json")
    manifest = load_json(manifest_path)
    require(manifest.get("artifacts") and isinstance(manifest["artifacts"], dict), "Manifest artifacts absent")
    for name, expected in manifest["artifacts"].items():
        require(isinstance(name, str) and isinstance(expected, str), "Malformed manifest entry")
        path = reference(output, name, "manifest artifact")
        require(digest(path) == expected, f"Manifest hash mismatch: {name}")

    quality = load_json(output / "data_quality.json")
    snapshots = [path for path in output.glob("raw_source.*") if path.is_file()]
    require(len(snapshots) == 1, "Exactly one raw source snapshot is required")
    raw_snapshot = snapshots[0]
    require(manifest.get("script_sha256") and manifest.get("font_sha256"), "Code/font provenance missing")
    require(str(raw_snapshot.relative_to(output)) in manifest["artifacts"], "Raw source absent from manifest")
    require(digest(raw_snapshot) == visual.get("source", {}).get("sha256") == manifest.get("source_sha256"), "Raw snapshot/source hash mismatch")
    raw_rules = output / "raw_rules.json"
    require(raw_rules.is_file() and digest(raw_rules) == manifest.get("rules_sha256"), "Raw rules snapshot/hash missing")
    rules = load_json(output / "rules_resolved.json")
    require(json.loads(raw_rules.read_text(encoding="utf-8")) == rules, "Resolved/raw rules differ")
    require(quality.get("case_id") == result["case_id"], "Quality case mismatch")
    require(quality.get("source_sha256") == visual.get("source", {}).get("sha256") == manifest.get("source_sha256"), "Source hash mismatch")
    require(quality.get("imputation") == "none", "Imputation was not disclosed as none")
    analysis = pd.read_csv(output / "analysis_data.csv")
    require("__source_record__" in analysis.columns, "Analysis data lack source record IDs")
    require(len(analysis) == quality.get("analysis_rows_after_exact_deduplication"), "Analysis row count mismatch")
    require(rows(output / "row_audit.csv") == quality.get("input_rows"), "Row audit count mismatch")
    issue_count = rows(output / "data_issues.csv") if (output / "data_issues.csv").stat().st_size > 2 else 0
    require(issue_count == quality.get("issue_total") == sum(quality.get("issue_counts", {}).values()), "Issue count mismatch")

    figures = visual.get("figures")
    require(isinstance(figures, list) and figures, "No figure records")
    require([figure.get("id") for figure in figures] == [plot.get("id") for plot in rules.get("plots", [])], "Figure IDs/rules mismatch")
    captions = resolved.get("captions", output / "captions.md").read_text(encoding="utf-8")
    mandatory = {str(path.relative_to(output)) for path in resolved.values()}
    mandatory.discard(str(manifest_path.relative_to(output)))
    mandatory |= {"analysis_data.csv", "data_issues.csv", "row_audit.csv", "data_quality.json", "rules_resolved.json", "raw_rules.json", "validation.json", str(raw_snapshot.relative_to(output))}
    png_count = 0
    successful_count = sum(figure.get("status") in {"completed", "completed_with_review_items"} for figure in figures)
    failed_count = sum(figure.get("status") == "failed" for figure in figures)
    require(successful_count + failed_count == len(figures), "Unknown figure status")
    require((result["status"] == "failed" and successful_count == 0) or
            (result["status"] == "partial" and successful_count > 0 and failed_count > 0) or
            (result["status"] in {"completed", "completed_with_review_items"} and failed_count == 0 and successful_count > 0), "Overall/figure status mismatch")
    for figure, plot in zip(figures, rules["plots"]):
        require(figure.get("caption", "").strip() and figure["caption"] in captions, f"Caption absent: {figure['id']}")
        if figure["status"] == "failed":
            require(figure.get("error") and not figure.get("exports"), f"Failure record incomplete: {figure['id']}")
            continue
        require(figure.get("case_id", result["case_id"]) == result["case_id"], "Figure case mismatch")
        source_data = reference(output, figure.get("source_data"), "figure source data")
        summary_data = reference(output, figure.get("summary_data"), "figure summary data")
        verify_figure_data(plot, figure, analysis, source_data, summary_data)
        require(visual["source"]["sha256"] in figure["caption"], f"Caption lacks source hash: {figure['id']}")
        mandatory |= {str(source_data.relative_to(output)), str(summary_data.relative_to(output))}
        exports = figure.get("exports")
        require(isinstance(exports, list) and exports, f"No exports: {figure['id']}")
        formats = {record.get("format") for record in exports}
        require("png" in formats, f"PNG preview absent: {figure['id']}")
        require(formats & {"pdf", "svg"}, f"Vector export absent: {figure['id']}")
        for record in exports:
            path = reference(output, record.get("path"), "figure export")
            relative = str(path.relative_to(output))
            mandatory.add(relative)
            require(record.get("sha256") == manifest["artifacts"].get(relative) == digest(path), f"Export hash mismatch: {relative}")
            if record["format"] == "png":
                png_count += 1
                with Image.open(path) as check_image:
                    check_image.verify()
                with Image.open(path) as image:
                    image.load()
                    dpi = image.info.get("dpi", (0, 0))
                    require(all(value >= 299 for value in dpi), f"PNG below 300 dpi: {relative}")
                    require(list(image.size) == record.get("pixels"), f"PNG dimensions changed: {relative}")
                    expected = record.get("expected_canvas_pixels")
                    require(isinstance(expected, list) and len(expected) == 2 and all(abs(a - b) <= 2 for a, b in zip(image.size, expected)), f"Canvas size mismatch: {relative}")
            elif record["format"] == "pdf":
                require(path.read_bytes()[:4] == b"%PDF", f"Invalid PDF: {relative}")
                require(record.get("fonts_embedded") is not False, f"Unembedded PDF fonts: {relative}")
                if record.get("fonts_embedded") is None:
                    require(figure["status"] == "completed_with_review_items" and any("pdffonts" in warning for warning in figure.get("warnings", [])), f"Unchecked PDF fonts not disclosed: {relative}")
            elif record["format"] == "svg":
                root = ET.fromstring(path.read_text(encoding="utf-8"))
                require(root.tag.endswith("svg"), f"Invalid SVG: {relative}")
            else:
                raise CheckError(f"Unknown export format: {record.get('format')}")
    require(mandatory <= set(manifest["artifacts"]), f"Mandatory files missing from manifest: {sorted(mandatory - set(manifest['artifacts']))}")
    validation = load_json(output / "validation.json")
    require(validation.get("all_checks_passed") is True, "Internal validation failed")
    require(validation.get("counts", {}).get("figures") == len(figures), "Internal figure count mismatch")
    report = {"case_id": result["case_id"], "status": result["status"],
              "contract_fields": fields, "figures": len(figures), "successful_figures": successful_count,
              "failed_figures": failed_count, "png_exports": png_count,
              "issues": issue_count, "all_checks_passed": True}
    (output / "result_validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = validate(args.output_dir)
        print(json.dumps(report, ensure_ascii=False))
        return 0
    except (CheckError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, ET.ParseError, pd.errors.ParserError) as exc:
        print(f"VALIDATION FAILED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
