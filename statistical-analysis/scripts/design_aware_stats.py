#!/usr/bin/env python3
"""Design-aware, auditable statistics for configured CSV or read-only SQLite data."""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import math
import re
import shutil
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

VERSION = "1.0.0"
GENERATED = {
    "analysis_data.csv", "row_audit.csv", "data_issues.csv", "data_quality.json",
    "descriptive.csv", "inferential.csv", "analysis_results.json", "summary.md",
    "rules_resolved.json", "validation.json", "run_manifest.json", "regression_diagnostics.csv",
}
IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class AnalysisError(ValueError):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def native(value):
    if isinstance(value, dict):
        return {str(key): native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [native(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        if not math.isfinite(number):
            raise AnalysisError(f"Non-finite numeric output requires explicit null handling: {value}")
        return number
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if pd.isna(value) if not isinstance(value, (str, bytes)) else False:
        return None
    return value


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(native(value), ensure_ascii=False, indent=2,
                               allow_nan=False) + "\n", encoding="utf-8")


def finite_or_none(value) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def numeric_values(frame: pd.DataFrame, column: str) -> np.ndarray:
    values = pd.to_numeric(frame[column], errors="coerce").dropna().to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise AnalysisError(f"Non-finite numeric values remain in {column!r}")
    return values


def mean_ci(values: np.ndarray, alpha: float) -> tuple[float | None, float | None, float | None, float | None]:
    n = len(values)
    if n == 0:
        return None, None, None, None
    mean = float(np.mean(values))
    if n < 2:
        return mean, None, None, None
    sd = float(np.std(values, ddof=1))
    se = sd / math.sqrt(n)
    if se == 0:
        return mean, 0.0, mean, mean
    critical = float(stats.t.ppf(1 - alpha / 2, n - 1))
    return mean, se, mean - critical * se, mean + critical * se


def describe_array(values: np.ndarray, alpha: float) -> dict:
    n = len(values)
    result = {"n": n, "mean": None, "sd": None, "se": None,
              "mean_ci_low": None, "mean_ci_high": None, "min": None,
              "q1": None, "median": None, "q3": None, "max": None,
              "iqr": None, "skewness": None, "excess_kurtosis": None,
              "shapiro_w": None, "shapiro_p": None,
              "status": "insufficient_data" if n == 0 else "ok"}
    if n == 0:
        return result
    mean, se, low, high = mean_ci(values, alpha)
    quantiles = np.quantile(values, [0.25, 0.5, 0.75], method="linear")
    result.update({"mean": mean, "se": se, "mean_ci_low": low, "mean_ci_high": high,
                   "min": float(np.min(values)), "q1": float(quantiles[0]),
                   "median": float(quantiles[1]), "q3": float(quantiles[2]),
                   "max": float(np.max(values)), "iqr": float(quantiles[2] - quantiles[0])})
    if n >= 2:
        result["sd"] = float(np.std(values, ddof=1))
    if n >= 3 and np.std(values) > 0:
        result["skewness"] = finite_or_none(stats.skew(values, bias=False))
        result["excess_kurtosis"] = finite_or_none(stats.kurtosis(values, fisher=True, bias=False))
        if n <= 5000:
            shapiro = stats.shapiro(values)
            result["shapiro_w"] = float(shapiro.statistic)
            result["shapiro_p"] = float(shapiro.pvalue)
        else:
            result["status"] = "ok_shapiro_unavailable_n_over_5000"
    elif n >= 2:
        result["status"] = "ok_constant_distribution_diagnostics_undefined"
    return result


def hedges_g(first: np.ndarray, second: np.ndarray, alpha: float) -> tuple[float | None, float | None, float | None, float | None, float | None]:
    n1, n2 = len(first), len(second)
    if n1 < 2 or n2 < 2:
        return None, None, None, None, None
    df = n1 + n2 - 2
    pooled_var = ((n1 - 1) * np.var(first, ddof=1) + (n2 - 1) * np.var(second, ddof=1)) / df
    if pooled_var <= 0:
        return None, None, None, None, None
    d = (np.mean(first) - np.mean(second)) / math.sqrt(pooled_var)
    correction = 1 - 3 / (4 * (n1 + n2) - 9)
    g = correction * d
    variance_d = (n1 + n2) / (n1 * n2) + d * d / (2 * df)
    variance_g = correction * correction * variance_d
    z = float(stats.norm.ppf(1 - alpha / 2))
    return (float(d), float(g), float(math.sqrt(variance_g)),
            float(g - z * math.sqrt(variance_g)), float(g + z * math.sqrt(variance_g)))


def welch_mean_difference(first: np.ndarray, second: np.ndarray, alpha: float) -> dict:
    n1, n2 = len(first), len(second)
    difference = float(np.mean(first) - np.mean(second))
    result = {"estimate": difference, "std_error": None, "df": None,
              "ci_low": None, "ci_high": None, "ci_method": "Welch-Satterthwaite t"}
    if n1 < 2 or n2 < 2:
        result["ci_method"] = "undefined: each group needs n>=2"
        return result
    var1, var2 = float(np.var(first, ddof=1)), float(np.var(second, ddof=1))
    a, b = var1 / n1, var2 / n2
    se = math.sqrt(a + b)
    result["std_error"] = se
    if se == 0:
        result["ci_method"] = "undefined: both group variances are zero"
        return result
    df = (a + b) ** 2 / ((a * a / (n1 - 1) if a > 0 else 0) +
                         (b * b / (n2 - 1) if b > 0 else 0))
    critical = float(stats.t.ppf(1 - alpha / 2, df))
    result.update({"df": float(df), "ci_low": difference - critical * se,
                   "ci_high": difference + critical * se})
    return result


def holm_adjust(p_values: list[float | None]) -> list[float | None]:
    valid = [(index, p) for index, p in enumerate(p_values) if p is not None and math.isfinite(p)]
    adjusted: list[float | None] = [None] * len(p_values)
    ordered = sorted(valid, key=lambda item: item[1])
    running = 0.0
    m = len(ordered)
    for rank, (index, p) in enumerate(ordered):
        running = max(running, min(1.0, (m - rank) * p))
        adjusted[index] = running
    return adjusted


def load_source(source: dict, rules_path: Path) -> tuple[pd.DataFrame, bytes, str]:
    path = Path(source["path"])
    if not path.is_absolute():
        path = (rules_path.parent / path).resolve()
    data = path.read_bytes()
    fmt = source.get("format", "csv")
    if fmt == "csv":
        frame = pd.read_csv(path, encoding=source.get("encoding", "utf-8-sig"),
                            delimiter=source.get("delimiter", ","), keep_default_na=False)
        return frame, data, str(path)
    if fmt == "sqlite":
        query = source.get("query")
        table = source.get("table")
        if bool(query) == bool(table):
            raise AnalysisError("SQLite source requires exactly one of query or table")
        if table:
            if not isinstance(table, str) or "\x00" in table:
                raise AnalysisError("Unsafe SQLite table identifier")
            query = f'SELECT * FROM "{table.replace(chr(34), chr(34) * 2)}"'
        if not re.match(r"^\s*(SELECT|WITH)\b", query, re.IGNORECASE) or ";" in query.rstrip().rstrip(";"):
            raise AnalysisError("Only one read-only SELECT/WITH SQLite query is allowed")
        uri = path.resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True)
        try:
            frame = pd.read_sql_query(query, connection)
        finally:
            connection.close()
        return frame, data, f"{path} :: {query}"
    raise AnalysisError("source.format must be csv or sqlite")


def prepare_data(frame: pd.DataFrame, rules: dict, source_kind: str):
    columns = rules.get("columns", {})
    global_missing = {str(x) for x in rules.get("missing_tokens", [""])}
    issues = []
    source_records = np.arange(2 if source_kind == "csv" else 1, len(frame) + (2 if source_kind == "csv" else 1))
    frame.insert(0, "__source_record__", source_records)
    original = frame.copy()
    raw_duplicate_frame = frame.copy()
    for name, spec in columns.items():
        if name not in frame:
            raise AnalysisError(f"Declared column {name!r} is absent")
        tokens = global_missing | {str(x) for x in spec.get("missing_tokens", [])}
        mask = frame[name].astype(str).isin(tokens) | frame[name].isna()
        for idx in frame.index[mask]:
            issues.append({"source_record": frame.at[idx, "__source_record__"], "column": name,
                           "code": "MISSING", "value": original.at[idx, name], "action": "excluded_from_relevant_analysis"})
        frame.loc[mask, name] = np.nan
        if spec.get("type") == "numeric":
            converted = pd.to_numeric(frame[name], errors="coerce")
            invalid = frame[name].notna() & converted.isna()
            for idx in frame.index[invalid]:
                issues.append({"source_record": frame.at[idx, "__source_record__"], "column": name,
                               "code": "INVALID_NUMERIC", "value": original.at[idx, name],
                               "action": "set_missing_no_imputation"})
            frame[name] = converted
            nonfinite = frame[name].notna() & ~np.isfinite(frame[name])
            for idx in frame.index[nonfinite]:
                issues.append({"source_record": frame.at[idx, "__source_record__"], "column": name,
                               "code": "NONFINITE_NUMERIC", "value": original.at[idx, name],
                               "action": "set_missing_no_imputation; infinite values are not valid measurements"})
            frame.loc[nonfinite, name] = np.nan

    exact_dup = raw_duplicate_frame.duplicated(subset=[c for c in raw_duplicate_frame.columns if c != "__source_record__"], keep=False)
    duplicate_action = rules.get("exact_duplicate_action", "flag")
    if duplicate_action not in {"flag", "drop"}:
        raise AnalysisError("exact_duplicate_action must be flag or drop")
    for idx in frame.index[exact_dup]:
        issues.append({"source_record": frame.at[idx, "__source_record__"], "column": "__row__",
                       "code": "EXACT_DUPLICATE", "value": "full row",
                       "action": duplicate_action})
    drop_indices = set(frame.index[raw_duplicate_frame.duplicated(subset=[c for c in raw_duplicate_frame.columns if c != "__source_record__"], keep="first")]) if duplicate_action == "drop" else set()

    key_columns = rules.get("key_columns", [])
    if key_columns:
        missing_keys = frame[key_columns].isna().any(axis=1)
        duplicated_keys = frame[key_columns].astype(str).apply(lambda row: tuple(row), axis=1)
        key_dup = duplicated_keys.duplicated(keep=False) & ~missing_keys
        for idx in frame.index[key_dup]:
            issues.append({"source_record": frame.at[idx, "__source_record__"], "column": "|".join(key_columns),
                           "code": "KEY_DUPLICATE", "value": str(duplicated_keys.loc[idx]),
                           "action": "flag_only_no_automatic_key_deduplication"})
        for idx in frame.index[missing_keys]:
            issues.append({"source_record": frame.at[idx, "__source_record__"], "column": "|".join(key_columns),
                           "code": "MISSING_KEY", "value": "", "action": "flag_only"})

    outliers = []
    for name, spec in columns.items():
        if spec.get("type") != "numeric":
            continue
        values = frame[name].dropna()
        if len(values) < 4:
            continue
        q1, q3 = np.quantile(values, [0.25, 0.75], method="linear")
        iqr = q3 - q1
        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        mask = frame[name].notna() & ((frame[name] < low) | (frame[name] > high))
        for idx in frame.index[mask]:
            record = {"source_record": frame.at[idx, "__source_record__"], "column": name,
                      "code": "OUTLIER_IQR", "value": frame.at[idx, name],
                      "action": f"flag_only; fence=[{low},{high}]"}
            issues.append(record)
            outliers.append(record)

    row_audit = []
    for idx, row in frame.iterrows():
        dropped = idx in drop_indices
        row_audit.append({"source_record": row["__source_record__"],
                          "action": "dropped_exact_duplicate" if dropped else "retained",
                          "reason": "exact_duplicate_action=drop" if dropped else "missing values are handled per analysis; IQR outliers are never dropped"})
    analysis_frame = frame.drop(index=list(drop_indices)).copy()
    return analysis_frame, issues, row_audit, {
        "input_rows": len(frame), "analysis_rows_after_exact_deduplication": len(analysis_frame),
        "exact_duplicate_rows": int(exact_dup.sum()), "dropped_exact_duplicate_rows": len(drop_indices),
        "issue_total": len(issues), "issue_counts": dict(Counter(issue["code"] for issue in issues)),
        "imputation": "none", "outlier_policy": "1.5*IQR flag only; never automatic removal",
    }


def run_describe(analysis: dict, frame: pd.DataFrame, columns: dict, alpha: float):
    variables = analysis.get("variables") or [name for name, spec in columns.items() if spec.get("type") == "numeric"]
    group_by = analysis.get("group_by")
    rows = []
    for variable in variables:
        if columns.get(variable, {}).get("type") != "numeric":
            raise AnalysisError(f"Describe variable {variable!r} must be declared numeric")
        subsets = [("__overall__", frame)]
        if group_by:
            subsets = [(str(value), group) for value, group in frame.dropna(subset=[group_by]).groupby(group_by, sort=False, observed=True)]
        for group_value, subset in subsets:
            present = subset[variable].notna()
            values = numeric_values(subset[present], variable)
            row = {"analysis_id": analysis["id"], "variable": variable, "group_by": group_by or "",
                   "group": group_value, "unit": columns[variable].get("unit", ""),
                   "n_missing": int((~present).sum()), **describe_array(values, alpha)}
            rows.append(row)
    return {"type": "describe", "rows": rows}


def student_mean_difference(first: np.ndarray, second: np.ndarray, alpha: float) -> dict:
    n1, n2 = len(first), len(second)
    difference = float(np.mean(first) - np.mean(second))
    result = {"estimate": difference, "std_error": None, "df": n1 + n2 - 2,
              "ci_low": None, "ci_high": None, "ci_method": "pooled-variance Student t"}
    if n1 < 2 or n2 < 2:
        result["ci_method"] = "undefined: each group needs n>=2"
        return result
    df = n1 + n2 - 2
    pooled_var = ((n1 - 1) * np.var(first, ddof=1) + (n2 - 1) * np.var(second, ddof=1)) / df
    if pooled_var <= 0:
        result["ci_method"] = "undefined: pooled variance is zero"
        return result
    se = math.sqrt(pooled_var * (1 / n1 + 1 / n2))
    critical = float(stats.t.ppf(1 - alpha / 2, df))
    result.update({"std_error": se, "ci_low": difference - critical * se,
                   "ci_high": difference + critical * se})
    return result


def two_group_result(first: np.ndarray, second: np.ndarray, method: str, alpha: float):
    result = {"method": method, "statistic": None, "df": None, "p_value": None,
              "mean_difference": student_mean_difference(first, second, alpha) if method == "student_t" else welch_mean_difference(first, second, alpha),
              "cohens_d": None, "hedges_g": None, "hedges_g_se": None,
              "hedges_g_ci_low": None, "hedges_g_ci_high": None,
              "rank_biserial": None, "status": "ok"}
    d, g, gse, glow, ghigh = hedges_g(first, second, alpha)
    result.update({"cohens_d": d, "hedges_g": g, "hedges_g_se": gse,
                   "hedges_g_ci_low": glow, "hedges_g_ci_high": ghigh,
                   "hedges_g_ci_method": f"large-sample normal approximation; confidence={100 * (1 - alpha):g}%"})
    if min(len(first), len(second)) < 2 and method in {"welch_t", "student_t"}:
        result["status"] = "insufficient_group_n_for_t_test"
        return result
    if method in {"welch_t", "student_t"}:
        equal_var = method == "student_t"
        test = stats.ttest_ind(first, second, equal_var=equal_var, nan_policy="omit")
        if not math.isfinite(float(test.statistic)) or not math.isfinite(float(test.pvalue)):
            result["status"] = "undefined_zero_variance_or_degenerate_test"
            result["statistic"] = None
            result["p_value"] = None
        else:
            result["statistic"] = float(test.statistic)
            result["p_value"] = float(test.pvalue)
            if equal_var:
                result["df"] = len(first) + len(second) - 2
            else:
                result["df"] = result["mean_difference"]["df"]
    elif method == "mannwhitney":
        test = stats.mannwhitneyu(first, second, alternative="two-sided", method="auto")
        if not math.isfinite(float(test.statistic)) or not math.isfinite(float(test.pvalue)):
            result["status"] = "undefined_degenerate_rank_test"
        else:
            result["statistic"] = float(test.statistic)
            result["p_value"] = float(test.pvalue)
            result["rank_biserial"] = float(2 * test.statistic / (len(first) * len(second)) - 1)
    else:
        raise AnalysisError(f"Unsupported two-group method {method}")
    return result


def oneway_result(groups: list[np.ndarray], method: str):
    k = len(groups)
    ns = np.array([len(group) for group in groups])
    means = np.array([np.mean(group) for group in groups])
    variances = np.array([np.var(group, ddof=1) for group in groups])
    all_values = np.concatenate(groups)
    grand_mean = np.mean(all_values)
    ss_between = float(np.sum(ns * (means - grand_mean) ** 2))
    ss_total = float(np.sum((all_values - grand_mean) ** 2))
    eta = ss_between / ss_total if ss_total > 0 else None
    result = {"method": method, "statistic": None, "df1": k - 1, "df2": None,
              "p_value": None, "eta_squared": eta, "omega_squared": None,
              "epsilon_squared": None, "status": "ok"}
    if method == "oneway":
        ms_within = float(np.sum((ns - 1) * variances) / (ns.sum() - k))
        ms_between = ss_between / (k - 1)
        result["df2"] = int(ns.sum() - k)
        result["omega_squared"] = float((ss_between - (k - 1) * ms_within) / (ss_total + ms_within)) if ss_total + ms_within > 0 else None
        if ms_within <= 0:
            result["status"] = "undefined_zero_within_group_variance"
        else:
            f_value = ms_between / ms_within
            result["statistic"] = float(f_value)
            result["p_value"] = float(stats.f.sf(f_value, k - 1, ns.sum() - k))
    elif method == "welch_anova":
        if np.any(variances <= 0):
            result["status"] = "undefined_zero_group_variance_for_welch_anova"
            return result
        weights = ns / variances
        weight_sum = weights.sum()
        weighted_mean = np.sum(weights * means) / weight_sum
        correction_sum = np.sum((1 - weights / weight_sum) ** 2 / (ns - 1))
        if correction_sum <= 0:
            result["status"] = "undefined_welch_df"
            return result
        numerator = np.sum(weights * (means - weighted_mean) ** 2) / (k - 1)
        denominator = 1 + 2 * (k - 2) / (k * k - 1) * correction_sum
        f_value = numerator / denominator
        df2 = (k * k - 1) / (3 * correction_sum)
        result.update({"statistic": float(f_value), "df2": float(df2),
                       "p_value": float(stats.f.sf(f_value, k - 1, df2))})
    elif method == "kruskal":
        test = stats.kruskal(*groups)
        if not math.isfinite(float(test.statistic)) or not math.isfinite(float(test.pvalue)):
            result["status"] = "undefined_all_values_identical"
        else:
            result.update({"statistic": float(test.statistic), "df2": None,
                           "p_value": float(test.pvalue),
                           "epsilon_squared": float((test.statistic - k + 1) / (ns.sum() - k))})
    else:
        raise AnalysisError(f"Unsupported multi-group method {method}")
    return result


def scalar_value(value):
    return value.item() if isinstance(value, np.generic) else value


def group_token(value) -> tuple[str, str]:
    value = scalar_value(value)
    return type(value).__name__, repr(value)


def run_compare(analysis: dict, frame: pd.DataFrame, columns: dict, alpha: float):
    variable, group_by = analysis["variable"], analysis["group_by"]
    usable = frame.dropna(subset=[variable, group_by])
    observed = {}
    for value, group in usable.groupby(group_by, sort=False, observed=True):
        value = scalar_value(value)
        observed[group_token(value)] = {"value": value, "label": str(value),
                                        "values": numeric_values(group, variable)}
    requested_order = analysis.get("group_order")
    if requested_order is None:
        ordered_tokens = sorted(observed)
        order_basis = "deterministic type-and-value ordering; not SQLite row order"
    else:
        if not isinstance(requested_order, list):
            raise AnalysisError("group_order must be an array containing every observed group exactly once")
        ordered_tokens = [group_token(value) for value in requested_order]
        if len(set(ordered_tokens)) != len(ordered_tokens):
            raise AnalysisError("group_order contains duplicate groups")
        if set(ordered_tokens) != set(observed):
            raise AnalysisError(f"group_order must match observed groups exactly; observed={list(observed)}, requested={ordered_tokens}")
        order_basis = "explicit complete group_order"
    ordered_names = [observed[token]["label"] for token in ordered_tokens]
    if len(set(ordered_names)) != len(ordered_names):
        raise AnalysisError("Groups with distinct types but identical display labels require source-level recoding before analysis")
    if len(ordered_tokens) < 2:
        return {"type": "compare", "status": "insufficient_nonempty_groups",
                "group_n": {observed[token]["label"]: len(observed[token]["values"]) for token in ordered_tokens}}
    method = analysis.get("method", "auto")
    if method == "auto":
        method = "mannwhitney" if columns[variable].get("ordinal") and len(ordered_tokens) == 2 else ("welch_t" if len(ordered_tokens) == 2 else "welch_anova")
    if len(ordered_tokens) == 2 and method in {"oneway", "welch_anova", "kruskal"}:
        raise AnalysisError("Use a two-group method for exactly two groups")
    if len(ordered_tokens) > 2 and method in {"welch_t", "student_t", "mannwhitney"}:
        raise AnalysisError("Use a multi-group method for more than two groups")
    result = {"type": "compare", "variable": variable, "group_by": group_by,
              "unit": columns[variable].get("unit", ""), "group_order": ordered_names,
              "group_n": {observed[token]["label"]: len(observed[token]["values"]) for token in ordered_tokens},
              "alpha": alpha, "group_order_basis": order_basis,
              "method_selection": "auto defaults to Welch for independent numeric groups; ordinal two-group defaults to Mann-Whitney" if analysis.get("method", "auto") == "auto" else "explicit workorder rule",
              "__plot_data__": [{"label": f"{observed[token]['label']} (n={len(observed[token]['values'])})",
                                 "values": observed[token]["values"]} for token in ordered_tokens]}
    if len(ordered_tokens) == 2:
        reference_value = scalar_value(analysis.get("reference", observed[ordered_tokens[0]]["value"]))
        comparison_value = scalar_value(analysis.get("comparison", observed[ordered_tokens[1]]["value"]))
        reference_token, comparison_token = group_token(reference_value), group_token(comparison_value)
        if reference_token not in observed or comparison_token not in observed or reference_token == comparison_token:
            raise AnalysisError("reference and comparison must be distinct observed groups in group_order")
        if {reference_token, comparison_token} != set(ordered_tokens):
            raise AnalysisError("Two-group reference/comparison must cover both ordered groups")
        reference, comparison = observed[reference_token]["label"], observed[comparison_token]["label"]
        result.update({"reference": reference, "comparison": comparison,
                       "contrast": f"{comparison} - {reference}",
                       **two_group_result(observed[comparison_token]["values"], observed[reference_token]["values"], method, alpha)})
    else:
        arrays = [observed[token]["values"] for token in ordered_tokens]
        if any(len(group) < 2 for group in arrays) and method in {"oneway", "welch_anova"}:
            result.update({"method": method, "status": "insufficient_group_n_for_anova"})
        else:
            result.update(oneway_result(arrays, method))
        post_hoc = analysis.get("post_hoc", "none")
        if post_hoc != "none":
            if post_hoc not in {"welch_t", "mannwhitney"}:
                raise AnalysisError("post_hoc must be none, welch_t, or mannwhitney")
            pairwise = []
            for reference_token, comparison_token in itertools.combinations(ordered_tokens, 2):
                reference, comparison = observed[reference_token]["label"], observed[comparison_token]["label"]
                pair = two_group_result(observed[comparison_token]["values"], observed[reference_token]["values"], post_hoc, alpha)
                pair["ci_multiplicity"] = "nominal unadjusted intervals; only p-values are Holm-adjusted"
                pairwise.append({"reference": reference, "comparison": comparison,
                                 "contrast": f"{comparison} - {reference}", **pair})
            adjusted = holm_adjust([pair["p_value"] for pair in pairwise])
            for pair, p_adj in zip(pairwise, adjusted):
                pair["p_adjusted_holm"] = p_adj
            result["post_hoc"] = {"method": post_hoc, "family": "all pairwise contrasts within this analysis",
                                  "multiplicity": "Holm p-values; pairwise CIs remain nominal and unadjusted", "rows": pairwise}
    return result


def fisher_ci(r: float, n: int, alpha: float, label: str):
    if n <= 3 or not math.isfinite(r) or abs(r) >= 1:
        return None, None, f"{label} CI undefined for n<=3 or |r|=1"
    z = np.arctanh(r)
    se = 1 / math.sqrt(n - 3)
    critical = stats.norm.ppf(1 - alpha / 2)
    return (float(np.tanh(z - critical * se)), float(np.tanh(z + critical * se)),
            f"Fisher-z approximation for {label}")


def run_correlation(analysis: dict, frame: pd.DataFrame, columns: dict, alpha: float):
    variables = analysis["variables"]
    methods = analysis.get("methods", [analysis.get("method", "pearson")])
    if isinstance(methods, str):
        methods = [methods]
    if not methods or any(method not in {"pearson", "spearman"} for method in methods):
        raise AnalysisError("Correlation methods must be pearson and/or spearman")
    rows = []
    for first, second in itertools.combinations(variables, 2):
        pair = frame[[first, second]].dropna()
        n = len(pair)
        for method in methods:
            row = {"analysis_id": analysis["id"], "x": first, "y": second, "n": n,
                   "method": method, "estimate_name": "r" if method == "pearson" else "rho",
                   "estimate": None, "p_value": None, "ci_low": None, "ci_high": None,
                   "ci_method": None, "status": "ok"}
            if n < 3:
                row["status"] = "insufficient_complete_pairs_n<3"
            else:
                test = stats.pearsonr(pair[first], pair[second]) if method == "pearson" else stats.spearmanr(pair[first], pair[second])
                if not math.isfinite(float(test.statistic)) or not math.isfinite(float(test.pvalue)):
                    row["status"] = "undefined_zero_variance_or_degenerate_pair"
                else:
                    row["estimate"] = float(test.statistic)
                    row["p_value"] = float(test.pvalue)
                    low, high, ci_method = fisher_ci(row["estimate"], n, alpha, method)
                    row.update({"ci_low": low, "ci_high": high, "ci_method": ci_method})
                    if low is None or high is None:
                        row["status"] = "ok_estimate_but_ci_undefined"
            rows.append(row)
    for method in methods:
        indices = [i for i, row in enumerate(rows) if row["method"] == method]
        adjusted = holm_adjust([rows[i]["p_value"] for i in indices])
        for i, value in zip(indices, adjusted):
            rows[i]["p_adjusted_holm"] = value
            rows[i]["multiplicity_family"] = f"all {method} pairs within {analysis['id']}"
    return {"type": "correlation", "rows": rows, "complete_case_rule": "pairwise complete observations; n reported for every pair"}


def run_paired(analysis: dict, frame: pd.DataFrame, columns: dict, alpha: float):
    first, second = analysis["column_a"], analysis["column_b"]
    pairs = frame[[first, second]].dropna()
    a, b = numeric_values(pairs, first), numeric_values(pairs, second)
    differences = b - a
    method = analysis.get("method", "paired_t")
    result = {"type": "paired", "column_a": first, "column_b": second, "contrast": f"{second} - {first}",
              "n_pairs": len(differences), "method": method,
              "difference_descriptive": describe_array(differences, alpha),
              "statistic": None, "df": None, "p_value": None, "cohens_dz": None,
              "cohens_dz_se": None, "cohens_dz_ci_low": None, "cohens_dz_ci_high": None,
              "cohens_dz_ci_method": "large-sample normal approximation", "status": "ok"}
    if len(differences) < 2:
        result["status"] = "insufficient_pairs"
        return result
    sd = np.std(differences, ddof=1)
    if sd > 0:
        dz = float(np.mean(differences) / sd)
        se_dz = math.sqrt(1 / len(differences) + dz * dz / (2 * (len(differences) - 1)))
        critical = float(stats.norm.ppf(1 - alpha / 2))
        result.update({"cohens_dz": dz, "cohens_dz_se": se_dz,
                       "cohens_dz_ci_low": dz - critical * se_dz,
                       "cohens_dz_ci_high": dz + critical * se_dz})
    if method == "paired_t":
        test = stats.ttest_rel(b, a)
        result["df"] = len(differences) - 1
    else:
        raise AnalysisError("The generic engine supports paired_t only; use a case-specific signed-rank workflow with matched estimand and CI for Wilcoxon")
    if math.isfinite(float(test.statistic)) and math.isfinite(float(test.pvalue)):
        result["statistic"] = float(test.statistic)
        result["p_value"] = float(test.pvalue)
    else:
        result["status"] = "undefined_degenerate_paired_test"
    return result


def run_regression(analysis: dict, frame: pd.DataFrame, columns: dict, alpha: float):
    predictors, outcome = analysis["x"], analysis["y"]
    if isinstance(predictors, str):
        predictors = [predictors]
    needed = predictors + [outcome]
    complete = frame[needed].dropna()
    n = len(complete)
    y = complete[outcome].to_numpy(dtype=float)
    x_raw = complete[predictors].to_numpy(dtype=float)
    design = np.column_stack([np.ones(n), x_raw]) if n else np.empty((0, len(predictors) + 1))
    p = design.shape[1]
    result = {"type": "regression", "outcome": outcome, "predictors": predictors,
              "n_complete": n, "estimand": "ordinary least squares conditional association; not causal or out-of-sample performance",
              "coefficients": [], "r_squared": None, "adjusted_r_squared": None,
              "f_statistic": None, "f_df1": len(predictors), "f_df2": None, "f_p_value": None,
              "residual_shapiro_w": None, "residual_shapiro_p": None, "status": "ok"}
    if n <= p or np.linalg.matrix_rank(design) < p:
        result["status"] = "insufficient_n_or_rank_deficient_design"
        return result
    beta, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    fitted = design @ beta
    residuals = y - fitted
    df = n - p
    sse = float(residuals @ residuals)
    sst = float(np.sum((y - np.mean(y)) ** 2))
    sigma2 = sse / df
    covariance = sigma2 * np.linalg.pinv(design.T @ design)
    se = np.sqrt(np.diag(covariance))
    critical = stats.t.ppf(1 - alpha / 2, df)
    sy = np.std(y, ddof=1)
    for index, term in enumerate(["intercept"] + predictors):
        t_value = beta[index] / se[index] if se[index] > 0 else None
        row = {"term": term, "estimate": float(beta[index]), "std_error": float(se[index]),
               "t": finite_or_none(t_value), "df": df,
               "p_value": float(2 * stats.t.sf(abs(t_value), df)) if t_value is not None and math.isfinite(t_value) else None,
               "ci_low": float(beta[index] - critical * se[index]),
               "ci_high": float(beta[index] + critical * se[index]), "standardized_beta": None}
        if term != "intercept" and sy > 0:
            sx = np.std(complete[term].to_numpy(dtype=float), ddof=1)
            row["standardized_beta"] = float(beta[index] * sx / sy)
        result["coefficients"].append(row)
    result["r_squared"] = 1 - sse / sst if sst > 0 else None
    result["adjusted_r_squared"] = 1 - (1 - result["r_squared"]) * (n - 1) / df if result["r_squared"] is not None else None
    result["f_df2"] = df
    residual_tolerance = np.finfo(float).eps * max(sst, 1.0) * n
    if sst <= 0:
        result["status"] = "degenerate_constant_outcome_r_squared_and_f_undefined"
    elif len(predictors) > 0:
        if sse <= residual_tolerance:
            result["status"] = "degenerate_perfect_or_numerically_perfect_fit_f_undefined"
        else:
            ssr = sst - sse
            if ssr <= 0:
                result["f_statistic"] = 0.0
                result["f_p_value"] = 1.0
            else:
                f_value = (ssr / len(predictors)) / (sse / df)
                result["f_statistic"] = float(f_value)
                result["f_p_value"] = float(stats.f.sf(f_value, len(predictors), df))
    if 3 <= n <= 5000 and np.std(residuals) > 0:
        test = stats.shapiro(residuals)
        result["residual_shapiro_w"] = float(test.statistic)
        result["residual_shapiro_p"] = float(test.pvalue)
    result["diagnostics"] = {"residual_mean": float(np.mean(residuals)), "residual_sse": sse,
                             "residual_df": df, "note": "Inspect residual-vs-fitted and Q-Q plots; Shapiro alone does not establish model adequacy."}
    result["__diagnostic_rows__"] = [{"fitted": float(f), "residual": float(r)} for f, r in zip(fitted, residuals)]
    return result


def flatten_inferential(analyses: list[dict]) -> list[dict]:
    rows = []
    for analysis in analyses:
        aid = analysis.get("id", "analysis")
        if analysis.get("type") == "compare":
            if analysis.get("method") == "mannwhitney":
                primary_effect, primary_value = "rank_biserial", analysis.get("rank_biserial")
                primary_low = primary_high = None
            elif analysis.get("method") == "kruskal":
                primary_effect, primary_value = "epsilon_squared", analysis.get("epsilon_squared")
                primary_low = primary_high = None
            elif "hedges_g" in analysis:
                primary_effect, primary_value = "hedges_g", analysis.get("hedges_g")
                primary_low, primary_high = analysis.get("hedges_g_ci_low"), analysis.get("hedges_g_ci_high")
            else:
                primary_effect, primary_value = "eta_squared", analysis.get("eta_squared")
                primary_low = primary_high = None
            base = {"analysis_id": aid, "analysis_type": "compare", "term": analysis.get("contrast", analysis.get("variable")),
                    "method": analysis.get("method"), "n": json.dumps(analysis.get("group_n"), ensure_ascii=False),
                    "estimate": analysis.get("mean_difference", {}).get("estimate"),
                    "std_error": analysis.get("mean_difference", {}).get("std_error"),
                    "ci_low": analysis.get("mean_difference", {}).get("ci_low"),
                    "ci_high": analysis.get("mean_difference", {}).get("ci_high"),
                    "statistic": analysis.get("statistic"), "df1": analysis.get("df1"),
                    "df2": analysis.get("df2", analysis.get("df")), "p_value": analysis.get("p_value"),
                    "p_adjusted": None, "effect_name": primary_effect,
                    "effect_value": primary_value,
                    "effect_ci_low": primary_low, "effect_ci_high": primary_high,
                    "status": analysis.get("status"),
                    "details": analysis.get("mean_difference", {}).get("ci_method", "omnibus effect; raw eta_squared is supplementary for Kruskal")}
            rows.append(base)
            for pair in analysis.get("post_hoc", {}).get("rows", []):
                rows.append({"analysis_id": aid, "analysis_type": "post_hoc", "term": pair["contrast"],
                             "method": pair["method"], "n": "", "estimate": pair["mean_difference"]["estimate"],
                             "std_error": pair["mean_difference"]["std_error"], "ci_low": pair["mean_difference"]["ci_low"],
                             "ci_high": pair["mean_difference"]["ci_high"], "statistic": pair["statistic"],
                             "df1": None, "df2": pair["df"], "p_value": pair["p_value"],
                             "p_adjusted": pair.get("p_adjusted_holm"),
                             "effect_name": "rank_biserial" if pair["method"] == "mannwhitney" else "hedges_g",
                             "effect_value": pair.get("rank_biserial") if pair["method"] == "mannwhitney" else pair.get("hedges_g"),
                             "effect_ci_low": None if pair["method"] == "mannwhitney" else pair.get("hedges_g_ci_low"),
                             "effect_ci_high": None if pair["method"] == "mannwhitney" else pair.get("hedges_g_ci_high"),
                             "status": pair["status"], "details": "Holm-adjusted p; nominal unadjusted CI; " + pair["mean_difference"]["ci_method"]})
        elif analysis.get("type") == "correlation":
            for row in analysis["rows"]:
                rows.append({"analysis_id": aid, "analysis_type": "correlation", "term": f"{row['y']} ~ {row['x']}",
                             "method": row["method"], "n": row["n"], "estimate": row["estimate"],
                             "std_error": None, "ci_low": row["ci_low"], "ci_high": row["ci_high"],
                             "statistic": None, "df1": None, "df2": row["n"] - 2,
                             "p_value": row["p_value"], "p_adjusted": row.get("p_adjusted_holm"),
                             "effect_name": row["estimate_name"], "effect_value": row["estimate"],
                             "effect_ci_low": row["ci_low"], "effect_ci_high": row["ci_high"],
                             "status": row["status"], "details": row.get("ci_method")})
        elif analysis.get("type") == "paired":
            desc = analysis.get("difference_descriptive", {})
            rows.append({"analysis_id": aid, "analysis_type": "paired", "term": analysis.get("contrast"),
                         "method": analysis.get("method"), "n": analysis.get("n_pairs"),
                         "estimate": desc.get("mean"), "std_error": desc.get("se"),
                         "ci_low": desc.get("mean_ci_low"), "ci_high": desc.get("mean_ci_high"),
                         "statistic": analysis.get("statistic"), "df1": None, "df2": analysis.get("df"),
                         "p_value": analysis.get("p_value"), "p_adjusted": None,
                         "effect_name": "cohens_dz", "effect_value": analysis.get("cohens_dz"),
                         "effect_ci_low": analysis.get("cohens_dz_ci_low"), "effect_ci_high": analysis.get("cohens_dz_ci_high"),
                         "status": analysis.get("status"), "details": analysis.get("cohens_dz_ci_method", "")})
        elif analysis.get("type") == "regression":
            rows.append({"analysis_id": aid, "analysis_type": "regression_model", "term": "overall OLS model",
                         "method": "OLS F", "n": analysis["n_complete"], "estimate": None,
                         "std_error": None, "ci_low": None, "ci_high": None,
                         "statistic": analysis.get("f_statistic"), "df1": analysis.get("f_df1"),
                         "df2": analysis.get("f_df2"), "p_value": analysis.get("f_p_value"),
                         "p_adjusted": None, "effect_name": "r_squared", "effect_value": analysis.get("r_squared"),
                         "effect_ci_low": None, "effect_ci_high": None, "status": analysis.get("status"),
                         "details": analysis.get("estimand", "")})
            for row in analysis.get("coefficients", []):
                rows.append({"analysis_id": aid, "analysis_type": "regression_coefficient", "term": row["term"],
                             "method": "OLS", "n": analysis["n_complete"], "estimate": row["estimate"],
                             "std_error": row["std_error"], "ci_low": row["ci_low"], "ci_high": row["ci_high"],
                             "statistic": row["t"], "df1": None, "df2": row["df"], "p_value": row["p_value"],
                             "p_adjusted": None, "effect_name": "standardized_beta" if row["term"] != "intercept" else "",
                             "effect_value": row["standardized_beta"], "effect_ci_low": None,
                             "effect_ci_high": None, "status": analysis["status"], "details": "conditional association; not causal"})
    return rows


def make_plots(frame: pd.DataFrame, analyses: list[dict], output: Path) -> list[str]:
    requested = [analysis for analysis in analyses if analysis.get("plot_requested")]
    if not requested:
        return []
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    paths = []
    for analysis in requested:
        if analysis["type"] == "compare":
            variable, group_by = analysis["variable"], analysis["group_by"]
            plot_groups = analysis.get("__plot_data__", [])
            if not plot_groups:
                continue
            labels = [group["label"] for group in plot_groups]
            data = [group["values"] for group in plot_groups]
            fig, ax = plt.subplots(figsize=(7, 4.5))
            ax.boxplot(data)
            ax.set_xticks(range(1, len(labels) + 1))
            ax.set_xticklabels(labels)
            ax.set_ylabel(variable + (f" ({analysis.get('unit')})" if analysis.get("unit") else ""))
            ax.set_xlabel(group_by)
            ax.set_title(f"Observed distributions: {variable} by {group_by}")
            fig.tight_layout()
            path = output / f"{analysis['id']}_boxplot.png"
            fig.savefig(path, dpi=160)
            plt.close(fig)
            paths.append(path.name)
        elif analysis["type"] == "regression":
            rows = analysis.get("__diagnostic_rows__", [])
            if not rows:
                continue
            fitted = [row["fitted"] for row in rows]
            residuals = [row["residual"] for row in rows]
            for kind in ("residual_fit", "qq"):
                fig, ax = plt.subplots(figsize=(6, 4.5))
                if kind == "residual_fit":
                    ax.scatter(fitted, residuals, s=18, alpha=0.75)
                    ax.axhline(0, color="black", linewidth=1)
                    ax.set_xlabel("Fitted value")
                    ax.set_ylabel("Residual")
                    ax.set_title("Residuals vs fitted values")
                else:
                    stats.probplot(residuals, dist="norm", plot=ax)
                    ax.set_title("Normal Q-Q plot of residuals")
                fig.tight_layout()
                path = output / f"{analysis['id']}_{kind}.png"
                fig.savefig(path, dpi=160)
                plt.close(fig)
                paths.append(path.name)
    return paths


def analysis_warnings(analysis: dict) -> list[dict]:
    warnings = []
    top_status = analysis.get("status", "ok")
    if top_status != "ok":
        warnings.append({"location": "analysis", "status": top_status})
    for index, row in enumerate(analysis.get("rows", [])):
        if row.get("status", "ok") != "ok":
            warnings.append({"location": f"rows[{index}]", "status": row["status"]})
    for index, row in enumerate(analysis.get("post_hoc", {}).get("rows", [])):
        if row.get("status", "ok") != "ok":
            warnings.append({"location": f"post_hoc.rows[{index}]", "status": row["status"]})
    return warnings


def run(rules_path: Path, output: Path, force: bool) -> None:
    rules_bytes = rules_path.read_bytes()
    rules = json.loads(rules_bytes.decode("utf-8"))
    if rules.get("schema_version") != "1.0":
        raise AnalysisError("schema_version must be '1.0'")
    source = rules["source"]
    source_path = Path(source["path"])
    if not source_path.is_absolute():
        source_path = (rules_path.parent / source_path).resolve()
    raw_snapshot = output / f"raw_source{source_path.suffix or '.bin'}"
    protected = {str((output / name).resolve()) for name in GENERATED} | {str(raw_snapshot.resolve())}
    if str(source_path.resolve()) in protected or str(rules_path.resolve()) in protected:
        raise AnalysisError("Source/rules must not coincide with generated outputs")
    output.mkdir(parents=True, exist_ok=True)
    collisions = [name for name in GENERATED if (output / name).exists()] + ([raw_snapshot.name] if raw_snapshot.exists() else [])
    if collisions and not force:
        raise AnalysisError(f"Refusing to overwrite generated outputs without --force: {sorted(collisions)}")

    frame, source_bytes, source_locator = load_source(source, rules_path)
    expected_hash = source.get("sha256")
    observed_hash = sha256_bytes(source_bytes)
    if expected_hash and expected_hash.lower() != observed_hash:
        raise AnalysisError("Source SHA-256 mismatch")
    source_kind = source.get("format", "csv")
    analysis_frame, issues, row_audit, quality = prepare_data(frame, rules, source_kind)
    quality.update({"case_id": rules.get("case_id"), "source_sha256": observed_hash,
                    "source_locator": source_locator, "column_contract": rules.get("columns", {})})
    alpha = float(rules.get("alpha", 0.05))
    if not 0 < alpha < 1:
        raise AnalysisError("alpha must be between 0 and 1")
    analyses = []
    for spec in rules.get("analyses", []):
        analysis_id = spec.get("id")
        if not isinstance(analysis_id, str) or not IDENTIFIER_RE.fullmatch(analysis_id):
            raise AnalysisError("Every analysis id must match ^[A-Za-z_][A-Za-z0-9_]*$ and is used in safe artifact filenames")
        kind = spec["type"]
        if kind == "describe":
            result = run_describe(spec, analysis_frame, rules.get("columns", {}), alpha)
        elif kind == "compare":
            result = run_compare(spec, analysis_frame, rules.get("columns", {}), alpha)
        elif kind == "correlation":
            result = run_correlation(spec, analysis_frame, rules.get("columns", {}), alpha)
        elif kind == "paired":
            result = run_paired(spec, analysis_frame, rules.get("columns", {}), alpha)
        elif kind == "regression":
            result = run_regression(spec, analysis_frame, rules.get("columns", {}), alpha)
        else:
            raise AnalysisError(f"Unsupported analysis type {kind}")
        result["id"] = spec["id"]
        result["plot_requested"] = bool(spec.get("plot"))
        warnings = analysis_warnings(result)
        result["warnings"] = warnings
        if warnings and result.get("status", "ok") == "ok":
            result["status"] = "completed_with_review_items"
        analyses.append(result)
    if len({analysis["id"] for analysis in analyses}) != len(analyses):
        raise AnalysisError("Analysis ids must be unique")
    planned_plots = []
    for spec in rules.get("analyses", []):
        if spec.get("plot") and spec["type"] == "compare":
            planned_plots.append(f"{spec['id']}_boxplot.png")
        if spec.get("plot") and spec["type"] == "regression":
            planned_plots.extend([f"{spec['id']}_residual_fit.png", f"{spec['id']}_qq.png"])
    existing_plots = [name for name in planned_plots if (output / name).exists()]
    if existing_plots and not force:
        raise AnalysisError(f"Refusing to overwrite plots without --force: {existing_plots}")
    if force:
        stale_names = set(GENERATED) | set(planned_plots) | {"result_validation.json"}
        previous_manifest = output / "run_manifest.json"
        if previous_manifest.is_file():
            try:
                previous_artifacts = json.loads(previous_manifest.read_text(encoding="utf-8")).get("artifacts", {})
                if isinstance(previous_artifacts, dict):
                    stale_names.update(name for name in previous_artifacts if isinstance(name, str))
            except (json.JSONDecodeError, OSError):
                pass
        for name in sorted(stale_names):
            candidate = output / name
            if Path(name).name == name and candidate.is_file():
                candidate.unlink()
        for candidate in output.glob("raw_source.*"):
            if candidate.is_file():
                candidate.unlink()

    descriptive = [row for analysis in analyses if analysis["type"] == "describe" for row in analysis["rows"]]
    inferential = flatten_inferential(analyses)
    plot_files = make_plots(analysis_frame, analyses, output)
    diagnostic_rows = [{"analysis_id": analysis["id"], **row}
                       for analysis in analyses if analysis["type"] == "regression"
                       for row in analysis.get("__diagnostic_rows__", [])]
    for analysis in analyses:
        analysis.pop("__diagnostic_rows__", None)
        analysis.pop("__plot_data__", None)

    shutil.copyfile(source_path, raw_snapshot)
    export = analysis_frame.drop(columns=["__source_record__"])
    export.to_csv(output / "analysis_data.csv", index=False)
    pd.DataFrame(row_audit, columns=["source_record", "action", "reason"]).to_csv(output / "row_audit.csv", index=False)
    issue_columns = ["source_record", "column", "code", "value", "action"]
    pd.DataFrame(issues, columns=issue_columns).to_csv(output / "data_issues.csv", index=False)
    descriptive_columns = ["analysis_id", "variable", "group_by", "group", "unit", "n_missing", "n",
                           "mean", "sd", "se", "mean_ci_low", "mean_ci_high", "min", "q1", "median",
                           "q3", "max", "iqr", "skewness", "excess_kurtosis", "shapiro_w", "shapiro_p", "status"]
    pd.DataFrame(descriptive, columns=descriptive_columns).to_csv(output / "descriptive.csv", index=False)
    inferential_columns = ["analysis_id", "analysis_type", "term", "method", "n", "estimate", "std_error",
                           "ci_low", "ci_high", "statistic", "df1", "df2", "p_value", "p_adjusted",
                           "effect_name", "effect_value", "effect_ci_low", "effect_ci_high", "status", "details"]
    pd.DataFrame(inferential, columns=inferential_columns).to_csv(output / "inferential.csv", index=False)
    if diagnostic_rows:
        pd.DataFrame(diagnostic_rows).to_csv(output / "regression_diagnostics.csv", index=False)
    write_json(output / "data_quality.json", quality)
    write_json(output / "rules_resolved.json", rules)
    status = "completed_with_review_items" if any(analysis.get("status", "ok") != "ok" for analysis in analyses) or issues else "completed"
    run_uncertainty = list(rules.get("uncertainty", []))
    for analysis in analyses:
        run_uncertainty.extend(f"{analysis['id']} {warning['location']}: {warning['status']}"
                               for warning in analysis.get("warnings", []))
    results = {"case_id": rules.get("case_id"), "status": status, "alpha": alpha,
               "source": {"locator": source_locator, "sha256": observed_hash},
               "quality": quality, "analyses": analyses, "plots": plot_files,
               "uncertainty": run_uncertainty,
               "interpretation_guardrails": [
                   "Statistical significance is not proof of practical importance or causation.",
                   "Confidence intervals concern estimates, not individual observation ranges.",
                   "IQR outliers and assumption diagnostics are reported, not used for silent deletion or method shopping.",
                   "Missing values are excluded only within each analysis; denominator n is reported."
               ]}
    write_json(output / "analysis_results.json", results)

    validation_checks = {
        "source_hash_matches": observed_hash == sha256_file(source_path),
        "analysis_data_rows_match_quality": len(export) == quality["analysis_rows_after_exact_deduplication"],
        "issue_rows_match_quality": len(issues) == quality["issue_total"],
        "all_analysis_ids_unique": len({a["id"] for a in analyses}) == len(analyses),
        "all_descriptive_n_nonnegative": all(row["n"] >= 0 and row["n_missing"] >= 0 for row in descriptive),
        "all_p_values_in_range": all(row[key] is None or 0 <= row[key] <= 1
                                      for row in inferential for key in ("p_value", "p_adjusted")),
        "all_ci_ordered": all(row["ci_low"] is None or row["ci_high"] is None or row["ci_low"] <= row["ci_high"]
                               for row in inferential),
        "no_imputation_declared": quality["imputation"] == "none",
    }
    validation = {"all_checks_passed": all(validation_checks.values()), "checks": validation_checks,
                  "counts": {"descriptive_rows": len(descriptive), "inferential_rows": len(inferential),
                             "issue_rows": len(issues), "analysis_rows": len(export)}}
    write_json(output / "validation.json", validation)
    if not validation["all_checks_passed"]:
        raise AnalysisError(f"Internal validation failed: {validation}")

    lines = ["# Statistical analysis report", "", f"- Case: `{rules.get('case_id')}`",
             f"- Status: **{status}**", f"- Input rows: {quality['input_rows']}",
             f"- Analysis rows after exact deduplication: {quality['analysis_rows_after_exact_deduplication']}",
             f"- Missing/duplicate/outlier issue records: {len(issues)}",
             f"- Alpha: {alpha}; confidence level: {100 * (1 - alpha):g}%",
             "- No source-value imputation or automatic IQR-outlier deletion was performed.", "",
             "## Analyses", ""]
    for analysis in analyses:
        lines.append(f"### {analysis['id']}")
        lines.append("")
        lines.append(f"Type: `{analysis['type']}`; status: `{analysis.get('status', 'ok')}`.")
        for warning in analysis.get("warnings", []):
            lines.append(f"Review `{warning['location']}`: `{warning['status']}`.")
        if analysis["type"] == "compare":
            lines.append(f"Method: `{analysis.get('method')}`; groups and n: `{analysis.get('group_n')}`.")
            if analysis.get("p_value") is not None:
                lines.append(f"Statistic: {analysis.get('statistic')}; p = {analysis.get('p_value')}.")
            if analysis.get("mean_difference"):
                estimate = analysis["mean_difference"]
                effect_label = "rank-biserial" if analysis.get("method") == "mannwhitney" else "Hedges g"
                effect_value = analysis.get("rank_biserial") if analysis.get("method") == "mannwhitney" else analysis.get("hedges_g")
                lines.append(f"Contrast `{analysis['contrast']}`: supplementary mean difference = {estimate['estimate']}, {100 * (1 - alpha):g}% CI [{estimate['ci_low']}, {estimate['ci_high']}]; {effect_label} = {effect_value}.")
            if analysis.get("eta_squared") is not None:
                lines.append(f"Eta squared = {analysis.get('eta_squared')}; this descriptive decomposition is not a causal explained proportion.")
        elif analysis["type"] == "correlation":
            lines.append(f"Computed {len(analysis['rows'])} complete-pair correlation records with Holm adjustment within each method family.")
        elif analysis["type"] == "regression":
            lines.append(f"OLS n={analysis['n_complete']}; R²={analysis.get('r_squared')}; adjusted R²={analysis.get('adjusted_r_squared')}. Coefficients are conditional associations, not causal effects.")
        elif analysis["type"] == "describe":
            lines.append(f"Descriptive rows: {len(analysis['rows'])}; each row reports its valid n, missing n, units, distribution diagnostics, and mean CI.")
        elif analysis["type"] == "paired":
            lines.append(f"Paired n={analysis['n_pairs']}; method={analysis['method']}; p={analysis.get('p_value')}.")
        lines.append("")
    lines.extend(["## Interpretation limits", "",
                  "A p-value does not prove an effect or its practical importance. Report effect direction, magnitude, interval, design, multiplicity family, and unresolved data limitations together.", ""])
    (output / "summary.md").write_text("\n".join(lines), encoding="utf-8")

    current_names = ["analysis_data.csv", "row_audit.csv", "data_issues.csv", "data_quality.json",
                     "descriptive.csv", "inferential.csv", "analysis_results.json", "summary.md",
                     "rules_resolved.json", "validation.json"]
    if diagnostic_rows:
        current_names.append("regression_diagnostics.csv")
    artifact_paths = [raw_snapshot] + [output / name for name in current_names] + [output / name for name in plot_files]
    manifest = {"tool": "design_aware_stats.py", "version": VERSION,
                "run_utc": datetime.now(timezone.utc).isoformat(),
                "python": sys.version.split()[0], "numpy": np.__version__, "pandas": pd.__version__,
                "scipy": stats.__name__.split(".")[0], "source_path": str(source_path),
                "source_sha256": observed_hash,
                "rules_sha256": sha256_bytes(rules_bytes), "randomness": "none",
                "artifacts": {path.name: sha256_file(path) for path in artifact_paths}}
    # Record the actual SciPy version without relying on scipy.stats internals.
    import scipy
    manifest["scipy"] = scipy.__version__
    write_json(output / "run_manifest.json", manifest)
    print(json.dumps({"status": status, "output_dir": str(output), "analyses": len(analyses),
                      "issues": len(issues), "all_checks_passed": True}, ensure_ascii=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        run(args.rules.resolve(), args.output_dir.resolve(), args.force)
    except (AnalysisError, OSError, KeyError, ValueError, sqlite3.Error, pd.errors.ParserError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
