#!/usr/bin/env python3
"""Create a synthetic PDF and PPTX template; no organizer case or answer is used."""
from pathlib import Path
import argparse
import hashlib
import json
import shutil

EXAMPLES = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise SystemExit("ERROR: output_dir must be empty")
    (output / "sources").mkdir()
    import fitz
    pdf = output / "sources/paper.pdf"
    document = fitz.open()
    page = document.new_page(width=612, height=792)
    page.insert_text((60, 62), "Synthetic Study: Evidence Mapping", fontname="hebo", fontsize=18)
    page.insert_text((60, 122), "Problem: Existing agents often detach slide claims from paper evidence.", fontname="helv", fontsize=12)
    page.insert_text((60, 162), "We propose an evidence-gated slide planning method.", fontname="helv", fontsize=12)
    page = document.new_page(width=612, height=792)
    page.insert_text((60, 92), "Method: Every slide claim must link to a page-specific quotation.", fontname="helv", fontsize=12)
    page.insert_text((60, 132), "An audit checks numeric values and evidence nature.", fontname="helv", fontsize=12)
    page = document.new_page(width=612, height=792)
    page.insert_text((60, 92), "Experiment: The synthetic example includes 5 slides and 8 evidence items.", fontname="helv", fontsize=12)
    page.insert_text((60, 132), "Result: All 5 slides retain page-level evidence.", fontname="helv", fontsize=12)
    page.insert_text((60, 172), "Limitation: This synthetic example does not estimate real presentation quality.", fontname="helv", fontsize=12)
    page.insert_text((60, 212), "Conclusion: Evidence mapping makes slide claims traceable.", fontname="helv", fontsize=12)
    page.draw_circle(fitz.Point(150, 342), 55, color=None, fill=(0, 0.447, 0.698))
    page.draw_circle(fitz.Point(450, 342), 55, color=None, fill=(0.902, 0.624, 0))
    page.draw_line(fitz.Point(215, 342), fitz.Point(380, 342), color=(0.102, 0.102, 0.102), width=6)
    page.draw_line(fitz.Point(380, 342), fitz.Point(360, 327), color=(0.102, 0.102, 0.102), width=6)
    page.draw_line(fitz.Point(380, 342), fitz.Point(360, 357), color=(0.102, 0.102, 0.102), width=6)
    page.insert_text((60, 442), "Fig. 1. Synthetic process from paper evidence to slide claim.", fontname="helv", fontsize=12)
    document.save(pdf)
    document.close()
    from pptx import Presentation
    from pptx.util import Inches
    template = Presentation()
    template.slide_width, template.slide_height = Inches(13.333333), Inches(7.5)
    template.save(output / "sources/template.pptx")
    plan = json.loads((EXAMPLES / "deck_plan.example.json").read_text(encoding="utf-8"))
    plan["template"]["sha256"] = sha(output / "sources/template.pptx")
    plan["sources"]["paper"]["sha256"] = sha(pdf)
    (output / "deck_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    shutil.copyfile(EXAMPLES / "case.json", output / "case.json")
    shutil.copyfile(EXAMPLES / "result.example.json", output / "result.json")
    print(output)


if __name__ == "__main__":
    main()
