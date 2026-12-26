#!/usr/bin/env python3
"""Extract editable source-deck content for planned migration to a target template."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

try:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
except ImportError:
    Presentation = None

EMU = 914400


def inches(value):
    return round(float(value or 0) / EMU, 4)


def box(shape):
    return [inches(shape.left), inches(shape.top), inches(shape.width), inches(shape.height)]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def placeholder(shape):
    try:
        if shape.is_placeholder:
            return {"idx": shape.placeholder_format.idx, "type": str(shape.placeholder_format.type)}
    except Exception:
        pass
    return None


def text_content(shape):
    if not getattr(shape, "has_text_frame", False):
        return None
    paragraphs = []
    for paragraph in shape.text_frame.paragraphs:
        runs = []
        for run in paragraph.runs:
            runs.append({
                "text": run.text,
                "font": run.font.name,
                "size_pt": round(run.font.size.pt, 2) if run.font.size else None,
                "bold": run.font.bold,
                "italic": run.font.italic,
            })
        paragraphs.append({"text": paragraph.text, "level": paragraph.level, "runs": runs})
    return paragraphs


def chart_content(shape):
    try:
        if not shape.has_chart:
            return None
        chart = shape.chart
        result = {"chart_type": str(chart.chart_type), "series": []}
        try:
            result["title"] = chart.chart_title.text_frame.text if chart.has_title else ""
        except Exception:
            result["title"] = ""
        for series in chart.series:
            item = {"name": str(series.name)}
            try:
                item["values"] = [None if value is None else float(value) for value in series.values]
            except Exception:
                item["values"] = None
            result["series"].append(item)
        return result
    except Exception as exc:
        return {"extraction_error": str(exc)}


def extract_shape(shape, slide_number, asset_dir):
    item = {
        "shape_id": shape.shape_id,
        "name": shape.name,
        "type": str(shape.shape_type),
        "bbox_inches": box(shape),
        "placeholder": placeholder(shape),
        "paragraphs": text_content(shape),
    }
    if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
        image = shape.image
        suffix = image.ext or "png"
        target = asset_dir / f"slide-{slide_number:03d}-shape-{shape.shape_id:04d}.{suffix}"
        target.write_bytes(image.blob)
        item["image"] = {
            "path": str(target),
            "sha256": sha(image.blob),
            "size_px": list(image.size),
            "crop": [shape.crop_left, shape.crop_top, shape.crop_right, shape.crop_bottom],
            "source_alt_text": "",
        }
        try:
            nodes = shape._element.xpath(".//p:cNvPr")
            if nodes:
                item["image"]["source_alt_text"] = nodes[0].get("descr", "")
        except Exception:
            pass
    try:
        if shape.has_table:
            item["table"] = [[cell.text for cell in row.cells] for row in shape.table.rows]
    except Exception:
        pass
    chart = chart_content(shape)
    if chart is not None:
        item["chart"] = chart
    if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
        item["children"] = [extract_shape(child, slide_number, asset_dir) for child in shape.shapes]
    return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deck", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        if Presentation is None:
            raise RuntimeError("python-pptx is required")
        deck = args.deck.resolve()
        if not deck.is_file() or deck.suffix.lower() != ".pptx":
            raise ValueError("Input must be a PPTX file")
        out = args.out.resolve()
        asset_dir = out / "assets"
        asset_dir.mkdir(parents=True, exist_ok=True)
        prs = Presentation(str(deck))
        slides = []
        md = [f"# Extracted source deck: {deck.name}", "", "This is a content inventory, not evidence validation. Verify scientific claims against the actual source material.", ""]
        for number, slide in enumerate(prs.slides, 1):
            try:
                notes = slide.notes_slide.notes_text_frame.text
            except Exception:
                notes = ""
            record = {
                "slide": number,
                "layout": slide.slide_layout.name,
                "layout_partname": str(slide.slide_layout.part.partname),
                "title": slide.shapes.title.text if slide.shapes.title is not None else "",
                "shapes": [extract_shape(shape, number, asset_dir) for shape in slide.shapes],
                "notes": notes,
            }
            slides.append(record)
            md.extend([f"## Slide {number}: {record['title']}", "", f"Source layout: `{record['layout']}`", ""])
            for shape in record["shapes"]:
                if shape.get("paragraphs"):
                    text = "\n".join(p["text"] for p in shape["paragraphs"] if p["text"])
                    if text:
                        md.extend([f"### {shape['name']}", "", text, ""])
                if "table" in shape:
                    md.extend([f"### Table: {shape['name']}", "", json.dumps(shape["table"], ensure_ascii=False), ""])
                if "image" in shape:
                    md.extend([f"- Image `{shape['name']}`: `{shape['image']['path']}`; SHA-256 `{shape['image']['sha256']}`", ""])
                if "chart" in shape:
                    md.extend([f"### Chart: {shape['name']}", "", json.dumps(shape["chart"], ensure_ascii=False), ""])
            if notes:
                md.extend(["### Notes", "", notes, ""])
        result = {
            "schema_version": "source-deck-content/v1",
            "source_deck": str(deck),
            "source_sha256": hashlib.sha256(deck.read_bytes()).hexdigest(),
            "slide_size_inches": [inches(prs.slide_width), inches(prs.slide_height)],
            "slide_count": len(prs.slides),
            "slides": slides,
            "limitations": [
                "Text/image extraction does not establish scientific evidence or authorize content changes.",
                "Charts and grouped shapes may require manual verification in native Office; no unavailable values are invented.",
            ],
        }
        (out / "content.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (out / "content.md").write_text("\n".join(md), encoding="utf-8")
        print(json.dumps({"status": "ok", "slides": len(slides), "out": str(out)}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
