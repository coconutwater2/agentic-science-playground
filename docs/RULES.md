# Rule contract for `clean_table.py`

Version 1.0. The cleaner accepts a delimited text table and a UTF-8 JSON rule file. It uses only the Python standard library. Rules are derived from the case workorder and data dictionary; they are not inferred from column names alone.

## Invocation

```bash
python3 /skills/weekly-skill/scripts/clean_table.py \
  --rules /app/work/rules.json \
  --output-dir /app/output
```

The output directory may already exist. Existing generated files cause a refusal unless `--force` is explicitly supplied. `--force` overwrites only known outputs and never deletes unknown files. Preserve the original input separately; never use `--force` as a substitute for review.

## Top-level structure

```json
{
  "schema_version": "1.0",
  "case_id": "copy-the-actual-case-id",
  "source": {},
  "fields": {},
  "duplicates": {},
  "notes": []
}
```

`case_id` must equal `case.json.case_id`. `notes` records scope, unresolved questions, and provenance caveats. `fields` and `duplicates` use **original input column names**.

## Source declaration

| Key | Meaning | Default / constraint |
|---|---|---|
| `path` | Source CSV/TSV path; relative paths resolve from the rule file | Required |
| `encoding` | Python codec used with strict decoding | `utf-8-sig`; no automatic repair |
| `delimiter` | `,`, `tab`, `\t`, `;`, or `|` | `,`; never sniffed |
| `sha256` | Expected source hash | Optional; mismatch aborts |
| `row_id_field` | Original column copied to audit ledgers as `row_id` | Optional; otherwise record locator is used |
| `column_map` | Exact original-header to output-header mapping | `{}`; collisions abort |

A strict decoding error aborts the run. Select an encoding only from file/workorder evidence. Repair mojibake with an explicit `value_map` whose source and rationale are recorded; never run repeated encode/decode guesses on the whole file.

The parser supports CSV quoting. `input_row` is a 2-based **record locator** (header plus one-based data-record index), not necessarily a physical line number when quoted fields contain newlines.

## Field rules

Each key under `fields` is an original column name. Unlisted columns are copied unchanged. All normalization is opt-in except the documented defaults below.

### Text and encoding normalization

| Key | Effect |
|---|---|
| `trim` | Strip leading/trailing whitespace |
| `collapse_whitespace` | Replace internal whitespace runs with one space |
| `unicode_nfkc` | Apply Unicode NFKC; review compatibility-character effects before use |
| `casefold_output` | Casefold the actual output; usually use duplicate-key casefolding instead |
| `value_map` | Exact normalized-source string to output-string mapping |
| `unmapped_action` | For nonempty `value_map`: `preserve` (default), `null`, or `error` |

Every changed value is recorded with its original representation and exact rule reference. A value map is suitable for explicitly documented spelling or encoding repairs; it is not a license to canonicalize scientifically distinct categories.

### Missing and invalid values

| Key | Meaning |
|---|---|
| `missing_tokens` | Exact tokens, evaluated after configured normalization and mapping |
| `missing_action` | `null` (default when a token is recognized), `preserve`, or `error` |
| `empty_is_missing` | Report an empty string as missing even if `""` is not listed |
| `invalid_action` | For failed numeric parsing: `error` (default), `null`, or `preserve` |

`null` is serialized as an empty CSV cell and recorded in `issues.csv`. It is an unresolved value, **not numeric zero and not an imputed value**. A source `0` remains zero. Do not list `0`, `0.0`, or other genuine measurements as missing tokens. Do not use mean, median, group, regression, or forward-fill imputation in this challenge.

### Numeric parsing and units

| Key | Meaning |
|---|---|
| `type` | `string` (default), `decimal`, or `integer` |
| `decimal_separator` | `.` (default) or `,` |
| `thousands_separator` | Explicit separator removed before parsing; unset by default |
| `unicode_minus` | Convert Unicode minus/dash variants to ASCII `-` when `true` |
| `decimal_precision` | Optional exact-arithmetic precision ceiling; omitted means compute the required precision, up to 10000 |
| `unit.scale` | Multiplier in `target = source * scale + offset` |
| `unit.offset` | Offset in the same formula; default `0` |
| `unit.source_unit`, `unit.target_unit` | Required documentation strings whenever conversion is used |
| `output_decimals` | Explicit decimal places; omitted means no rounding |
| `rounding` | Python decimal rounding mode, default `ROUND_HALF_EVEN` |
| `valid_min`, `valid_max` | Inclusive physical/QC bounds in the converted target unit, evaluated before output rounding |
| `out_of_range_action` | `flag` (default), `null`, or `error` |

Only finite ASCII decimal syntax is accepted directly. Non-ASCII digits require explicit NFKC normalization or an exact value map. When a thousands separator is configured, the entire grouped-number grammar is validated before separators are removed: forms such as `12,34`, `1,2,3`, and `1.2.3,4` are rejected rather than reinterpreted. Thousands and decimal separators must be justified by the dictionary/workorder; ambiguous forms must not be guessed. Syntax normalization and lossless fixed-point canonicalization receive issue-ledger entries.

Arithmetic uses `decimal.Decimal`, not binary floats. `unit.scale`, `unit.offset`, `valid_min`, and `valid_max` must be **quoted decimal strings**; unquoted JSON numbers are rejected to prevent binary-float precision loss. Without `output_decimals`, conversion precision is sized for an exact result and inexact/rounded arithmetic aborts (maximum precision 10000). Fixed-point output avoids silent exponent-format changes. `output_decimals` creates an explicit rounding ledger entry and must be authorized by the workorder.

A flagged out-of-range value remains in the clean table under `flag`. `null` is allowed only when the workorder explicitly requires invalidation. Statistical outlier scores alone never justify deletion or capping.

## Duplicate rules

Omit `duplicates` or use `{}` to retain all rows without key matching. Otherwise:

```json
{
  "keys": ["sample_id"],
  "action": "flag",
  "keep": "first",
  "key_normalization": {
    "unicode_nfkc": true,
    "trim": true,
    "collapse_whitespace": true,
    "casefold": true
  },
  "ignore_fields": ["record_id"],
  "conflict_action": "flag",
  "drop_conflicts": false,
  "allow_missing_keys": false
}
```

- `keys` are the real business keys authorized by the dictionary, not a full-row hash.
- `action`: `flag` (default) retains all rows, `drop` removes non-retained rows, and `error` aborts on duplicate groups.
- `keep`: `first` (default), `last`, or `most_complete`; completeness ties retain the earliest record. The choice must match the workorder.
- `key_normalization`: duplicate matching has `trim=true` by default; all other normalizations are opt-in. Output case is not changed by key-only casefolding.
- `ignore_fields`: columns excluded from conflict comparison, in addition to key fields. Use for row identifiers or ingestion metadata only.
- `conflict_action`: `flag` (default) or `error`. Conflicting non-key values are never silently reconciled. With `action="drop"` and `conflict_action="flag"`, the **entire conflicting group is retained** by default.
- `drop_conflicts`: `false` by default. Set to `true` only when the workorder explicitly authorizes discarding non-retained variants even when their values conflict.
- Blank keys are not collapsed unless `allow_missing_keys=true`; this avoids treating all unknown IDs as one sample.

Dropping duplicates requires both an explicit `action="drop"` and a defensible retention rule. `row_audit.csv` records every retained/dropped row and duplicate group. The group ledger distinguishes retained, flagged, and dropped members.

## Outputs

| File | Content |
|---|---|
| `raw_source.<ext>` | Byte-for-byte source snapshot |
| `rules_resolved.json` | Exact rules used |
| `cleaned.csv` | Clean table with mapped headers; unresolved nulls are blank |
| `issues.csv` | Original value, resulting value, issue code, severity, rule basis, record locator |
| `changes.csv` | Every changed cell and dropped-row record |
| `row_audit.csv` | Retention and duplicate-group decision for every row |
| `quality_report.json` | Counts computed from the actual rows and issue ledger |
| `summary.md` | Human-readable report generated from the same counts |
| `validation.json` | Internal round-trip and ledger-count checks |
| `run_manifest.json` | Tool/Python versions, source and rule hashes, artifact hashes, UTC run time |

The cleaner does **not** invent `result.json`. The Agent must populate the actual case's `output_contract` and link these artifacts as appropriate.

## Failure behavior and boundaries

The run aborts on source hash mismatch, strict decode failure, source/rule paths coinciding with output targets, duplicate headers, malformed rows, rule-schema errors, unmapped values configured as errors, invalid numeric values configured as errors, duplicate groups configured as errors, conflicting duplicates configured as errors, inexact conversion without authorized rounding, or artifact self-check failure. It does not silently fall back to another encoding, delimiter, unit, or rule.

The cleaner handles delimited aggregate tables, not PDF/OCR extraction, database administration, inferential statistics, raw experimental reconstruction, or automatic anomaly diagnosis. Empty tables and all-missing columns are valid inputs and must be reported honestly. For unsupported source formats, first create a faithful CSV transcription with source/page references and then apply the cleaner.
