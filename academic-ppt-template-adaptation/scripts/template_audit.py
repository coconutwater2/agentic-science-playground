#!/usr/bin/env python3
"""Audit real PPTX template lineage and whole-deck layout/font/image consistency."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
except ImportError:
    Presentation = None

EMU = 914400
PART_PATTERN = re.compile(r"^ppt/(slideMasters|slideLayouts)/.*\.xml(?:\.rels)?$")


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    return sha_bytes(Path(path).read_bytes())


def dump(obj, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def inches(value):
    return round(float(value or 0) / EMU, 4)


def bbox(shape):
    return [inches(shape.left), inches(shape.top), inches(shape.width), inches(shape.height)]


def require_pptx(path):
    if Presentation is None:
        raise RuntimeError("python-pptx is required")
    path = Path(path).resolve()
    if not path.is_file() or path.suffix.lower() != ".pptx":
        raise ValueError(f"Not a PPTX: {path}")
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError(f"Corrupt PPTX ZIP: {path}")
    return path


def template_parts(path):
    parts = {}
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        selected = {name for name in names if PART_PATTERN.match(name)}
        # Notes slides may legitimately add a separate notes-master theme.
        # Track only themes referenced by actual slide masters, not every theme/*.xml.
        for rels_name in names:
            if not re.fullmatch(r"ppt/slideMasters/_rels/[^/]+\.xml\.rels", rels_name):
                continue
            root = ET.fromstring(archive.read(rels_name))
            for relationship in root:
                if not str(relationship.attrib.get("Type", "")).endswith("/theme"):
                    continue
                target = relationship.attrib.get("Target", "")
                normalized = Path("ppt/slideMasters") / target
                theme_name = str(Path(normalized))
                # Normalize '..' without resolving a filesystem path.
                components = []
                for component in Path(normalized).parts:
                    if component == "..":
                        if components:
                            components.pop()
                    elif component not in ("", "."):
                        components.append(component)
                theme_name = "/".join(components)
                if theme_name in names:
                    selected.add(theme_name)
        for name in selected:
            parts[name] = sha_bytes(archive.read(name))
    if not parts:
        raise ValueError(f"No master/layout/theme parts found in {path}")
    combined = hashlib.sha256()
    for name, digest in sorted(parts.items()):
        combined.update(name.encode("utf-8") + b"\0" + digest.encode("ascii") + b"\0")
    return parts, combined.hexdigest()


def placeholder(shape):
    try:
        if shape.is_placeholder:
            return {"idx": shape.placeholder_format.idx, "type": str(shape.placeholder_format.type)}
    except Exception:
        pass
    return None


def is_title_shape(record):
    info = record.get("placeholder") or {}
    kind = str(info.get("type", ""))
    return kind.startswith("TITLE (") or kind.startswith("CENTER_TITLE (")


def run_records(shape):
    records = []
    try:
        if not shape.has_text_frame:
            return records
        for pi, paragraph in enumerate(shape.text_frame.paragraphs):
            for ri, run in enumerate(paragraph.runs):
                if not run.text:
                    continue
                color = None
                try:
                    if run.font.color.type is not None and run.font.color.rgb is not None:
                        color = str(run.font.color.rgb)
                except Exception:
                    pass
                records.append({
                    "paragraph": pi,
                    "run": ri,
                    "text": run.text,
                    "font": run.font.name,
                    "size_pt": round(run.font.size.pt, 2) if run.font.size else None,
                    "bold": run.font.bold,
                    "italic": run.font.italic,
                    "rgb": color,
                })
    except Exception:
        pass
    return records


def shape_record(shape):
    record = {
        "shape_id": shape.shape_id,
        "name": shape.name,
        "type": str(shape.shape_type),
        "bbox": bbox(shape),
        "placeholder": placeholder(shape),
        "runs": run_records(shape),
    }
    try:
        record["text"] = shape.text if shape.has_text_frame else ""
    except Exception:
        record["text"] = ""
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        try:
            record["image"] = {
                "sha256": sha_bytes(shape.image.blob),
                "filename": shape.image.filename,
                "size_px": list(shape.image.size),
                "crop": [shape.crop_left, shape.crop_top, shape.crop_right, shape.crop_bottom],
            }
        except Exception as exc:
            record["image_error"] = str(exc)
    try:
        if shape.has_table:
            record["table"] = [[cell.text for cell in row.cells] for row in shape.table.rows]
    except Exception:
        pass
    return record


def presentation_record(path, include_slides=True):
    prs = Presentation(str(path))
    parts, lineage = template_parts(path)
    layouts = []
    for index, layout in enumerate(prs.slide_layouts):
        layouts.append({
            "index": index,
            "name": layout.name,
            "partname": str(layout.part.partname),
            "placeholders": [
                {"name": shape.name, "bbox": bbox(shape), **(placeholder(shape) or {})}
                for shape in layout.placeholders
            ],
        })
    result = {
        "schema_version": "template-lineage/v1",
        "file": str(path),
        "sha256": sha_file(path),
        "slide_size_inches": [inches(prs.slide_width), inches(prs.slide_height)],
        "slide_count": len(prs.slides),
        "master_layout_theme_sha256": lineage,
        "template_part_sha256": parts,
        "layouts": layouts,
    }
    if include_slides:
        slides = []
        for index, slide in enumerate(prs.slides, 1):
            try:
                notes = slide.notes_slide.notes_text_frame.text
            except Exception:
                notes = ""
            slides.append({
                "slide": index,
                "layout_name": slide.slide_layout.name,
                "layout_partname": str(slide.slide_layout.part.partname),
                "title": slide.shapes.title.text if slide.shapes.title is not None else "",
                "title_bbox": bbox(slide.shapes.title) if slide.shapes.title is not None else None,
                "shapes": [shape_record(shape) for shape in slide.shapes],
                "notes": notes,
            })
        result["slides"] = slides
    return result


def installed_families():
    exe = shutil.which("fc-list")
    if not exe:
        return None
    proc = subprocess.run([exe, ":", "family"], text=True, capture_output=True, timeout=60, check=False)
    if proc.returncode != 0:
        return None
    families = set()
    for line in proc.stdout.splitlines():
        for family in line.split(","):
            family = family.strip().casefold()
            if family:
                families.add(family)
    return families


def visible_image_ratio(image):
    width, height = image["size_px"]
    left, top, right, bottom = image["crop"]
    visible_width = max(1e-9, 1 - left - right)
    visible_height = max(1e-9, 1 - top - bottom)
    return (width / height) * (visible_width / visible_height)


def fingerprint_command(args):
    record = presentation_record(require_pptx(args.file), include_slides=args.include_slides)
    dump(record, args.out)
    print(json.dumps({"status": "ok", "lineage": record["master_layout_theme_sha256"], "layouts": len(record["layouts"]), "out": str(args.out)}, ensure_ascii=False))


def audit_command(args):
    template_path = require_pptx(args.template)
    deck_path = require_pptx(args.deck)
    template = presentation_record(template_path, include_slides=False)
    deck = presentation_record(deck_path, include_slides=True)
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8")) if args.plan else {}
    errors, warnings = [], []
    if deck["slide_size_inches"] != template["slide_size_inches"]:
        errors.append(f"Slide size differs from target: {deck['slide_size_inches']} != {template['slide_size_inches']}")
    if deck["master_layout_theme_sha256"] != template["master_layout_theme_sha256"]:
        changed = []
        for name in sorted(set(template["template_part_sha256"]) | set(deck["template_part_sha256"])):
            before = template["template_part_sha256"].get(name)
            after = deck["template_part_sha256"].get(name)
            if before != after:
                changed.append({"part": name, "template_sha256": before, "deck_sha256": after})
        errors.append(f"Master/layout/theme lineage differs in {len(changed)} parts")
    else:
        changed = []
    target_layouts = {item["partname"]: item for item in template["layouts"]}
    target_layout_names = {item["name"] for item in template["layouts"]}
    planned_slides = plan.get("slides", [])
    if planned_slides and len(planned_slides) != deck["slide_count"]:
        errors.append("Plan/deck slide count mismatch")
    exact_count = args.slides if args.slides is not None else plan.get("slide_count")
    limit_count = plan.get("slide_limit")
    if exact_count is not None and deck["slide_count"] != int(exact_count):
        errors.append(f"Exact slide count mismatch: {deck['slide_count']} != {exact_count}")
    if limit_count is not None and deck["slide_count"] > int(limit_count):
        errors.append(f"Slide limit exceeded: {deck['slide_count']} > {limit_count}")
    families = installed_families()
    declared_fonts = plan.get("fonts", {})
    for name, font_path in declared_fonts.items():
        if not Path(font_path).is_file():
            errors.append(f"Declared font file missing: {name}: {font_path}")
    slide_records = []
    title_positions = defaultdict(list)
    for index, slide in enumerate(deck["slides"], 1):
        slide_errors, slide_warnings = [], []
        partname = slide["layout_partname"]
        if partname not in target_layouts and slide["layout_name"] not in target_layout_names:
            slide_errors.append(f"Layout not inherited from target: {slide['layout_name']} / {partname}")
        if index <= len(planned_slides):
            planned_layout = planned_slides[index - 1].get("layout")
            if isinstance(planned_layout, int) or (isinstance(planned_layout, str) and planned_layout.isdigit()):
                layout_index = int(planned_layout)
                if 0 <= layout_index < len(template["layouts"]):
                    planned_layout = template["layouts"][layout_index]["name"]
            if planned_layout is not None and str(planned_layout) != slide["layout_name"]:
                slide_errors.append(f"Layout differs from plan: {slide['layout_name']} != {planned_layout}")
        title = next((s for s in slide["shapes"] if is_title_shape(s)), None)
        if title is None and slide["title"]:
            slide_warnings.append("Title text is not in a title placeholder")
        if slide["title_bbox"]:
            title_positions[partname].append((index, slide["title_bbox"]))
        for shape in slide["shapes"]:
            x, y, w, h = shape["bbox"]
            if x < -0.001 or y < -0.001 or w <= 0 or h <= 0 or x + w > deck["slide_size_inches"][0] + 0.001 or y + h > deck["slide_size_inches"][1] + 0.001:
                slide_errors.append(f"Shape outside slide: {shape['name']}")
            for run in shape["runs"]:
                font, size = run["font"], run["size_pt"]
                if font is None or size is None:
                    slide_warnings.append(f"Unresolved run font/size: {shape['name']} paragraph {run['paragraph']} run {run['run']}")
                if font and declared_fonts and font not in declared_fonts:
                    slide_warnings.append(f"Font not declared in plan: {font}")
                if font and families is not None and font.casefold() not in families:
                    slide_errors.append(f"Font not installed: {font}")
                if size is not None:
                    if shape["name"] == "EVIDENCE_FOOTER":
                        if size < 8:
                            slide_warnings.append(f"Evidence footer below 8 pt: {size}")
                    elif is_title_shape(shape):
                        if size < 20:
                            slide_warnings.append(f"Title below 20 pt: {size}")
                    elif size < 12:
                        slide_warnings.append(f"Body/text below 12 pt: {shape['name']}: {size}")
            if "image" in shape:
                image = shape["image"]
                try:
                    expected_ratio = visible_image_ratio(image)
                    actual_ratio = w / h
                    if not math.isclose(expected_ratio, actual_ratio, rel_tol=args.image_tolerance):
                        slide_errors.append(f"Image aspect ratio distorted: {shape['name']}: native={expected_ratio:.4f}, shape={actual_ratio:.4f}")
                    left, top, right, bottom = image["crop"]
                    visible_px_w = image["size_px"][0] * max(0.0, 1 - left - right)
                    visible_px_h = image["size_px"][1] * max(0.0, 1 - top - bottom)
                    dpi = min(visible_px_w / max(w, 1e-6), visible_px_h / max(h, 1e-6))
                    if dpi < args.min_dpi:
                        slide_warnings.append(f"Effective image resolution below {args.min_dpi} dpi: {shape['name']}: {dpi:.1f}")
                except (ZeroDivisionError, TypeError, ValueError) as exc:
                    slide_errors.append(f"Invalid image geometry: {shape['name']}: {exc}")
        errors.extend(f"Slide {index}: {item}" for item in slide_errors)
        warnings.extend(f"Slide {index}: {item}" for item in slide_warnings)
        slide_records.append({
            "slide": index,
            "layout_name": slide["layout_name"],
            "layout_partname": partname,
            "target_layout_inherited": partname in target_layouts or slide["layout_name"] in target_layout_names,
            "title_bbox": slide["title_bbox"],
            "errors": slide_errors,
            "warnings": slide_warnings,
        })
    tolerance = args.title_tolerance
    for layout, entries in title_positions.items():
        if len(entries) < 2:
            continue
        reference = entries[0][1]
        for number, box in entries[1:]:
            delta = max(abs(a - b) for a, b in zip(reference, box))
            if delta > tolerance:
                warnings.append(f"Slides {entries[0][0]}/{number}: title geometry differs by {delta:.4f} in on shared layout {layout}")
    result = {
        "schema_version": "template-adaptation-audit/v1",
        "status": "error" if errors else ("pass_with_warnings" if warnings else "pass"),
        "template": str(template_path),
        "template_sha256": template["sha256"],
        "deck": str(deck_path),
        "deck_sha256": deck["sha256"],
        "target_lineage_sha256": template["master_layout_theme_sha256"],
        "deck_lineage_sha256": deck["master_layout_theme_sha256"],
        "lineage_preserved": not changed,
        "changed_template_parts": changed,
        "slide_count": deck["slide_count"],
        "slides": slide_records,
        "errors": errors,
        "warnings": warnings,
        "checks": {
            "slide_size": True,
            "master_layout_theme_parts": True,
            "actual_layout_use": True,
            "slide_bounds": True,
            "font_availability": families is not None,
            "font_hierarchy_warnings": True,
            "image_aspect_ratio": True,
            "batch_title_consistency": True,
            "visual_and_scientific_quality": "requires separate review",
        },
    }
    dump(result, args.out)
    print(json.dumps({"status": result["status"], "errors": len(errors), "warnings": len(warnings), "lineage_preserved": not changed, "out": str(args.out)}, ensure_ascii=False))
    if errors and args.strict:
        return 2
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("fingerprint")
    p.add_argument("--file", required=True)
    p.add_argument("--include-slides", action="store_true")
    p.add_argument("--out", required=True)
    p.set_defaults(func=fingerprint_command)
    p = sub.add_parser("audit")
    p.add_argument("--template", required=True)
    p.add_argument("--deck", required=True)
    p.add_argument("--plan")
    p.add_argument("--slides", type=int)
    p.add_argument("--image-tolerance", type=float, default=0.02)
    p.add_argument("--title-tolerance", type=float, default=0.03)
    p.add_argument("--min-dpi", type=float, default=120)
    p.add_argument("--strict", action="store_true")
    p.add_argument("--out", required=True)
    p.set_defaults(func=audit_command)
    args = parser.parse_args()
    try:
        return int(args.func(args) or 0)
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
