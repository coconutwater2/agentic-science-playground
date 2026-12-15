#!/usr/bin/env python3
"""Validate cross-stage lineage, checkpoints, report bindings and final contract."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import pandas as pd

SCRIPTS = {"clean": "clean_table.py", "statistics": "design_aware_stats.py", "visualization": "publication_figures.py"}
RESULT_FILES = {"clean": "quality_report.json", "statistics": "analysis_results.json", "visualization": "visualization_results.json"}
SUCCESS = {"completed", "completed_with_review_items"}
STAGE_REQUIRED = {"clean": {"quality_report.json", "validation.json", "cleaned.csv"},
                  "statistics": {"analysis_results.json", "validation.json", "analysis_data.csv"},
                  "visualization": {"visualization_results.json", "validation.json", "captions.md"}}
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^}|]+?)(?:\|([^}]+))?\s*\}\}")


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
    require(isinstance(value, dict), f"Expected object: {path}")
    return value


def reference(output: Path, value, label):
    require(isinstance(value, str) and value.strip(), f"{label} must be a relative path")
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts, f"Unsafe {label}: {value}")
    resolved = (output / path).resolve()
    require(resolved.is_relative_to(output.resolve()) and resolved.is_file(), f"Missing {label}: {value}")
    return resolved


def verify_stage_manifest(stage: Path, kind: str):
    manifest = load_json(stage / "run_manifest.json")
    artifacts = manifest.get("artifacts")
    require(isinstance(artifacts, dict) and artifacts and STAGE_REQUIRED[kind] <= set(artifacts), f"Stage manifest artifacts absent/incomplete: {stage}")
    for name, expected in artifacts.items():
        path = reference(stage, name, "stage manifest artifact")
        require(digest(path) == expected, f"Stage artifact hash mismatch: {stage}/{name}")
    return manifest


def pointer(context, expression):
    require(expression.startswith("/"), f"Invalid JSON Pointer: {expression}")
    value = context
    for raw in expression[1:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", token) and int(token) < len(value):
            value = value[int(token)]
        elif isinstance(value, dict) and token in value:
            value = value[token]
        else:
            raise CheckError(f"Unavailable report pointer: {expression}")
    return value


def render(value, fmt):
    if value is None:
        return "NA"
    if isinstance(value, bool):
        return "true" if value else "false"
    if fmt:
        return format(value, fmt.strip())
    if isinstance(value, float):
        return format(value, ".12g")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    return str(value)


def validate(output: Path):
    output = output.resolve()
    require(not (output / "pipeline_failure.json").exists(), "Current pipeline run failed; stale success artifacts are not valid")
    result = load_json(output / "result.json")
    case = load_json(output / "case.json")
    require(result.get("case_id") == case.get("case_id"), "case_id mismatch")
    pipeline_path = output / "pipeline_results.json"
    pipeline = load_json(pipeline_path)
    require(pipeline.get("case_id") == result["case_id"] == case["case_id"], "Pipeline case mismatch")
    require(pipeline.get("status") == result.get("status"), "Pipeline/result status mismatch")
    contract = case.get("output_contract", {})
    fields = contract.get("required") or list(contract.get("properties", {}))
    resolved = {}
    for field in fields:
        require(field in result, f"Missing output_contract field: {field}")
        resolved[field] = reference(output, result[field], field)
    manifest = load_json(output / "run_manifest.json")
    artifacts = manifest.get("artifacts")
    require(isinstance(artifacts, dict) and artifacts, "Root manifest artifacts absent")
    for name, expected in artifacts.items():
        path = reference(output, name, "manifest artifact")
        require(digest(path) == expected, f"Manifest hash mismatch: {name}")

    raw_plan = output / "raw_plan.json"
    require(raw_plan.is_file() and digest(raw_plan) == manifest.get("plan_sha256"), "Raw plan/hash missing")
    plan = json.loads(raw_plan.read_text(encoding="utf-8"))
    ids = [step.get("id") for step in plan.get("steps", [])]
    require(len(ids) == len(set(ids)) and not {"00_import", "pipeline"}.intersection(ids), "Duplicate/reserved step IDs")
    positions = {step_id: index for index, step_id in enumerate(ids)}
    for step in plan["steps"]:
        for dependency in step.get("depends_on", []):
            require(dependency in positions and positions[dependency] < positions[step["id"]], f"Invalid dependency order: {step['id']} -> {dependency}")
        if "source_from" in step:
            upstream = step["source_from"].get("step")
            require(upstream in positions and positions[upstream] < positions[step["id"]] and upstream in step.get("depends_on", []), f"Undeclared source dependency: {step['id']}")
    for dependency in plan.get("report", {}).get("depends_on", ids):
        require(dependency in positions, f"Unknown report dependency: {dependency}")
    import_manifest = load_json(output / "steps/00_import/import_manifest.json")
    source_format = plan["source"].get("format", "csv")
    expected_encoding = plan["source"].get("encoding", "utf-8-sig") if source_format == "csv" else "utf-8"
    expected_delimiter = plan["source"].get("delimiter", ",") if source_format == "csv" else ","
    expected_delimiter = "\t" if expected_delimiter == "tab" else expected_delimiter
    require(import_manifest.get("status") == "completed" and import_manifest.get("source_format") == source_format, "Import status/format mismatch")
    require(import_manifest.get("encoding") == expected_encoding and import_manifest.get("delimiter") == expected_delimiter, "Import parsing metadata mismatch")
    for name, expected in import_manifest.get("artifacts", {}).items():
        require(digest(reference(output / "steps/00_import", name, "import artifact")) == expected, f"Import artifact hash mismatch: {name}")
    expected_source_rules = hashlib.sha256(json.dumps(plan["source"], sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    require(import_manifest.get("source_rules_sha256") == expected_source_rules, "Import source rules hash mismatch")
    require(import_manifest.get("source_sha256") == pipeline.get("source", {}).get("sha256") == manifest.get("source_sha256"), "Import source hash mismatch")
    imported_csv = output / "steps/00_import/source.csv"
    require(digest(imported_csv) == import_manifest.get("imported_csv_sha256"), "Imported CSV hash mismatch")
    if plan["source"].get("format", "csv") == "csv":
        require(import_manifest["source_sha256"] == import_manifest["imported_csv_sha256"], "CSV import changed raw bytes")
    else:
        snapshots = list((output / "steps/00_import").glob("raw_source.*"))
        require(len(snapshots) == 1 and digest(snapshots[0]) == import_manifest["source_sha256"], "SQLite raw snapshot/hash missing")
        require((output / "steps/00_import/query.sql").is_file(), "SQLite query provenance missing")

    records = pipeline.get("stages")
    require(isinstance(records, list) and [record.get("id") for record in records] == [step.get("id") for step in plan.get("steps", [])], "Stage order/plan mismatch")
    successful = [record for record in records if record.get("status") in SUCCESS]
    failed = [record for record in records if record.get("status") not in SUCCESS]
    mandatory = {str(path.relative_to(output)) for path in resolved.values()}
    mandatory.discard("run_manifest.json")
    mandatory |= {"pipeline_results.json", "validation.json", "raw_plan.json", "steps/00_import/import_manifest.json", "steps/00_import/source.csv"}
    for record, step in zip(records, plan["steps"]):
        stage = output / "steps" / step["id"]
        if record["status"] not in SUCCESS:
            continue
        checkpoint = load_json(stage / "checkpoint.json")
        require(checkpoint.get("status") == record["status"] and checkpoint.get("fingerprint") == record.get("fingerprint"), f"Checkpoint mismatch: {step['id']}")
        expected_source = imported_csv
        if "source_from" in step:
            upstream_stage = output / "steps" / step["source_from"]["step"]
            expected_source = upstream_stage / step["source_from"]["artifact"]
            upstream_type = next(item["type"] for item in plan["steps"] if item["id"] == step["source_from"]["step"])
            upstream_manifest = verify_stage_manifest(upstream_stage, upstream_type)
            require(upstream_manifest.get("artifacts", {}).get(step["source_from"]["artifact"]) is not None, f"Undeclared upstream artifact: {step['id']}")
        require(expected_source.is_file(), f"Upstream source missing: {step['id']}")
        source_hash = digest(expected_source)
        require(record.get("source_sha256") == checkpoint.get("source_sha256") == source_hash, f"Stage source hash mismatch: {step['id']}")
        require(record.get("source_artifact_relative") == str(expected_source.relative_to(output)), f"Stage source lineage mismatch: {step['id']}")
        rules_path = output / "_resolved_rules" / f"{step['id']}.json"
        rules_bytes = rules_path.read_bytes()
        require(digest(rules_path) == record.get("resolved_rules_sha256"), f"Resolved rules hash mismatch: {step['id']}")
        rules = json.loads(rules_bytes.decode("utf-8"))
        resolved_source = Path(rules["source"]["path"])
        if not resolved_source.is_absolute():
            resolved_source = rules_path.parent / resolved_source
        require(resolved_source.resolve() == expected_source.resolve(), f"Resolved source path mismatch: {step['id']}")
        script_hash = manifest.get("script_sha256", {}).get(step["type"])
        require(script_hash, f"Script provenance missing: {step['type']}")
        expected_fingerprint = hashlib.sha256(rules_bytes + source_hash.encode("ascii") + script_hash.encode("ascii")).hexdigest()
        require(record.get("fingerprint") == expected_fingerprint, f"Stage fingerprint mismatch: {step['id']}")
        stage_validation = load_json(stage / "validation.json")
        require(stage_validation.get("all_checks_passed") is True, f"Stage validation failed: {step['id']}")
        stage_manifest = verify_stage_manifest(stage, step["type"])
        manifest_source_hash = stage_manifest.get("source", {}).get("sha256") if step["type"] == "clean" else stage_manifest.get("source_sha256")
        require(manifest_source_hash == source_hash and stage_manifest.get("rules_sha256") == record["resolved_rules_sha256"], f"Stage manifest source/rules mismatch: {step['id']}")
        mandatory |= {str((stage / name).relative_to(output)) for name in ("checkpoint.json", "validation.json", "run_manifest.json", RESULT_FILES[step["type"]])}
        if step["type"] == "clean":
            current_cleaned_rows = len(pd.read_csv(stage / "cleaned.csv"))
            quality = load_json(stage / "quality_report.json")
            require(quality.get("status") == record["status"], f"Clean result status mismatch: {step['id']}")
            require(quality.get("output_rows") == current_cleaned_rows, "Cleaned row count mismatch")
            mandatory.add(str((stage / "cleaned.csv").relative_to(output)))
        else:
            stage_result = load_json(stage / RESULT_FILES[step["type"]])
            require(stage_result.get("status") == record["status"], f"Stage result status mismatch: {step['id']}")
            require(stage_result.get("source", {}).get("sha256") == source_hash, f"Stage result source mismatch: {step['id']}")
            expected_input_rows = len(pd.read_csv(expected_source))
            require(stage_result.get("quality", {}).get("input_rows") == expected_input_rows, f"Cross-stage input rows mismatch: {step['id']}")

    report = pipeline.get("report", {})
    if report.get("status") == "completed":
        report_path = output / "report.md"
        bindings = load_json(output / "report_bindings.json")
        template = output / "report_template.md"
        require(template.is_file() and digest(template) == bindings.get("template_sha256"), "Report template/hash missing")
        context = {step["id"]: load_json(output / "steps" / step["id"] / RESULT_FILES[step["type"]])
                   for step in plan["steps"] if (output / "steps" / step["id"] / RESULT_FILES[step["type"]]).is_file()}
        context["pipeline"] = {"case_id": pipeline["case_id"], "status": pipeline["status"]}
        seen = []
        def replace(match):
            expression, fmt = match.group(1).strip(), match.group(2)
            value = pointer(context, expression)
            rendered = render(value, fmt)
            seen.append({"pointer": expression, "format": fmt, "value": value, "rendered": rendered})
            return rendered
        expected_report = PLACEHOLDER_RE.sub(replace, template.read_text(encoding="utf-8"))
        caption_files = sorted(output.glob("steps/*/captions.md"))
        if caption_files and "## Figure captions" not in expected_report:
            captions = "\n\n".join(path.read_text(encoding="utf-8").replace("# Figure captions", "").strip() for path in caption_files)
            expected_report += "\n\n## Figure captions\n\n" + captions + "\n"
        require(report_path.read_text(encoding="utf-8") == expected_report, "Report does not match independent template rendering")
        require(seen == bindings.get("bindings"), "Report bindings differ from current context")
        require(digest(report_path) == bindings.get("report_sha256"), "Report binding hash mismatch")
        for target in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", report_path.read_text(encoding="utf-8")):
            if "://" not in target and not target.startswith("#"):
                reference(output, target.split("#", 1)[0], "report asset")
        mandatory |= {"report.md", "report_bindings.json", "report_template.md"}
    else:
        require(not (output / "report.md").exists() and not (output / "report_bindings.json").exists(), "Stale canonical report is exposed for an incomplete current report")
        require((output / "report_failure.json").is_file(), "Incomplete report lacks structured failure record")
        mandatory.add("report_failure.json")

    if not successful:
        expected_status = "failed"
    elif failed or report.get("status") not in {"completed"}:
        expected_status = "partial"
    elif any(record["status"] == "completed_with_review_items" for record in successful):
        expected_status = "completed_with_review_items"
    else:
        expected_status = "completed"
    require(pipeline["status"] == expected_status, f"Overall status mismatch: {pipeline['status']} != {expected_status}")
    require(mandatory <= set(artifacts), f"Mandatory files absent from manifest: {sorted(mandatory - set(artifacts))}")
    internal = load_json(output / "validation.json")
    require(internal.get("all_checks_passed") is True, "Pipeline internal checks failed")
    report_result = {"case_id": pipeline["case_id"], "status": pipeline["status"], "contract_fields": fields,
                     "stages": len(records), "successful_stages": len(successful),
                     "report_bindings": len(bindings.get("bindings", [])) if report.get("status") == "completed" else 0,
                     "all_checks_passed": True}
    (output / "result_validation.json").write_text(json.dumps(report_result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report_result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(validate(args.output_dir), ensure_ascii=False))
        return 0
    except (CheckError, OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError, pd.errors.ParserError) as exc:
        print(f"VALIDATION FAILED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
