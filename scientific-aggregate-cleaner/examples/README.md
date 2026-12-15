# Synthetic minimum invocation example

**This is a synthetic interface example, not an official case, formal test output, or prepared answer.** The five-row input demonstrates authorized rules only; it does not establish scientific defaults for other data.

## Input and call

- Input: `examples/input.csv`
- Rules: `examples/rules.json`
- Synthetic case contract: `examples/case.json`
- Source unit: µg/L; authorized target unit: mg/L; scale: 0.001
- `-999` is a declared missing token for this example only.
- `S-01` and `s-01` are the same example business key after trim/casefold; the first record is retained.

From the Skill root, run:

```bash
python3 scripts/clean_table.py \
  --rules examples/rules.json \
  --output-dir /app/work/example-output
```

To exercise the final validator, copy the illustrative `result.example.json` to that output directory as `result.json` and run:

```bash
cp examples/result.example.json /app/work/example-output/result.json
python3 scripts/validate_result.py \
  --case examples/case.json \
  --output-dir /app/work/example-output
```

In an official run, use `/app/output` and populate the actual case contract rather than copying this example.

## Illustrative cleaned output

The actual generated `cleaned.csv` is expected to contain:

```csv
record_id,sample_id,mean_concentration_mg_L,reported_n
r1,S-01,1.500,2
r2,S-02,,3
r3,S-03,1.200,4
r5,S-04,,5
```

The two blank concentration cells have different source causes: record `r2` is a declared missing token, while `r5` is an invalid numeric token. Neither is zero or imputed. Record `r4` is dropped only because the example explicitly configures duplicate dropping; `row_audit.csv` retains its disposition.

## Illustrative quality result

The run is expected to report 5 input rows, 4 output rows, 1 missing cell, 1 invalid numeric cell, 1 duplicate group, 1 dropped duplicate row, 3 unit-converted cells, and 9 total issue records. Informational issue records include numeric-separator removal, conversions, and retained-duplicate provenance; they are not errors.

`result.example.json` shows how the two synthetic contract fields and the required audit metadata fit together. Official outputs may have different contract fields and must use actual input paths and hashes.
