#!/usr/bin/env python3
"""Render declared editable SVG figures to exact-size PNG previews with CairoSVG."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path


def sha256(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--series", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        import cairosvg
    except ImportError:
        print("ERROR: CairoSVG is required; install it with python -m pip install cairosvg", file=sys.stderr)
        return 2
    try:
        series_path = args.series.resolve()
        root = args.output_root.resolve()
        series = json.loads(series_path.read_text(encoding="utf-8"))
        records = []
        for figure in series.get("figures", []):
            if figure.get("status") == "failed":
                if not figure.get("error"):
                    raise ValueError(f"Failed figure lacks error: {figure.get('id')}")
                records.append({"figure_id": figure.get("id"), "status": "failed", "error": figure["error"]})
                continue
            svg = (root / figure["svg"]).resolve()
            png = (root / figure["png"]).resolve()
            if not svg.is_relative_to(root) or not png.is_relative_to(root) or not svg.is_file():
                raise ValueError(f"Unsafe or missing figure path: {figure.get('id')}")
            if png.exists() and not args.force:
                raise ValueError(f"Refusing to overwrite {png} without --force")
            png.parent.mkdir(parents=True, exist_ok=True)
            cairosvg.svg2png(url=str(svg), write_to=str(png),
                             output_width=int(figure["width_px"]), output_height=int(figure["height_px"]))
            records.append({"figure_id": figure["id"], "svg": figure["svg"], "png": figure["png"],
                            "svg_sha256": sha256(svg), "png_sha256": sha256(png),
                            "width_px": int(figure["width_px"]), "height_px": int(figure["height_px"]),
                            "status": "completed"})
        manifest_path = root / "render_manifest.json"
        if manifest_path.exists() and not args.force:
            raise ValueError("Refusing to overwrite render_manifest.json without --force")
        manifest = {"schema_version": "1.0", "case_id": series.get("case_id"),
                    "renderer": "CairoSVG", "renderer_version": cairosvg.__version__,
                    "series_sha256": sha256(series_path), "figures": records}
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "completed", "figures": len(records), "render_manifest": str(manifest_path)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
