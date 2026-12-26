#!/usr/bin/env python3
"""Build synthetic old/target/adapted decks for template-audit interface testing."""
from pathlib import Path
import argparse
import json

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.util import Inches, Pt


def set_text(shape, text, size=18):
    shape.text_frame.clear()
    paragraph = shape.text_frame.paragraphs[0]
    run = paragraph.add_run()
    run.text = text
    run.font.name = "DejaVu Sans"
    run.font.size = Pt(size)


def remove_slides(prs):
    for slide_id in list(prs.slides._sldIdLst):
        prs.part.drop_rel(slide_id.rId)
        prs.slides._sldIdLst.remove(slide_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    root = args.output_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise SystemExit("ERROR: output_dir must be empty")
    image = Image.new("RGB", (800, 400), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 780, 380), outline="navy", width=8)
    draw.line((60, 330, 740, 70), fill="orange", width=12)
    figure = root / "source-figure.png"
    image.save(figure)

    source = Presentation()
    source.slide_width, source.slide_height = Inches(10), Inches(7.5)
    slide = source.slides.add_slide(source.slide_layouts[1])
    slide.shapes.title.text = "Old template result"
    slide.placeholders[1].text = "Exact source value: 2.75 units."
    slide.shapes.add_picture(str(figure), Inches(1), Inches(3), Inches(4), Inches(2))
    slide.notes_slide.notes_text_frame.text = "Original speaker notes."
    slide = source.slides.add_slide(source.slide_layouts[1])
    slide.shapes.title.text = "Old template table"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(2)).table
    for row, values in enumerate((("Method", "Value"), ("A", "2.75 units"))):
        for column, value in enumerate(values):
            table.cell(row, column).text = value
    source.save(root / "source.pptx")

    target = Presentation()
    target.slide_width, target.slide_height = Inches(13.333333), Inches(7.5)
    for layout in target.slide_layouts:
        title = next((ph for ph in layout.placeholders if ph.placeholder_format.idx == 0), None)
        if title is not None:
            title.left, title.top = Inches(0.8), Inches(0.35)
            title.width, title.height = Inches(11.7), Inches(0.75)
        for placeholder in layout.placeholders:
            if placeholder.placeholder_format.idx == 1:
                placeholder.left, placeholder.top = Inches(0.8), Inches(1.45)
                placeholder.width, placeholder.height = Inches(6), Inches(4.6)
    sample = target.slides.add_slide(target.slide_layouts[0])
    sample.shapes.title.text = "Target example slide"
    target.save(root / "target.pptx")

    adapted = Presentation(root / "target.pptx")
    remove_slides(adapted)
    content = ["Synthetic migration test", "Exact source value: 2.75 units.", "Synthetic checks do not prove presentation quality."]
    for index in range(3):
        layout = adapted.slide_layouts[0] if index == 0 else adapted.slide_layouts[1]
        slide = adapted.slides.add_slide(layout)
        set_text(slide.shapes.title, ["Adapted cover", "Adapted result", "Adapted limitation"][index], 26)
        try:
            body = slide.placeholders[1]
        except KeyError:
            body = None
        if body is not None:
            set_text(body, content[index], 18)
        if index == 1:
            slide.shapes.add_picture(str(figure), Inches(7.3), Inches(1.6), Inches(4.8), Inches(2.4))
        footer = slide.shapes.add_textbox(Inches(0.8), Inches(7.05), Inches(11.7), Inches(0.22))
        footer.name = "EVIDENCE_FOOTER"
        set_text(footer, "Evidence: synthetic source", 9)
        slide.notes_slide.notes_text_frame.text = "Adapted notes for synthetic template test."
    adapted.save(root / "adapted.pptx")
    plan = {
        "case_id": "synthetic-template-adaptation",
        "slide_limit": 3,
        "default_font": "DejaVu Sans",
        "fonts": {"DejaVu Sans": "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"},
        "slides": [
            {"id": "s1", "layout": "Title Slide"},
            {"id": "s2", "layout": "Title and Content"},
            {"id": "s3", "layout": "Title and Content"},
        ],
    }
    (root / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(root)


if __name__ == "__main__":
    main()
