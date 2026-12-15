#!/usr/bin/env python3
"""Checkpointed import -> clean -> statistics/visualization -> report pipeline."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

VERSION = "1.0.0"
ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PLACEHOLDER_RE = re.compile(r"\{\{\s*([^}|]+?)(?:\|([^}]+))?\s*\}\}")
SCRIPTS = {"clean": "clean_table.py", "statistics": "design_aware_stats.py", "visualization": "publication_figures.py"}
SUCCESS = {"completed", "completed_with_review_items"}
STAGE_REQUIRED = {"clean": {"quality_report.json", "validation.json", "cleaned.csv"},
                  "statistics": {"analysis_results.json", "validation.json", "analysis_data.csv"},
                  "visualization": {"visualization_results.json", "validation.json", "captions.md"}}


class PipelineError(ValueError):
    pass


def sha256_bytes(data: bytes):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path):
    return sha256_bytes(path.read_bytes())


def write_json(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_path(base: Path, value: str):
    path = Path(value)
    return path.resolve() if path.is_absolute() else (base / path).resolve()


def safe_artifact(step_output: Path, relative: str):
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts:
        raise PipelineError(f"Unsafe source artifact path: {relative}")
    resolved = (step_output / path).resolve()
    if not resolved.is_relative_to(step_output.resolve()) or not resolved.is_file():
        raise PipelineError(f"Declared upstream artifact is missing or unsafe: {relative}")
    manifest_name = "import_manifest.json" if step_output.name == "00_import" else "run_manifest.json"
    manifest = load_json(step_output / manifest_name)
    expected = manifest.get("artifacts", {}).get(str(path))
    if not expected or sha256_file(resolved) != expected:
        raise PipelineError(f"Upstream artifact is absent from the current valid manifest or has changed: {relative}")
    return resolved


def import_source(plan: dict, plan_dir: Path, output: Path, clean: bool):
    source = plan["source"]
    source_path = resolve_path(plan_dir, source["path"])
    if not source_path.is_file():
        raise PipelineError(f"Input source does not exist: {source_path}")
    raw_hash = sha256_file(source_path)
    fmt = source.get("format", "csv")
    if fmt == "csv":
        expected_encoding = source.get("encoding", "utf-8-sig")
        expected_delimiter = source.get("delimiter", ",")
        expected_delimiter = "\t" if expected_delimiter == "tab" else expected_delimiter
        if not isinstance(expected_delimiter, str) or len(expected_delimiter) != 1:
            raise PipelineError("CSV delimiter must be one character or the 'tab' alias")
    elif fmt == "sqlite":
        expected_encoding, expected_delimiter = "utf-8", ","
    else:
        raise PipelineError("Pipeline source format must be csv or sqlite")
    source_rules_hash = sha256_bytes(json.dumps(source, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    stage = output / "steps/00_import"
    stage.parent.mkdir(parents=True, exist_ok=True)
    previous_path = stage / "import_manifest.json"
    if clean and previous_path.is_file():
        try:
            previous = load_json(previous_path)
            if (previous.get("status") == "completed" and previous.get("source_format") == fmt
                    and previous.get("encoding") == expected_encoding and previous.get("delimiter") == expected_delimiter
                    and previous.get("source_sha256") == raw_hash and previous.get("source_rules_sha256") == source_rules_hash
                    and previous.get("imported_csv_sha256") == sha256_file(stage / "source.csv")
                    and manifest_artifacts_valid(stage, "import_manifest.json", {"source.csv"})):
                previous["imported_csv"] = str(stage / "source.csv")
                write_json(previous_path, previous)
                return previous
        except (OSError, ValueError, AttributeError, json.JSONDecodeError):
            pass
    candidate = Path(tempfile.mkdtemp(prefix=".import-candidate-", dir=stage.parent))
    try:
        query_text = None
        if fmt == "csv":
            imported = candidate / "source.csv"
            shutil.copyfile(source_path, imported)
            encoding, delimiter = expected_encoding, expected_delimiter
        elif fmt == "sqlite":
            query, table = source.get("query"), source.get("table")
            if bool(query) == bool(table):
                raise PipelineError("SQLite source requires exactly one of query or table")
            query_text = query or f'SELECT * FROM "{str(table).replace(chr(34), chr(34) * 2)}"'
            if not re.match(r"^\s*(SELECT|WITH)\b", query_text, re.IGNORECASE) or ";" in query_text.rstrip().rstrip(";"):
                raise PipelineError("Only one read-only SELECT/WITH query is allowed")
            connection = sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True)
            try:
                cursor = connection.execute(query_text)
                names = [item[0] for item in cursor.description]
                rows = cursor.fetchall()
            finally:
                connection.close()
            imported = candidate / "source.csv"
            with imported.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(names)
                writer.writerows(rows)
            (candidate / "query.sql").write_text(query_text + "\n", encoding="utf-8")
            raw_snapshot = candidate / f"raw_source{source_path.suffix or '.db'}"
            shutil.copyfile(source_path, raw_snapshot)
            encoding, delimiter = "utf-8", ","
        else:
            raise PipelineError("Pipeline source format must be csv or sqlite")
        artifacts = {path.name: sha256_file(path) for path in candidate.iterdir() if path.is_file()}
        manifest = {"stage": "import", "status": "completed", "source_path": str(source_path),
                    "source_format": fmt, "source_sha256": raw_hash, "source_rules_sha256": source_rules_hash,
                    "imported_csv": str(stage / "source.csv"), "imported_csv_sha256": sha256_file(imported),
                    "encoding": encoding, "delimiter": delimiter, "query": query_text, "artifacts": artifacts}
        write_json(candidate / "import_manifest.json", manifest)
        stage.mkdir(exist_ok=True)
        if previous_path.is_file():
            try:
                for name in load_json(previous_path).get("artifacts", {}):
                    if Path(name).name == name and (stage / name).is_file():
                        (stage / name).unlink()
            except (json.JSONDecodeError, OSError, AttributeError):
                pass
        for path in candidate.iterdir():
            os.replace(path, stage / path.name)
        candidate.rmdir()
        return manifest
    except Exception:
        shutil.rmtree(candidate, ignore_errors=True)
        raise


def stage_status(kind: str, stage: Path):
    names = {"clean": "quality_report.json", "statistics": "analysis_results.json", "visualization": "visualization_results.json"}
    path = stage / names[kind]
    if path.is_file():
        return load_json(path).get("status", "failed")
    failure = stage / "run_failure.json"
    if failure.is_file():
        return "failed"
    return "failed"


def manifest_artifacts_valid(stage: Path, manifest_name="run_manifest.json", required=frozenset()):
    manifest_path = stage / manifest_name
    if not manifest_path.is_file():
        return False
    try:
        manifest = load_json(manifest_path)
        artifacts = manifest.get("artifacts", {})
        if not isinstance(artifacts, dict) or not artifacts or not set(required) <= set(artifacts):
            return False
        for name, expected in artifacts.items():
            if not isinstance(name, str) or Path(name).is_absolute() or ".." in Path(name).parts:
                return False
            path = (stage / name).resolve()
            if not path.is_relative_to(stage.resolve()) or not path.is_file() or sha256_file(path) != expected:
                return False
        return True
    except (OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
        return False


def resolve_stage_rules(kind: str, original: dict, source: dict, case_id: str):
    rules = json.loads(json.dumps(original))
    rules["case_id"] = case_id
    if kind == "clean":
        source_rules = dict(rules.get("source", {}))
        source_rules.update({"path": source["imported_csv"], "encoding": source["encoding"], "delimiter": source["delimiter"]})
        rules["source"] = source_rules
    else:
        rules["source"] = {"format": "csv", "path": source["imported_csv"],
                           "encoding": source["encoding"], "delimiter": source["delimiter"]}
    return rules


def run_stage(step: dict, plan_dir: Path, output: Path, imported: dict, case_id: str, force: bool):
    kind, step_id = step["type"], step["id"]
    stage = output / "steps" / step_id
    stage.mkdir(parents=True, exist_ok=True)
    original_path = resolve_path(plan_dir, step["rules"])
    original = load_json(original_path)
    if "source_from" in step:
        upstream = output / "steps" / step["source_from"]["step"]
        artifact = safe_artifact(upstream, step["source_from"]["artifact"])
        source = dict(imported)
        source.update({"imported_csv": str(artifact), "imported_csv_sha256": sha256_file(artifact),
                       "encoding": "utf-8", "delimiter": ","})
    else:
        source = imported
    resolved_dir = output / "_resolved_rules"
    resolved_dir.mkdir(exist_ok=True)
    source_for_rules = dict(source)
    source_for_rules["imported_csv"] = os.path.relpath(source["imported_csv"], resolved_dir)
    resolved = resolve_stage_rules(kind, original, source_for_rules, case_id)
    resolved_path = resolved_dir / f"{step_id}.json"
    resolved_bytes = (json.dumps(resolved, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    resolved_path.write_bytes(resolved_bytes)
    fingerprint = sha256_bytes(resolved_bytes + source["imported_csv_sha256"].encode("ascii") + sha256_file(Path(__file__).parent / SCRIPTS[kind]).encode("ascii"))
    checkpoint_path = stage / "checkpoint.json"
    if checkpoint_path.is_file():
        try:
            checkpoint = load_json(checkpoint_path)
            if (checkpoint.get("fingerprint") == fingerprint and checkpoint.get("status") in SUCCESS
                    and manifest_artifacts_valid(stage, required=STAGE_REQUIRED[kind]) and stage_status(kind, stage) == checkpoint.get("status")):
                return {**checkpoint, "resumed": True}
        except (json.JSONDecodeError, OSError):
            pass
    command = [sys.executable, str(Path(__file__).parent / SCRIPTS[kind]), "--rules", str(resolved_path), "--output-dir", str(stage)]
    if force or stage.joinpath("run_manifest.json").exists():
        command.append("--force")
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    (stage / "driver.log").write_text(completed.stdout + completed.stderr, encoding="utf-8")
    status = stage_status(kind, stage) if completed.returncode == 0 else "failed"
    artifact_error = None
    if status in SUCCESS and not manifest_artifacts_valid(stage, required=STAGE_REQUIRED[kind]):
        status = "failed"
        artifact_error = "Stage manifest artifact verification failed after execution"
    checkpoint = {"id": step_id, "type": kind, "status": status, "returncode": completed.returncode,
                  "fingerprint": fingerprint, "source_artifact": source["imported_csv"],
                  "source_artifact_relative": str(Path(source["imported_csv"]).relative_to(output)),
                  "source_sha256": source["imported_csv_sha256"], "resolved_rules": str(resolved_path),
                  "resolved_rules_sha256": sha256_bytes(resolved_bytes), "resumed": False}
    if status == "failed":
        checkpoint["error"] = artifact_error or (completed.stdout + completed.stderr).strip()[-4000:]
    write_json(checkpoint_path, checkpoint)
    return checkpoint


def pointer_value(context, pointer: str):
    if not pointer.startswith("/"):
        raise PipelineError(f"Report binding must be a JSON Pointer starting with '/': {pointer}")
    value = context
    for raw_token in pointer[1:].split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            if not re.fullmatch(r"0|[1-9][0-9]*", token) or int(token) >= len(value):
                raise PipelineError(f"Report pointer index is unavailable: {pointer}")
            value = value[int(token)]
        elif isinstance(value, dict) and token in value:
            value = value[token]
        else:
            raise PipelineError(f"Report pointer is unavailable: {pointer}")
    return value


def render_value(value, fmt):
    if value is None:
        return "NA"
    if isinstance(value, bool):
        return "true" if value else "false"
    if fmt:
        try:
            return format(value, fmt.strip())
        except (ValueError, TypeError) as exc:
            raise PipelineError(f"Invalid report numeric format {fmt!r} for {value!r}") from exc
    if isinstance(value, float):
        return format(value, ".12g")
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    return str(value)


def build_context(output: Path, steps: list[dict]):
    context = {}
    files = {"clean": "quality_report.json", "statistics": "analysis_results.json", "visualization": "visualization_results.json"}
    for step in steps:
        result = output / "steps" / step["id"] / files[step["type"]]
        if result.is_file():
            context[step["id"]] = load_json(result)
    return context


def render_report(template_path: Path, context: dict, output: Path):
    template_bytes = template_path.read_bytes()
    template_candidate = output / ".report_template.md.candidate"
    template_candidate.write_bytes(template_bytes)
    template = template_bytes.decode("utf-8")
    bindings = []

    def replace(match):
        pointer, fmt = match.group(1).strip(), match.group(2)
        value = pointer_value(context, pointer)
        rendered = render_value(value, fmt)
        bindings.append({"pointer": pointer, "format": fmt, "value": value, "rendered": rendered})
        return rendered

    report = PLACEHOLDER_RE.sub(replace, template)
    if "{{" in report or "}}" in report:
        raise PipelineError("Unresolved or malformed report placeholder")
    caption_files = sorted(output.glob("steps/*/captions.md"))
    if caption_files and "## Figure captions" not in report:
        captions = "\n\n".join(path.read_text(encoding="utf-8").replace("# Figure captions", "").strip() for path in caption_files)
        report += "\n\n## Figure captions\n\n" + captions + "\n"
    report_path = output / ".report.md.candidate"
    report_path.write_text(report, encoding="utf-8")
    binding_record = {"template": str(template_path), "template_sha256": sha256_bytes(template_bytes),
                      "report": "report.md", "report_sha256": sha256_file(report_path), "bindings": bindings,
                      "context_artifacts": {step_id: ("pipeline_results.json" if step_id == "pipeline" else f"steps/{step_id}/") for step_id in context}}
    binding_candidate = output / ".report_bindings.candidate.json"
    write_json(binding_candidate, binding_record)
    return binding_record, report_path, binding_candidate, template_candidate


def markdown_assets(output: Path, report_path: Path):
    text = report_path.read_text(encoding="utf-8")
    missing = []
    for target in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text):
        if "://" in target or target.startswith("#"):
            continue
        path = target.split("#", 1)[0]
        resolved = (output / path).resolve()
        if not resolved.is_relative_to(output.resolve()) or not resolved.is_file():
            missing.append(target)
    return missing


def clear_report_outputs(output: Path):
    for name in ("report.md", "report_bindings.json", "report_template.md", ".report.md.candidate",
                 ".report_bindings.candidate.json", ".report_template.md.candidate"):
        path = output / name
        if path.is_file():
            path.unlink()


def run(plan_path: Path, output: Path, force: bool, resume: bool):
    plan_bytes = plan_path.read_bytes()
    plan = json.loads(plan_bytes.decode("utf-8"))
    if plan.get("schema_version") != "1.0" or not plan.get("case_id"):
        raise PipelineError("Plan requires schema_version='1.0' and case_id")
    if not plan.get("report", {}).get("template"):
        raise PipelineError("This multistep workflow requires report.template for auditable report generation")
    steps = plan.get("steps", [])
    if not steps or any(step.get("type") not in SCRIPTS or not isinstance(step.get("id"), str) or not ID_RE.fullmatch(step["id"]) for step in steps):
        raise PipelineError("Steps need safe unique IDs and types clean/statistics/visualization")
    ids = [step["id"] for step in steps]
    if len(ids) != len(set(ids)):
        raise PipelineError("Step IDs must be unique")
    if {"00_import", "pipeline"}.intersection(ids):
        raise PipelineError("Step IDs '00_import' and 'pipeline' are reserved")
    positions = {step_id: index for index, step_id in enumerate(ids)}
    for step in steps:
        dependencies = step.get("depends_on", [])
        if any(dependency not in positions or positions[dependency] >= positions[step["id"]] for dependency in dependencies):
            raise PipelineError(f"Dependencies must be known, acyclic and declared before {step['id']}: {dependencies}")
        if "source_from" in step:
            upstream_id = step["source_from"].get("step")
            if upstream_id not in positions or positions[upstream_id] >= positions[step["id"]] or upstream_id not in dependencies:
                raise PipelineError(f"source_from.step must be a completed direct dependency declared before {step['id']}")
    report_dependencies = plan.get("report", {}).get("depends_on", ids)
    if any(dependency not in positions for dependency in report_dependencies):
        raise PipelineError(f"Unknown report dependency: {report_dependencies}")
    if force and resume:
        raise PipelineError("Choose either --force or --resume, not both")
    protected_inputs = [plan_path, resolve_path(plan_path.parent, plan["source"]["path"])]
    protected_inputs += [resolve_path(plan_path.parent, step["rules"]) for step in steps]
    protected_inputs.append(resolve_path(plan_path.parent, plan["report"]["template"]))
    if any(path.resolve().is_relative_to(output.resolve()) for path in protected_inputs):
        raise PipelineError("Plan, source, original rules and report template must be outside output_dir")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()) and not force and not resume:
        raise PipelineError("Output directory must be fresh; use --resume for checkpoints or --force for a full rerun")
    (output / "raw_plan.json").write_bytes(plan_bytes)
    imported = import_source(plan, plan_path.parent, output, force or resume)
    stage_records = []
    failed_ids = set()
    for step in steps:
        dependencies = step.get("depends_on", [])
        if any(dependency not in ids for dependency in dependencies):
            raise PipelineError(f"Unknown dependency in {step['id']}: {dependencies}")
        blocked = failed_ids.intersection(dependencies)
        if blocked:
            record = {"id": step["id"], "type": step["type"], "status": "skipped",
                      "reason": f"Blocked by failed dependencies: {sorted(blocked)}"}
        else:
            try:
                record = run_stage(step, plan_path.parent, output, imported, plan["case_id"], resume)
            except Exception as exc:
                record = {"id": step["id"], "type": step["type"], "status": "failed",
                          "error": f"{type(exc).__name__}: {exc}"}
        stage_records.append(record)
        if record["status"] not in SUCCESS:
            failed_ids.add(step["id"])

    successful = [record for record in stage_records if record["status"] in SUCCESS]
    if not successful:
        status = "failed"
    elif failed_ids:
        status = "partial"
    elif any(record["status"] == "completed_with_review_items" for record in stage_records):
        status = "completed_with_review_items"
    else:
        status = "completed"

    context = build_context(output, steps)
    context["pipeline"] = {"case_id": plan["case_id"], "status": status}
    report_record = {"status": "skipped", "reason": "No report template was declared"}
    if plan.get("report", {}).get("template"):
        dependencies = plan["report"].get("depends_on", ids)
        if failed_ids.intersection(dependencies) or not successful:
            report_record = {"status": "skipped", "reason": f"Report dependencies not completed: {sorted(failed_ids.intersection(dependencies))}"}
            clear_report_outputs(output)
        else:
            try:
                binding, report_candidate, binding_candidate, template_candidate = render_report(resolve_path(plan_path.parent, plan["report"]["template"]), context, output)
                missing_assets = markdown_assets(output, report_candidate)
                if missing_assets:
                    raise PipelineError(f"Report links missing assets: {missing_assets}")
                os.replace(report_candidate, output / "report.md")
                os.replace(binding_candidate, output / "report_bindings.json")
                os.replace(template_candidate, output / "report_template.md")
                report_record = {"status": "completed", "report": "report.md", "bindings": "report_bindings.json",
                                 "binding_count": len(binding["bindings"])}
            except (PipelineError, OSError, UnicodeError) as exc:
                clear_report_outputs(output)
                report_record = {"status": "failed", "error": str(exc)}
                status = "partial" if successful else "failed"
    if report_record["status"] == "failed":
        failed_ids.add("report")
    if report_record["status"] == "completed":
        if (output / "report_failure.json").is_file():
            (output / "report_failure.json").unlink()
    else:
        write_json(output / "report_failure.json", report_record)

    uncertainty = list(plan.get("uncertainty", []))
    uncertainty += [f"{record['id']}: {record.get('error') or record.get('reason') or record['status']}" for record in stage_records if record["status"] not in SUCCESS]
    if report_record["status"] != "completed":
        uncertainty.append(f"report: {report_record.get('error') or report_record.get('reason')}")
    results = {"case_id": plan["case_id"], "status": status,
               "source": {"sha256": imported["source_sha256"], "path": imported["source_path"], "format": imported["source_format"]},
               "import": imported, "stages": stage_records, "report": report_record,
               "uncertainty": uncertainty,
               "changes": [{"stage": "import", "imported_csv_sha256": imported["imported_csv_sha256"]},
                           *[{"stage": record["id"], "status": record["status"], "source_sha256": record.get("source_sha256"),
                              "resolved_rules_sha256": record.get("resolved_rules_sha256"), "resumed": record.get("resumed", False)} for record in stage_records]]}
    write_json(output / "pipeline_results.json", results)
    checks = {"stage_internal_checks_passed": all(load_json(output / "steps" / record["id"] / "validation.json").get("all_checks_passed") is True
                                                   for record in successful),
              "successful_source_hashes_match_checkpoint": all(sha256_file(output / record["source_artifact_relative"]) == record["source_sha256"] for record in successful),
              "report_consistent": report_record["status"] != "completed" or ((output / "report.md").is_file() and (output / "report_bindings.json").is_file()),
              "status_consistent": (not successful and status == "failed") or (successful and (failed_ids or report_record["status"] == "skipped" and plan.get("report", {}).get("template")) and status == "partial") or (successful and not failed_ids and status in {"completed", "completed_with_review_items", "partial"})}
    validation = {"all_checks_passed": all(checks.values()), "checks": checks,
                  "counts": {"stages": len(stage_records), "successful_stages": len(successful),
                             "failed_or_skipped_stages": len(stage_records) - len(successful),
                             "report_bindings": report_record.get("binding_count", 0)}}
    write_json(output / "validation.json", validation)
    if not validation["all_checks_passed"]:
        raise PipelineError(f"Pipeline internal validation failed: {validation}")
    generated = [output / name for name in ("pipeline_results.json", "validation.json", "report.md", "report_bindings.json", "report_failure.json", "raw_plan.json", "report_template.md") if (output / name).is_file()]
    generated += [path for path in (output / "steps").rglob("*") if path.is_file()]
    generated += [path for path in (output / "_resolved_rules").glob("*.json")]
    manifest = {"tool": "run_analysis_pipeline.py", "version": VERSION, "run_utc": datetime.now(timezone.utc).isoformat(),
                "python": sys.version.split()[0], "plan_sha256": sha256_bytes(plan_bytes),
                "source_sha256": imported["source_sha256"], "raw_plan_snapshot": "raw_plan.json",
                "script_sha256": {name: sha256_file(Path(__file__).parent / filename) for name, filename in {**SCRIPTS, "pipeline": "run_analysis_pipeline.py"}.items()},
                "artifacts": {str(path.relative_to(output)): sha256_file(path) for path in generated},
                "randomness": "none"}
    write_json(output / "run_manifest.json", manifest)
    if (output / "pipeline_failure.json").is_file():
        (output / "pipeline_failure.json").unlink()
    print(json.dumps({"case_id": plan["case_id"], "status": status, "stages": len(stage_records),
                      "successful_stages": len(successful), "report": report_record["status"],
                      "all_checks_passed": True}, ensure_ascii=False))
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    try:
        status = run(args.plan.resolve(), args.output_dir.resolve(), args.force, args.resume)
        return 0 if status != "failed" else 1
    except (PipelineError, OSError, ValueError, TypeError, KeyError, sqlite3.Error, json.JSONDecodeError) as exc:
        output = args.output_dir.resolve()
        try:
            output.mkdir(parents=True, exist_ok=True)
            write_json(output / "pipeline_failure.json", {"status": "failed", "error": f"{type(exc).__name__}: {exc}"})
            clear_report_outputs(output)
            for name in ("pipeline_results.json", "run_manifest.json", "validation.json", "result_validation.json", "result.json", "report_failure.json"):
                path = output / name
                if path.is_file():
                    path.unlink()
        except OSError:
            pass
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
