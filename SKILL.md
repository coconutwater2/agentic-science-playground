---
name: scientific-aggregate-cleaner
description: Clean published scientific aggregate-table transcriptions under an explicit data dictionary and cleaning workorder, with loss-aware unit conversion, missing/invalid value handling, duplicate-key adjudication, cell-level provenance, and independently checked quality reports. Use for CSV/TSV tables or PDF/document tables requiring faithful transcription; especially when missing sentinels, encoding faults, units, QC bounds, duplicates, statistics, or plots must be reconciled without imputation.
---

# Scientific aggregate cleaning with auditable rules

Apply this Skill to the **actual case files**, not to the topic label or a remembered example. The cases contain published aggregate-table transcriptions with injected storage/encoding faults. They are not raw experiments. The workorder and data dictionary are the governing sources.

## Non-negotiable constraints

1. Do not impute missing or invalid source values. Do not turn missing, below detection, not measured, not reported, or invalid values into zero. Preserve semantic distinctions in the issue ledger.
2. Do not infer population statistics, reconstruct raw observations, or run hypothesis tests from published summaries. Use only aggregate calculations explicitly requested and supported by reported fields.
3. Do not silently repair encoding, delimiters, units, identifiers, outliers, or duplicates. Every transformation needs a rule and source basis.
4. Do not delete or cap a value merely because a statistical rule flags it. Apply physical/QC bounds and the workorder; unresolved conflicts remain visible.
5. Do not overwrite `/input`, invent a `quality-gold.md`, fabricate a score, or submit a prepared answer. There is no promised runtime gold file.
6. The final `/app/output/result.json` must contain the actual `case_id`, **every field in the original `output_contract`**, and honest status, sources, uncertainty, and change records.

## Runtime layout and resources

- Read-only inputs: `/input/case.json`, `/input/task.md`, and the materials actually present under `/input`.
- Skill root: `/skills/weekly-skill`.
- Scratch/transcription/rules: `/app/work`.
- Final editable artifacts: `/app/output`.
- Cleaner: `/skills/weekly-skill/scripts/clean_table.py`; standard library only.
- Final validator: `/skills/weekly-skill/scripts/validate_result.py`.
- Detailed configuration: `/skills/weekly-skill/docs/RULES.md`.
- Synthetic interface example: `/skills/weekly-skill/examples/README.md`; it is not a formal case or answer.

Work within the case budget. Save an honest partial `result.json` after the initial inventory if extraction or cleaning may be lengthy, then replace it with improved actual results. Never leave placeholders in a purported completed result.

## Procedure

### 1. Establish the contract and evidence hierarchy

Read `case.json`, `task.md`, the workorder, data dictionary, and table/material files before editing data. Extract:

- `case_id` and every `output_contract` field, preserving names and requested types;
- each table's grain (what one row represents), column semantics, source unit, allowed missing tokens, valid range, and required output unit/precision;
- natural/business keys and the specified duplicate retention rule;
- requested statistics, plots, code execution, or database fields;
- required source locators and acceptable uncertainty.

Use this precedence when instructions conflict: **explicit case workorder > data dictionary and metric QC rules > case output contract/task > this Skill's safe defaults**. Record any material conflict in `uncertainty`; do not silently choose a convenient interpretation.

Inventory input paths and compute SHA-256 hashes. If the source is a PDF or document, use the provided extraction/rendering tools and inspect the actual page. Retain PDF page/table/row locators and a faithful UTF-8 CSV transcription under `/app/work`; do not infer values from labels or OCR guesses. If extraction is uncertain, mark the affected cells for review.

### 2. Write a field-rule crosswalk before cleaning

Create `/app/work/field_rules.md` or a structured equivalent with one row per source field:

| source field | output field | meaning / row grain | source unit | target unit | missing semantics | valid/QC rule | duplicate role | action | source locator |
|---|---|---|---|---|---|---|---|---|---|

Include exact sentinel spellings and distinguish a reported zero from an empty or sentinel cell. Include unit identities as well as conversions (for example, an authorized identity still needs a rule). Do not infer units from similar magnitudes.

Translate the crosswalk into `/app/work/rules.json`. Set `case_id` from the case, declare the exact source encoding/delimiter, and use original column names in `fields` and `duplicates`. See `docs/RULES.md` for the complete schema.

Key rules:

- List every authorized missing token in that field's `missing_tokens`; use `missing_action="null"` only when the workorder wants an unresolved blank.
- For malformed numeric source values, prefer the workorder's explicit action. `invalid_action="null"` leaves a blank plus an issue record; it never imputes.
- Declare `thousands_separator`, `decimal_separator`, Unicode-minus handling, and rounding only when justified.
- Express conversion as `target = source * scale + offset`, with source/target units and exact quoted decimal scale/offset. Bounds apply in the target unit before output rounding. Numeric syntax accepts ASCII digits directly; authorize NFKC or an exact value map before using non-ASCII digits.
- Use `out_of_range_action="flag"` unless the workorder explicitly orders invalidation. A blank after invalidation remains unresolved.
- Repair a documented mojibake token with an exact `value_map`; record the evidence. If the encoding or mapping is not defensible, stop that transformation and report uncertainty.
- Configure duplicate matching with real keys. Casefold/trim for matching only when authorized. Blank keys must not collapse into one group. Conflicting duplicate values require review; with `action="drop"`, the entire conflicting group remains unless the workorder separately authorizes `drop_conflicts=true`. Never pick a value solely because it looks plausible.

### 3. Run and inspect

```bash
mkdir -p /app/work /app/output
python3 /skills/weekly-skill/scripts/clean_table.py \
  --rules /app/work/rules.json \
  --output-dir /app/output
```

The cleaner refuses unsafe overwrites. Use a fresh output directory while iterating, or use `--force` only after confirming that the generated targets are disposable and the source is preserved.

Inspect `issues.csv`, `changes.csv`, `row_audit.csv`, `quality_report.json`, and `validation.json`; do not merely check the process exit code. Confirm that:

- original and cleaned values agree with the field crosswalk;
- blanks in numeric outputs are unresolved source values, not zeros;
- unit conversion applies only to the intended fields and has the correct direction;
- no duplicate was dropped without the workorder's retention basis;
- conflicting duplicates, missing keys, invalid values, and out-of-range observations are separately visible;
- `validation.json.all_checks_passed` is `true`.

If the case requires behavior outside the rule contract, preserve the same audit fields in a case-specific script under `/app/work` and copy the executable code to `/app/output`. Do not weaken a rule or edit an output ledger by hand to make counts agree.

### 4. Perform only supported downstream work

Use cleaned aggregate values for requested sums, differences, transpositions, or other deterministic calculations. State the row set and denominator for each calculation. Treat reported sample sizes and reported uncertainty as published fields, not as newly observed raw data.

When a plot is requested, choose it from the variable types and comparison goal: categorical group comparisons generally use bars, ordered/time series use lines/points, and distributions require actual distributional observations rather than fabricated summaries. Do not draw error bars without reported variability or plot unresolved blanks as zero. Save plotting code, data, and a real PNG/PDF preview when applicable. Publication-quality styling is not the goal; axis units and source fidelity are mandatory.

For a failed query, unsupported calculation, unreadable source, unknown unit, or ambiguous key, report the failure separately from a valid zero or an empty result. A partial deliverable must identify the completed subset and exact limits.

### 5. Assemble the actual case result

Retain the standard cleaner artifacts in `/app/output`:

- `cleaned.csv` and byte-for-byte `raw_source.<ext>`;
- `rules_resolved.json`, `issues.csv`, `changes.csv`, and `row_audit.csv`;
- `quality_report.json`, `summary.md`, `validation.json`, and `run_manifest.json`;
- any requested statistics, plots, editable source, rendered previews, or case-specific code.

Populate `result.json` with the original contract fields and these audit metadata (additional case fields remain exactly as requested):

```json
{
  "case_id": "actual case id",
  "status": "completed_with_review_items",
  "sources": [
    {"path": "actual input path", "sha256": "actual hash", "locator": "actual table/page/field"}
  ],
  "uncertainty": ["actual unresolved item, or use an empty list"],
  "changes": {
    "rules": "rules_resolved.json",
    "cell_ledger": "changes.csv",
    "row_audit": "row_audit.csv"
  }
}
```

Do not paste the generic template into the final result. Fill every contract field with actual output, a truthful null where the contract permits it, or a partial-status explanation. Use relative artifact paths that exist. Distinguish material absence, inability to judge, and execution failure. Do not claim `completed` when required fields or review items remain unresolved.

The quality report must be generated from final artifacts, not typed independently. If downstream processing changes cleaned data after the cleaner run, rerun the cleaner/validation so all hashes and counts describe the delivered version.

### 6. Independently validate before finishing

```bash
python3 /skills/weekly-skill/scripts/validate_result.py \
  --case /input/case.json \
  --output-dir /app/output
```

Require `result_validation.json.all_checks_passed=true`. The validator fails closed on missing standard artifacts, unavailable source hashes, unsupported nonempty contract schemas, missing contract fields, declared-type/nested-required violations, inconsistent ledger recounts, failed pipeline checks, or hash mismatches. If an unusual contract remains unsupported, adapt the validator's explicit schema parser or perform and document an independent equivalent check; never treat a skipped check as success.

Finally compare the actual output files with the task: requested analyses are present, source locators are usable, unresolved items are explicit, and no credentials or nonexistent benchmark results appear.

## Failure handling

| Condition | Required response |
|---|---|
| Empty table | Preserve headers; report zero input/output rows and do not invent observations |
| Entire field missing/invalid | Retain field, record each unresolved cell, do not impute |
| Unknown or mixed unit without a rule | Stop conversion for affected cells; report unit uncertainty |
| Strict decoding failure or corrupt file | Preserve bytes/hash; do not try silent codec fallbacks |
| Mojibake without documented mapping | Preserve token and request review; do not guess repaired text |
| Blank duplicate key | Retain row and flag missing key; do not collapse blank IDs |
| Conflicting duplicate group | Follow workorder; otherwise flag and retain for review |
| Out-of-range but plausible observation | Flag and retain unless explicit invalidation is ordered |
| Missing required material | Mark partial/failed, identify the absent path and affected contract fields |
| Permission/tool failure | Preserve completed artifacts, state the failed operation; never claim success |

## Boundaries

This Skill is optimized for deterministic cleaning of published aggregate tables. It does not perform statistical imputation, inferential modeling, raw-data reconstruction, database administration, or experimental design. PDF transcription and requested plots/statistics are supported only with case evidence. A self-check establishes internal consistency, not scientific truth beyond the supplied sources.
