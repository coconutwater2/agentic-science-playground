# Runtime review and failure contract

The strict machine interface is defined in `docs/CONTRACT.md`; this file summarizes review obligations that automated checks cannot replace. The actual case `output_contract` always takes precedence.

## Status semantics

The strict validator accepts:

| Status | Use only when |
|---|---|
| `completed` | Required artifacts, source/evidence review, real render, per-slide visual review, and independent validation are complete with no unresolved review item. |
| `completed_with_review_items` | Deliverables validate and are usable, but explicit uncertainty or review items remain; `result.uncertainty` must be nonempty. |
| `partial` | A usable main artifact exists but required work is incomplete; plan status is also `partial` and uncertainty explains the gap. |
| `failed` | No usable requested main artifact can be delivered. Preserve actual sources, failure reasons, executed steps, uncertainty, and changes; do not fabricate an empty PPTX. |

Classify the cause separately as missing material, inability to determine a supported fact/target, or runtime failure. A parser failure is not missing scientific content; an unsupported scientific claim is not a software failure.

## Required artifact binding

Unless the actual case specifies other names, root output contains `case.json`, `result.json`, `deck_plan.json`, `evidence_text.json`, `deck_manifest.json`, `render_manifest.json`, `deck.pptx`, `deck.pdf`, `previews/slide-*.png`, `evidence_audit.json`, actual source/template copies, visual assets, and change/review records. All result file references are relative to the output root and must exist when required.

After any deck change, regenerate PDF and PNG and rerun `validate_deck.py`. The render manifest must bind final deck/PDF hashes, and the independent audit must be able to reproduce the PDF and preview pixels. Never deliver previews from an earlier version.

## Evidence audit

For every slide, check:

1. Title, claim, bullets, and visual are supported by their evidence, not merely related to the topic.
2. Exact quote occurs on the declared page; OCR evidence has a real rerunnable artifact.
3. Numbers, units, signs, metric direction, dataset/model/baseline conditions, and qualifiers match.
4. Evidence nature matches claim type; an illustration is not an experiment.
5. Figure crop contains its stated reference and necessary axes/panels/legend/units; caption does not overstate the comparison.
6. Limitations are stated or directly supported; unknowns remain unknown.
7. Derived values, if permitted, are labeled and reproducible from recorded inputs.

## Template and local-edit audit

Generation preserves actual slide dimensions, master/layout/theme, layout names, placeholder hierarchy, and template footer/logo. Adaptation additionally classifies and preserves non-target content. Local edits use expected original text and parent hashes, then compare authorized text and pixel changes. A diff proves edit scope, not scientific quality.

If a required font is missing, record the font and observed export behavior. Do not claim identical rendering because conversion returned zero. Use a fallback only when allowed, name it, and rerender.

## Per-slide visual review

Record in `visual_review.md`:

```markdown
## Slide s3 — specific title
- Evidence checked: source/page/figure, exact values, units, conditions, claim strength.
- Render checked: overflow, overlap, font, contrast, crop, aspect ratio, footer, reading order.
- Changes: observed defect and its local fix.
- Remaining uncertainty: specific item or `none observed in this render`.
```

“All slides look good” without opening every image is not a review. Automated bounds and font-based height estimates cannot detect all collisions, font substitutions, or misleading scientific visuals.
