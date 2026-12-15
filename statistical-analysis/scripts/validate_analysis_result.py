#!/usr/bin/env python3
"""Fail-closed validation of result contract, statistical artifacts, and hashes."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import Counter
from pathlib import Path

SCHEMA_MARKERS = {"type", "title", "description", "$schema", "required", "properties", "items"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON number is forbidden: {value}")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)


def parse_contract(contract: object) -> tuple[list[str], dict[str, dict], bool]:
    """Return all declared fields, available specs, and schema-support status."""
    if isinstance(contract, list):
        fields: list[str] = []
        specs: dict[str, dict] = {}
        for item in contract:
            if isinstance(item, str):
                fields.append(item)
                specs[item] = {}
            elif isinstance(item, dict):
                name = item.get("name", item.get("key", item.get("field")))
                if not isinstance(name, str) or not name:
                    return [], {}, False
                fields.append(name)
                specs[name] = item
            else:
                return [], {}, False
        return fields, specs, True
    if isinstance(contract, dict):
        if not contract:
            return [], {}, True
        if "properties" in contract:
            properties = contract["properties"]
            required = contract.get("required", [])
            if not isinstance(properties, dict) or not isinstance(required, list) or not all(isinstance(x, str) for x in required):
                return [], {}, False
            fields = list(dict.fromkeys(list(properties) + required))
            specs = {name: value if isinstance(value, dict) else {} for name, value in properties.items()}
            return fields, specs, True
        if "fields" in contract:
            return parse_contract(contract["fields"])
        if "required" in contract and set(contract).issubset(SCHEMA_MARKERS):
            required = contract["required"]
            if not isinstance(required, list) or not all(isinstance(x, str) for x in required):
                return [], {}, False
            return required, {}, True
        if set(contract) & SCHEMA_MARKERS:
            return [], {}, False
        # Direct mapping: field name -> optional field specification.
        fields = list(contract)
        specs = {name: value if isinstance(value, dict) else {} for name, value in contract.items()}
        return fields, specs, True
    return [], {}, False


def matches_type(value: object, declared: str) -> bool:
    if declared == "string":
        return isinstance(value, str)
    if declared == "object":
        return isinstance(value, dict)
    if declared == "array":
        return isinstance(value, list)
    if declared == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and walk_finite(value)
    if declared == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if declared == "boolean":
        return isinstance(value, bool)
    if declared == "null":
        return value is None
    return False


def validate_spec(value: object, spec: dict, path: str, errors: list[str]) -> None:
    declared = spec.get("type")
    if isinstance(declared, str):
        if declared not in {"string", "object", "array", "number", "integer", "boolean", "null"}:
            errors.append(f"{path}: unsupported declared type {declared!r}")
        elif not matches_type(value, declared):
            errors.append(f"{path}: expected {declared}, observed {type(value).__name__}")
    elif isinstance(declared, list):
        if not declared or not all(isinstance(item, str) for item in declared) or not any(matches_type(value, item) for item in declared):
            errors.append(f"{path}: value does not match declared type union {declared!r}")
    elif declared is not None:
        errors.append(f"{path}: invalid type declaration")
    if isinstance(value, dict):
        required = spec.get("required", [])
        if isinstance(required, list):
            errors.extend(f"{path}: missing nested required field {name!r}" for name in required if name not in value)
        properties = spec.get("properties", {})
        if isinstance(properties, dict):
            for name, child_spec in properties.items():
                if name in value and isinstance(child_spec, dict):
                    validate_spec(value[name], child_spec, f"{path}.{name}", errors)
    if isinstance(value, list) and isinstance(spec.get("items"), dict):
        for index, item in enumerate(value):
            validate_spec(item, spec["items"], f"{path}[{index}]", errors)


def walk_finite(value: object) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(walk_finite(item) for item in value.values())
    if isinstance(value, list):
        return all(walk_finite(item) for item in value)
    return True


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def artifact_path(output: Path, name: object) -> Path:
    if not isinstance(name, str) or not name or Path(name).is_absolute():
        raise ValueError(f"Unsafe artifact path: {name!r}")
    resolved = (output / name).resolve()
    try:
        resolved.relative_to(output.resolve())
    except ValueError as exc:
        raise ValueError(f"Artifact escapes output directory: {name!r}") from exc
    return resolved


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    case_path = args.case.resolve()
    output = args.output_dir.resolve()
    stale_report = output / "result_validation.json"
    if stale_report.is_file():
        stale_report.unlink()
    checks: dict[str, bool] = {}
    details: dict[str, object] = {}
    try:
        case = load_json(case_path)
        result = load_json(output / "result.json")
        if not isinstance(case, dict) or not isinstance(result, dict):
            raise ValueError("case.json and result.json must contain JSON objects")
        expected_case_id = case.get("case_id", case.get("id"))
        contract_present = "output_contract" in case
        fields, specs, supported = parse_contract(case.get("output_contract"))
        missing = [field for field in fields if field not in result]
        type_errors: list[str] = []
        for field, spec in specs.items():
            if field in result:
                validate_spec(result[field], spec, field, type_errors)
        checks.update({
            "output_contract_present": contract_present,
            "output_contract_schema_supported": supported,
            "case_id_present": "case_id" in result,
            "case_id_matches_input": result.get("case_id") == expected_case_id,
            "all_output_contract_fields_present": not missing,
            "declared_contract_types_and_nested_required_valid": not type_errors,
            "status_sources_uncertainty_changes_present": all(
                key in result for key in ("status", "sources", "uncertainty", "changes")
            ),
            "audit_metadata_types_valid": isinstance(result.get("status"), str)
                and isinstance(result.get("sources"), list)
                and isinstance(result.get("uncertainty"), list)
                and isinstance(result.get("changes"), dict),
            "all_json_numbers_finite": walk_finite(result),
            "completed_status_has_sources": result.get("status") not in {"completed", "completed_with_review_items"}
                or bool(result.get("sources")),
        })
        details.update({"expected_case_id": expected_case_id, "contract_fields": fields,
                        "missing_contract_fields": missing, "contract_type_errors": type_errors})
        expected_file_fields = {"analysis_results": "analysis_results.json",
                                "quality_report": "data_quality.json",
                                "reproducibility_manifest": "run_manifest.json"}
        file_link_errors = []
        for field, expected_name in expected_file_fields.items():
            if field in fields and field in result:
                try:
                    linked = artifact_path(output, result[field])
                    if not linked.is_file() or Path(result[field]).name != expected_name:
                        file_link_errors.append(f"{field}: must link existing {expected_name}")
                except ValueError as exc:
                    file_link_errors.append(str(exc))
        for field, spec in specs.items():
            if field in result and isinstance(spec, dict) and spec.get("format") in {"path", "artifact-path"}:
                try:
                    if not artifact_path(output, result[field]).is_file():
                        file_link_errors.append(f"{field}: linked artifact does not exist")
                except ValueError as exc:
                    file_link_errors.append(str(exc))
        checks["declared_file_contract_paths_valid"] = not file_link_errors
        details["file_contract_errors"] = file_link_errors

        quality_path = output / "data_quality.json"
        issues_path = output / "data_issues.csv"
        analysis_data_path = output / "analysis_data.csv"
        row_audit_path = output / "row_audit.csv"
        analysis_results_path = output / "analysis_results.json"
        descriptive_path = output / "descriptive.csv"
        inferential_path = output / "inferential.csv"
        standard_paths = [output / name for name in (
            "analysis_data.csv", "data_issues.csv", "row_audit.csv", "data_quality.json",
            "descriptive.csv", "inferential.csv", "analysis_results.json",
            "rules_resolved.json", "summary.md", "validation.json", "run_manifest.json",
        )]
        checks["standard_statistical_artifacts_present"] = all(path.is_file() for path in standard_paths)
        checks["raw_source_snapshot_present"] = any(path.is_file() for path in output.glob("raw_source.*"))
        if all(path.is_file() for path in (quality_path, issues_path, analysis_data_path, row_audit_path,
                                           analysis_results_path, descriptive_path, inferential_path)):
            quality = load_json(quality_path)
            issues = read_csv(issues_path)
            analysis_data = read_csv(analysis_data_path)
            row_audit = read_csv(row_audit_path)
            analysis_results = load_json(analysis_results_path)
            if not isinstance(quality, dict) or not isinstance(analysis_results, dict):
                raise ValueError("data_quality.json and analysis_results.json must contain objects")
            descriptive = read_csv(descriptive_path)
            inferential = read_csv(inferential_path)
            codes = Counter(row["code"] for row in issues)
            dropped_audit = sum(row["action"] == "dropped_exact_duplicate" for row in row_audit)
            checks["analysis_rows_match_quality_report"] = len(analysis_data) == quality["analysis_rows_after_exact_deduplication"]
            checks["input_rows_match_row_audit"] = len(row_audit) == quality["input_rows"]
            checks["issue_rows_match_quality_report"] = len(issues) == quality["issue_total"]
            checks["issue_code_recount_matches"] = dict(codes) == quality["issue_counts"]
            checks["duplicate_drop_recount_matches"] = quality["dropped_exact_duplicate_rows"] == dropped_audit
            checks["quality_case_id_matches"] = quality.get("case_id") == expected_case_id
            checks["analysis_results_case_id_matches"] = analysis_results.get("case_id") == expected_case_id
            checks["at_least_one_analysis_present"] = bool(analysis_results.get("analyses"))
            checks["inferential_p_values_in_range"] = all(
                not row[key] or 0 <= float(row[key]) <= 1
                for row in inferential for key in ("p_value", "p_adjusted")
            )
            checks["inferential_intervals_ordered"] = all(
                not row["ci_low"] or not row["ci_high"] or float(row["ci_low"]) <= float(row["ci_high"])
                for row in inferential
            )
            plots = analysis_results.get("plots", [])
            checks["all_declared_plots_exist_and_are_png"] = all(
                artifact_path(output, name).is_file() and artifact_path(output, name).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
                for name in plots
            )
            details["independent_counts"] = {
                "analysis_rows": len(analysis_data), "input_rows": len(row_audit),
                "issues": len(issues), "dropped_exact_duplicates": dropped_audit,
                "descriptive_rows": len(descriptive), "inferential_rows": len(inferential),
                "plots": len(plots), "issue_codes": dict(sorted(codes.items())),
            }

        manifest_path = output / "run_manifest.json"
        if manifest_path.is_file():
            manifest = load_json(manifest_path)
            if not isinstance(manifest, dict) or not isinstance(manifest.get("artifacts"), dict):
                raise ValueError("run_manifest.json must be an object with an artifacts object")
            artifacts = manifest["artifacts"]
            mismatches = []
            for name, expected_hash in artifacts.items():
                artifact = artifact_path(output, name)
                if not artifact.is_file() or sha256_file(artifact) != expected_hash:
                    mismatches.append(name)
            checks["manifest_artifact_hashes_match"] = not mismatches
            details["manifest_hash_mismatches"] = mismatches
            declared_plots = load_json(analysis_results_path).get("plots", []) if analysis_results_path.is_file() else []
            if not isinstance(declared_plots, list):
                raise ValueError("analysis_results.plots must be an array")
            mandatory_hashes = {"analysis_data.csv", "row_audit.csv", "data_issues.csv", "data_quality.json",
                                "descriptive.csv", "inferential.csv", "analysis_results.json", "summary.md",
                                "rules_resolved.json", "validation.json"}
            mandatory_hashes.update(path.name for path in output.glob("raw_source.*") if path.is_file())
            mandatory_hashes.update(declared_plots)
            if (output / "regression_diagnostics.csv").is_file():
                mandatory_hashes.add("regression_diagnostics.csv")
            checks["mandatory_artifacts_hash_listed"] = mandatory_hashes.issubset(artifacts)
            checks["all_declared_plots_hash_locked"] = all(name in artifacts for name in declared_plots)
            source_name = manifest.get("source_path")
            if not isinstance(source_name, str) or not source_name:
                raise ValueError("manifest source_path must be a nonempty string")
            source_path = Path(source_name)
            checks["source_hash_matches_manifest"] = source_path.is_file() and sha256_file(source_path) == manifest.get("source_sha256")
            snapshot_hashes = [sha256_file(path) for path in output.glob("raw_source.*") if path.is_file()]
            checks["raw_snapshot_matches_source_hash"] = manifest.get("source_sha256") in snapshot_hashes
            if analysis_results_path.is_file():
                analysis_results = load_json(analysis_results_path)
                checks["analysis_source_hash_matches_manifest"] = analysis_results.get("source", {}).get("sha256") == manifest.get("source_sha256")
                checks["result_status_matches_analysis"] = result.get("status") == analysis_results.get("status")
                result_source_hashes = [source.get("sha256") for source in result.get("sources", []) if isinstance(source, dict)]
                checks["result_sources_include_analysis_source"] = manifest.get("source_sha256") in result_source_hashes
        validation_path = output / "validation.json"
        if validation_path.is_file():
            pipeline_validation = load_json(validation_path)
            if not isinstance(pipeline_validation, dict) or not isinstance(pipeline_validation.get("counts"), dict):
                raise ValueError("validation.json must contain an object with a counts object")
            checks["pipeline_self_check_passed"] = pipeline_validation.get("all_checks_passed") is True
            counts = pipeline_validation.get("counts", {})
            if descriptive_path.is_file() and inferential_path.is_file():
                checks["validator_table_counts_match"] = (
                    counts.get("descriptive_rows") == len(read_csv(descriptive_path))
                    and counts.get("inferential_rows") == len(read_csv(inferential_path))
                    and counts.get("issue_rows") == len(read_csv(issues_path))
                    and counts.get("analysis_rows") == len(read_csv(analysis_data_path))
                )
    except (OSError, ValueError, TypeError, AttributeError, KeyError, csv.Error, json.JSONDecodeError) as exc:
        checks["validator_completed"] = False
        details["error"] = str(exc)

    report = {"all_checks_passed": all(checks.values()) and bool(checks),
              "checks": checks, "details": details}
    try:
        (output / "result_validation.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        details["report_write_error"] = str(exc)
        print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["all_checks_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
