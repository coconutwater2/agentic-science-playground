#!/usr/bin/env python3
"""Build an editable evidence-linked deck on the actual supplied master/layouts."""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
from pathlib import Path

import fitz
from PIL import Image
from pptx import Presentation
from pptx.util import Inches, Pt


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def set_text(shape, text, font_name, size, name):
    shape.name = name
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap = True
    paragraph = frame.paragraphs[0]
    run = paragraph.add_run()
    run.text = text
    if font_name:
        run.font.name = font_name
    if size:
        run.font.size = Pt(size)
    return frame


def body_shape(slide, slide_plan):
    title = slide.shapes.title
    if slide_plan.get("body_placeholder_idx") is not None:
        shape = slide.placeholders[slide_plan["body_placeholder_idx"]]
        require(shape.has_text_frame and shape != title, "Configured body placeholder is not editable text")
        return shape
    candidates = [shape for shape in slide.placeholders if shape.has_text_frame and shape != title]
    require(len(candidates) == 1, "Set body_placeholder_idx when layout has zero/multiple non-title placeholders")
    return candidates[0]


def invalidate_audits(output):
    paths = [output / "evidence_audit.json"]
    try:
        result = json.loads((output / "result.json").read_text(encoding="utf-8"))
        candidate = result.get("evidence_map") if isinstance(result, dict) else None
        if isinstance(candidate, str) and not Path(candidate).is_absolute() and ".." not in Path(candidate).parts:
            path = (output / candidate).resolve()
            if path.is_relative_to(output) and path not in paths:
                paths.append(path)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"all_checks_passed": False, "error": "Deck rebuild in progress or failed"}, indent=2) + "\n", encoding="utf-8")


def remove_all_slides(prs):
    while len(prs.slides):
        slide_id = prs.slides._sldIdLst[0]
        prs.part.drop_rel(slide_id.rId)
        del prs.slides._sldIdLst[0]


def evidence_label(item):
    return f"{item['id']} ({item.get('locator', 'p. ' + str(item['page']))})"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        plan_path = args.plan.resolve()
        output = args.output_root.resolve()
        output.mkdir(parents=True, exist_ok=True)
        invalidate_audits(output)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        template = (output / plan["template"]["path"]).resolve()
        require(template.is_relative_to(output) and template.is_file() and sha(template) == plan["template"]["sha256"], "Template path/hash mismatch")
        prs = Presentation(template)
        mode = plan["template"].get("start_mode", "template")
        require(mode in {"template", "adapt_starting_deck"}, "Unknown template start_mode")
        if mode == "template":
            remove_all_slides(prs)
        else:
            require(len(prs.slides) == len(plan["slides"]), "Adapt mode requires the same existing/planned slide count")
        layouts = {layout.name: layout for layout in prs.slide_layouts}
        evidence = {item["id"]: item for item in plan["evidence"]}
        sources = plan["sources"]
        for source in sources.values():
            path = (output / source["path"]).resolve()
            require(path.is_relative_to(output) and path.is_file() and sha(path) == source["sha256"], f"Source/hash mismatch: {source['path']}")
        asset_records = []
        for index, slide_plan in enumerate(plan["slides"]):
            layout_name = slide_plan["layout"]
            require(layout_name in layouts, f"Missing template layout: {layout_name}")
            slide = prs.slides[index] if mode == "adapt_starting_deck" else prs.slides.add_slide(layouts[layout_name])
            require(slide.slide_layout.name == layout_name, f"Existing slide layout mismatch: {slide_plan['id']}")
            if mode == "adapt_starting_deck":
                for existing_shape in list(slide.shapes):
                    if existing_shape.name in {"VISUAL", "EVIDENCE_FOOTER"}:
                        existing_shape._element.getparent().remove(existing_shape._element)
            title = slide.shapes.title
            require(title is not None, f"Title placeholder missing: {layout_name}")
            set_text(title, slide_plan["title"], slide_plan.get("font", plan.get("default_font")), slide_plan.get("title_size"), "CLAIM_TITLE")
            body = body_shape(slide, slide_plan)
            if slide_plan.get("body_box_inches") is not None:
                body.left, body.top, body.width, body.height = [Inches(value) for value in slide_plan["body_box_inches"]]
            body.name = "BODY"
            frame = body.text_frame
            frame.clear()
            frame.word_wrap = True
            for bullet_index, bullet in enumerate(slide_plan.get("bullets", [])):
                paragraph = frame.paragraphs[0] if bullet_index == 0 else frame.add_paragraph()
                paragraph.level = bullet.get("level", 0)
                paragraph.space_after = Pt(slide_plan.get("bullet_spacing_pt", 10))
                run = paragraph.add_run()
                run.text = bullet["text"]
                run.font.name = bullet.get("font", slide_plan.get("font", plan.get("default_font"))) if bullet.get("font", slide_plan.get("font", plan.get("default_font"))) else None
                font_size = bullet.get("font_size", slide_plan.get("body_size"))
                if font_size:
                    run.font.size = Pt(font_size)
            if slide_plan.get("visual"):
                visual = slide_plan["visual"]
                item = evidence[visual["evidence_id"]]
                source = sources[item["source"]]
                require(source["path"].lower().endswith(".pdf"), "Figure crops require a PDF source")
                pdf = fitz.open(output / source["path"])
                page = pdf[visual["page"] - 1]
                rect = fitz.Rect(visual["rect"])
                require(page.rect.contains(rect), "Visual crop rectangle outside PDF page")
                asset = output / "assets" / f"{slide_plan['id']}_{item['id']}.png"
                asset.parent.mkdir(parents=True, exist_ok=True)
                page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=rect, alpha=False).save(asset)
                box_x, box_y, box_width, box_height = visual["box_inches"]
                with Image.open(asset) as image:
                    image_ratio = image.width / image.height
                box_ratio = box_width / box_height
                if image_ratio >= box_ratio:
                    picture_width, picture_height = box_width, box_width / image_ratio
                else:
                    picture_height, picture_width = box_height, box_height * image_ratio
                picture_x = box_x + (box_width - picture_width) / 2
                picture_y = box_y + (box_height - picture_height) / 2
                picture = slide.shapes.add_picture(str(asset), Inches(picture_x), Inches(picture_y), Inches(picture_width), Inches(picture_height))
                picture.name = "VISUAL"
                asset_records.append({"slide_id": slide_plan["id"], "evidence_id": item["id"], "path": str(asset.relative_to(output)), "sha256": sha(asset), "aspect_ratio": image_ratio})
            footer_box = slide_plan.get("footer_box_inches", [0.6, 7.08, 12.1, 0.25])
            footer = slide.shapes.add_textbox(*[Inches(value) for value in footer_box])
            footer_text = "Evidence: " + "; ".join(evidence_label(evidence[eid]) for eid in slide_plan["evidence_ids"])
            set_text(footer, footer_text, slide_plan.get("font", plan.get("default_font")), slide_plan.get("footer_size", 9), "EVIDENCE_FOOTER")
            notes = slide_plan["notes"]
            backup = [evidence_label(evidence[eid]) for eid in notes.get("backup_evidence_ids", [])]
            notes_text = f"Transition: {notes['transition']}\nEmphasis: {notes['emphasis']}\nBackup evidence: {'; '.join(backup) or 'None'}"
            slide.notes_slide.notes_text_frame.text = notes_text
        deck = output / plan.get("output", "deck.pptx")
        require(args.force or not deck.exists(), "Refusing to overwrite deck without --force")
        prs.core_properties.title = plan.get("presentation_title", plan["case_id"])
        prs.core_properties.subject = "Evidence-linked academic presentation"
        prs.save(deck)
        manifest = {"schema_version": "1.0", "case_id": plan["case_id"], "presentation": plan.get("output", "deck.pptx"),
                    "presentation_sha256": sha(deck), "plan_sha256": sha(plan_path),
                    "template": plan["template"], "sources": sources, "slide_count": len(prs.slides),
                    "slide_size_inches": [prs.slide_width / 914400, prs.slide_height / 914400],
                    "assets": asset_records, "fonts": plan["fonts"], "builder": "python-pptx 1.0.2"}
        (output / "deck_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "completed", "slides": len(prs.slides), "presentation": str(deck)}, ensure_ascii=False))
        return 0
    except (ImportError, OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
