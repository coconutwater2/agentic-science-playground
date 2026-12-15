#!/usr/bin/env python3
"""Build a synthetic, reuse-only editable SVG series; no model call is claimed."""
from pathlib import Path
import argparse
import shutil

EXAMPLES = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("output_dir", type=Path)
args = parser.parse_args()
out = args.output_dir.resolve()
out.mkdir(parents=True, exist_ok=True)
if any(out.iterdir()):
    raise SystemExit("ERROR: output_dir must be empty")
for directory in ["sources", "assets", "figures", "previews"]:
    (out / directory).mkdir()
for figure in ["figure_a", "figure_b"]:
    shutil.copyfile(EXAMPLES / f"input_svg/{figure}.svg", out / f"sources/{figure}.svg")
for asset in ["cell", "molecule"]:
    shutil.copyfile(EXAMPLES / f"assets/{asset}.svg", out / f"assets/{asset}.svg")
for source, target in [("series.example.json", "series.json"), ("style.example.json", "style.json"),
                       ("asset_map.example.json", "asset_map.json"), ("generation.example.json", "generation_manifest.json"),
                       ("case.json", "case.json"), ("result.example.json", "result.json")]:
    shutil.copyfile(EXAMPLES / source, out / target)
specs = {
    "figure_a": {
        "title": "Original figure A",
        "nodes": [("n_input", "cell", 110, 300, 115, "Input"), ("n_process", "molecule", 510, 300, 480, "Process"), ("n_output", "cell", 890, 300, 895, "Output")],
        "edges": [("e_input_process", "M300 390 H490"), ("e_process_output", "M690 390 H880")]
    },
    "figure_b": {
        "title": "Original figure B",
        "nodes": [("n_control", "cell", 100, 300, 102, "Control"), ("n_measure", "molecule", 510, 300, 505, "Measure"), ("n_report", "cell", 890, 300, 902, "Report")],
        "edges": [("e_control_measure", "M290 390 H500"), ("e_measure_report", "M700 390 H880")]
    }
}
for figure_id, spec in specs.items():
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="800" viewBox="0 0 1200 800" data-figure-id="{figure_id}" data-orientation="landscape" font-family="DejaVu Sans">',
             '<rect width="1200" height="800" fill="#FFFFFF"/>',
             f'<text x="70" y="70" font-size="30" fill="#1A1A1A">{spec["title"]}</text>']
    for edge_id, path in spec["edges"]:
        parts.append(f'<path data-role="edge" data-edge-id="{edge_id}" d="{path}" fill="none" stroke="#1A1A1A" stroke-width="5" stroke-linecap="round"/>')
    for node_id, asset_id, x, y, text_x, label in spec["nodes"]:
        parts.append(f'<g data-role="node" data-node-id="{node_id}" data-asset-id="{asset_id}">')
        parts.append(f'<g data-vector-asset="{asset_id}" transform="translate({x} {y}) scale(0.9)">')
        if asset_id == "cell":
            parts.append('<circle cx="100" cy="100" r="86" fill="#0072B2" stroke="#1A1A1A" stroke-width="5"/><circle cx="100" cy="100" r="34" fill="#E69F00" stroke="#1A1A1A" stroke-width="4"/>')
        else:
            parts.append('<path d="M100 18 L174 60 L174 140 L100 182 L26 140 L26 60 Z" fill="#E69F00" stroke="#1A1A1A" stroke-width="5"/><circle cx="74" cy="88" r="20" fill="#0072B2"/><circle cx="126" cy="112" r="20" fill="#009E73"/>')
        parts.append("</g>")
        parts.append(f'<text x="{text_x}" y="530" font-size="24" fill="#1A1A1A">{label}</text></g>')
    parts.append("</svg>")
    (out / f"figures/{figure_id}.svg").write_text("\n".join(parts) + "\n", encoding="utf-8")
print(out)
