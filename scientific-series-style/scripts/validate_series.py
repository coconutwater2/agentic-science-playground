#!/usr/bin/env python3
"""Fail-closed validation of source preservation, reusable assets and real SVG/PNG pairs."""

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

STATUSES = {"completed", "completed_with_review_items", "partial", "failed"}
STYLE_PROPERTY_RE = re.compile(r"(?:^|;)\s*(font-family|font-size|fill|stroke|color|stop-color)\s*:\s*([^;]+)")
GEOMETRY_TAGS = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line"}
GEOMETRY_ATTRS = {"d", "x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry",
                  "width", "height", "points", "pathLength", "transform"}
NON_FILE_FIELDS = {"case_id", "status", "sources", "uncertainty", "changes"}
NUMBER = r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
ASSET_TRANSFORM_RE = re.compile(rf"^(?:translate\(\s*({NUMBER})[ ,]+({NUMBER})\s*\))?(?:\s*scale\(\s*({NUMBER})(?:[ ,]+({NUMBER}))?\s*\))?$")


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


def reference(root: Path, value, label):
    require(isinstance(value, str) and value.strip(), f"{label} must be a relative file string")
    path = Path(value)
    require(not path.is_absolute() and ".." not in path.parts, f"Unsafe {label}: {value}")
    resolved = (root / path).resolve()
    require(resolved.is_relative_to(root.resolve()) and resolved.is_file(), f"Missing {label}: {value}")
    return resolved


def local(tag):
    return tag.rsplit("}", 1)[-1]


def normalized(text):
    return " ".join(text.split())


def orientation(width, height):
    return "landscape" if width > height else "portrait" if width < height else "square"


def viewbox(root):
    values = [float(value) for value in root.attrib.get("viewBox", "").replace(",", " ").split()]
    require(len(values) == 4 and values[2] > 0 and values[3] > 0, "Invalid SVG viewBox")
    return values


def source_dimensions(path: Path):
    if path.suffix.lower() == ".svg":
        root = ET.parse(path).getroot()
        box = viewbox(root)
        return root, box[2], box[3]
    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
        with Image.open(path) as image:
            return None, image.width, image.height
    return None, None, None


def text_signature(element):
    tspans = tuple((normalized("".join(child.itertext())), child.attrib.get("baseline-shift", ""),
                    child.attrib.get("dy", "")) for child in element if local(child.tag) == "tspan")
    return normalized("".join(element.itertext())), tspans


def text_elements(root):
    return [element for element in root.iter() if local(element.tag) == "text"]


def geometry_signature(container):
    signature = []
    for element in container.iter():
        if local(element.tag) not in GEOMETRY_TAGS:
            continue
        attrs = tuple(sorted((local(key), normalized(value)) for key, value in element.attrib.items()
                             if local(key) in GEOMETRY_ATTRS))
        signature.append((local(element.tag), attrs))
    return tuple(signature)


def style_properties(element):
    values = []
    for key, value in element.attrib.items():
        name = local(key)
        if name in {"fill", "stroke", "color", "stop-color", "font-family", "font-size"}:
            values.append((name, value))
    values.extend(STYLE_PROPERTY_RE.findall(element.attrib.get("style", "")))
    return values


def hidden(element, parent_map):
    current = element
    while current is not None:
        style = current.attrib.get("style", "")
        values = {key.strip().lower(): value.strip().lower() for key, value in
                  (item.split(":", 1) for item in style.split(";") if ":" in item)}
        if current.attrib.get("display", values.get("display")) == "none":
            return True
        if "clip-path" in current.attrib or "mask" in current.attrib:
            return True
        if current.attrib.get("visibility", values.get("visibility")) in {"hidden", "collapse"}:
            return True
        for name in ("opacity", "fill-opacity", "stroke-opacity"):
            raw = current.attrib.get(name, values.get(name))
            if raw is not None and float(raw) == 0:
                return True
        current = parent_map.get(current)
    if inherited_style(element, parent_map, "fill") == "none" and inherited_style(element, parent_map, "stroke") in {None, "none", "transparent"}:
        return True
    return False


def inherited_style(element, parent_map, name):
    current = element
    while current is not None:
        if name in current.attrib:
            return current.attrib[name].strip().lower()
        for item in current.attrib.get("style", "").split(";"):
            if ":" in item:
                key, value = item.split(":", 1)
                if key.strip().lower() == name:
                    return value.strip().lower()
        current = parent_map.get(current)
    return None


def nearest_node(element, parent_map):
    current = parent_map.get(element)
    while current is not None:
        if current.attrib.get("data-role") == "node":
            return current
        current = parent_map.get(current)
    return None


def require_no_transform(element, parent_map, label):
    current = element
    while current is not None:
        require("transform" not in current.attrib, f"Transform prohibited for {label}; flatten to canvas coordinates")
        current = parent_map.get(current)


def check_text_position(text, parent_map, box):
    require_no_transform(text, parent_map, "scientific text")
    require("rotate" not in text.attrib, "Text rotate attribute requires flattening")
    for element in [text, *[child for child in text.iter() if local(child.tag) == "tspan"]]:
        if element is not text and "x" not in element.attrib and "y" not in element.attrib:
            continue
        require(re.fullmatch(NUMBER, element.attrib.get("x", "")) and re.fullmatch(NUMBER, element.attrib.get("y", "")), "Text must have numeric canvas x/y")
        dx, dy = element.attrib.get("dx", "0"), element.attrib.get("dy", "0")
        require(re.fullmatch(NUMBER, dx) and re.fullmatch(NUMBER, dy), "Text dx/dy must be numeric scalars")
        x, y = float(element.attrib["x"]) + float(dx), float(element.attrib["y"]) + float(dy)
        require(box[0] <= x <= box[0] + box[2] and box[1] <= y <= box[1] + box[3], "Text anchor lies outside canvas")


def check_vector_transform(vector, parent_map, asset_root, box):
    current = parent_map.get(vector)
    while current is not None:
        require("transform" not in current.attrib, "Asset ancestor transforms prohibited; use one bounded asset transform")
        current = parent_map.get(current)
    match = ASSET_TRANSFORM_RE.fullmatch(vector.attrib.get("transform", "").strip())
    require(match, "Asset transform must be translate followed by positive scale")
    tx = float(match.group(1) or 0)
    ty = float(match.group(2) or 0)
    sx = float(match.group(3) or 1)
    sy = float(match.group(4) or match.group(3) or 1)
    require(tx >= 0 and ty >= 0 and sx > 0 and sy > 0, "Asset translation/scale must be visible and positive")
    asset_box = viewbox(asset_root)
    require(tx + asset_box[2] * sx <= box[0] + box[2] and ty + asset_box[3] * sy <= box[1] + box[3], "Inline vector asset extends outside canvas")


def contract_files(output, result, case):
    contract = case.get("output_contract", {})
    fields = contract.get("required") or list(contract.get("properties", {}))
    resolved = {}
    for field in fields:
        require(field in result, f"Missing output_contract field: {field}")
        if field in NON_FILE_FIELDS:
            continue
        value = result[field]
        if isinstance(value, list):
            require(all(isinstance(item, str) for item in value), f"{field} file array must contain strings")
            resolved[field] = [reference(output, item, field) for item in value]
        elif isinstance(value, str):
            resolved[field] = reference(output, value, field)
    for standard in ("series_config", "style_config", "asset_map", "generation_manifest", "render_manifest"):
        if standard not in resolved:
            resolved[standard] = reference(output, result.get(standard), standard)
    for standard in ("figures", "previews"):
        if standard not in resolved:
            require(isinstance(result.get(standard), list), f"{standard} must be an array")
            resolved[standard] = [reference(output, value, standard) for value in result[standard]]
    return resolved


def validate(output: Path):
    output = output.resolve()
    result = load_json(output / "result.json")
    case = load_json(output / "case.json")
    require(result.get("case_id") == case.get("case_id"), "case_id mismatch")
    require(result.get("status") in STATUSES, "Invalid result status")
    resolved = contract_files(output, result, case)
    require(isinstance(result.get("sources"), list) and isinstance(result.get("uncertainty"), list) and isinstance(result.get("changes"), list), "sources/uncertainty/changes must be arrays")
    if result["status"] == "completed_with_review_items":
        require(result["uncertainty"], "Review-items status requires explicit uncertainty")

    series = load_json(resolved["series_config"])
    style = load_json(resolved["style_config"])
    asset_map = load_json(resolved["asset_map"])
    generation = load_json(resolved["generation_manifest"])
    render = load_json(resolved["render_manifest"])
    for name, config in (("series", series), ("style", style), ("asset map", asset_map), ("generation", generation), ("render", render)):
        require(config.get("case_id") == result["case_id"], f"{name} case_id mismatch")
    require(render.get("renderer") == "CairoSVG" and render.get("renderer_version") == cairosvg.__version__, "Renderer identity/version mismatch")
    require(render.get("series_sha256") == digest(resolved["series_config"]), "Render manifest series hash mismatch")

    assets = {}
    for asset in asset_map.get("assets", []):
        asset_id = asset.get("asset_id")
        require(isinstance(asset_id, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", asset_id), "Unsafe asset ID")
        require(asset_id not in assets, f"Duplicate asset ID: {asset_id}")
        path = reference(output, asset.get("path"), "asset")
        require(digest(path) == asset.get("sha256"), f"Asset hash mismatch: {asset_id}")
        require(asset.get("semantic") and asset.get("source") in {"input", "generated", "derived"}, f"Asset provenance incomplete: {asset_id}")
        assets[asset_id] = {**asset, "resolved_path": path}

    calls = generation.get("calls", [])
    require(isinstance(calls, list), "Generation calls must be an array")
    successful_calls = {}
    for call in calls:
        require(call.get("status") in {"completed", "failed"}, "Unknown generation call status")
        if call["status"] == "failed":
            require(call.get("error"), "Failed generation call lacks error")
            continue
        asset_id = call.get("asset_id")
        require(asset_id in assets, f"Generated asset is unregistered: {asset_id}")
        output_path = reference(output, call.get("output"), "generation output")
        require(output_path == assets[asset_id]["resolved_path"], f"Generation output/asset mismatch: {asset_id}")
        operation = call.get("operation")
        require(call.get("tool") and operation in {"generate", "edit", "reuse", "derive"}, f"Generation operation incomplete: {asset_id}")
        require(isinstance(call.get("prompt"), str), f"Generation prompt missing: {asset_id}")
        if operation in {"generate", "edit"}:
            require(call["prompt"].strip(), f"Model generation prompt empty: {asset_id}")
        references = call.get("reference_assets", [])
        require(isinstance(references, list), f"Generation references invalid: {asset_id}")
        for item in references:
            reference(output, item, "generation reference")
        if operation == "edit":
            require(references, f"Edit call lacks reference: {asset_id}")
        successful_calls.setdefault(asset_id, []).append(call)
    for asset_id, asset in assets.items():
        related = successful_calls.get(asset_id, [])
        require(related, f"Registered asset lacks provenance call: {asset_id}")
        operations = {call["operation"] for call in related}
        if asset["source"] == "generated":
            require(operations & {"generate", "edit"}, f"Generated asset lacks model call: {asset_id}")
        elif asset["source"] == "input":
            require(operations & {"reuse", "derive"}, f"Input asset lacks reuse/derive call: {asset_id}")
        else:
            require(operations & {"derive", "edit"}, f"Derived asset lacks derivation call: {asset_id}")

    allowed_colors = {color.upper() for color in style.get("palette", {}).get("allowed_colors", [])}
    require(allowed_colors and all(re.fullmatch(r"#[0-9A-F]{6}", color) for color in allowed_colors), "Style palette must list six-digit colors")
    fonts = style.get("fonts", {})
    allowed_fonts = {fonts.get("primary"), *fonts.get("fallbacks", [])} - {None}
    require(allowed_fonts, "Approved font family missing")
    min_font_size = float(fonts.get("min_size_px", 0))
    require(min_font_size >= 12, "Minimum font size must be at least 12 px")

    figures = series.get("figures", [])
    require(isinstance(figures, list) and figures, "No figure specifications")
    figure_ids = [figure.get("id") for figure in figures]
    require(len(figure_ids) == len(set(figure_ids)), "Duplicate figure IDs")
    svg_results = [str(path.relative_to(output)) for path in resolved["figures"]]
    png_results = [str(path.relative_to(output)) for path in resolved["previews"]]
    render_by_id = {record.get("figure_id"): record for record in render.get("figures", [])}
    require(set(render_by_id) == set(figure_ids), "Render manifest figure coverage mismatch")
    successful = failed = checked_nodes = 0
    review_figures = 0
    used_assets = set()
    for figure in figures:
        figure_id = figure["id"]
        if figure.get("status") == "failed":
            failed += 1
            require(figure.get("error"), f"Failed figure lacks error: {figure_id}")
            require(render_by_id[figure_id].get("status") == "failed", f"Failed render record mismatch: {figure_id}")
            continue
        require(figure.get("status") in {"completed", "completed_with_review_items"}, f"Unknown figure status: {figure_id}")
        successful += 1
        review_figures += figure["status"] == "completed_with_review_items"
        for key in ("preserve_node_ids", "preserve_edge_ids", "preserve_text"):
            require(key in figure and isinstance(figure[key], list), f"Missing explicit preservation ledger: {figure_id}/{key}")
        svg_path = reference(output, figure.get("svg"), "SVG figure")
        png_path = reference(output, figure.get("png"), "PNG preview")
        require(figure["svg"] in svg_results and figure["png"] in png_results, f"Figure missing from result arrays: {figure_id}")
        width, height = int(figure["width_px"]), int(figure["height_px"])
        require(width > 0 and height > 0 and figure.get("orientation") == orientation(width, height), f"Orientation/dimensions mismatch: {figure_id}")
        source = reference(output, figure.get("source_snapshot"), "source snapshot")
        require(digest(source) == figure.get("source_sha256"), f"Source snapshot hash mismatch: {figure_id}")
        render_record = render_by_id[figure_id]
        require(render_record.get("status") == "completed" and render_record.get("svg") == figure["svg"] and render_record.get("png") == figure["png"], f"Render record mismatch: {figure_id}")
        require(render_record.get("svg_sha256") == digest(svg_path) and render_record.get("png_sha256") == digest(png_path), f"Render hashes mismatch: {figure_id}")
        expected_png = cairosvg.svg2png(url=str(svg_path), output_width=width, output_height=height)
        require(hashlib.sha256(expected_png).hexdigest() == digest(png_path), f"Preview is not an independent render of SVG: {figure_id}")
        with Image.open(png_path) as image:
            image.load()
            require(image.format == "PNG" and image.size == (width, height), f"PNG format/dimensions mismatch: {figure_id}")
        root = ET.parse(svg_path).getroot()
        require(local(root.tag) == "svg" and root.attrib.get("data-figure-id") == figure_id, f"SVG identity mismatch: {figure_id}")
        require(root.attrib.get("data-orientation") == figure["orientation"], f"SVG orientation missing: {figure_id}")
        box = viewbox(root)
        require(box[2] == width and box[3] == height, f"SVG viewBox mismatch: {figure_id}")
        source_root, source_width, source_height = source_dimensions(source)
        if source_width is not None and figure.get("source_role", "existing_figure") != "new_figure_spec":
            require(figure["orientation"] == orientation(source_width, source_height), f"Source orientation changed: {figure_id}")
            require(abs(width / height - source_width / source_height) < 1e-9, f"Source aspect ratio changed: {figure_id}")

        elements = list(root.iter())
        require(not any(local(element.tag) in {"style", "use", "animate", "set"} for element in elements), f"External/CSS/animated SVG constructs prohibited: {figure_id}")
        parent_map = {child: parent for parent in root.iter() for child in parent}
        nodes = [element for element in elements if element.attrib.get("data-role") == "node"]
        edges = [element for element in elements if element.attrib.get("data-role") == "edge"]
        node_ids = [element.attrib.get("data-node-id") for element in nodes]
        edge_ids = [element.attrib.get("data-edge-id") for element in edges]
        require(None not in node_ids and len(nodes) == int(figure["node_count"]) and len(node_ids) == len(set(node_ids)), f"Node count/IDs mismatch: {figure_id}")
        require(Counter(figure["preserve_node_ids"]) == Counter(node_ids), f"Preserved/output node set mismatch: {figure_id}")
        require(Counter(figure["preserve_edge_ids"]) == Counter(edge_ids), f"Preserved/output edge set mismatch: {figure_id}")
        checked_nodes += len(nodes)
        texts = text_elements(root)
        text_values = [text_signature(element)[0] for element in texts]
        require(Counter(figure["preserve_text"]) == Counter(text_values), f"Preserved/output text multiset mismatch: {figure_id}")
        for element in texts:
            require(not hidden(element, parent_map), f"Hidden scientific text: {figure_id}")
            check_text_position(element, parent_map, box)
        for edge in edges:
            require_no_transform(edge, parent_map, "scientific edge")
        if source_root is not None and figure.get("source_role", "existing_figure") != "new_figure_spec":
            source_texts = text_elements(source_root)
            expected_texts = [text_signature(element)[0] for element in source_texts] + figure.get("allowed_new_text", [])
            require(Counter(text_values) == Counter(expected_texts), f"Source text content changed: {figure_id}")
            source_signatures = Counter(text_signature(element) for element in source_texts)
            output_signatures = Counter(text_signature(element) for element in texts)
            for signature, count in source_signatures.items():
                require(output_signatures[signature] >= count, f"Text/subscript structure changed: {figure_id}")
            source_nodes = [element.attrib.get("data-node-id") for element in source_root.iter() if element.attrib.get("data-role") == "node"]
            if source_nodes:
                expected_nodes = source_nodes + figure.get("allowed_new_node_ids", [])
                require(Counter(node_ids) == Counter(expected_nodes), f"Source node set changed: {figure_id}")
            source_edges = {element.attrib.get("data-edge-id"): element.attrib.get("d", "") for element in source_root.iter() if element.attrib.get("data-role") == "edge"}
            if source_edges:
                expected_edges = list(source_edges) + figure.get("allowed_new_edge_ids", [])
                require(Counter(edge_ids) == Counter(expected_edges), f"Source edge set changed: {figure_id}")
                output_edges = {element.attrib.get("data-edge-id"): element.attrib.get("d", "") for element in edges}
                for edge_id, path_data in source_edges.items():
                    require(normalized(output_edges.get(edge_id, "")) == normalized(path_data), f"Source edge geometry changed: {figure_id}/{edge_id}")
        elif figure.get("source_role") != "new_figure_spec":
            if not figure["preserve_text"]:
                require(figure.get("source_has_text") is False, f"Raster text preservation not established: {figure_id}")
            if not figure["preserve_edge_ids"]:
                require(figure.get("source_has_edges") is False, f"Raster edge preservation not established: {figure_id}")

        for element in elements:
            for name, value in style_properties(element):
                value = value.strip()
                if name in {"fill", "stroke", "color", "stop-color"}:
                    if value in {"none", "currentColor", "transparent"} or value.startswith("url("):
                        continue
                    require(re.fullmatch(r"#[0-9A-Fa-f]{6}", value) and value.upper() in allowed_colors, f"Undeclared SVG color {value}: {figure_id}")
                elif name == "font-family":
                    families = {part.strip().strip("'\"") for part in value.split(",")}
                    require(families <= allowed_fonts, f"Undeclared font {families}: {figure_id}")
                elif name == "font-size":
                    match = re.fullmatch(r"([0-9.]+)(px|pt)?", value)
                    require(match, f"Invalid font size {value}: {figure_id}")
                    size = float(match.group(1)) * (4 / 3 if match.group(2) == "pt" else 1)
                    require(size >= min_font_size, f"Font below minimum: {figure_id}: {size}")

        expected_mapping = asset_map.get("figure_assets", {}).get(figure_id, {})
        require(isinstance(expected_mapping, dict), f"Figure asset mapping missing: {figure_id}")
        node_by_id = {node.attrib["data-node-id"]: node for node in nodes}
        for node_id, asset_id in expected_mapping.items():
            require(node_id in node_by_id and asset_id in assets, f"Invalid asset mapping: {figure_id}/{node_id}")
            node = node_by_id[node_id]
            require(node.attrib.get("data-asset-id") == asset_id, f"Node/asset mismatch: {figure_id}/{node_id}")
            images = [element for element in node.iter() if local(element.tag) == "image" and element.attrib.get("data-asset-id") == asset_id]
            vectors = [element for element in node.iter() if element.attrib.get("data-vector-asset") == asset_id]
            require(images or vectors, f"Mapped asset has no displayed geometry: {figure_id}/{node_id}")
            for vector in vectors:
                require(not hidden(vector, parent_map), f"Hidden inline vector asset: {figure_id}/{node_id}")
                require(assets[asset_id]["resolved_path"].suffix.lower() == ".svg", f"Vector registry must reference SVG: {asset_id}")
                asset_root = ET.parse(assets[asset_id]["resolved_path"]).getroot()
                check_vector_transform(vector, parent_map, asset_root, box)
                displayed_geometry = geometry_signature(vector)
                registered_geometry = geometry_signature(asset_root)
                require(displayed_geometry and registered_geometry, f"Empty vector asset geometry: {figure_id}/{node_id}")
                require(displayed_geometry == registered_geometry, f"Inline vector geometry differs from registry: {figure_id}/{node_id}")
            used_assets.add(asset_id)
        for image in [element for element in elements if local(element.tag) == "image"]:
            asset_id = image.attrib.get("data-asset-id")
            require(asset_id in assets, f"Unregistered raster asset instance: {figure_id}")
            require(not hidden(image, parent_map), f"Hidden raster asset: {figure_id}")
            require(float(image.attrib.get("width", "0")) > 0 and float(image.attrib.get("height", "0")) > 0, f"Zero-size raster asset: {figure_id}")
            require_no_transform(image, parent_map, "raster asset")
            x, y = float(image.attrib.get("x", "0")), float(image.attrib.get("y", "0"))
            image_width, image_height = float(image.attrib["width"]), float(image.attrib["height"])
            require(x >= box[0] and y >= box[1] and x + image_width <= box[0] + box[2] and y + image_height <= box[1] + box[3], f"Raster asset extends outside canvas: {figure_id}")
            node = nearest_node(image, parent_map)
            require(node is not None and expected_mapping.get(node.attrib.get("data-node-id")) == asset_id, f"Image does not match node mapping: {figure_id}")
            href = image.attrib.get("href") or image.attrib.get("{http://www.w3.org/1999/xlink}href", "")
            require(href.startswith("data:") and ";base64," in href, f"Raster images must be embedded data URIs: {figure_id}")
            encoded = href.split("base64,", 1)[1]
            require(hashlib.sha256(base64.b64decode(encoded, validate=True)).hexdigest() == assets[asset_id]["sha256"], f"Embedded asset hash mismatch: {figure_id}")
        for vector in [element for element in elements if element.attrib.get("data-vector-asset")]:
            asset_id = vector.attrib["data-vector-asset"]
            require(asset_id in assets, f"Unregistered inline vector: {figure_id}")
            node = nearest_node(vector, parent_map)
            require(node is not None and expected_mapping.get(node.attrib.get("data-node-id")) == asset_id, f"Inline vector does not match node mapping: {figure_id}")
    require(svg_results == [figure["svg"] for figure in figures if figure.get("status") != "failed"], "SVG result order/spec mismatch")
    require(png_results == [figure["png"] for figure in figures if figure.get("status") != "failed"], "PNG result order/spec mismatch")
    if successful:
        require(used_assets == set(assets), f"Registered assets are not all displayed: {sorted(set(assets) - used_assets)}")
    if failed and successful:
        require(result["status"] == "partial", "Partial figure series status mismatch")
    elif failed and not successful:
        require(result["status"] == "failed", "Failed figure series status mismatch")
    elif review_figures:
        require(result["status"] == "completed_with_review_items", "Figure review status not propagated")
    else:
        require(result["status"] in {"completed", "completed_with_review_items"}, "Completed figure series status mismatch")
    report = {"case_id": result["case_id"], "status": result["status"], "figures": len(figures),
              "successful_figures": successful, "failed_figures": failed, "assets": len(assets),
              "checked_nodes": checked_nodes, "generation_calls": len(calls), "all_checks_passed": True}
    (output / "series_validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    global cairosvg, Image
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        import cairosvg as cairo
        from PIL import Image as pillow_image
        cairosvg, Image = cairo, pillow_image
        print(json.dumps(validate(args.output_dir), ensure_ascii=False))
        return 0
    except (ImportError, CheckError, OSError, ValueError, TypeError, KeyError, AttributeError, ET.ParseError, json.JSONDecodeError) as exc:
        try:
            report_path = args.output_dir.resolve() / "series_validation.json"
            report_path.write_text(json.dumps({"all_checks_passed": False, "error": str(exc)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
        print(f"VALIDATION FAILED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
