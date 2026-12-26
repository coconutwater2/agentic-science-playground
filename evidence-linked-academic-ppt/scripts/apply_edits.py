#!/usr/bin/env python3
"""Apply evidence-checked run-level text edits without overwriting the parent deck."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

from pptx import Presentation

NUMBER_UNIT = re.compile(r"(?<![A-Za-z])(?P<number>[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(?P<unit>%|[^\W\d_][\w·/^⁻²³-]*)?")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def norm(text):
    return " ".join(str(text).split())


def check_numbers_units(text, quote, label):
    available = {(m.group("number"), (m.group("unit") or "").casefold()) for m in NUMBER_UNIT.finditer(quote)}
    for match in NUMBER_UNIT.finditer(text):
        pair = (match.group("number"), (match.group("unit") or "").casefold())
        require(pair in available, f"Number/unit absent from evidence: {label}: {match.group(0).strip()}")


def copy_file(source_root, target_root, relative):
    source = (source_root / relative).resolve()
    require(source.is_relative_to(source_root.resolve()) and source.is_file(), f"Missing version input: {relative}")
    target = target_root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def master_fingerprint(prs):
    master_parts = sorted((part.partname, part.blob) for part in prs.part.package.iter_parts() if "/slideMasters/" in str(part.partname) or "/slideLayouts/" in str(part.partname) or "/theme/" in str(part.partname))
    return hashlib.sha256(b"".join(str(name).encode() + b"\0" + blob for name, blob in master_parts)).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous-root", required=True, type=Path)
    parser.add_argument("--edit-plan", required=True, type=Path)
    parser.add_argument("--new-root", required=True, type=Path)
    args = parser.parse_args()
    try:
        previous = args.previous_root.resolve()
        current = args.new_root.resolve()
        require(previous.is_dir() and current != previous and previous not in current.parents, "Use a separate non-nested new version root")
        require(not current.exists(), "New version root already exists; refusing to overwrite")
        edit_path = args.edit_plan.resolve()
        edit = json.loads(edit_path.read_text(encoding="utf-8"))
        plan = json.loads((previous / "deck_plan.json").read_text(encoding="utf-8"))
        manifest = json.loads((previous / "deck_manifest.json").read_text(encoding="utf-8"))
        result = json.loads((previous / "result.json").read_text(encoding="utf-8"))
        case = json.loads((previous / "case.json").read_text(encoding="utf-8"))
        require(edit["case_id"] == case["case_id"] == plan["case_id"], "Edit case_id mismatch")
        previous_deck = previous / manifest["presentation"]
        require(sha(previous_deck) == edit["previous_deck_sha256"] == manifest["presentation_sha256"], "Parent deck hash mismatch")
        current.mkdir(parents=True)
        for name in ("case.json", "evidence_text.json"):
            copy_file(previous, current, name)
        for source in plan["sources"].values():
            copy_file(previous, current, source["path"])
        copy_file(previous, current, plan["template"]["path"])
        for asset in manifest.get("assets", []):
            copy_file(previous, current, asset["path"])
        prs = Presentation(previous_deck)
        before_master = master_fingerprint(prs)
        slides = {slide["id"]: (index, slide) for index, slide in enumerate(plan["slides"])}
        operations = []
        for operation in edit["edits"]:
            require(operation.get("operation") == "replace_text", "Only explicit replace_text is supported")
            target = operation["target"]
            slide_id = target["slide_id"]
            require(slide_id in slides, f"Unknown slide_id: {slide_id}")
            slide_index, slide_plan = slides[slide_id]
            shape = next((shape for shape in prs.slides[slide_index].shapes if shape.name == target["shape_name"]), None)
            require(shape is not None and shape.has_text_frame, f"Target text shape missing: {slide_id}")
            paragraph = shape.text_frame.paragraphs[target["paragraph_index"]]
            run = paragraph.runs[target["run_index"]]
            require(run.text == operation["expected_text"], f"Expected text mismatch: {slide_id}")
            evidence_ids = operation.get("evidence_ids", [])
            evidence = {item["id"]: item for item in plan["evidence"]}
            require(evidence_ids and set(evidence_ids) <= set(evidence), f"Edit evidence missing: {slide_id}")
            quote = norm(" ".join(evidence[eid]["quote"] for eid in evidence_ids))
            check_numbers_units(operation["new_text"], quote, slide_id)
            for term in edit.get("preserve_terms", []):
                if term in operation["expected_text"]:
                    require(term in operation["new_text"], f"Protected term removed: {term}")
            formatting = run._r.rPr.xml if run._r.rPr is not None else ""
            run.text = operation["new_text"]
            require((run._r.rPr.xml if run._r.rPr is not None else "") == formatting, f"Run formatting changed: {slide_id}")
            field = target["field"]
            if field == "title":
                require(slide_plan["title"] == operation["expected_text"], "Plan title mismatch")
                slide_plan["title"] = operation["new_text"]
                if slide_plan["claim"] == operation["expected_text"]:
                    slide_plan["claim"] = operation["new_text"]
                slide_plan["evidence_ids"] = evidence_ids
            elif field == "bullet":
                bullet = slide_plan["bullets"][target["bullet_index"]]
                require(bullet["text"] == operation["expected_text"], "Plan bullet mismatch")
                bullet["text"] = operation["new_text"]
                bullet["evidence_ids"] = evidence_ids
                if operation.get("claim_type"):
                    bullet["claim_type"] = operation["claim_type"]
            else:
                raise ValueError(f"Unsupported target field: {field}")
            operations.append({"slide_id": slide_id, "shape_name": target["shape_name"], "shape_id": shape.shape_id,
                               "field": field, "before": operation["expected_text"], "after": operation["new_text"],
                               "evidence_ids": evidence_ids, "reason": operation["reason"]})
        require(operations, "No edits supplied")
        output_name = manifest.get("presentation", "deck.pptx")
        prs.save(current / output_name)
        require(master_fingerprint(Presentation(current / output_name)) == before_master, "Master/layout/theme changed")
        plan["status"] = "partial" if edit.get("status") == "partial" else plan.get("status", "completed")
        (current / "deck_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (current / "edit_plan.json").write_text(json.dumps(edit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest.update(presentation_sha256=sha(current / output_name), plan_sha256=sha(current / "deck_plan.json"))
        (current / "deck_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["changes"] = result.get("changes", []) + [{"step": "local_edit", "version": edit["new_version_id"], "detail": operation["reason"]} for operation in edit["edits"]]
        result["status"] = "completed_with_review_items"
        result["uncertainty"] = list(dict.fromkeys(result.get("uncertainty", []) + ["New version requires independent render and iteration diff review before delivery."]))
        (current / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        version = {"schema_version": "1.0", "case_id": edit["case_id"], "version_id": edit["new_version_id"],
                   "parent_version_id": edit["previous_version_id"], "parent_deck_sha256": sha(previous_deck),
                   "deck_sha256": sha(current / output_name), "edit_plan_sha256": sha(current / "edit_plan.json"),
                   "master_layout_theme_sha256": before_master, "operations": operations,
                   "created_at": datetime.now(timezone.utc).isoformat()}
        (current / "version_manifest.json").write_text(json.dumps(version, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        history = current.parent / "history.jsonl"
        with history.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "local_edit", "version_id": edit["new_version_id"], "parent_version_id": edit["previous_version_id"],
                                     "path": current.name, "deck_sha256": version["deck_sha256"], "created_at": version["created_at"]}, ensure_ascii=False) + "\n")
        print(json.dumps({"status": "completed", "version": edit["new_version_id"], "edits": len(operations), "deck": str(current / output_name)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
