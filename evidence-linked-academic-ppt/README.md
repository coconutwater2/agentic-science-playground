# Evidence-Locked Academic Slides

An Agent Skill for template-preserving academic PPT generation, starting-deck adaptation, and reversible local editing. It links actual PDF evidence to native editable PowerPoint content and independently checks the final render and version scope.

## Included resources

- `SKILL.md`: default Agent procedure, scientific safeguards, and failure semantics.
- `docs/CONTRACT.md`: strict page-plan, evidence, output, and audit interface.
- `scripts/extract_pdf.py`: page-specific PDF text and OCR-needed status.
- `scripts/build_deck.py`: actual master/layout-based generation and starting-deck adaptation.
- `scripts/render_deck.py`: LibreOffice PDF, 120-dpi PNG previews, and artifact hashes.
- `scripts/validate_deck.py`: independent evidence, contract, editability, overflow, crop, and render audit.
- `scripts/apply_edits.py`, `diff_versions.py`, `rollback_version.py`: guarded versions, text/pixel diffs, and non-destructive rollback.
- `scripts/source_tool.py`, `deck_tool.py`: supplemental source localization, template inspection, and flexible layout/edit operations.
- `examples/`: synthetic text-only examples and generators; no organizer case or prepared formal answer.

## Dependencies

Python 3, `python-pptx>=1.0,<2`, `PyMuPDF>=1.24,<3`, Pillow, LibreOffice, and Poppler (`pdftoppm`; `pdftotext`/`pdfinfo` for fallbacks). Python packages are listed in `requirements.txt`. PyMuPDF also generates the synthetic example PDF, so ReportLab is not required.

Check installed tools before attempting installation. If a dependency or renderer is unavailable, retain the editable partial result and record exactly which downstream check could not run.

## Minimal strict workflow

The actual case contract is authoritative. Copy the real case, PDFs, and template/starting deck into the output root, then prepare `deck_plan.json` and `result.json` according to `docs/CONTRACT.md`.

```bash
export SKILL_DIR=/skills/weekly-skill
mkdir -p /app/work /app/output/sources
cp /input/case.json /app/output/case.json
# Copy actual source/template files into /app/output/sources without changing them.

python "$SKILL_DIR/scripts/extract_pdf.py" \
  --pdf /app/output/sources/paper.pdf \
  --output /app/output/evidence_text.json

python "$SKILL_DIR/scripts/deck_tool.py" inspect \
  --file /app/output/sources/template.pptx \
  --out /app/work/template_inspection.json

python "$SKILL_DIR/scripts/build_deck.py" \
  --plan /app/output/deck_plan.json --output-root /app/output
python "$SKILL_DIR/scripts/render_deck.py" \
  --deck /app/output/deck.pptx --output-root /app/output
python "$SKILL_DIR/scripts/validate_deck.py" \
  --output-dir /app/output
```

Open every preview and record scientific and visual review separately. After any change, rerender and revalidate so that manifest hashes and preview pixels bind to the final deck. The builder and renderer have explicit `--force` options for intentional replacement and invalidate stale audits.

For versioned text edits, use `apply_edits.py` with the parent deck hash and expected run text, then `render_deck.py`, `diff_versions.py`, and `validate_deck.py`. `rollback_version.py` restores a selected version as a new directory rather than deleting history. See `examples/edit_plan.example.json` and `prepare_edit.py`.

## Runnable synthetic example

From the submission root:

```bash
OUT="$(mktemp -d)"
python examples/build_example.py "$OUT"
python scripts/extract_pdf.py --pdf "$OUT/sources/paper.pdf" --output "$OUT/evidence_text.json"
python scripts/build_deck.py --plan "$OUT/deck_plan.json" --output-root "$OUT"
python scripts/render_deck.py --deck "$OUT/deck.pptx" --output-root "$OUT"
python scripts/validate_deck.py --output-dir "$OUT"
```

The example generates a three-page synthetic source PDF and five-slide editable deck. It is an interface test, not a scientific result or baseline comparison.

## Verification approach

The strict validator rechecks:

- dynamic output-contract fields/types/paths and case ID;
- source/template/plan/deck/PDF/PNG hashes;
- exact page-localized evidence quotes and optional reproducible OCR artifacts;
- evidence nature, numeric value/unit pairs, required mainline slide kinds, and notes;
- actual layout names, native editable title/bullets, preserved starting-deck content, and PPTX ZIP integrity;
- explicit fonts and estimated wrapped text height, bounds, and generated/preserved overlap;
- figure reference inside the crop, regenerated source-crop bytes, embedded image bytes, and aspect ratio;
- fresh LibreOffice rendering of the delivered PPTX and pixel-exact regeneration of previews from the delivered PDF.

These checks do not prove semantic sufficiency, scientific presentation quality, or absence of every PowerPoint-specific rendering difference. The Agent must compare claims with actual source context and open every final PNG.

## Local verification performed

Three synthetic interface workflows were run without organizer cases:

1. The strict workflow produced five PPTX slides, five PDF pages, and five PNGs; all eight evidence items and all strict independent checks passed. The result and conclusion previews were visually inspected.
2. A guarded edit changed only authorized slide `s2`; text and pixel diffs agreed, and strict revalidation passed. A non-destructive rollback then passed full validation.
3. The supplemental generic workflow produced a two-slide PPTX/PDF/PNG set with zero basic-QA errors/warnings; a title/notes-only edit left slide 1 unchanged. Both initial previews were visually inspected.

These results establish tool executability and artifact binding only. No official hidden-case result, quality gain, efficiency gain, or benchmark score is claimed.
