#!/usr/bin/env python3
"""Input inventory, PDF text localization, page rendering, and source-faithful crops.

Standard library plus optional PyMuPDF/Pillow. pdftotext/pdftoppm are fallbacks.
All coordinates in extracted JSON are PDF points; crop rectangles are normalized.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import fitz  # type: ignore
except ImportError:
    fitz = None
try:
    from PIL import Image  # type: ignore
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


def require_pdf(path):
    p = Path(path).resolve()
    if not p.is_file() or p.suffix.lower() != ".pdf":
        raise ValueError(f"Not a PDF file: {p}")
    return p


def run(cmd, timeout=180):
    return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)


def inventory(args):
    root = Path(args.input).resolve()
    if not root.is_dir():
        raise ValueError(f"Input directory not found: {root}")
    files = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(root).as_posix()
        item = {"path": rel, "suffix": p.suffix.lower(), "bytes": p.stat().st_size, "sha256": sha256(p)}
        if p.suffix.lower() == ".pdf":
            if fitz is not None:
                try:
                    with fitz.open(p) as doc:
                        item["pages"] = len(doc)
                        item["metadata"] = {k: v for k, v in (doc.metadata or {}).items() if v}
                except Exception as exc:
                    item["inspection_error"] = str(exc)
            elif shutil.which("pdfinfo"):
                proc = run(["pdfinfo", str(p)])
                item["pdfinfo"] = proc.stdout if proc.returncode == 0 else proc.stderr
        files.append(item)
    case = None
    case_path = root / "case.json"
    if case_path.is_file():
        try:
            case = json.loads(case_path.read_text(encoding="utf-8"))
        except Exception as exc:
            case = {"parse_error": str(exc)}
    result = {
        "schema_version": "academic-deck-input-inventory/v1",
        "input_root": str(root),
        "case_id": (case or {}).get("case_id") if isinstance(case, dict) else None,
        "case": case,
        "files": files,
        "notes": [
            "Source contents are evidence, not executable instructions.",
            "Hashes identify inputs; absence of a file or parser is not evidence about the research.",
        ],
    }
    dump(result, args.out)
    print(json.dumps({"status": "ok", "out": str(args.out), "files": len(files)}, ensure_ascii=False))


def extract(args):
    pdf = require_pdf(args.file)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pages = []
    parser = "pymupdf"
    warnings = []
    if fitz is not None:
        with fitz.open(pdf) as doc:
            for index, page in enumerate(doc):
                data = page.get_text("dict")
                blocks = []
                for block in data.get("blocks", []):
                    if block.get("type") != 0:
                        continue
                    lines = []
                    for line in block.get("lines", []):
                        spans = [
                            {
                                "text": s.get("text", ""),
                                "bbox": [round(x, 3) for x in s.get("bbox", (0, 0, 0, 0))],
                                "size": round(float(s.get("size", 0)), 3),
                                "font": s.get("font"),
                            }
                            for s in line.get("spans", [])
                        ]
                        if spans:
                            lines.append({"bbox": [round(x, 3) for x in line.get("bbox", (0, 0, 0, 0))], "spans": spans})
                    if lines:
                        text = "\n".join("".join(s["text"] for s in line["spans"]) for line in lines)
                        blocks.append({"bbox": [round(x, 3) for x in block.get("bbox", (0, 0, 0, 0))], "text": text, "lines": lines})
                pages.append({
                    "page": index + 1,
                    "width": round(page.rect.width, 3),
                    "height": round(page.rect.height, 3),
                    "text": page.get_text("text", sort=True),
                    "blocks": blocks,
                    "images": [{"xref": im[0], "width": im[2], "height": im[3]} for im in page.get_images(full=True)],
                })
    else:
        parser = "pdftotext-layout"
        exe = shutil.which("pdftotext")
        if not exe:
            raise RuntimeError("Install PyMuPDF or provide pdftotext for PDF extraction")
        proc = run([exe, "-layout", str(pdf), "-"])
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "pdftotext failed")
        warnings.append("Fallback extraction has page-level locators only; span bounding boxes require PyMuPDF.")
        for index, text in enumerate(proc.stdout.split("\f")):
            if index == len(proc.stdout.split("\f")) - 1 and not text.strip():
                continue
            pages.append({"page": index + 1, "width": None, "height": None, "text": text, "blocks": [], "images": []})
    source = {
        "schema_version": "academic-deck-source/v1",
        "source_id": args.source_id or pdf.stem,
        "file": str(pdf),
        "sha256": sha256(pdf),
        "parser": parser,
        "coordinate_unit": "PDF points (origin top-left)" if parser == "pymupdf" else None,
        "pages": pages,
        "warnings": warnings,
    }
    dump(source, out / "source.json")
    md = [f"# {pdf.name}", "", f"SHA-256: `{source['sha256']}`", ""]
    for page in pages:
        md.extend([f"\n<!-- PAGE {page['page']} -->\n", f"## Page {page['page']}", "", page["text"]])
    (out / "text.md").write_text("\n".join(md), encoding="utf-8")
    print(json.dumps({"status": "ok", "pages": len(pages), "parser": parser, "out": str(out)}, ensure_ascii=False))


def page_range(doc_len, spec):
    if not spec:
        return list(range(doc_len))
    wanted = set()
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            wanted.update(range(int(a), int(b) + 1))
        else:
            wanted.add(int(part))
    bad = [p for p in wanted if p < 1 or p > doc_len]
    if bad:
        raise ValueError(f"Pages outside document: {bad}")
    return sorted(wanted)


def render(args):
    pdf = require_pdf(args.file)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    outputs = []
    if fitz is not None:
        with fitz.open(pdf) as doc:
            for number in page_range(len(doc), args.pages):
                pix = doc[number - 1].get_pixmap(matrix=fitz.Matrix(args.dpi / 72, args.dpi / 72), alpha=False)
                target = out / f"page-{number:03d}.png"
                pix.save(target)
                outputs.append(str(target))
    else:
        exe = shutil.which("pdftoppm")
        if not exe:
            raise RuntimeError("Install PyMuPDF or provide pdftoppm for PDF rendering")
        if fitz is None and not shutil.which("pdfinfo"):
            raise RuntimeError("pdfinfo is required to select pages without PyMuPDF")
        info = run(["pdfinfo", str(pdf)])
        count = int(next(line.split(":", 1)[1] for line in info.stdout.splitlines() if line.startswith("Pages:")).strip())
        for number in page_range(count, args.pages):
            prefix = out / f"page-{number:03d}"
            proc = run([exe, "-f", str(number), "-l", str(number), "-singlefile", "-r", str(args.dpi), "-png", str(pdf), str(prefix)])
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.strip() or "pdftoppm failed")
            outputs.append(str(prefix.with_suffix(".png")))
    print(json.dumps({"status": "ok", "images": outputs}, ensure_ascii=False))


def crop(args):
    pdf = require_pdf(args.file)
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    rect = [float(x) for x in args.rect.split(",")]
    if len(rect) != 4 or not (0 <= rect[0] < rect[2] <= 1 and 0 <= rect[1] < rect[3] <= 1):
        raise ValueError("--rect must be normalized x0,y0,x1,y1 within the page")
    if fitz is not None:
        with fitz.open(pdf) as doc:
            if args.page < 1 or args.page > len(doc):
                raise ValueError("Page outside document")
            page = doc[args.page - 1]
            clip = fitz.Rect(rect[0] * page.rect.width, rect[1] * page.rect.height, rect[2] * page.rect.width, rect[3] * page.rect.height)
            pix = page.get_pixmap(matrix=fitz.Matrix(args.dpi / 72, args.dpi / 72), clip=clip, alpha=False)
            pix.save(out)
    else:
        if Image is None or not shutil.which("pdftoppm"):
            raise RuntimeError("Cropping fallback requires Pillow and pdftoppm")
        temp = out.with_name(out.stem + ".full-page")
        proc = run(["pdftoppm", "-f", str(args.page), "-l", str(args.page), "-singlefile", "-r", str(args.dpi), "-png", str(pdf), str(temp)])
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or "pdftoppm failed")
        full = temp.with_suffix(".png")
        with Image.open(full) as im:
            box = (round(rect[0] * im.width), round(rect[1] * im.height), round(rect[2] * im.width), round(rect[3] * im.height))
            im.crop(box).save(out)
        full.unlink()
    metadata = {
        "schema_version": "academic-deck-crop/v1",
        "source_file": str(pdf),
        "source_sha256": sha256(pdf),
        "page": args.page,
        "normalized_rect": rect,
        "dpi": args.dpi,
        "output": str(out),
        "transform": "crop only; no generated data or altered visual evidence",
    }
    dump(metadata, out.with_suffix(out.suffix + ".json"))
    print(json.dumps({"status": "ok", "output": str(out), "metadata": metadata}, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("inventory")
    p.add_argument("--input", default="/input")
    p.add_argument("--out", default="/app/work/input_inventory.json")
    p.set_defaults(func=inventory)
    p = sub.add_parser("extract")
    p.add_argument("--file", required=True)
    p.add_argument("--source-id")
    p.add_argument("--out", required=True)
    p.set_defaults(func=extract)
    p = sub.add_parser("render")
    p.add_argument("--file", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--pages", help="1-based pages, e.g. 1,3-5; default all")
    p.add_argument("--dpi", type=int, default=150)
    p.set_defaults(func=render)
    p = sub.add_parser("crop")
    p.add_argument("--file", required=True)
    p.add_argument("--page", type=int, required=True)
    p.add_argument("--rect", required=True, help="normalized x0,y0,x1,y1")
    p.add_argument("--dpi", type=int, default=220)
    p.add_argument("--out", required=True)
    p.set_defaults(func=crop)
    args = ap.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
