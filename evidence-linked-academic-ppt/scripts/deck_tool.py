#!/usr/bin/env python3
"""Template-preserving PPTX inspection, generation, local editing, rendering and QA.

Requires python-pptx for PPTX operations. Rendering uses LibreOffice and either
PyMuPDF or pdftoppm. All slide coordinates in plans are inches [x, y, w, h].
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
    from pptx.oxml.xmlchemy import OxmlElement
    from pptx.util import Inches, Pt
except ImportError:
    Presentation = None
try:
    import fitz  # type: ignore
except ImportError:
    fitz = None
try:
    from PIL import Image
except ImportError:
    Image = None


def dump(obj, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def require_pptx(path):
    if Presentation is None:
        raise RuntimeError("python-pptx is required: python -m pip install python-pptx")
    p = Path(path).resolve()
    if not p.is_file() or p.suffix.lower() != ".pptx":
        raise ValueError(f"Not a PPTX file: {p}")
    return p


def emu_to_inches(value):
    return round(float(value or 0) / 914400, 4)


def bbox(shape):
    return [emu_to_inches(shape.left), emu_to_inches(shape.top), emu_to_inches(shape.width), emu_to_inches(shape.height)]


def safe_text(shape):
    try:
        return shape.text if shape.has_text_frame else ""
    except Exception:
        return ""


def notes_text(slide):
    try:
        tf = slide.notes_slide.notes_text_frame
        return tf.text if tf is not None else ""
    except Exception:
        return ""


def set_notes(slide, text):
    tf = slide.notes_slide.notes_text_frame
    if tf is None:
        raise RuntimeError("This presentation does not expose a notes text frame")
    tf.text = text or ""


def set_alt(shape, description):
    if not description:
        return
    try:
        nodes = shape._element.xpath(".//p:cNvPr")
        if nodes:
            nodes[0].set("descr", str(description))
    except Exception:
        pass


def alt_text(shape):
    try:
        nodes = shape._element.xpath(".//p:cNvPr")
        return nodes[0].get("descr", "") if nodes else ""
    except Exception:
        return ""


def placeholder_info(shape):
    try:
        if not shape.is_placeholder:
            return None
        pf = shape.placeholder_format
        return {"idx": pf.idx, "type": str(pf.type)}
    except Exception:
        return None


def image_hash(shape):
    try:
        if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
            return hashlib.sha256(shape.image.blob).hexdigest()
    except Exception:
        pass
    return None


def shape_info(shape, recursive=True):
    info = {
        "shape_id": shape.shape_id,
        "name": shape.name,
        "shape_type": str(shape.shape_type),
        "bbox": bbox(shape),
        "placeholder": placeholder_info(shape),
        "text": safe_text(shape),
        "alt_text": alt_text(shape),
        "image_sha256": image_hash(shape),
    }
    sizes = []
    fonts = []
    try:
        if shape.has_text_frame:
            for p in shape.text_frame.paragraphs:
                for run in p.runs:
                    if run.font.size:
                        sizes.append(round(run.font.size.pt, 2))
                    if run.font.name:
                        fonts.append(run.font.name)
    except Exception:
        pass
    info["font_sizes_pt"] = sorted(set(sizes))
    info["fonts"] = sorted(set(fonts))
    if recursive and shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        info["children"] = [shape_info(s) for s in shape.shapes]
    return info


def slide_info(slide, index):
    layout = slide.slide_layout
    return {
        "slide": index,
        "layout": layout.name,
        "shapes": [shape_info(s) for s in slide.shapes],
        "notes": notes_text(slide),
        "title": slide.shapes.title.text if slide.shapes.title is not None else "",
    }


def theme_info(path):
    result = {"theme_parts": [], "fonts": {}, "colors": {}}
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                if not re.fullmatch(r"ppt/theme/theme\d+\.xml", name):
                    continue
                result["theme_parts"].append(name)
                root = ET.fromstring(zf.read(name))
                for kind in ("majorFont", "minorFont"):
                    node = root.find(f".//a:{kind}", ns)
                    if node is not None:
                        latin = node.find("a:latin", ns)
                        ea = node.find("a:ea", ns)
                        result["fonts"][kind] = {
                            "latin": latin.attrib.get("typeface") if latin is not None else None,
                            "east_asian": ea.attrib.get("typeface") if ea is not None else None,
                        }
                scheme = root.find(".//a:clrScheme", ns)
                if scheme is not None:
                    for child in scheme:
                        color = next(iter(child), None)
                        if color is not None:
                            result["colors"][child.tag.split("}")[-1]] = color.attrib.get("val") or color.attrib.get("lastClr")
    except Exception as exc:
        result["error"] = str(exc)
    return result


def presentation_info(path):
    prs = Presentation(str(path))
    layouts = []
    for i, layout in enumerate(prs.slide_layouts):
        layouts.append({
            "index": i,
            "name": layout.name,
            "placeholders": [
                {"name": ph.name, "bbox": bbox(ph), **(placeholder_info(ph) or {})}
                for ph in layout.placeholders
            ],
        })
    return {
        "schema_version": "academic-deck-inspection/v1",
        "file": str(path),
        "sha256": sha256(path),
        "slide_width_inches": emu_to_inches(prs.slide_width),
        "slide_height_inches": emu_to_inches(prs.slide_height),
        "slide_count": len(prs.slides),
        "layouts": layouts,
        "slides": [slide_info(s, i) for i, s in enumerate(prs.slides, 1)],
        "theme": theme_info(path),
    }


def inspect_command(args):
    path = require_pptx(args.file)
    info = presentation_info(path)
    dump(info, args.out)
    print(json.dumps({"status": "ok", "slides": info["slide_count"], "layouts": len(info["layouts"]), "out": str(args.out)}, ensure_ascii=False))


def remove_all_slides(prs):
    for slide_id in list(prs.slides._sldIdLst):
        rel_id = slide_id.rId
        prs.slides._sldIdLst.remove(slide_id)
        prs.part.drop_rel(rel_id)


def choose_layout(prs, requested):
    if requested is None:
        for layout in prs.slide_layouts:
            if any(placeholder_info(ph) and placeholder_info(ph)["idx"] == 1 for ph in layout.placeholders):
                return layout
        return prs.slide_layouts[min(1, len(prs.slide_layouts) - 1)]
    if isinstance(requested, int) or str(requested).isdigit():
        index = int(requested)
        if index < 0 or index >= len(prs.slide_layouts):
            raise ValueError(f"Layout index {index} outside 0..{len(prs.slide_layouts)-1}")
        return prs.slide_layouts[index]
    matches = [l for l in prs.slide_layouts if l.name == requested]
    if not matches:
        matches = [l for l in prs.slide_layouts if str(requested).lower() in l.name.lower()]
    if not matches:
        raise ValueError(f"Layout not found: {requested}; available: {[l.name for l in prs.slide_layouts]}")
    return matches[0]


def get_placeholder(slide, idx):
    for ph in slide.placeholders:
        info = placeholder_info(ph)
        if info and info["idx"] == int(idx):
            return ph
    raise ValueError(f"Slide has no placeholder idx={idx}; available={[placeholder_info(p) for p in slide.placeholders]}")


def parse_bbox(value, prs=None):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError("bbox must be [x,y,w,h] inches")
    vals = [float(x) for x in value]
    if vals[2] <= 0 or vals[3] <= 0 or vals[0] < 0 or vals[1] < 0:
        raise ValueError(f"Invalid bbox: {value}")
    if prs is not None:
        width, height = emu_to_inches(prs.slide_width), emu_to_inches(prs.slide_height)
        if vals[0] + vals[2] > width + 0.01 or vals[1] + vals[3] > height + 0.01:
            raise ValueError(f"bbox {value} exceeds slide {width} x {height} inches")
    return vals


def box_values(value, prs=None):
    return [Inches(v) for v in parse_bbox(value, prs)]


def apply_run_style(run, size=None, family=None, bold=None, color=None):
    if size is not None:
        run.font.size = Pt(float(size))
    if family:
        run.font.name = family
    if bold is not None:
        run.font.bold = bool(bold)
    if color:
        value = str(color).lstrip("#")
        if not re.fullmatch(r"[0-9A-Fa-f]{6}", value):
            raise ValueError(f"Color must be RRGGBB: {color}")
        run.font.color.rgb = RGBColor.from_string(value.upper())


def set_bullet(paragraph, char="•"):
    ppr = paragraph._p.get_or_add_pPr()
    for child in list(ppr):
        if child.tag.endswith("}buNone") or child.tag.endswith("}buChar") or child.tag.endswith("}buAutoNum"):
            ppr.remove(child)
    bullet = OxmlElement("a:buChar")
    bullet.set("char", char)
    ppr.append(bullet)


def fill_text_frame(tf, content, style=None, bullet=False):
    style = style or {}
    if isinstance(content, str):
        items = [{"text": content}]
    else:
        items = [{"text": str(x)} if not isinstance(x, dict) else x for x in content]
    tf.clear()
    tf.word_wrap = True
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = str(item.get("text", ""))
        p.level = int(item.get("level", 0))
        if bullet or item.get("bullet"):
            set_bullet(p, item.get("bullet_char", "•" if p.level == 0 else "–"))
        if item.get("space_after", style.get("space_after")) is not None:
            p.space_after = Pt(float(item.get("space_after", style.get("space_after"))))
        for run in p.runs:
            apply_run_style(
                run,
                item.get("font_size", style.get("font_size")),
                item.get("font_family", style.get("font_family")),
                item.get("bold", style.get("bold")),
                item.get("color", style.get("color")),
            )


def add_text(slide, prs, element, default_style=None):
    style = dict(default_style or {})
    style.update(element.get("style") or {})
    if element.get("placeholder") is not None and not element.get("bbox"):
        shape = get_placeholder(slide, element["placeholder"])
    else:
        shape = slide.shapes.add_textbox(*box_values(element["bbox"], prs))
    content = element.get("paragraphs", element.get("items", element.get("text", "")))
    fill_text_frame(shape.text_frame, content, style, bullet=element.get("kind") == "bullets")
    if element.get("name"):
        shape.name = element["name"]
    set_alt(shape, element.get("source", ""))
    return shape


def image_size(path):
    if Image is None:
        raise RuntimeError("Pillow is required for image sizing")
    with Image.open(path) as im:
        return im.size


def add_image(slide, prs, element):
    path = Path(element["path"]).resolve()
    if not path.is_file():
        raise ValueError(f"Image not found: {path}")
    x, y, w, h = box_values(element["bbox"], prs)
    fit = element.get("fit", "contain")
    if fit == "stretch":
        pic = slide.shapes.add_picture(str(path), x, y, w, h)
    elif fit == "cover":
        iw, ih = image_size(path)
        image_ratio, box_ratio = iw / ih, float(w) / float(h)
        pic = slide.shapes.add_picture(str(path), x, y, w, h)
        if image_ratio > box_ratio:
            crop = (1 - box_ratio / image_ratio) / 2
            pic.crop_left = crop
            pic.crop_right = crop
        else:
            crop = (1 - image_ratio / box_ratio) / 2
            pic.crop_top = crop
            pic.crop_bottom = crop
    elif fit == "contain":
        iw, ih = image_size(path)
        image_ratio, box_ratio = iw / ih, float(w) / float(h)
        if image_ratio >= box_ratio:
            pw, ph = w, int(float(w) / image_ratio)
            px, py = x, y + int((h - ph) / 2)
        else:
            ph, pw = h, int(float(h) * image_ratio)
            py, px = y, x + int((w - pw) / 2)
        pic = slide.shapes.add_picture(str(path), px, py, pw, ph)
    else:
        raise ValueError(f"Unknown image fit: {fit}")
    if element.get("name"):
        pic.name = element["name"]
    source = element.get("source", "")
    set_alt(pic, source)
    if element.get("caption"):
        caption = {
            "kind": "text",
            "text": element["caption"],
            "bbox": [element["bbox"][0], element["bbox"][1] + element["bbox"][3] + 0.03, element["bbox"][2], element.get("caption_height", 0.28)],
            "style": {"font_size": element.get("caption_font_size", 10), **(element.get("caption_style") or {})},
            "source": source,
        }
        add_text(slide, prs, caption, {})
    return pic


def add_table(slide, prs, element, default_style=None):
    columns = element.get("columns") or []
    rows = element.get("rows") or []
    if not columns:
        raise ValueError("Table requires columns")
    shape = slide.shapes.add_table(len(rows) + 1, len(columns), *box_values(element["bbox"], prs))
    table = shape.table
    data = [columns] + rows
    style = {**(default_style or {}), **(element.get("style") or {})}
    for r, row in enumerate(data):
        for c, value in enumerate(row):
            cell = table.cell(r, c)
            cell.text = str(value)
            for p in cell.text_frame.paragraphs:
                for run in p.runs:
                    apply_run_style(run, style.get("font_size", 12), style.get("font_family"), r == 0, style.get("color"))
    if element.get("name"):
        shape.name = element["name"]
    set_alt(shape, element.get("source", ""))
    return shape


def evidence_notes(slide_spec):
    lines = []
    for ev in slide_spec.get("evidence", []):
        locator = ev.get("locator", "unspecified locator")
        source = ev.get("source_id", "unspecified source")
        quote = ev.get("quote", "")
        lines.append(f"Evidence: {source} — {locator}" + (f" — “{quote}”" if quote else ""))
    for item in slide_spec.get("uncertainty", []):
        lines.append(f"Uncertainty: {item}")
    return lines


def build_command(args):
    template = require_pptx(args.template)
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    prs = Presentation(str(template))
    if not plan.get("keep_template_slides", False):
        remove_all_slides(prs)
    style = plan.get("style") or {}
    evidence_doc = {
        "schema_version": "academic-deck-evidence/v1",
        "case_id": plan.get("case_id"),
        "deck": str(Path(args.out).resolve()),
        "template": str(template),
        "template_sha256": sha256(template),
        "slides": [],
    }
    for index, spec in enumerate(plan.get("slides", []), 1):
        layout = choose_layout(prs, spec.get("layout"))
        slide = prs.slides.add_slide(layout)
        title = spec.get("title", "")
        title_shape = slide.shapes.title
        if title_shape is not None:
            title_shape.text = title
            for p in title_shape.text_frame.paragraphs:
                for run in p.runs:
                    apply_run_style(run, spec.get("title_font_size", style.get("title_font_size")), style.get("font_family"), color=style.get("title_color"))
        elif title:
            title_box = spec.get("title_bbox", [0.5, 0.25, emu_to_inches(prs.slide_width) - 1.0, 0.6])
            add_text(slide, prs, {"kind": "text", "text": title, "bbox": title_box, "style": {"font_size": spec.get("title_font_size", style.get("title_font_size", 26)), "bold": True, "color": style.get("title_color")}}, style)
        elements = list(spec.get("elements", []))
        if spec.get("bullets") is not None:
            body = {"kind": "bullets", "items": spec["bullets"], "style": style.get("body_style", {})}
            if spec.get("body_placeholder") is not None:
                body["placeholder"] = spec["body_placeholder"]
            else:
                body["bbox"] = spec.get("body_bbox", [0.65, 1.35, emu_to_inches(prs.slide_width) - 1.3, emu_to_inches(prs.slide_height) - 2.0])
            elements.insert(0, body)
        for element in elements:
            kind = element.get("kind", "text")
            if kind in ("text", "bullets"):
                add_text(slide, prs, element, style.get("body_style") or style)
            elif kind == "image":
                add_image(slide, prs, element)
            elif kind == "table":
                add_table(slide, prs, element, style.get("body_style") or style)
            else:
                raise ValueError(f"Unsupported element kind: {kind}")
        note_parts = [spec.get("notes", "").strip(), *evidence_notes(spec)]
        set_notes(slide, "\n\n".join(x for x in note_parts if x))
        evidence_doc["slides"].append({
            "slide": index,
            "id": spec.get("id", f"S{index:02d}"),
            "role": spec.get("role"),
            "claim": spec.get("claim"),
            "title": title,
            "evidence": spec.get("evidence", []),
            "uncertainty": spec.get("uncertainty", []),
            "notes": spec.get("notes", ""),
        })
    prs.core_properties.title = plan.get("deck_title", plan.get("title", "Academic presentation"))
    prs.core_properties.subject = "Evidence-mapped academic presentation"
    prs.core_properties.comments = "Generated from an explicit page plan; see evidence map and change records."
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out)
    evidence_doc["deck_sha256"] = sha256(out)
    evidence_out = args.evidence_out or str(out.with_suffix(".evidence.json"))
    dump(evidence_doc, evidence_out)
    dump(plan, out.with_suffix(".plan.json"))
    print(json.dumps({"status": "ok", "deck": str(out), "slides": len(prs.slides), "evidence": evidence_out}, ensure_ascii=False))


def find_shape(slide, op):
    if op.get("shape_id") is not None:
        for shape in slide.shapes:
            if shape.shape_id == int(op["shape_id"]):
                return shape
    if op.get("shape_name"):
        for shape in slide.shapes:
            if shape.name == op["shape_name"]:
                return shape
    if op.get("placeholder") is not None:
        return get_placeholder(slide, op["placeholder"])
    if op.get("target") == "title" and slide.shapes.title is not None:
        return slide.shapes.title
    raise ValueError(f"Target shape not found on slide; use inspect to obtain shape_id/name/placeholder: {op}")


def target_slide(prs, op):
    number = int(op.get("slide", 0))
    if number < 1 or number > len(prs.slides):
        raise ValueError(f"Slide {number} outside 1..{len(prs.slides)}")
    return prs.slides[number - 1]


def delete_shape(shape):
    element = shape._element
    element.getparent().remove(element)


def replace_image(slide, prs, shape, op):
    old = {"bbox": bbox(shape), "name": shape.name, "alt_text": alt_text(shape)}
    old_element = shape._element
    parent = old_element.getparent()
    position = parent.index(old_element)
    parent.remove(old_element)
    pic = add_image(slide, prs, {"path": op["path"], "bbox": old["bbox"], "fit": op.get("fit", "contain"), "source": op.get("source", old["alt_text"]), "name": old["name"]})
    parent.remove(pic._element)
    parent.insert(position, pic._element)
    return pic


def edit_command(args):
    base = require_pptx(args.base)
    change_spec = json.loads(Path(args.operations).read_text(encoding="utf-8"))
    operations = change_spec.get("operations", change_spec if isinstance(change_spec, list) else [])
    before = presentation_info(base)
    prs = Presentation(str(base))
    applied = []
    for seq, op in enumerate(operations, 1):
        action = op.get("action")
        if action == "delete_slide":
            number = int(op["slide"])
            slide = target_slide(prs, op)
            # Locate the relationship through the matching slide part.
            for slide_id in list(prs.slides._sldIdLst):
                if prs.part.related_part(slide_id.rId) is slide.part:
                    prs.slides._sldIdLst.remove(slide_id)
                    prs.part.drop_rel(slide_id.rId)
                    break
        elif action == "move_slide":
            old_index = int(op["slide"]) - 1
            new_index = int(op["to"]) - 1
            ids = prs.slides._sldIdLst
            if old_index < 0 or old_index >= len(ids) or new_index < 0 or new_index >= len(ids):
                raise ValueError("move_slide index outside deck")
            item = ids[old_index]
            ids.remove(item)
            ids.insert(new_index, item)
        else:
            slide = target_slide(prs, op)
            if action in ("update_text", "update_title"):
                if action == "update_title":
                    op = {**op, "target": "title"}
                shape = find_shape(slide, op)
                content = op.get("paragraphs", op.get("items", op.get("text", "")))
                fill_text_frame(shape.text_frame, content, op.get("style") or {}, bullet=op.get("bullet", False))
            elif action == "set_notes":
                slide = target_slide(prs, op)
                set_notes(slide, op.get("text", ""))
            elif action == "add_text":
                add_text(slide, prs, {**op, "kind": op.get("kind", "text")})
            elif action == "add_image":
                add_image(slide, prs, op)
            elif action == "replace_image":
                replace_image(slide, prs, find_shape(slide, op), op)
            elif action == "delete_shape":
                delete_shape(find_shape(slide, op))
            elif action == "move_shape":
                shape = find_shape(slide, op)
                shape.left, shape.top, shape.width, shape.height = box_values(op["bbox"], prs)
            else:
                raise ValueError(f"Unsupported edit action: {action}")
        applied.append({"sequence": seq, **op})
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(out)
    after = presentation_info(out)
    diff = compare_info(before, after)
    record = {
        "schema_version": "academic-deck-changes/v1",
        "case_id": change_spec.get("case_id") if isinstance(change_spec, dict) else None,
        "base": str(base),
        "base_sha256": sha256(base),
        "output": str(out),
        "output_sha256": sha256(out),
        "reason": change_spec.get("reason") if isinstance(change_spec, dict) else None,
        "operations": applied,
        "diff": diff,
        "rollback": {"file": str(base), "sha256": sha256(base)},
    }
    record_out = args.changes_out or str(out.with_suffix(".changes.json"))
    dump(record, record_out)
    dump(after, out.with_suffix(".inspection.json"))
    print(json.dumps({"status": "ok", "deck": str(out), "changes": record_out, "operations": len(applied)}, ensure_ascii=False))


def flatten_shapes(shapes, prefix=""):
    result = {}
    for shape in shapes:
        key = f"{prefix}id:{shape['shape_id']}"
        result[key] = {k: v for k, v in shape.items() if k != "children"}
        result.update(flatten_shapes(shape.get("children", []), key + "/"))
    return result


def compare_info(before, after):
    slides = []
    count = max(len(before.get("slides", [])), len(after.get("slides", [])))
    for i in range(count):
        b = before["slides"][i] if i < len(before.get("slides", [])) else None
        a = after["slides"][i] if i < len(after.get("slides", [])) else None
        if b is None:
            slides.append({"slide": i + 1, "status": "added", "title": a.get("title")})
            continue
        if a is None:
            slides.append({"slide": i + 1, "status": "removed", "title": b.get("title")})
            continue
        bs, as_ = flatten_shapes(b["shapes"]), flatten_shapes(a["shapes"])
        changes = []
        for key in sorted(set(bs) | set(as_)):
            if key not in bs:
                changes.append({"shape": key, "status": "added", "after": as_[key]})
            elif key not in as_:
                changes.append({"shape": key, "status": "removed", "before": bs[key]})
            else:
                fields = {}
                for field in ("text", "bbox", "image_sha256", "alt_text"):
                    if bs[key].get(field) != as_[key].get(field):
                        fields[field] = {"before": bs[key].get(field), "after": as_[key].get(field)}
                if fields:
                    changes.append({"shape": key, "status": "changed", "fields": fields})
        slide_change = {"slide": i + 1, "status": "unchanged" if not changes and b.get("notes") == a.get("notes") and b.get("layout") == a.get("layout") else "changed", "shapes": changes}
        if b.get("notes") != a.get("notes"):
            slide_change["notes"] = {"before": b.get("notes"), "after": a.get("notes")}
        if b.get("layout") != a.get("layout"):
            slide_change["layout"] = {"before": b.get("layout"), "after": a.get("layout")}
        slides.append(slide_change)
    return {"schema_version": "academic-deck-diff/v1", "before_sha256": before.get("sha256"), "after_sha256": after.get("sha256"), "slides": slides}


def diff_command(args):
    def load(path):
        p = Path(path)
        if p.suffix.lower() == ".json":
            return json.loads(p.read_text(encoding="utf-8"))
        return presentation_info(require_pptx(p))
    result = compare_info(load(args.before), load(args.after))
    dump(result, args.out)
    print(json.dumps({"status": "ok", "out": str(args.out), "changed_slides": sum(s["status"] != "unchanged" for s in result["slides"])}, ensure_ascii=False))


def run_process(cmd, timeout=180):
    return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)


def render_command(args):
    deck = require_pptx(args.deck)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    office = args.libreoffice or os.environ.get("LIBREOFFICE") or shutil.which("libreoffice") or shutil.which("soffice")
    report = {"schema_version": "academic-deck-render/v1", "deck": str(deck), "deck_sha256": sha256(deck), "status": "error", "pdf": None, "images": [], "warnings": []}
    if not office:
        report["error"] = "LibreOffice/soffice not found; PPTX remains editable but no rendered preview was produced"
        dump(report, out / "render_report.json")
        raise RuntimeError(report["error"])
    with tempfile.TemporaryDirectory(prefix="deck-lo-profile-") as profile:
        proc = run_process([office, f"-env:UserInstallation=file://{profile}", "--headless", "--convert-to", "pdf", "--outdir", str(out), str(deck)], args.timeout)
    report["command_returncode"] = proc.returncode
    report["stdout"] = proc.stdout[-4000:]
    report["stderr"] = proc.stderr[-4000:]
    pdf = out / (deck.stem + ".pdf")
    if proc.returncode != 0 or not pdf.is_file():
        report["error"] = "LibreOffice PDF conversion failed"
        dump(report, out / "render_report.json")
        raise RuntimeError(report["error"] + ": " + (proc.stderr or proc.stdout)[-1000:])
    report["pdf"] = str(pdf)
    report["pdf_sha256"] = sha256(pdf)
    if fitz is not None:
        with fitz.open(pdf) as doc:
            for i, page in enumerate(doc):
                target = out / f"slide-{i+1:03d}.png"
                page.get_pixmap(matrix=fitz.Matrix(args.dpi / 72, args.dpi / 72), alpha=False).save(target)
                report["images"].append(str(target))
            report["pages"] = len(doc)
    else:
        exe = shutil.which("pdftoppm")
        if not exe:
            report["warnings"].append("PDF produced but PNG previews require PyMuPDF or pdftoppm")
        else:
            proc = run_process([exe, "-r", str(args.dpi), "-png", str(pdf), str(out / "slide")], args.timeout)
            if proc.returncode != 0:
                report["warnings"].append("pdftoppm failed: " + proc.stderr[-1000:])
            else:
                generated = sorted(out.glob("slide-*.png"))
                for i, old in enumerate(generated, 1):
                    new = out / f"slide-{i:03d}.png"
                    if old != new:
                        old.rename(new)
                    report["images"].append(str(new))
                report["pages"] = len(generated)
    report["status"] = "ok" if report["images"] else "partial"
    report["visual_review"] = "required: inspect every PNG for clipping, substitutions, overlap, legibility and figure fidelity"
    dump(report, out / "render_report.json")
    print(json.dumps({"status": report["status"], "pdf": str(pdf), "pages": report.get("pages"), "images": len(report["images"])}, ensure_ascii=False))


def validate_command(args):
    deck = require_pptx(args.deck)
    info = presentation_info(deck)
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8")) if args.plan else None
    checks = []
    errors, warnings = [], []
    expected = args.slides or (len(plan.get("slides", [])) if plan else None)
    if expected is not None:
        ok = info["slide_count"] == expected
        checks.append({"check": "slide_count", "status": "pass" if ok else "error", "expected": expected, "actual": info["slide_count"]})
        if not ok:
            errors.append("slide_count")
    width, height = info["slide_width_inches"], info["slide_height_inches"]
    for slide in info["slides"]:
        n = slide["slide"]
        if not slide["title"].strip():
            warnings.append(f"slide {n}: empty title placeholder/text")
        if not slide["notes"].strip():
            warnings.append(f"slide {n}: no speaker notes")
        for shape in flatten_shapes(slide["shapes"]).values():
            x, y, w, h = shape["bbox"]
            if x < -0.01 or y < -0.01 or x + w > width + 0.01 or y + h > height + 0.01:
                errors.append(f"slide {n}: shape {shape['shape_id']} outside slide bounds")
            small = [s for s in shape.get("font_sizes_pt", []) if s < args.min_font]
            if small:
                warnings.append(f"slide {n}: shape {shape['shape_id']} has font below {args.min_font} pt: {small}")
            if shape.get("image_sha256") and not shape.get("alt_text"):
                warnings.append(f"slide {n}: picture {shape['shape_id']} lacks source alt text")
    if plan:
        for i, spec in enumerate(plan.get("slides", []), 1):
            if not spec.get("evidence"):
                warnings.append(f"slide {i}: no evidence entries in plan")
            if not spec.get("claim"):
                warnings.append(f"slide {i}: no page-level claim in plan")
    if args.pdf:
        pdf = Path(args.pdf)
        if not pdf.is_file():
            errors.append(f"rendered PDF missing: {pdf}")
        elif fitz is not None:
            with fitz.open(pdf) as doc:
                checks.append({"check": "rendered_page_count", "status": "pass" if len(doc) == info["slide_count"] else "error", "actual": len(doc), "expected": info["slide_count"]})
                if len(doc) != info["slide_count"]:
                    errors.append("rendered_page_count")
                for i, page in enumerate(doc):
                    rect = page.rect
                    for block in page.get_text("dict").get("blocks", []):
                        if block.get("type") != 0:
                            continue
                        x0, y0, x1, y1 = block.get("bbox", (0, 0, 0, 0))
                        if x0 < -1 or y0 < -1 or x1 > rect.width + 1 or y1 > rect.height + 1:
                            errors.append(f"rendered page {i+1}: text block outside page")
        else:
            warnings.append("PDF geometric validation requires PyMuPDF")
    checks.extend([
        {"check": "visual_clipping_overlap_and_legibility", "status": "unknown", "reason": "requires review of every rendered slide PNG"},
        {"check": "scientific_numbers_quotes_and_evidence", "status": "unknown", "reason": "requires comparison with actual source, not merely plan self-consistency"},
        {"check": "font_substitution", "status": "unknown", "reason": "inspect rendered PNG and installed-font diagnostics"},
    ])
    status = "error" if errors else ("pass_with_warnings" if warnings else "checks_completed_visual_review_required")
    result = {
        "schema_version": "academic-deck-qa/v1",
        "deck": str(deck),
        "deck_sha256": sha256(deck),
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
        "limitations": ["Automated checks do not certify scientific correctness, layout quality, or absence of font substitution."],
    }
    dump(result, args.out)
    print(json.dumps({"status": status, "errors": len(errors), "warnings": len(warnings), "out": str(args.out)}, ensure_ascii=False))
    if errors and args.strict:
        return 2
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("--file", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=inspect_command)
    p = sub.add_parser("build")
    p.add_argument("--template", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--evidence-out")
    p.set_defaults(func=build_command)
    p = sub.add_parser("edit")
    p.add_argument("--base", required=True)
    p.add_argument("--operations", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--changes-out")
    p.set_defaults(func=edit_command)
    p = sub.add_parser("diff")
    p.add_argument("--before", required=True)
    p.add_argument("--after", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=diff_command)
    p = sub.add_parser("render")
    p.add_argument("--deck", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--dpi", type=int, default=150)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--libreoffice")
    p.set_defaults(func=render_command)
    p = sub.add_parser("validate")
    p.add_argument("--deck", required=True)
    p.add_argument("--plan")
    p.add_argument("--pdf")
    p.add_argument("--slides", type=int)
    p.add_argument("--min-font", type=float, default=10)
    p.add_argument("--strict", action="store_true")
    p.add_argument("--out", required=True)
    p.set_defaults(func=validate_command)
    args = ap.parse_args()
    try:
        result = args.func(args)
        return int(result or 0)
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
