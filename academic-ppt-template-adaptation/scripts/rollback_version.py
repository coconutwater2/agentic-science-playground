#!/usr/bin/env python3
"""Create a new version by restoring an earlier validated deck without overwriting history."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import shutil
import sys
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-version", required=True, type=Path)
    parser.add_argument("--new-root", required=True, type=Path)
    parser.add_argument("--new-version-id", required=True)
    parser.add_argument("--reason", required=True)
    args = parser.parse_args()
    try:
        source = args.source_version.resolve()
        target = args.new_root.resolve()
        if not source.is_dir() or target.exists() or source == target or source in target.parents:
            raise ValueError("Rollback requires a source version and a separate non-nested new root")
        shutil.copytree(source, target)
        for name in ("version_manifest.json", "edit_plan.json"):
            path = target / name
            if path.is_file():
                path.unlink()
        copied_diff = target / "iteration_diff"
        if copied_diff.is_dir():
            shutil.rmtree(copied_diff)
        result_path = target / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8"))
        result.pop("version_manifest", None)
        result.pop("iteration_diff", None)
        result["changes"] = result.get("changes", []) + [{"step": "rollback", "version": args.new_version_id,
                                                          "rollback_of": source.name, "detail": args.reason}]
        result["status"] = "completed_with_review_items"
        result["uncertainty"] = list(dict.fromkeys(result.get("uncertainty", []) + ["Rollback restored the selected deck bytes; confirm this is the intended delivery version."]))
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest_path = target / "deck_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        deck = target / manifest["presentation"]
        record = {"schema_version": "1.0", "case_id": result["case_id"], "version_id": args.new_version_id,
                  "rollback_of": source.name, "deck_sha256": sha(deck), "source_deck_sha256": sha(source / manifest["presentation"]),
                  "reason": args.reason, "created_at": datetime.now(timezone.utc).isoformat()}
        if record["deck_sha256"] != record["source_deck_sha256"]:
            raise ValueError("Rollback deck bytes differ from selected source")
        (target / "version_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["version_manifest"] = "version_manifest.json"
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        history = target.parent / "history.jsonl"
        with history.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "rollback", "version_id": args.new_version_id, "rollback_of": source.name,
                                     "path": target.name, "deck_sha256": record["deck_sha256"], "created_at": record["created_at"]}, ensure_ascii=False) + "\n")
        print(json.dumps({"status": "completed", "version": args.new_version_id, "rollback_of": source.name,
                          "deck_sha256": record["deck_sha256"]}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
