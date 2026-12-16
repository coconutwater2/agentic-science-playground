#!/usr/bin/env python3
"""Independent evidence, editability, template, overflow and render audit for academic decks."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

fitz = None
Presentation = None
ImageFont = None
STATUSES = {"completed", "completed_with_review_items", "partial", "failed"}
NON_FILE = {"case_id", "status", "sources", "uncertainty", "changes", "evidence_map"}
NUMBER = re.compile(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?")
NUMBER_UNIT = re.compile(r"(?<![A-Za-z])(?P<number>[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(?P<unit>%|[^\W\d_][\w·/^⁻²³-]*)?")
NATURE = {"experiment": {"experiment"}, "related_work": {"related_work"}, "method": {"method"},
          "illustration": {"illustration"}, "limitation": {"limitation", "discussion"}, "general": None}
CLAIM_TYPES = set(NATURE)


class CheckError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CheckError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path):
    require(path.is_file(), f"Missing JSON: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), f"Expected JSON object: {path}")
    return value


def reference(root, value, label, must_exist=True):
    require(isinstance(value, str) and value.strip(), f"{label} must be relative file string")
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts, f"Unsafe {label}: {value}")
    resolved = (root / path).resolve()
    require(resolved.is_relative_to(root), f"Escaping {label}")
    if must_exist:
        require(resolved.is_file(), f"Missing {label}: {value}")
    return resolved


def norm(text):
    return " ".join(str(text).split())


def rect(shape):
    return shape.left, shape.top, shape.left + shape.width, shape.top + shape.height


def intersects(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def tokens(text):
    return re.findall(r"\s+|[A-Za-z0-9_]+(?:[.·/][A-Za-z0-9_]+)*|.", text, flags=re.S)


def wrapped_line_count(text, font, max_width):
    lines, current = 0, ""
    for token in tokens(text):
        if "\n" in token or "\r" in token:
            for part in re.split(r"[\r\n]+", token):
                if part:
                    candidate = current + part
                    if current and font.getlength(candidate) > max_width:
                        lines += 1
                        current = part
                    else:
                        current = candidate
                lines += 1
                current = ""
            continue
        candidate = current + token
        if current and font.getlength(candidate) > max_width:
            lines += 1
            current = token.lstrip()
        else:
            current = candidate
        if font.getlength(current) > max_width:
            fragment = ""
            for character in current:
                if fragment and font.getlength(fragment + character) > max_width:
                    lines += 1
                    fragment = character
                else:
                    fragment += character
            current = fragment
    return lines + (1 if current else 0)


def check_text_fit(shape, font_map):
    if not shape.has_text_frame or not shape.text.strip():
        return
    width = shape.width / 9525 - (shape.text_frame.margin_left + shape.text_frame.margin_right) / 9525
    height = shape.height / 9525 - (shape.text_frame.margin_top + shape.text_frame.margin_bottom) / 9525
    require(width > 0 and height > 0, f"Invalid text box dimensions: {shape.name}")
    used_height = 0
    for paragraph in shape.text_frame.paragraphs:
        if not paragraph.text:
            continue
        for run in paragraph.runs:
            require(run.font.name in font_map and run.font.size is not None, f"Unresolved font/size: {shape.name}")
            size_px = run.font.size.pt * 96 / 72
            font = ImageFont.truetype(font_map[run.font.name], max(1, round(size_px)))
            lines = wrapped_line_count(run.text, font, width)
            used_height += lines * size_px * 1.2
        if paragraph.space_after is not None:
            used_height += paragraph.space_after.pt * 96 / 72
    require(used_height <= height + 1, f"Estimated text overflow: {shape.name}: {used_height:.1f}>{height:.1f}px")


def check_number_units(text, quote, label):
    available = {(match.group("number"), (match.group("unit") or "").casefold()) for match in NUMBER_UNIT.finditer(quote)}
    for match in NUMBER_UNIT.finditer(text):
        pair = (match.group("number"), (match.group("unit") or "").casefold())
        require(pair in available, f"Number/unit absent from evidence: {label}: {match.group(0).strip()}")


def verify_ocr(page, artifact_text, case):
    native_text = page.get_text("text", sort=True)
    require(len(native_text.strip()) < 20, "OCR evidence is not allowed on a text-native PDF page")
    command = case.get("ocr_command")
    require(isinstance(command, list) and command and all(isinstance(part, str) for part in command), "OCR evidence requires case-provided reproducible ocr_command")
    with tempfile.TemporaryDirectory(prefix="ppt-ocr-audit-") as temporary:
        image_path = Path(temporary) / "page.png"
        page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False).save(image_path)
        command = [part.format(page_image=str(image_path), page=page.number + 1) for part in command]
        completed = subprocess.run(command, check=True, capture_output=True, text=True, timeout=120)
    require(norm(completed.stdout) == norm(artifact_text), "OCR artifact differs from independent case-tool output")


def check_render_binding(deck_path, pdf_path, preview_paths):
    from PIL import Image, ImageChops
    libreoffice = shutil.which("libreoffice")
    pdftoppm = shutil.which("pdftoppm")
    require(libreoffice and pdftoppm, "Independent render audit requires LibreOffice and pdftoppm")
    with tempfile.TemporaryDirectory(prefix="ppt-render-audit-") as temporary:
        temp = Path(temporary)
        profile = temp / "profile"
        subprocess.run([libreoffice, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--convert-to", "pdf", "--outdir", str(temp), str(deck_path)], check=True, capture_output=True, text=True, timeout=120)
        fresh_pdf_path = temp / (deck_path.stem + ".pdf")
        require(fresh_pdf_path.is_file(), "Independent LibreOffice render failed")
        delivered_document = fitz.open(pdf_path)
        fresh_document = fitz.open(fresh_pdf_path)
        require(len(delivered_document) == len(fresh_document), "Independent PDF page count mismatch")
        for index, (delivered_page, fresh_page) in enumerate(zip(delivered_document, fresh_document), start=1):
            delivered_pixmap = delivered_page.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
            fresh_pixmap = fresh_page.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False)
            require((delivered_pixmap.width, delivered_pixmap.height, delivered_pixmap.samples) ==
                    (fresh_pixmap.width, fresh_pixmap.height, fresh_pixmap.samples), f"PDF is not a render of delivered PPTX: page {index}")
        subprocess.run([pdftoppm, "-png", "-r", "120", str(pdf_path), str(temp / "slide")], check=True, capture_output=True, text=True, timeout=120)
        for index, preview_path in enumerate(preview_paths, start=1):
            fresh_preview = temp / f"slide-{index}.png"
            require(fresh_preview.is_file(), f"Independent preview missing: page {index}")
            with Image.open(preview_path) as delivered_image, Image.open(fresh_preview) as fresh_image:
                delivered_image.load()
                fresh_image.load()
                require(delivered_image.size == fresh_image.size, f"Preview dimensions mismatch: page {index}")
                difference = ImageChops.difference(delivered_image.convert("RGB"), fresh_image.convert("RGB"))
                require(difference.getbbox() is None, f"Preview is not a render of delivered PDF: page {index}")


def validate(output):
    output = output.resolve()
    result = load_json(output / "result.json")
    case = load_json(output / "case.json")
    require(result.get("case_id") == case.get("case_id"), "case_id mismatch")
    require(result.get("status") in STATUSES, "Invalid result status")
    if result["status"] == "failed":
        require(all(isinstance(result.get(key), list) for key in ("sources", "uncertainty", "changes")), "Failed result requires sources/uncertainty/changes arrays")
        require(result["uncertainty"] and result["changes"], "Failed result requires explicit uncertainty and changes")
        audit_path = reference(output, result.get("evidence_map", "evidence_audit.json"), "evidence audit", False)
        audit_path.write_text(json.dumps({"case_id": result["case_id"], "status": "failed", "all_checks_passed": True,
                                          "checks": {"honest_failure_contract": True}, "uncertainty": result["uncertainty"]}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"case_id": result["case_id"], "status": "failed", "all_checks_passed": True}
    fields = case.get("output_contract", {}).get("required") or list(case.get("output_contract", {}).get("properties", {}))
    properties = case.get("output_contract", {}).get("properties", {})
    artifact_fields = {"deck_plan", "evidence_text", "deck_manifest", "render_manifest", "presentation", "pdf", "previews"}
    resolved = {}
    type_checks = {"string": str, "array": list, "object": dict, "boolean": bool, "number": (int, float), "integer": int}
    for field in fields:
        require(field in result, f"Missing output_contract field: {field}")
        value = result[field]
        prop = properties.get(field, {})
        declared_type = prop.get("type")
        if declared_type:
            require(declared_type in type_checks and isinstance(value, type_checks[declared_type]), f"Contract type mismatch: {field}")
            if declared_type == "number":
                require(not isinstance(value, bool) and math.isfinite(value), f"Contract number invalid: {field}")
            if declared_type == "integer":
                require(not isinstance(value, bool), f"Contract integer invalid: {field}")
        is_artifact = field in artifact_fields or prop.get("format") in {"path", "file-path", "artifact-path"} or prop.get("x-file") is True
        if not is_artifact or field in NON_FILE:
            continue
        if isinstance(value, list):
            require(all(isinstance(item, str) for item in value), f"{field} must be file array")
            resolved[field] = [reference(output, item, field) for item in value]
        else:
            require(isinstance(value, str), f"Artifact field must be path string: {field}")
            resolved[field] = reference(output, value, field)
    for key in ("deck_plan", "evidence_text", "deck_manifest", "render_manifest", "presentation", "pdf"):
        if key not in resolved:
            resolved[key] = reference(output, result.get(key), key)
    if "previews" not in resolved:
        require(isinstance(result.get("previews"), list), "previews must be array")
        resolved["previews"] = [reference(output, value, "previews") for value in result["previews"]]
    audit_path = reference(output, result.get("evidence_map", "evidence_audit.json"), "evidence audit", False)
    require(all(isinstance(result.get(key), list) for key in ("sources", "uncertainty", "changes")), "sources/uncertainty/changes must be arrays")
    if result["status"] in {"completed_with_review_items", "partial"}:
        require(result["uncertainty"], "Review/partial status requires uncertainty")
    plan = load_json(resolved["deck_plan"])
    extracted = load_json(resolved["evidence_text"])
    manifest = load_json(resolved["deck_manifest"])
    render = load_json(resolved["render_manifest"])
    for config in (plan, manifest, render):
        require(config.get("case_id") == result["case_id"], "Config case_id mismatch")
    require(manifest.get("plan_sha256") == sha(resolved["deck_plan"]), "Manifest plan hash mismatch")
    require(manifest.get("presentation") == result["presentation"] and manifest.get("presentation_sha256") == sha(resolved["presentation"]), "Presentation manifest mismatch")
    require(render.get("deck_sha256") == sha(resolved["presentation"]) and render.get("pdf_sha256") == sha(resolved["pdf"]), "Render deck/PDF hash mismatch")
    require(manifest.get("template", {}).get("sha256") == plan["template"]["sha256"], "Template manifest mismatch")
    template = reference(output, plan["template"]["path"], "template")
    require(sha(template) == plan["template"]["sha256"], "Actual template hash mismatch")
    sources = plan["sources"]
    source_paths = {}
    source_documents = {}
    for source_id, source in sources.items():
        path = reference(output, source["path"], "source")
        require(sha(path) == source["sha256"] and path.suffix.lower() == ".pdf", f"Source hash/type mismatch: {source['path']}")
        source_paths[source_id] = path
        source_documents[source_id] = fitz.open(path)
    paper_source = sources.get("paper")
    require(paper_source and extracted.get("source_sha256") == paper_source["sha256"], "Evidence text is not from current paper")
    stored_pages = {page["page"]: page for page in extracted["pages"]}
    for number, record in stored_pages.items():
        fresh = source_documents["paper"][number - 1].get_text("text", sort=True)
        if record.get("status") == "ocr":
            ocr = record.get("ocr", {})
            artifact = reference(output, ocr.get("artifact"), "OCR artifact")
            require(ocr.get("tool") and ocr.get("sha256") == sha(artifact), f"OCR provenance/hash missing: page {number}")
            require(norm(record.get("text", "")) == norm(artifact.read_text(encoding="utf-8")), f"OCR text/artifact mismatch: page {number}")
            verify_ocr(source_documents["paper"][number - 1], record["text"], case)
        else:
            require(norm(record.get("text", "")) == norm(fresh), f"Stored extraction differs from actual PDF: page {number}")
    evidence = {}
    for item in plan["evidence"]:
        eid = item.get("id")
        require(isinstance(eid, str) and eid and eid not in evidence, "Evidence ID missing/duplicated")
        source_id = item.get("source")
        require(source_id in source_documents, f"Invalid evidence source: {eid}")
        document = source_documents[source_id]
        require(isinstance(item.get("page"), int) and 1 <= item["page"] <= len(document), f"Invalid evidence page: {eid}")
        if item.get("ocr"):
            ocr = item["ocr"]
            artifact = reference(output, ocr.get("artifact"), "evidence OCR artifact")
            require(ocr.get("tool") and ocr.get("sha256") == sha(artifact), f"Evidence OCR provenance/hash missing: {eid}")
            actual_text = artifact.read_text(encoding="utf-8")
            verify_ocr(document[item["page"] - 1], actual_text, case)
        elif source_id == "paper" and stored_pages.get(item["page"], {}).get("status") == "ocr":
            actual_text = stored_pages[item["page"]]["text"]
        else:
            actual_text = document[item["page"] - 1].get_text("text", sort=True)
        require(item.get("nature") in {"experiment", "related_work", "method", "illustration", "limitation", "discussion"}, f"Invalid evidence nature: {eid}")
        require(norm(item.get("quote", "")) and norm(item["quote"]) in norm(actual_text), f"Evidence quote/page mismatch: {eid}")
        require(item.get("locator"), f"Evidence locator missing: {eid}")
        evidence[eid] = item
    slides = plan.get("slides", [])
    require(slides and len(slides) <= int(plan["slide_limit"]), "Slide limit exceeded")
    require(len(slides) <= int(case.get("slide_limit", plan["slide_limit"])), "Case slide limit exceeded")
    if case.get("slide_count") is not None:
        require(len(slides) == int(case["slide_count"]), "Exact case slide count mismatch")
    required_kinds = case.get("required_slide_kinds", ["problem", "method", "result", "limitation", "conclusion"])
    require(set(required_kinds) <= {slide.get("kind") for slide in slides}, "Required mainline slide kinds missing")
    audit_slides = []
    for slide in slides:
        require(slide.get("claim") and slide.get("evidence_ids") and slide.get("claim_type"), f"Slide claim/evidence/claim_type missing: {slide.get('id')}")
        ids = slide["evidence_ids"]
        require(set(ids) <= set(evidence), f"Unknown slide evidence: {slide['id']}")
        claim_type = slide.get("claim_type", "general")
        require(claim_type in CLAIM_TYPES, f"Unknown claim_type: {slide['id']}")
        allowed = NATURE[claim_type]
        if allowed is not None:
            require({evidence[eid]["nature"] for eid in ids} <= allowed, f"Claim/evidence nature mismatch: {slide['id']}")
        combined_quote = norm(" ".join(evidence[eid]["quote"] for eid in ids))
        check_number_units(slide["title"], combined_quote, slide["id"] + " title")
        check_number_units(slide["claim"], combined_quote, slide["id"] + " claim")
        for bullet in slide.get("bullets", []):
            bullet_ids = bullet.get("evidence_ids", [])
            require(bullet_ids and set(bullet_ids) <= set(evidence) and bullet.get("claim_type"), f"Bullet evidence/claim_type missing: {slide['id']}")
            bullet_type = bullet.get("claim_type", "general")
            require(bullet_type in CLAIM_TYPES, f"Unknown bullet claim_type: {slide['id']}")
            bullet_allowed = NATURE[bullet_type]
            if bullet_allowed is not None:
                require({evidence[eid]["nature"] for eid in bullet_ids} <= bullet_allowed, f"Bullet/evidence nature mismatch: {slide['id']}")
            bullet_quote = norm(" ".join(evidence[eid]["quote"] for eid in bullet_ids))
            check_number_units(bullet["text"], bullet_quote, slide["id"] + " bullet")
        notes = slide.get("notes", {})
        require(notes.get("transition") and notes.get("emphasis"), f"Speaker notes incomplete: {slide['id']}")
        require(set(notes.get("backup_evidence_ids", [])) <= set(evidence), f"Unknown backup evidence: {slide['id']}")
        page_words = norm(slide["title"] + " " + " ".join(bullet["text"] for bullet in slide.get("bullets", [])))
        note_words = norm(notes["transition"] + " " + notes["emphasis"])
        require(note_words != page_words and note_words not in page_words, f"Notes merely repeat slide: {slide['id']}")
        if slide.get("visual"):
            visual = slide["visual"]
            item = evidence.get(visual.get("evidence_id"))
            require(item and visual.get("page") == item["page"], f"Visual evidence/page mismatch: {slide['id']}")
            require(item.get("reference") and item["reference"] in item["quote"], f"Visual reference/caption mismatch: {slide['id']}")
            page = source_documents[item["source"]][item["page"] - 1]
            crop = fitz.Rect(visual["rect"])
            require(page.rect.contains(crop), f"Visual crop outside source page: {slide['id']}")
            require(any(crop.intersects(found) for found in page.search_for(item["reference"])), f"Figure reference not inside crop: {slide['id']}")
            if slide.get("claim_type") == "experiment":
                require(item["nature"] == "experiment", f"Illustration cannot support experimental result: {slide['id']}")
        audit_slides.append({"slide_id": slide["id"], "claim": slide["claim"], "evidence_ids": ids,
                             "source_locations": [{"evidence_id": eid, "page": evidence[eid]["page"], "locator": evidence[eid]["locator"]} for eid in ids]})
    with zipfile.ZipFile(resolved["presentation"]) as archive:
        require(archive.testzip() is None, "Corrupt PPTX zip")
    prs = Presentation(resolved["presentation"])
    require(len(prs.slides) == len(slides), "Actual/planned slide count mismatch")
    font_map = plan["fonts"]
    for index, (actual, planned) in enumerate(zip(prs.slides, slides), start=1):
        require(actual.slide_layout.name == planned["layout"], f"Template layout mismatch: slide {index}")
        title = actual.shapes.title
        require(title is not None and title.text == planned["title"], f"Title text mismatch: slide {index}")
        body = next((shape for shape in actual.shapes if shape.name == "BODY"), None)
        require(body is not None, f"Editable body missing: slide {index}")
        actual_bullets = [paragraph.text for paragraph in body.text_frame.paragraphs if paragraph.text]
        require(actual_bullets == [bullet["text"] for bullet in planned.get("bullets", [])], f"Editable bullets mismatch: slide {index}")
        footer = next((shape for shape in actual.shapes if shape.name == "EVIDENCE_FOOTER"), None)
        require(footer is not None and all(eid in footer.text for eid in planned["evidence_ids"]), f"Evidence footer mismatch: slide {index}")
        notes = actual.notes_slide.notes_text_frame.text
        require(planned["notes"]["transition"] in notes and planned["notes"]["emphasis"] in notes, f"Actual speaker notes mismatch: slide {index}")
        preserved_records = {item.get("name"): item for item in planned.get("preserved_text", [])}
        generated = [title, body, footer] + [shape for shape in actual.shapes if shape.name == "VISUAL"]
        for shape in actual.shapes:
            if shape in generated:
                continue
            if shape.has_table:
                shape_text = "\n".join(cell.text for row in shape.table.rows for cell in row.cells)
            elif shape.has_text_frame:
                shape_text = shape.text
            elif shape.has_chart:
                shape_text = preserved_records.get(shape.name, {}).get("text", "")
            else:
                continue
            if not shape_text.strip() and not shape.has_chart:
                continue
            record = preserved_records.get(shape.name)
            require(record and record.get("text") == shape_text and record.get("role") in {"evidence", "template_footer", "navigation"}, f"Unclassified preserved content: slide {index}: {shape.name}")
            if record["role"] == "evidence" or shape.has_table or shape.has_chart:
                preserved_ids = record.get("evidence_ids", [])
                require(preserved_ids and set(preserved_ids) <= set(evidence), f"Preserved content evidence missing: slide {index}: {shape.name}")
                preserved_quote = norm(" ".join(evidence[eid]["quote"] for eid in preserved_ids))
                check_number_units(shape_text, preserved_quote, slide["id"] + " preserved content")
        for shape in actual.shapes:
            x0, y0, x1, y1 = rect(shape)
            require(x0 >= 0 and y0 >= 0 and x1 <= prs.slide_width and y1 <= prs.slide_height, f"Shape outside slide: {shape.name}")
            check_text_fit(shape, font_map)
        generated_shapes = [shape for shape in actual.shapes if shape in generated]
        for i, shape in enumerate(generated_shapes):
            for other in generated_shapes[i + 1:]:
                require(not intersects(rect(shape), rect(other)), f"Content shapes overlap: slide {index}: {shape.name}/{other.name}")
        decorative = set(planned.get("preserved_decorative_shapes", []))
        for shape in generated_shapes:
            for other in actual.shapes:
                if other in generated or other.name in decorative:
                    continue
                if other.is_placeholder and not (other.has_text_frame and other.text.strip()) and not other.has_table and not other.has_chart:
                    continue
                require(not intersects(rect(shape), rect(other)), f"Generated/preserved content overlap: slide {index}: {shape.name}/{other.name}")
        if planned.get("visual"):
            picture = next((shape for shape in actual.shapes if shape.name == "VISUAL" and shape.shape_type == 13), None)
            require(picture is not None, f"Editable picture missing: slide {index}")
            asset_record = next((item for item in manifest.get("assets", []) if item.get("slide_id") == planned["id"]), None)
            require(asset_record, f"Visual asset manifest missing: slide {index}")
            asset_path = reference(output, asset_record.get("path"), "visual asset")
            require(sha(asset_path) == asset_record.get("sha256"), f"Visual asset hash mismatch: slide {index}")
            visual = planned["visual"]
            item = evidence[visual["evidence_id"]]
            page = source_documents[item["source"]][visual["page"] - 1]
            fresh_asset = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=fitz.Rect(visual["rect"]), alpha=False).tobytes("png")
            require(asset_path.read_bytes() == fresh_asset, f"Visual asset is not declared source crop: slide {index}")
            require(picture.image.blob == fresh_asset, f"Embedded picture differs from declared source crop: slide {index}")
            require(abs((picture.width / picture.height) - float(asset_record["aspect_ratio"])) <= 0.01 * float(asset_record["aspect_ratio"]), f"Visual aspect ratio distorted: slide {index}")
    pdf = fitz.open(resolved["pdf"])
    require(len(pdf) == len(slides) and render.get("page_count") == len(slides), "PDF page count mismatch")
    previews = resolved["previews"]
    require(len(previews) == len(slides), "PNG preview count mismatch")
    render_previews = render.get("previews", [])
    require(len(render_previews) == len(slides), "Render manifest preview count mismatch")
    for path, record in zip(previews, render_previews):
        require(path.is_file() and path.stat().st_size > 0 and record.get("path") == str(path.relative_to(output)) and record.get("sha256") == sha(path), "PNG preview/hash mismatch")
    check_render_binding(resolved["presentation"], resolved["pdf"], previews)
    if result["status"] == "partial":
        require(plan.get("status") == "partial", "Partial result requires partial plan status")
    report = {"case_id": result["case_id"], "status": result["status"], "slides": len(slides),
              "evidence_items": len(evidence), "pages_with_evidence": sorted({item["page"] for item in evidence.values()}),
              "slide_evidence": audit_slides, "template_sha256": plan["template"]["sha256"],
              "renderer": render.get("renderer"), "checks": {"mainline": True, "quotes": True, "numbers": True,
              "evidence_nature": True, "notes": True, "template": True, "editable": True, "fonts": True,
              "bounds": True, "text_fit": True, "visual_aspect_ratio": True, "pptx_zip": True, "pdf": True, "previews": True, "contract": True},
              "all_checks_passed": True}
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"case_id": result["case_id"], "slides": len(slides), "evidence_items": len(evidence), "all_checks_passed": True}


def main():
    global fitz, Presentation, ImageFont
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        import fitz as pymupdf
        from pptx import Presentation as presentation_class
        from PIL import ImageFont as pillow_font
        fitz, Presentation, ImageFont = pymupdf, presentation_class, pillow_font
        print(json.dumps(validate(args.output_dir), ensure_ascii=False))
        return 0
    except (ImportError, CheckError, OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, zipfile.BadZipFile, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        try:
            output = args.output_dir.resolve()
            audit = output / "evidence_audit.json"
            result_path = output / "result.json"
            if result_path.is_file():
                data = json.loads(result_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    candidate = data.get("evidence_map")
                    if isinstance(candidate, str) and not Path(candidate).is_absolute() and ".." not in Path(candidate).parts:
                        audit = reference(output, candidate, "evidence audit", False)
            audit.write_text(json.dumps({"all_checks_passed": False, "error": str(exc)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError):
            pass
        print(f"VALIDATION FAILED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
