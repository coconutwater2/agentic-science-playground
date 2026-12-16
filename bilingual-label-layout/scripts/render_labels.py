#!/usr/bin/env python3
"""Render exact corrected label layers while preserving SVG structure or raster pixels."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageFont

SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)


def sha256(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def font_for(line):
    return ImageFont.truetype(line["font_path"], int(line["font_size"]))


def overlaps(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return min(ax + aw, bx + bw) > max(ax, bx) and min(ay + ah, by + bh) > max(ay, by)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def luminance(color):
    values = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in values]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def validate_label(label, canvas):
    x, y, width, height = label["box"]
    require(x >= 0 and y >= 0 and width > 0 and height > 0 and x + width <= canvas[0] and y + height <= canvas[1], f"Label box outside canvas: {label['id']}")
    lines = label.get("lines", [])
    require(lines and float(label["line_height"]) > 0, f"Invalid line height: {label['id']}")
    fill, background = label.get("fill", "#1A1A1A"), label.get("background_color")
    require(re.fullmatch(r"#[0-9A-Fa-f]{6}", fill) and re.fullmatch(r"#[0-9A-Fa-f]{6}", background or ""), f"Visible six-digit text/background colors required: {label['id']}")
    require(contrast(fill, background) >= 3.0, f"Text contrast below 3:1: {label['id']}")
    previous_bottom = None
    for index, line in enumerate(lines):
        require(line["text"] and int(line["font_size"]) >= 12, f"Empty text or unreadable font: {label['id']}")
        font = font_for(line)
        left, top, right, bottom = font.getbbox(line["text"])
        require(right - left <= width, f"Text width overflow: {label['id']}: {line['text']}")
        baseline = int(line["font_size"]) + index * float(label["line_height"])
        glyph_top, glyph_bottom = baseline + top, baseline + bottom
        require(glyph_top >= 0 and glyph_bottom <= height, f"Glyph vertical overflow: {label['id']}")
        if previous_bottom is not None:
            require(glyph_top >= previous_bottom + 2, f"Actual glyph lines overlap: {label['id']}")
        previous_bottom = glyph_bottom
        require(line.get("language") in {"zh", "en", "symbol", "number"}, f"Unknown line language: {label['id']}")


def source_root(source, canvas):
    root = ET.parse(source).getroot()
    viewbox = [float(value) for value in root.attrib.get("viewBox", "").replace(",", " ").split()]
    require(len(viewbox) == 4 and viewbox[2] == canvas[0] and viewbox[3] == canvas[1], "Source SVG viewBox/canvas mismatch")
    return root


def remove_target_labels(root, target_ids):
    parent_map = {child: parent for parent in root.iter() for child in parent}
    found = {label_id: 0 for label_id in target_ids}
    for element in list(root.iter()):
        label_id = element.attrib.get("data-label-id")
        if label_id in found:
            found[label_id] += 1
            parent_map[element].remove(element)
    require(all(count == 1 for count in found.values()), f"Target SVG labels must occur exactly once: {found}")


def append_labels(root, version):
    layer = ET.SubElement(root, f"{{{SVG}}}g", {"data-label-layer": "labels"})
    for label in version["labels"]:
        group = ET.SubElement(layer, f"{{{SVG}}}g", {"data-label-id": label["id"]})
        box_x, box_y, box_width, _ = label["box"]
        anchor = {"start": "start", "middle": "middle", "end": "end"}[label.get("align", "start")]
        x = box_x + (box_width / 2 if anchor == "middle" else box_width if anchor == "end" else 0)
        for index, line in enumerate(label["lines"]):
            y = box_y + int(line["font_size"]) + index * float(label["line_height"])
            attributes = {"data-label-id": label["id"], "data-language": line["language"],
                          "x": str(x), "y": str(y), "font-family": line["font_family"],
                          "font-size": str(line["font_size"]), "fill": label.get("fill", "#1A1A1A"),
                          "text-anchor": anchor}
            text = ET.SubElement(group, f"{{{SVG}}}text", attributes)
            text.text = line["text"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        import cairosvg
        layout_path = args.layout.resolve()
        output = args.output_root.resolve()
        layout = json.loads(layout_path.read_text(encoding="utf-8"))
        canvas = (int(layout["canvas"]["width"]), int(layout["canvas"]["height"]))
        source = (output / layout["source"]["path"]).resolve()
        require(source.is_relative_to(output) and source.is_file() and sha256(source) == layout["source"]["sha256"], "Source snapshot/hash mismatch")
        source_format = layout["source"].get("format", source.suffix.lower().lstrip("."))
        require(source_format in {"svg", "png", "jpg", "jpeg"}, "Unsupported source format")
        if source_format != "svg":
            base = (output / layout["base"]["path"]).resolve()
            require(base.is_relative_to(output) and base.is_file() and sha256(base) == layout["base"]["sha256"], "Raster base/hash mismatch")
            with Image.open(source) as source_image, Image.open(base) as base_image:
                require(source_image.size == canvas and base_image.size == canvas, "Raster source/base canvas mismatch")
        for version in layout["versions"]:
            if version.get("status") == "failed":
                continue
            for label in version["labels"]:
                validate_label(label, canvas)
            boxes = [label["box"] for label in version["labels"]]
            for index, box in enumerate(boxes):
                for other in boxes[index + 1:]:
                    require(not overlaps(box, other), f"Label boxes overlap: {version['id']}")
                for protected in layout.get("protected_regions", []):
                    require(not overlaps(box, protected), f"Label overlaps protected graphic: {version['id']}")
        records = []
        for version in layout["versions"]:
            if version.get("status") == "failed":
                require(version.get("error"), f"Failed version lacks error: {version.get('id')}")
                records.append({"version_id": version.get("id"), "status": "failed", "error": version["error"]})
                continue
            svg_path = (output / version["svg"]).resolve()
            png_path = (output / version["png"]).resolve()
            for path in (svg_path, png_path):
                require(path.is_relative_to(output), "Output path escapes output root")
                require(args.force or not path.exists(), f"Refusing to overwrite {path} without --force")
            svg_path.parent.mkdir(parents=True, exist_ok=True)
            png_path.parent.mkdir(parents=True, exist_ok=True)
            if source_format == "svg":
                root = source_root(source, canvas)
                remove_target_labels(root, layout["target_label_ids"])
            else:
                root = ET.Element(f"{{{SVG}}}svg", {"width": str(canvas[0]), "height": str(canvas[1]),
                                                       "viewBox": f"0 0 {canvas[0]} {canvas[1]}"})
                encoded = base64.b64encode(base.read_bytes()).decode("ascii")
                ET.SubElement(root, f"{{{SVG}}}image", {"data-raster-base": "true", "x": "0", "y": "0",
                                                          "width": str(canvas[0]), "height": str(canvas[1]),
                                                          "href": f"data:image/png;base64,{encoded}"})
            root.attrib["data-version-id"] = version["id"]
            root.attrib["data-language-mode"] = version["language_mode"]
            append_labels(root, version)
            svg_path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))
            cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), output_width=canvas[0], output_height=canvas[1])
            records.append({"version_id": version["id"], "language_mode": version["language_mode"],
                            "status": "completed", "svg": version["svg"], "png": version["png"],
                            "svg_sha256": sha256(svg_path), "png_sha256": sha256(png_path),
                            "width_px": canvas[0], "height_px": canvas[1]})
        manifest_path = output / "render_manifest.json"
        require(args.force or not manifest_path.exists(), "Refusing to overwrite render manifest without --force")
        manifest = {"schema_version": "1.0", "case_id": layout["case_id"], "renderer": "CairoSVG",
                    "renderer_version": cairosvg.__version__, "layout_sha256": sha256(layout_path), "versions": records}
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "completed", "versions": len(records), "render_manifest": str(manifest_path)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, ET.ParseError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
