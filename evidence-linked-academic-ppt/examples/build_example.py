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
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.colors import HexColor
    pdf = output / "sources/paper.pdf"
    c = canvas.Canvas(str(pdf), pagesize=LETTER)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(60, 730, "Synthetic Study: Evidence Mapping")
    c.setFont("Helvetica", 12)
    c.drawString(60, 670, "Problem: Existing agents often detach slide claims from paper evidence.")
    c.drawString(60, 630, "We propose an evidence-gated slide planning method.")
    c.showPage()
    c.setFont("Helvetica", 12)
    c.drawString(60, 700, "Method: Every slide claim must link to a page-specific quotation.")
    c.drawString(60, 660, "An audit checks numeric values and evidence nature.")
    c.showPage()
    c.drawString(60, 700, "Experiment: The synthetic example includes 5 slides and 8 evidence items.")
    c.drawString(60, 660, "Result: All 5 slides retain page-level evidence.")
    c.drawString(60, 620, "Limitation: This synthetic example does not estimate real presentation quality.")
    c.drawString(60, 580, "Conclusion: Evidence mapping makes slide claims traceable.")
    c.setFillColor(HexColor("#0072B2"))
    c.circle(150, 450, 55, stroke=0, fill=1)
    c.setFillColor(HexColor("#E69F00"))
    c.circle(450, 450, 55, stroke=0, fill=1)
    c.setStrokeColor(HexColor("#1A1A1A"))
    c.setLineWidth(6)
    c.line(215, 450, 380, 450)
    c.line(380, 450, 360, 465)
    c.line(380, 450, 360, 435)
    c.setFillColor(HexColor("#1A1A1A"))
    c.drawString(60, 350, "Fig. 1. Synthetic process from paper evidence to slide claim.")
    c.showPage()
    c.save()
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
