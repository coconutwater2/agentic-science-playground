#!/usr/bin/env python3
"""Validate exact multilingual labels, layout, non-target preservation and real previews."""

from __future__ import annotations

import argparse
import base64
from collections import Counter
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

cairosvg = None
Image = None
ImageChops = None
ImageDraw = None
ImageFont = None
SVG = "http://www.w3.org/2000/svg"
STATUSES = {"completed", "completed_with_review_items", "partial", "failed"}
NON_FILE_FIELDS = {"case_id", "status", "sources", "uncertainty", "changes", "label_audit"}
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
LATIN = re.compile(r"[A-Za-z]")


class CheckError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise CheckError(message)


def digest(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path):
    require(path.is_file(), f"Missing JSON: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(value, dict), f"Expected JSON object: {path}")
    return value


def reference(root: Path, value, label, must_exist=True):
    require(isinstance(value, str) and value.strip(), f"{label} must be a relative file string")
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts, f"Unsafe {label}: {value}")
    resolved = (root / path).resolve()
    require(resolved.is_relative_to(root.resolve()), f"Escaping {label}: {value}")
    if must_exist:
        require(resolved.is_file(), f"Missing {label}: {value}")
    return resolved


def local(tag):
    return tag.rsplit("}", 1)[-1]


def overlaps(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return min(ax + aw, bx + bw) > max(ax, bx) and min(ay + ah, by + bh) > max(ay, by)


def luminance(color):
    values = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in values]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def canonical(element):
    return ET.canonicalize(ET.tostring(element, encoding="unicode"))


def remove_targets(root, target_ids):
    parents = {child: parent for parent in root.iter() for child in parent}
    counts = Counter()
    for element in list(root.iter()):
        label_id = element.attrib.get("data-label-id")
        if label_id in target_ids:
            counts[label_id] += 1
            parents[element].remove(element)
    require(all(counts[label_id] == 1 for label_id in target_ids), f"Source target labels must occur once: {dict(counts)}")


def expected_position(label, index, line):
    x, y, width, _ = label["box"]
    anchor = label.get("align", "start")
    expected_x = x + (width / 2 if anchor == "middle" else width if anchor == "end" else 0)
    expected_y = y + int(line["font_size"]) + index * float(label["line_height"])
    return expected_x, expected_y


def check_language(version):
    mode = version["language_mode"]
    require(mode in {"zh", "en", "bilingual"}, f"Unknown language mode: {mode}")
    for label in version["labels"]:
        lines = label["lines"]
        languages = [line["language"] for line in lines]
        for line in lines:
            language, text = line["language"], line["text"]
            if language == "zh":
                require(CJK.search(text), f"Chinese line lacks Chinese text: {label['id']}")
            elif language == "en":
                require(LATIN.search(text) and not CJK.search(text), f"English line contains wrong language: {label['id']}")
            elif language in {"symbol", "number"}:
                require(not CJK.search(text), f"Symbol/number line contains Chinese: {label['id']}")
        if mode == "zh":
            require(set(languages) <= {"zh", "symbol", "number"}, f"English content in Chinese-only version: {label['id']}")
        elif mode == "en":
            require(set(languages) <= {"en", "symbol", "number"}, f"Chinese content in English-only version: {label['id']}")
        elif not label.get("bilingual_exempt", False):
            require("zh" in languages and "en" in languages, f"Missing bilingual pair: {label['id']}")
            allowed = [line for line in lines if line["language"] in {"zh", "en"}]
            order = label.get("bilingual_order", version.get("bilingual_order", "zh-en"))
            expected = ["zh", "en"] if order == "zh-en" else ["en", "zh"]
            require([line["language"] for line in allowed] == expected, f"Bilingual order mismatch: {label['id']}")


def check_layout(version, canvas, protected_regions):
    boxes = []
    for label in version["labels"]:
        x, y, width, height = label["box"]
        require(x >= 0 and y >= 0 and width > 0 and height > 0 and x + width <= canvas[0] and y + height <= canvas[1], f"Label outside canvas: {label['id']}")
        lines = label["lines"]
        require(lines and float(label["line_height"]) > 0, f"Invalid line height: {label['id']}")
        fill, background = label.get("fill", "#1A1A1A"), label.get("background_color")
        require(re.fullmatch(r"#[0-9A-Fa-f]{6}", fill) and re.fullmatch(r"#[0-9A-Fa-f]{6}", background or ""), f"Visible six-digit text/background colors required: {label['id']}")
        require(contrast(fill, background) >= 3.0, f"Text contrast below 3:1: {label['id']}")
        previous_bottom = None
        for index, line in enumerate(lines):
            size = int(line["font_size"])
            require(size >= 12, f"Font below 12 px: {label['id']}")
            font = ImageFont.truetype(line["font_path"], size)
            left, top, right, bottom = font.getbbox(line["text"])
            require(right - left <= width, f"Measured text overflow: {label['id']}: {line['text']}")
            baseline = size + index * float(label["line_height"])
            glyph_top, glyph_bottom = baseline + top, baseline + bottom
            require(glyph_top >= 0 and glyph_bottom <= height, f"Glyph vertical overflow: {label['id']}")
            if previous_bottom is not None:
                require(glyph_top >= previous_bottom + 2, f"Actual glyph lines overlap: {label['id']}")
            previous_bottom = glyph_bottom
        for protected in protected_regions:
            require(not overlaps(label["box"], protected), f"Label overlaps protected graphic: {label['id']}")
        for other in boxes:
            require(not overlaps(label["box"], other), f"Label boxes overlap: {label['id']}")
        boxes.append(label["box"])


def check_raster_preservation(output, layout, root, canvas):
    base = reference(output, layout.get("base", {}).get("path"), "raster base")
    require(digest(base) == layout["base"].get("sha256"), "Raster base hash mismatch")
    images = [element for element in root.iter() if local(element.tag) == "image"]
    require(len(images) == 1 and images[0].attrib.get("data-raster-base") == "true", "Final raster figure must contain exactly one registered base")
    href = images[0].attrib.get("href", "")
    require(href.startswith("data:image/png;base64,"), "Raster base must be embedded PNG")
    raw = base64.b64decode(href.split("base64,", 1)[1], validate=True)
    require(hashlib.sha256(raw).hexdigest() == digest(base), "Embedded base differs from registered base")
    source = reference(output, layout["source"]["path"], "raster source")
    with Image.open(source) as source_image, Image.open(base) as base_image:
        source_rgba, base_rgba = source_image.convert("RGBA"), base_image.convert("RGBA")
        require(source_rgba.size == canvas and base_rgba.size == canvas, "Raster source/base dimensions mismatch")
        difference = ImageChops.difference(source_rgba, base_rgba)
        mask = Image.new("L", canvas, 255)
        draw = ImageDraw.Draw(mask)
        regions = layout.get("target_regions", [])
        require(len(regions) == len(layout.get("target_label_ids", [])), "Raster target region count must equal target label count")
        total_area = 0
        for region in regions:
            x, y, width, height = region
            require(x >= 0 and y >= 0 and width > 0 and height > 0 and x + width <= canvas[0] and y + height <= canvas[1], "Invalid raster target region")
            total_area += width * height
            require(width * height <= 0.35 * canvas[0] * canvas[1], "Raster target region exceeds 35% canvas area")
            for protected in layout.get("protected_regions", []):
                require(not overlaps(region, protected), "Raster target region overlaps protected graphic")
            for version in layout.get("versions", []):
                if version.get("status") == "failed":
                    continue
                require(any(overlaps(region, label["box"]) for label in version["labels"]), "Raster target region unrelated to corrected labels")
            draw.rectangle((x, y, x + width - 1, y + height - 1), fill=0)
        require(total_area <= 0.5 * canvas[0] * canvas[1], "Combined raster target regions exceed 50% canvas area")
        for band in difference.split():
            masked = Image.composite(band, Image.new("L", canvas, 0), mask)
            require(masked.getbbox() is None, "RGBA pixels outside target label regions changed")


def validate(output: Path):
    global cairosvg
    output = output.resolve()
    result = load_json(output / "result.json")
    case = load_json(output / "case.json")
    require(result.get("case_id") == case.get("case_id"), "case_id mismatch")
    require(result.get("status") in STATUSES, "Invalid result status")
    contract = case.get("output_contract", {})
    fields = contract.get("required") or list(contract.get("properties", {}))
    resolved = {}
    for field in fields:
        require(field in result, f"Missing output_contract field: {field}")
        if field in NON_FILE_FIELDS:
            continue
        value = result[field]
        if isinstance(value, list):
            require(all(isinstance(item, str) for item in value), f"{field} must be a file string array")
            resolved[field] = [reference(output, item, field) for item in value]
        elif isinstance(value, str):
            resolved[field] = reference(output, value, field)
    for standard in ("layout", "render_manifest", "generation_manifest"):
        if standard not in resolved:
            resolved[standard] = reference(output, result.get(standard), standard)
    for standard in ("figures", "previews"):
        if standard not in resolved:
            require(isinstance(result.get(standard), list), f"{standard} must be an array")
            resolved[standard] = [reference(output, value, standard) for value in result[standard]]
    audit_path = reference(output, result.get("label_audit", "label_audit.json"), "label audit", must_exist=False)
    require(isinstance(result.get("sources"), list) and isinstance(result.get("uncertainty"), list) and isinstance(result.get("changes"), list), "sources/uncertainty/changes must be arrays")
    if result["status"] == "completed_with_review_items":
        require(result["uncertainty"], "Review status requires explicit uncertainty")
    layout = load_json(resolved["layout"])
    render = load_json(resolved["render_manifest"])
    generation = load_json(resolved["generation_manifest"])
    require(layout.get("case_id") == result["case_id"] and render.get("case_id") == result["case_id"] and generation.get("case_id") == result["case_id"], "Config case_id mismatch")
    calls = generation.get("calls", [])
    require(isinstance(calls, list), "Generation calls must be an array")
    for call in calls:
        require(call.get("status") in {"completed", "failed"}, "Generation call status invalid")
        require(call.get("tool") and call.get("operation") in {"generate", "edit", "reuse", "derive"}, "Generation tool/operation missing")
        if call["status"] == "failed":
            require(call.get("error"), "Failed generation call lacks error")
            continue
        require(call.get("prompt").strip() if call["operation"] in {"generate", "edit"} else isinstance(call.get("prompt"), str), "Generation prompt evidence missing")
        reference(output, call.get("output"), "generation output")
        references = call.get("reference_assets", [])
        require(isinstance(references, list), "Generation references must be an array")
        for item in references:
            reference(output, item, "generation reference")
        if call["operation"] == "edit":
            require(references, "Edit call requires actual reference")
    require(render.get("renderer") == "CairoSVG" and render.get("renderer_version") == cairosvg.__version__, "Renderer identity/version mismatch")
    require(render.get("layout_sha256") == digest(resolved["layout"]), "Render manifest layout hash mismatch")
    source = reference(output, layout["source"]["path"], "source snapshot")
    require(digest(source) == layout["source"].get("sha256"), "Source snapshot hash mismatch")
    source_format = layout["source"].get("format", source.suffix.lower().lstrip("."))
    canvas = (int(layout["canvas"]["width"]), int(layout["canvas"]["height"]))
    versions = layout.get("versions", [])
    requested_versions = case.get("requested_language_versions")
    correct_labels = case.get("correct_labels")
    require(isinstance(requested_versions, list) and requested_versions and len(requested_versions) == len(set(requested_versions)), "Output case must preserve requested_language_versions")
    require(isinstance(correct_labels, dict) and correct_labels, "Output case must preserve exact correct_labels")
    require(versions and isinstance(versions, list), "No requested language versions")
    version_ids = [version.get("id") for version in versions]
    require(len(version_ids) == len(set(version_ids)), "Duplicate language version IDs")
    require(Counter(version.get("language_mode") for version in versions) == Counter(requested_versions), "Requested language versions mismatch")
    require(set(correct_labels) == set(layout.get("target_label_ids", [])), "Case/layout target label set mismatch")
    render_by_id = {record.get("version_id"): record for record in render.get("versions", [])}
    require(set(render_by_id) == set(version_ids), "Render manifest version coverage mismatch")
    svg_results = [str(path.relative_to(output)) for path in resolved["figures"]]
    png_results = [str(path.relative_to(output)) for path in resolved["previews"]]
    target_ids = layout.get("target_label_ids", [])
    require(target_ids and len(target_ids) == len(set(target_ids)), "Target label IDs missing or duplicated")
    audit_versions = []
    successful = failed = 0
    review_versions = 0
    for version in versions:
        version_id = version["id"]
        if version.get("status") == "failed":
            failed += 1
            require(version.get("error") and render_by_id[version_id].get("status") == "failed", f"Failed version evidence mismatch: {version_id}")
            audit_versions.append({"version_id": version_id, "status": "failed", "error": version["error"]})
            continue
        require(version.get("status") in {"completed", "completed_with_review_items"}, f"Unknown version status: {version_id}")
        successful += 1
        review_versions += version["status"] == "completed_with_review_items"
        check_language(version)
        check_layout(version, canvas, layout.get("protected_regions", []))
        require(Counter(label["id"] for label in version["labels"]) == Counter(target_ids), f"Target labels/version mismatch: {version_id}")
        for label in version["labels"]:
            expected_text = correct_labels[label["id"]].get(version["language_mode"])
            require(isinstance(expected_text, list) and expected_text, f"Case lacks exact text for {version_id}/{label['id']}")
            require([line["text"] for line in label["lines"]] == expected_text, f"Layout text differs from case-supplied correction: {label['id']}")
        svg_path = reference(output, version.get("svg"), "SVG figure")
        png_path = reference(output, version.get("png"), "PNG preview")
        require(version["svg"] in svg_results and version["png"] in png_results, f"Version missing from result arrays: {version_id}")
        record = render_by_id[version_id]
        require(record.get("status") == "completed" and record.get("svg") == version["svg"] and record.get("png") == version["png"], f"Render record mismatch: {version_id}")
        require(record.get("svg_sha256") == digest(svg_path) and record.get("png_sha256") == digest(png_path), f"Render hashes mismatch: {version_id}")
        expected_png = cairosvg.svg2png(url=str(svg_path), output_width=canvas[0], output_height=canvas[1])
        require(hashlib.sha256(expected_png).hexdigest() == digest(png_path), f"Preview is not an independent render: {version_id}")
        with Image.open(png_path) as image:
            image.load()
            require(image.format == "PNG" and image.size == canvas, f"PNG format/dimensions mismatch: {version_id}")
        root = ET.parse(svg_path).getroot()
        require(root.attrib.get("data-version-id") == version_id and root.attrib.get("data-language-mode") == version["language_mode"], f"Version identity mismatch: {version_id}")
        layers = [element for element in root.iter() if element.attrib.get("data-label-layer") == "labels"]
        require(len(layers) == 1, f"Unique label layer missing: {version_id}")
        layer = layers[0]
        require(set(layer.attrib) == {"data-label-layer"}, "Label layer contains unauthorized attributes")
        for child in layer:
            require(local(child.tag) == "g" and set(child.attrib) == {"data-label-id"}, "Label layer permits only plain corrected-label groups")
            require(all(local(descendant.tag) == "text" for descendant in child.iter() if descendant is not child), "Label group permits only real text elements")
        groups = [element for element in layer if element.attrib.get("data-label-id")]
        require(Counter(group.attrib["data-label-id"] for group in groups) == Counter(target_ids), f"Actual label layer IDs mismatch: {version_id}")
        actual_labels = []
        for label in version["labels"]:
            group = next(group for group in groups if group.attrib["data-label-id"] == label["id"])
            texts = [element for element in group.iter() if local(element.tag) == "text"]
            require(len(texts) == len(label["lines"]), f"Rendered line count mismatch: {label['id']}")
            for index, (text_element, line) in enumerate(zip(texts, label["lines"])):
                expected_x, expected_y = expected_position(label, index, line)
                require(set(text_element.attrib) == {"data-label-id", "data-language", "x", "y", "font-family", "font-size", "fill", "text-anchor"}, f"Unauthorized text visibility/layout attributes: {label['id']}")
                require(text_element.text == line["text"], f"Exact corrected text mismatch: {label['id']}")
                require(text_element.attrib.get("data-language") == line["language"], f"Line language mismatch: {label['id']}")
                require(text_element.attrib.get("font-family") == line["font_family"] and text_element.attrib.get("font-size") == str(line["font_size"]), f"Font mismatch: {label['id']}")
                require(text_element.attrib.get("fill") == label.get("fill", "#1A1A1A"), f"Text color mismatch: {label['id']}")
                require(abs(float(text_element.attrib.get("x", "nan")) - expected_x) < 1e-9 and abs(float(text_element.attrib.get("y", "nan")) - expected_y) < 1e-9, f"Text position mismatch: {label['id']}")
                actual_labels.append({"label_id": label["id"], "line": index, "text": text_element.text,
                                      "language": line["language"], "font_size": int(line["font_size"]),
                                      "box": label["box"], "exact_match": True})
        if source_format == "svg":
            source_root = ET.parse(source).getroot()
            remove_targets(source_root, target_ids)
            final_copy = ET.parse(svg_path).getroot()
            final_layer = next(element for element in final_copy.iter() if element.attrib.get("data-label-layer") == "labels")
            final_parent = {child: parent for parent in final_copy.iter() for child in parent}[final_layer]
            final_parent.remove(final_layer)
            final_copy.attrib.pop("data-version-id", None)
            final_copy.attrib.pop("data-language-mode", None)
            require(canonical(final_copy) == canonical(source_root), f"Non-target SVG structure changed: {version_id}")
        else:
            check_raster_preservation(output, layout, root, canvas)
        audit_versions.append({"version_id": version_id, "language_mode": version["language_mode"],
                               "status": version["status"], "labels": actual_labels, "non_target_preserved": True})
    expected_svg = [version["svg"] for version in versions if version.get("status") != "failed"]
    expected_png = [version["png"] for version in versions if version.get("status") != "failed"]
    require(svg_results == expected_svg and png_results == expected_png, "Result version order/spec mismatch")
    if failed and successful:
        require(result["status"] == "partial", "Partial version status mismatch")
    elif failed and not successful:
        require(result["status"] == "failed", "Failed version status mismatch")
    elif review_versions:
        require(result["status"] == "completed_with_review_items", "Review version status not propagated")
    else:
        require(result["status"] in {"completed", "completed_with_review_items"}, "Completed version status mismatch")
    report = {"case_id": result["case_id"], "status": result["status"], "requested_versions": len(versions),
              "successful_versions": successful, "failed_versions": failed,
              "checked_labels": sum(len(version.get("labels", [])) for version in audit_versions),
              "generation_calls": len(calls), "versions": audit_versions, "all_checks_passed": True}
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"case_id": result["case_id"], "status": result["status"], "versions": len(versions),
            "checked_labels": report["checked_labels"], "all_checks_passed": True}


def main():
    global cairosvg, Image, ImageChops, ImageDraw, ImageFont
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        import cairosvg as cairo
        from PIL import Image as pillow_image, ImageChops as pillow_chops, ImageDraw as pillow_draw, ImageFont as pillow_font
        cairosvg, Image, ImageChops, ImageDraw, ImageFont = cairo, pillow_image, pillow_chops, pillow_draw, pillow_font
        print(json.dumps(validate(args.output_dir), ensure_ascii=False))
        return 0
    except (ImportError, CheckError, OSError, ValueError, TypeError, KeyError, AttributeError, ET.ParseError, json.JSONDecodeError) as exc:
        try:
            output = args.output_dir.resolve()
            audit = output / "label_audit.json"
            result_path = output / "result.json"
            if result_path.is_file():
                result = json.loads(result_path.read_text(encoding="utf-8"))
                if isinstance(result, dict):
                    candidate = result.get("label_audit")
                    if isinstance(candidate, str) and not Path(candidate).is_absolute() and ".." not in Path(candidate).parts:
                        audit = reference(output, candidate, "label audit", must_exist=False)
            audit.parent.mkdir(parents=True, exist_ok=True)
            audit.write_text(json.dumps({"all_checks_passed": False, "error": str(exc)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError):
            pass
        print(f"VALIDATION FAILED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
