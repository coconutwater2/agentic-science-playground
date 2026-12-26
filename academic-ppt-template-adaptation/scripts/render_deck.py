#!/usr/bin/env python3
"""Render PPTX through LibreOffice to PDF and per-slide PNGs with provenance."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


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
        path.write_text(json.dumps({"all_checks_passed": False, "error": "Render rebuild in progress or failed"}, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deck", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        import fitz
        output = args.output_root.resolve()
        output.mkdir(parents=True, exist_ok=True)
        invalidate_audits(output)
        deck = args.deck.resolve()
        require = lambda condition, message: (_ for _ in ()).throw(ValueError(message)) if not condition else None
        require(deck.is_relative_to(output) and deck.is_file(), "Deck must be inside output root")
        libreoffice = shutil.which("libreoffice")
        pdftoppm = shutil.which("pdftoppm")
        require(libreoffice and pdftoppm, "LibreOffice and pdftoppm are required")
        pdf = output / (deck.stem + ".pdf")
        previews = output / "previews"
        require(args.force or not pdf.exists(), "Refusing to overwrite PDF without --force")
        if args.force and pdf.exists():
            pdf.unlink()
        subprocess.run([libreoffice, "--headless", "--convert-to", "pdf", "--outdir", str(output), str(deck)], check=True, capture_output=True, text=True, timeout=120)
        require(pdf.is_file(), "LibreOffice did not create PDF")
        if args.force and previews.is_dir():
            for path in previews.glob("slide-*.png"):
                path.unlink()
        previews.mkdir(exist_ok=True)
        subprocess.run([pdftoppm, "-png", "-r", "120", str(pdf), str(previews / "slide")], check=True, capture_output=True, text=True, timeout=120)
        document = fitz.open(pdf)
        images = sorted(previews.glob("slide-*.png"), key=lambda path: int(path.stem.split("-")[-1]))
        require(len(images) == len(document), "PDF/PNG page count mismatch")
        manifest = {"schema_version": "1.0", "case_id": json.loads((output / "deck_manifest.json").read_text())["case_id"],
                    "deck": str(deck.relative_to(output)), "deck_sha256": sha(deck),
                    "pdf": str(pdf.relative_to(output)), "pdf_sha256": sha(pdf), "page_count": len(document),
                    "previews": [{"path": str(path.relative_to(output)), "sha256": sha(path)} for path in images],
                    "renderer": subprocess.run([libreoffice, "--version"], capture_output=True, text=True).stdout.strip(),
                    "rasterizer": "pdftoppm", "raster_dpi": 120}
        (output / "render_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": "completed", "pages": len(document), "pdf": str(pdf), "previews": len(images)}))
        return 0
    except (ImportError, OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
