#!/usr/bin/env python3
"""Rule-driven, auditable cleaning for published aggregate tables.

Standard library only. Numeric arithmetic uses decimal.Decimal; no imputation,
encoding repair, outlier removal, or duplicate deletion occurs unless explicitly
configured. See docs/RULES.md for the rule contract.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import shutil
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, Inexact, InvalidOperation, Rounded, localcontext
from pathlib import Path

VERSION = "1.0.0"
NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
GENERATED = (
    "cleaned.csv", "issues.csv", "changes.csv", "row_audit.csv",
    "quality_report.json", "validation.json", "rules_resolved.json",
    "summary.md", "run_manifest.json",
)


class RuleError(ValueError):
    """An input or rule prevents a trustworthy cleaning run."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: object) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="raise")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def require_choice(value: str, allowed: set[str], label: str) -> str:
    if value not in allowed:
        raise RuleError(f"{label} must be one of {sorted(allowed)}; got {value!r}")
    return value


def normalize_text(value: str, rule: dict) -> tuple[str, list[str]]:
    result = value
    actions: list[str] = []
    if rule.get("unicode_nfkc", False):
        updated = unicodedata.normalize("NFKC", result)
        if updated != result:
            actions.append("NFKC_NORMALIZED")
        result = updated
    if rule.get("trim", False):
        updated = result.strip()
        if updated != result:
            actions.append("WHITESPACE_TRIMMED")
        result = updated
    if rule.get("collapse_whitespace", False):
        updated = " ".join(result.split())
        if updated != result:
            actions.append("WHITESPACE_COLLAPSED")
        result = updated
    if rule.get("casefold_output", False):
        updated = result.casefold()
        if updated != result:
            actions.append("CASEFOLDED")
        result = updated
    return result, actions


def parse_decimal(text: str, rule: dict) -> tuple[Decimal, list[str]]:
    value = text
    actions: list[str] = []
    if rule.get("unicode_minus", False):
        updated = value.replace("−", "-").replace("–", "-").replace("—", "-")
        if updated != value:
            actions.append("UNICODE_MINUS_NORMALIZED")
        value = updated
    decimal_separator = rule.get("decimal_separator", ".")
    thousands_separator = rule.get("thousands_separator")
    if decimal_separator not in (".", ","):
        raise RuleError("decimal_separator must be '.' or ','")
    if thousands_separator:
        if thousands_separator == decimal_separator:
            raise RuleError("thousands_separator and decimal_separator must differ")
        grouped_integer = rf"[0-9]{{1,3}}(?:{re.escape(thousands_separator)}[0-9]{{3}})+"
        plain_integer = r"[0-9]+"
        decimal_part = rf"(?:{re.escape(decimal_separator)}[0-9]*)?"
        grouped_pattern = re.compile(
            rf"[+-]?(?:(?:{grouped_integer}|{plain_integer}){decimal_part}|"
            rf"{re.escape(decimal_separator)}[0-9]+)(?:[eE][+-]?[0-9]+)?\Z"
        )
        if not grouped_pattern.fullmatch(value):
            raise InvalidOperation(f"invalid numeric grouping: {text!r}")
        value = value.replace(thousands_separator, "")
        if thousands_separator in text:
            actions.append("NUMERIC_SEPARATORS_REMOVED")
    if decimal_separator == ",":
        if decimal_separator in value:
            actions.append("DECIMAL_SEPARATOR_NORMALIZED")
        value = value.replace(",", ".")
    if not NUMBER_RE.fullmatch(value):
        raise InvalidOperation(f"not a finite ASCII decimal: {text!r}")
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise InvalidOperation(f"not a finite decimal: {text!r}") from exc
    if not number.is_finite():
        raise InvalidOperation(f"not a finite decimal: {text!r}")
    return number, actions


def decimal_rule_value(value: object, label: str) -> Decimal:
    if not isinstance(value, str):
        raise RuleError(f"{label} must be a quoted decimal string to avoid JSON float precision loss")
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise RuleError(f"{label} is not a valid decimal: {value!r}") from exc
    if not number.is_finite():
        raise RuleError(f"{label} must be finite")
    return number


def decimal_text(value: Decimal) -> str:
    # Fixed-point output avoids silently switching notation or using binary floats.
    return format(value, "f")


def convert_exactly(number: Decimal, scale: Decimal, offset: Decimal, rule: dict, label: str) -> Decimal:
    product_digits = len(number.as_tuple().digits) + len(scale.as_tuple().digits)
    product_exponent = number.as_tuple().exponent + scale.as_tuple().exponent
    product_adjusted = number.adjusted() + scale.adjusted() + 1
    if scale == 0:
        required = len(offset.as_tuple().digits)
    elif offset == 0:
        required = product_digits
    else:
        required = max(product_adjusted, offset.adjusted()) - min(product_exponent, offset.as_tuple().exponent) + 3
    required = max(required, 1)
    precision = int(rule.get("decimal_precision", required))
    if precision < required or precision > 10000:
        raise RuleError(f"{label} needs precision {required}; configured {precision}, allowed exact range {required}..10000")
    with localcontext() as context:
        context.prec = precision
        context.traps[Inexact] = True
        context.traps[Rounded] = True
        result = number * scale + offset
    if not result.is_finite():
        raise RuleError(f"{label} produced a non-finite result")
    return result


def duplicate_key_text(value: str, normalization: dict) -> str:
    result = value
    if normalization.get("unicode_nfkc", False):
        result = unicodedata.normalize("NFKC", result)
    if normalization.get("trim", True):
        result = result.strip()
    if normalization.get("collapse_whitespace", False):
        result = " ".join(result.split())
    if normalization.get("casefold", False):
        result = result.casefold()
    return result


def add_issue(
    issues: list[dict[str, object]], row_number: int, row_id: str, column: str,
    output_column: str, code: str, severity: str, original: str, resulting: str,
    basis: str,
) -> None:
    issues.append({
        "input_row": row_number, "row_id": row_id, "column": column,
        "output_column": output_column, "code": code, "severity": severity,
        "original_value": original, "resulting_value": resulting, "basis": basis,
    })


def clean_rows(
    raw_rows: list[dict[str, str]], fields: dict[str, dict], column_map: dict[str, str],
) -> tuple[list[dict[str, str]], list[dict[str, object]], list[dict[str, object]]]:
    cleaned_rows: list[dict[str, str]] = []
    issues: list[dict[str, object]] = []
    changes: list[dict[str, object]] = []

    for index, raw in enumerate(raw_rows):
        row_number = index + 2  # header occupies line 1; quoted newlines are not supported as locators
        row_id = raw.get("__row_id__", str(row_number))
        cleaned = dict(raw)
        for column, rule in fields.items():
            if column not in raw:
                raise RuleError(f"Configured field {column!r} is absent from the input header")
            original = raw[column]
            value, normalization_actions = normalize_text(original, rule)
            output_column = column_map.get(column, column)
            for action in normalization_actions:
                add_issue(issues, row_number, row_id, column, output_column, action,
                          "info", original, value, f"fields.{column}")

            value_map = rule.get("value_map", {})
            terminal_unmapped = False
            if not isinstance(value_map, dict):
                raise RuleError(f"fields.{column}.value_map must be an object")
            if value in value_map:
                mapped = str(value_map[value])
                add_issue(issues, row_number, row_id, column, output_column,
                          "VALUE_MAPPED", "info", original, mapped,
                          f"fields.{column}.value_map[{value!r}]")
                value = mapped
            elif value_map and rule.get("unmapped_action", "preserve") != "preserve":
                action = require_choice(rule["unmapped_action"], {"null", "error"}, 
                                        f"fields.{column}.unmapped_action")
                if action == "error":
                    raise RuleError(f"Unmapped value at input row {row_number}, {column}: {value!r}")
                add_issue(issues, row_number, row_id, column, output_column,
                          "UNMAPPED_VALUE", "warning", original, "",
                          f"fields.{column}.unmapped_action=null")
                value = ""
                terminal_unmapped = True

            missing_tokens = {str(token) for token in rule.get("missing_tokens", [])}
            if terminal_unmapped:
                cleaned[column] = ""
            elif value in missing_tokens:
                action = require_choice(rule.get("missing_action", "null"),
                                        {"null", "preserve", "error"},
                                        f"fields.{column}.missing_action")
                resulting = "" if action == "null" else value
                if action == "error":
                    raise RuleError(f"Missing token at input row {row_number}, {column}: {value!r}")
                add_issue(issues, row_number, row_id, column, output_column,
                          "MISSING_TOKEN", "warning", original, resulting,
                          f"fields.{column}.missing_tokens; {action}; no imputation")
                cleaned[column] = resulting
            elif value == "" and rule.get("empty_is_missing", False):
                add_issue(issues, row_number, row_id, column, output_column,
                          "MISSING_EMPTY", "warning", original, "",
                          f"fields.{column}.empty_is_missing; no imputation")
                cleaned[column] = ""
            else:
                field_type = rule.get("type", "string")
                require_choice(field_type, {"string", "decimal", "integer"},
                               f"fields.{column}.type")
                if field_type in {"decimal", "integer"}:
                    try:
                        number, numeric_actions = parse_decimal(value, rule)
                    except InvalidOperation:
                        action = require_choice(rule.get("invalid_action", "error"),
                                                {"null", "preserve", "error"},
                                                f"fields.{column}.invalid_action")
                        if action == "error":
                            raise RuleError(
                                f"Invalid {field_type} at input row {row_number}, {column}: {value!r}"
                            )
                        resulting = "" if action == "null" else value
                        add_issue(issues, row_number, row_id, column, output_column,
                                  "INVALID_NUMBER", "warning", original, resulting,
                                  f"fields.{column}.invalid_action={action}; no imputation")
                        cleaned[column] = resulting
                        number = None
                    if number is not None:
                        for numeric_action in numeric_actions:
                            add_issue(issues, row_number, row_id, column, output_column,
                                      numeric_action, "info", original, decimal_text(number),
                                      f"fields.{column} explicit numeric syntax rule")
                        if not numeric_actions and decimal_text(number) != value:
                            add_issue(issues, row_number, row_id, column, output_column,
                                      "NUMBER_CANONICALIZED", "info", original, decimal_text(number),
                                      "lossless Decimal fixed-point serialization")
                        if field_type == "integer" and number != number.to_integral_value():
                            action = require_choice(rule.get("invalid_action", "error"),
                                                    {"null", "preserve", "error"},
                                                    f"fields.{column}.invalid_action")
                            if action == "error":
                                raise RuleError(
                                    f"Non-integer at input row {row_number}, {column}: {value!r}"
                                )
                            resulting = "" if action == "null" else value
                            add_issue(issues, row_number, row_id, column, output_column,
                                      "INVALID_INTEGER", "warning", original, resulting,
                                      f"fields.{column}.invalid_action={action}; no imputation")
                            cleaned[column] = resulting
                            number = None
                    if number is not None:
                        unit = rule.get("unit", {})
                        if unit:
                            scale = decimal_rule_value(unit.get("scale", "1"), f"fields.{column}.unit.scale")
                            offset = decimal_rule_value(unit.get("offset", "0"), f"fields.{column}.unit.offset")
                            number = convert_exactly(number, scale, offset, rule, f"fields.{column}.unit")
                            add_issue(issues, row_number, row_id, column, output_column,
                                      "UNIT_CONVERTED", "info", original, decimal_text(number),
                                      f"target=source*scale+offset; scale={scale}; offset={offset}; "
                                      f"{unit.get('source_unit', '?')}->{unit.get('target_unit', '?')}")
                        minimum = rule.get("valid_min")
                        maximum = rule.get("valid_max")
                        below = minimum is not None and number < decimal_rule_value(minimum, f"fields.{column}.valid_min")
                        above = maximum is not None and number > decimal_rule_value(maximum, f"fields.{column}.valid_max")
                        invalidate = False
                        if below or above:
                            action = require_choice(rule.get("out_of_range_action", "flag"),
                                                    {"flag", "null", "error"},
                                                    f"fields.{column}.out_of_range_action")
                            if action == "error":
                                raise RuleError(
                                    f"Out-of-range value at input row {row_number}, {column}: {value!r}"
                                )
                            invalidate = action == "null"
                            resulting = "" if invalidate else decimal_text(number)
                            add_issue(issues, row_number, row_id, column, output_column,
                                      "OUT_OF_RANGE", "warning", original, resulting,
                                      f"valid_min={minimum}; valid_max={maximum}; action={action}; "
                                      "bounds evaluated after conversion and before output rounding")
                        if "output_decimals" in rule and not invalidate:
                            places = int(rule["output_decimals"])
                            if places < 0:
                                raise RuleError(f"fields.{column}.output_decimals must be nonnegative")
                            rounding = rule.get("rounding", "ROUND_HALF_EVEN")
                            required_precision = max(len(number.as_tuple().digits), number.adjusted() + places + 2, 1)
                            precision = int(rule.get("decimal_precision", required_precision))
                            if precision < required_precision or precision > 10000:
                                raise RuleError(f"fields.{column}.output_decimals needs precision {required_precision}; configured {precision}")
                            with localcontext() as context:
                                context.prec = precision
                                number = number.quantize(Decimal(1).scaleb(-places), rounding=rounding)
                            add_issue(issues, row_number, row_id, column, output_column,
                                      "EXPLICIT_ROUNDING", "info", original, decimal_text(number),
                                      f"output_decimals={places}; rounding={rounding}")
                        cleaned[column] = "" if invalidate else decimal_text(number)
                else:
                    cleaned[column] = value

            resulting = cleaned[column]
            if resulting != original:
                changes.append({
                    "input_row": row_number, "row_id": row_id, "column": column,
                    "output_column": output_column, "original_value": original,
                    "cleaned_value": resulting,
                    "action": ";".join(issue["code"] for issue in issues
                                       if issue["input_row"] == row_number
                                       and issue["column"] == column),
                    "rule_reference": f"fields.{column}",
                })
        cleaned_rows.append(cleaned)
    return cleaned_rows, issues, changes


def apply_duplicates(
    cleaned_rows: list[dict[str, str]], issues: list[dict[str, object]],
    changes: list[dict[str, object]], config: dict, column_map: dict[str, str],
) -> tuple[list[dict[str, str]], list[dict[str, object]], dict[str, int]]:
    if not config:
        audit = [{"input_row": i + 2, "row_id": row.get("__row_id__", str(i + 2)),
                  "action": "retained", "duplicate_group": "", "reason": "no duplicate rule"}
                 for i, row in enumerate(cleaned_rows)]
        return cleaned_rows, audit, {"groups": 0, "flagged_rows": 0, "dropped_rows": 0}

    keys = config.get("keys", [])
    if not keys or not isinstance(keys, list):
        raise RuleError("duplicates.keys must be a nonempty array of input column names")
    action = require_choice(config.get("action", "flag"), {"flag", "drop", "error"},
                            "duplicates.action")
    keep = require_choice(config.get("keep", "first"), {"first", "last", "most_complete"},
                          "duplicates.keep")
    conflict_action = require_choice(config.get("conflict_action", "flag"), {"flag", "error"},
                                     "duplicates.conflict_action")
    normalization = config.get("key_normalization", {})
    drop_conflicts = config.get("drop_conflicts", False)
    if not isinstance(drop_conflicts, bool):
        raise RuleError("duplicates.drop_conflicts must be true or false")
    output_keys = "|".join(column_map.get(key, key) for key in keys)
    ignore_fields = set(config.get("ignore_fields", [])) | set(keys)
    groups: dict[tuple[str, ...], list[int]] = defaultdict(list)
    row_keys: list[tuple[str, ...] | None] = []

    for i, row in enumerate(cleaned_rows):
        for key in keys:
            if key not in row:
                raise RuleError(f"Duplicate key {key!r} is absent from input")
        normalized = tuple(duplicate_key_text(row[key], normalization) for key in keys)
        if any(value == "" for value in normalized) and not config.get("allow_missing_keys", False):
            row_keys.append(None)
            add_issue(issues, i + 2, row.get("__row_id__", str(i + 2)), "|".join(keys),
                      output_keys, "MISSING_DUPLICATE_KEY", "warning", "", "",
                      "blank keys are not collapsed; duplicates.allow_missing_keys=false")
            continue
        row_keys.append(normalized)
        groups[normalized].append(i)

    duplicate_groups = {key: indices for key, indices in groups.items() if len(indices) > 1}
    if action == "error" and duplicate_groups:
        key, indices = next(iter(duplicate_groups.items()))
        raise RuleError(f"Duplicate group with key {key!r} at input records {[i + 2 for i in indices]}; duplicates.action=error")
    drop_indices: set[int] = set()
    group_ids: dict[int, str] = {}
    for group_number, (key, indices) in enumerate(sorted(duplicate_groups.items()), start=1):
        group_id = f"DUP{group_number:04d}"
        if keep == "first":
            retained = indices[0]
        elif keep == "last":
            retained = indices[-1]
        else:
            retained = max(indices, key=lambda i: (sum(row_value != "" for row_value in cleaned_rows[i].values()), -i))
        comparable = [column for column in cleaned_rows[0] if column not in ignore_fields and not column.startswith("__")]
        conflict = any(any(cleaned_rows[i].get(column) != cleaned_rows[retained].get(column)
                           for column in comparable) for i in indices)
        if conflict and conflict_action == "error":
            raise RuleError(f"Conflicting duplicate group {group_id}: {key!r}")
        drop_group = action == "drop" and (not conflict or drop_conflicts)
        for i in indices:
            group_ids[i] = group_id
            is_retained = i == retained
            if not is_retained and drop_group:
                drop_indices.add(i)
            code = "DUPLICATE_RETAINED" if is_retained else (
                "DUPLICATE_DROPPED" if drop_group else "DUPLICATE_FLAGGED"
            )
            add_issue(issues, i + 2, cleaned_rows[i].get("__row_id__", str(i + 2)),
                      "|".join(keys), output_keys, code,
                      "info" if is_retained else "warning",
                      json.dumps(key, ensure_ascii=False), group_id,
                      f"keep={keep}; action={action}; effective_drop={str(drop_group).lower()}; "
                      f"conflict={str(conflict).lower()}; conflict_action={conflict_action}; "
                      f"drop_conflicts={str(drop_conflicts).lower()}")
        if conflict:
            add_issue(issues, retained + 2, cleaned_rows[retained].get("__row_id__", str(retained + 2)),
                      "|".join(keys), output_keys, "DUPLICATE_CONFLICT", "warning",
                      json.dumps(key, ensure_ascii=False), group_id,
                      f"compared fields={comparable}; ignored fields={sorted(ignore_fields)}; "
                      f"entire group retained={str(not drop_group).lower()}")

    output_rows: list[dict[str, str]] = []
    row_audit: list[dict[str, object]] = []
    for i, row in enumerate(cleaned_rows):
        dropped = i in drop_indices
        group_id = group_ids.get(i, "")
        row_audit.append({
            "input_row": i + 2, "row_id": row.get("__row_id__", str(i + 2)),
            "action": "dropped_duplicate" if dropped else "retained",
            "duplicate_group": group_id,
            "reason": f"duplicates.action={action}; keep={keep}" if group_id else "unique or missing key",
        })
        if dropped:
            changes.append({
                "input_row": i + 2, "row_id": row.get("__row_id__", str(i + 2)),
                "column": "__row__", "output_column": "__row__",
                "original_value": json.dumps({k: v for k, v in row.items() if not k.startswith("__")},
                                             ensure_ascii=False),
                "cleaned_value": "", "action": "DROP_DUPLICATE_ROW",
                "rule_reference": f"duplicates; group={group_id}; keep={keep}",
            })
        else:
            output_rows.append(row)
    stats = {"groups": len(duplicate_groups),
             "flagged_rows": sum(len(v) for v in duplicate_groups.values()),
             "dropped_rows": len(drop_indices)}
    return output_rows, row_audit, stats


def validate_artifacts(
    cleaned_path: Path, issues: list[dict[str, object]], summary: dict,
    output_rows: list[dict[str, str]], duplicate_config: dict,
) -> dict:
    with cleaned_path.open("r", encoding="utf-8", newline="") as handle:
        reloaded = list(csv.DictReader(handle))
    code_counts = Counter(str(issue["code"]) for issue in issues)
    checks = {
        "cleaned_csv_roundtrip_row_count": len(reloaded) == len(output_rows) == summary["output_rows"],
        "issue_count_matches_summary": len(issues) == summary["issue_total"],
        "missing_count_matches_ledger": summary["missing_cells"] == code_counts["MISSING_TOKEN"] + code_counts["MISSING_EMPTY"],
        "invalid_count_matches_ledger": summary["invalid_cells"] == code_counts["INVALID_NUMBER"] + code_counts["INVALID_INTEGER"] + code_counts["UNMAPPED_VALUE"],
        "out_of_range_count_matches_ledger": summary["out_of_range_cells"] == code_counts["OUT_OF_RANGE"],
        "duplicate_drop_count_matches_row_audit": summary["dropped_duplicate_rows"] == sum(
            issue["code"] == "DUPLICATE_DROPPED" for issue in issues
        ),
    }
    if duplicate_config.get("action") == "drop":
        normalization = duplicate_config.get("key_normalization", {})
        keys = duplicate_config["keys"]
        retained_keys = [tuple(duplicate_key_text(row[key], normalization) for key in keys)
                         for row in output_rows]
        conflict_keys = {tuple(json.loads(str(issue["original_value"]))) for issue in issues
                         if issue["code"] == "DUPLICATE_CONFLICT"}
        nonblank = [key for key in retained_keys
                    if all(value != "" for value in key) and key not in conflict_keys]
        checks["no_retained_nonconflict_duplicate_keys"] = len(nonblank) == len(set(nonblank))
    checks["json_numbers_are_finite"] = all(
        math.isfinite(value) if isinstance(value, float) else True
        for value in summary.values()
    )
    return {"all_checks_passed": all(checks.values()), "checks": checks,
            "recomputed_issue_codes": dict(sorted(code_counts.items()))}


def run(rules_path: Path, output_dir: Path, force: bool) -> None:
    rules_bytes = rules_path.read_bytes()
    rules = json.loads(rules_bytes.decode("utf-8"))
    if rules.get("schema_version") != "1.0":
        raise RuleError("rules.schema_version must be '1.0'")
    source = rules.get("source", {})
    source_path = Path(source["path"])
    if not source_path.is_absolute():
        source_path = (rules_path.parent / source_path).resolve()
    source_bytes = source_path.read_bytes()
    source_hash = sha256_bytes(source_bytes)
    expected_hash = source.get("sha256")
    if expected_hash and source_hash != expected_hash.lower():
        raise RuleError(f"Source SHA-256 mismatch: expected {expected_hash}, observed {source_hash}")
    encoding = source.get("encoding", "utf-8-sig")
    delimiter = source.get("delimiter", ",")
    if delimiter == "tab":
        delimiter = "\t"
    if delimiter not in (",", "\t", ";", "|"):
        raise RuleError("Only explicit comma, tab, semicolon, or pipe delimiters are supported")
    try:
        text = source_bytes.decode(encoding, errors="strict")
    except UnicodeDecodeError as exc:
        raise RuleError(f"Strict {encoding} decoding failed at byte {exc.start}; no repair attempted") from exc

    raw_snapshot = output_dir / f"raw_source{source_path.suffix or '.txt'}"
    protected_targets = {str((output_dir / name).resolve()) for name in GENERATED}
    protected_targets.add(str(raw_snapshot.resolve()))
    if str(source_path.resolve()) in protected_targets or str(rules_path.resolve()) in protected_targets:
        raise RuleError("Source and rule paths must not coincide with generated output targets")
    output_dir.mkdir(parents=True, exist_ok=True)
    collisions = [name for name in GENERATED if (output_dir / name).exists()]
    if collisions and not force:
        raise RuleError(f"Refusing to overwrite generated files without --force: {collisions}")
    if raw_snapshot.exists() and not force:
        raise RuleError(f"Refusing to overwrite {raw_snapshot} without --force")

    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    raw_fields = reader.fieldnames
    if not raw_fields or any(field is None or field == "" for field in raw_fields):
        raise RuleError("Input must have a nonempty header with named columns")
    if len(raw_fields) != len(set(raw_fields)):
        raise RuleError("Duplicate input column names require explicit repair before cleaning")
    raw_rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in raw_rows):
        raise RuleError("At least one row has fewer/more values than the header; inspect delimiter/quoting")
    column_map = source.get("column_map", {})
    output_fields = [column_map.get(field, field) for field in raw_fields]
    if len(output_fields) != len(set(output_fields)):
        raise RuleError("column_map creates duplicate output column names")
    row_id_field = source.get("row_id_field")
    if row_id_field:
        if row_id_field not in raw_fields:
            raise RuleError(f"source.row_id_field {row_id_field!r} is absent")
        for row in raw_rows:
            row["__row_id__"] = row[row_id_field]

    fields = rules.get("fields", {})
    cleaned_rows, issues, changes = clean_rows(raw_rows, fields, column_map)
    duplicate_config = rules.get("duplicates", {})
    output_rows, row_audit, duplicate_stats = apply_duplicates(
        cleaned_rows, issues, changes, duplicate_config, column_map
    )
    for row in output_rows:
        row.pop("__row_id__", None)

    # Preserve bytes before publishing any transformed table.
    cleaned_path = output_dir / "cleaned.csv"
    shutil.copyfile(source_path, raw_snapshot)
    write_csv(cleaned_path, output_fields,
              [{column_map.get(key, key): value for key, value in row.items()
                if not key.startswith("__")} for row in output_rows])
    write_json(output_dir / "rules_resolved.json", rules)

    issue_fields = ["input_row", "row_id", "column", "output_column", "code", "severity",
                    "original_value", "resulting_value", "basis"]
    write_csv(output_dir / "issues.csv", issue_fields, issues)
    change_fields = ["input_row", "row_id", "column", "output_column", "original_value",
                     "cleaned_value", "action", "rule_reference"]
    write_csv(output_dir / "changes.csv", change_fields, changes)
    write_csv(output_dir / "row_audit.csv",
              ["input_row", "row_id", "action", "duplicate_group", "reason"], row_audit)

    code_counts = Counter(str(issue["code"]) for issue in issues)
    severity_counts = Counter(str(issue["severity"]) for issue in issues)
    per_field: dict[str, Counter] = defaultdict(Counter)
    for issue in issues:
        for column in str(issue["column"]).split("|"):
            per_field[column][str(issue["code"])] += 1
    review_codes = {"MISSING_TOKEN", "MISSING_EMPTY", "INVALID_NUMBER",
                    "INVALID_INTEGER", "UNMAPPED_VALUE", "OUT_OF_RANGE",
                    "DUPLICATE_CONFLICT", "MISSING_DUPLICATE_KEY"}
    review_required = [f"{code}: {count}" for code, count in sorted(code_counts.items())
                       if code in review_codes]
    summary = {
        "case_id": rules.get("case_id"),
        "status": "completed_with_review_items" if review_required else "completed",
        "input_rows": len(raw_rows), "output_rows": len(output_rows),
        "dropped_duplicate_rows": duplicate_stats["dropped_rows"],
        "duplicate_groups": duplicate_stats["groups"],
        "duplicate_rows_flagged": duplicate_stats["flagged_rows"],
        "issue_total": len(issues),
        "error_count": severity_counts["error"], "warning_count": severity_counts["warning"],
        "info_count": severity_counts["info"],
        "missing_cells": code_counts["MISSING_TOKEN"] + code_counts["MISSING_EMPTY"],
        "invalid_cells": code_counts["INVALID_NUMBER"] + code_counts["INVALID_INTEGER"] + code_counts["UNMAPPED_VALUE"],
        "out_of_range_cells": code_counts["OUT_OF_RANGE"],
        "unit_converted_cells": code_counts["UNIT_CONVERTED"],
        "changed_cell_or_row_records": len(changes),
        "per_field_issue_counts": {key: dict(sorted(value.items()))
                                   for key, value in sorted(per_field.items())},
        "review_required": review_required,
        "notes": rules.get("notes", []),
        "source_sha256": source_hash, "rules_sha256": sha256_bytes(rules_bytes),
    }
    write_json(output_dir / "quality_report.json", summary)
    validation = validate_artifacts(cleaned_path, issues, summary, output_rows, duplicate_config)
    write_json(output_dir / "validation.json", validation)
    if not validation["all_checks_passed"]:
        raise RuleError(f"Artifact self-check failed: {validation}")

    report_lines = [
        "# Data-quality report", "",
        f"- Case ID: `{summary['case_id']}`",
        f"- Status: **{summary['status']}**",
        f"- Input rows: {summary['input_rows']}; output rows: {summary['output_rows']}",
        f"- Missing cells: {summary['missing_cells']}; invalid cells: {summary['invalid_cells']}",
        f"- Out-of-range cells: {summary['out_of_range_cells']}",
        f"- Duplicate groups: {summary['duplicate_groups']}; dropped duplicate rows: {summary['dropped_duplicate_rows']}",
        f"- Unit-converted cells: {summary['unit_converted_cells']}",
        f"- Artifact self-check: **{validation['all_checks_passed']}**", "",
        "Counts are generated from `issues.csv` and `row_audit.csv`; blank numeric cells are unresolved source values, not zero.", "",
        "## Review items", "",
    ]
    report_lines.extend([f"- {item}" for item in summary["review_required"]] or ["- None."])
    report_lines.extend(["", "## Issue counts by field", ""])
    for field, counts in summary["per_field_issue_counts"].items():
        report_lines.append(f"- `{field}`: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
    (output_dir / "summary.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    generated_files = [cleaned_path, raw_snapshot, output_dir / "issues.csv",
                       output_dir / "changes.csv", output_dir / "row_audit.csv",
                       output_dir / "quality_report.json", output_dir / "validation.json",
                       output_dir / "rules_resolved.json", output_dir / "summary.md"]
    manifest = {
        "tool": "clean_table.py", "tool_version": VERSION,
        "python_version": sys.version.split()[0], "dependencies": "Python standard library only",
        "run_utc": datetime.now(timezone.utc).isoformat(),
        "source": {"path": str(source_path), "sha256": source_hash,
                   "encoding": encoding, "delimiter": delimiter},
        "rules_sha256": sha256_bytes(rules_bytes),
        "artifacts": {path.name: sha256_file(path) for path in generated_files},
        "randomness": "none",
    }
    write_json(output_dir / "run_manifest.json", manifest)
    print(json.dumps({"status": summary["status"], "output_dir": str(output_dir),
                      "input_rows": len(raw_rows), "output_rows": len(output_rows),
                      "issues": len(issues), "all_checks_passed": True}, ensure_ascii=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", required=True, type=Path, help="UTF-8 JSON rule file")
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--force", action="store_true",
                        help="Overwrite only this tool's known generated files; never deletes unknown files")
    args = parser.parse_args()
    try:
        run(args.rules.resolve(), args.output_dir.resolve(), args.force)
    except (ValueError, ArithmeticError, LookupError, KeyError, OSError, csv.Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
