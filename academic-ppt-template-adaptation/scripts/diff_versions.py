#!/usr/bin/env python3
"""Create independently checked text and per-slide pixel diffs for two deck versions."""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops
from pptx import Presentation


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def shape_signature(slide):
    return [(shape.shape_id, shape.name, int(shape.shape_type)) for shape in slide.shapes]


def text_map(slide):
    return {shape.name: [paragraph.text for paragraph in shape.text_frame.paragraphs] for shape in slide.shapes if shape.has_text_frame}


def preview_paths(root):
    result = json.loads((root / "result.json").read_text(encoding="utf-8"))
    return [root / path for path in result["previews"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous-root", required=True, type=Path)
    parser.add_argument("--current-root", required=True, type=Path)
    args = parser.parse_args()
    try:
        previous = args.previous_root.resolve()
        current = args.current_root.resolve()
        edit = json.loads((current / "edit_plan.json").read_text(encoding="utf-8"))
        version = json.loads((current / "version_manifest.json").read_text(encoding="utf-8"))
        previous_deck = previous / "deck.pptx"
        current_deck = current / "deck.pptx"
        require(sha(previous_deck) == version["parent_deck_sha256"], "Version parent hash mismatch")
        require(sha(current_deck) == version["deck_sha256"], "Version current hash mismatch")
        require(sha(current / "edit_plan.json") == version["edit_plan_sha256"], "Version edit-plan hash mismatch")
        previous_prs = Presentation(previous_deck)
        current_prs = Presentation(current_deck)
        require(len(previous_prs.slides) == len(current_prs.slides), "Slide count changed during local edit")
        slide_ids = [slide["id"] for slide in json.loads((current / "deck_plan.json").read_text(encoding="utf-8"))["slides"]]
        authorized = {(op["target"]["slide_id"], op["target"]["shape_name"], op["target"]["paragraph_index"]) for op in edit["edits"]}
        allowed_slides = {op["target"]["slide_id"] for op in edit["edits"]}
        text_changes = []
        unauthorized = []
        for index, slide_id in enumerate(slide_ids):
            old_slide, new_slide = previous_prs.slides[index], current_prs.slides[index]
            require(shape_signature(old_slide) == shape_signature(new_slide), f"Shape structure changed: {slide_id}")
            old_text, new_text = text_map(old_slide), text_map(new_slide)
            require(old_text.keys() == new_text.keys(), f"Text shape set changed: {slide_id}")
            for shape_name in old_text:
                old_paragraphs, new_paragraphs = old_text[shape_name], new_text[shape_name]
                require(len(old_paragraphs) == len(new_paragraphs), f"Paragraph count changed: {slide_id}/{shape_name}")
                for paragraph_index, (before, after) in enumerate(zip(old_paragraphs, new_paragraphs)):
                    if before != after:
                        record = {"slide_id": slide_id, "shape_name": shape_name, "paragraph_index": paragraph_index, "before": before, "after": after,
                                  "authorized": (slide_id, shape_name, paragraph_index) in authorized}
                        text_changes.append(record)
                        if not record["authorized"]:
                            unauthorized.append(record)
        old_previews, new_previews = preview_paths(previous), preview_paths(current)
        require(len(old_previews) == len(new_previews) == len(slide_ids), "Preview count mismatch")
        output = current / "iteration_diff"
        require(not output.exists(), "Iteration diff already exists; refusing to overwrite")
        output.mkdir()
        slide_records = []
        for index, (old_path, new_path) in enumerate(zip(old_previews, new_previews)):
            with Image.open(old_path) as old_image, Image.open(new_path) as new_image:
                old_image.load()
                new_image.load()
                require(old_image.size == new_image.size, f"Preview dimensions changed: slide {index + 1}")
                difference = ImageChops.difference(old_image.convert("RGB"), new_image.convert("RGB"))
                channels = difference.split()
                mask = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2]).point(lambda value: 255 if value else 0)
                bbox = mask.getbbox()
                changed_pixels = sum(mask.histogram()[1:]) // 255
                fraction = changed_pixels / (mask.width * mask.height)
                visualization = new_image.convert("L").convert("RGB")
                visualization.paste((220, 30, 30), mask=mask)
                diff_path = output / f"slide-{index + 1}.png"
                visualization.save(diff_path)
                changed = bbox is not None
                if changed and slide_ids[index] not in allowed_slides:
                    unauthorized.append({"slide_id": slide_ids[index], "type": "unauthorized_visual_change", "changed_fraction": fraction})
                slide_records.append({"slide_id": slide_ids[index], "pixel_changed": changed, "changed_pixels": changed_pixels,
                                      "changed_fraction": fraction, "bbox": list(bbox) if bbox else None,
                                      "diff_image": str(diff_path.relative_to(current)), "diff_sha256": sha(diff_path),
                                      "authorized": slide_ids[index] in allowed_slides})
        require(not unauthorized, f"Unauthorized iteration changes: {unauthorized}")
        changed_text_slides = sorted({record["slide_id"] for record in text_changes})
        require(changed_text_slides, "No actual text changes detected")
        manifest = {"schema_version": "1.0", "case_id": edit["case_id"], "previous_version_id": edit["previous_version_id"],
                    "current_version_id": edit["new_version_id"], "previous_deck_sha256": sha(previous_deck),
                    "current_deck_sha256": sha(current_deck), "edit_plan_sha256": sha(current / "edit_plan.json"),
                    "authorized_slide_ids": sorted(allowed_slides), "text_changes": text_changes,
                    "slides": slide_records, "unexpected_changes": unauthorized, "all_changes_authorized": True}
        manifest_path = output / "diff_manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        lines = ["# Iteration diff", "", f"- Parent: `{edit['previous_version_id']}` (`{sha(previous_deck)}`)",
                 f"- Current: `{edit['new_version_id']}` (`{sha(current_deck)}`)", f"- Authorized slides: {', '.join(sorted(allowed_slides))}", "",
                 "| Slide | Shape | Before | After |", "|---|---|---|---|"]
        for record in text_changes:
            before = record["before"].replace("|", "\\|")
            after = record["after"].replace("|", "\\|")
            lines.append(f"| {record['slide_id']} | {record['shape_name']} | {before} | {after} |")
        (output / "diff.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        result_path = current / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8"))
        result["version_manifest"] = "version_manifest.json"
        result["iteration_diff"] = "iteration_diff/diff_manifest.json"
        result["changes"] = result.get("changes", []) + [{"step": "iteration_diff", "detail": "Text and pixel diffs match authorized targets; no other slide changed."}]
        result["uncertainty"] = [item for item in result.get("uncertainty", []) if item != "New version requires independent render and iteration diff review before delivery."]
        result["status"] = "completed_with_review_items" if result.get("uncertainty") else "completed"
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "completed", "changed_text_slides": changed_text_slides,
                          "pixel_changed_slides": [r["slide_id"] for r in slide_records if r["pixel_changed"]],
                          "all_changes_authorized": True}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
