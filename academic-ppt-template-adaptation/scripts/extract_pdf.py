#!/usr/bin/env python3
"""Extract page-specific text and image status from a real PDF without inventing OCR."""
import argparse
import hashlib
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        import fitz
        pdf = args.pdf.resolve()
        document = fitz.open(pdf)
        if document.needs_pass:
            raise ValueError("Encrypted PDF requires an authorized password; no text was fabricated")
        pages = []
        for index, page in enumerate(document):
            text = page.get_text("text", sort=True)
            images = len(page.get_images(full=True))
            status = "completed" if len(text.strip()) >= 20 else "needs_ocr"
            if status == "needs_ocr" and images == 0:
                status = "no_extractable_content"
            pages.append({"page": index + 1, "text": text, "image_count": images, "status": status})
        result = {"schema_version": "1.0", "source_path": pdf.name,
                  "source_sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
                  "extractor": "PyMuPDF", "extractor_version": fitz.VersionBind,
                  "page_count": len(document), "pages": pages,
                  "uncertainty": ["Pages marked needs_ocr require the case-provided OCR tool; extracted text alone is insufficient."]}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"pages": len(pages), "needs_ocr": sum(p["status"] == "needs_ocr" for p in pages), "output": str(args.output)}))
        return 0
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
