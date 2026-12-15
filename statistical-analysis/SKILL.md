---
name: design-aware-scientific-statistics
description: Analyze scientific CSV or read-only SQLite data with explicit data-quality denominators, design-matched independent/paired comparisons, effect sizes, confidence intervals, multiplicity control, correlations, OLS diagnostics, reproducible plots, and restrained interpretation. Use for UCI-style Concrete, Iris, Wine or similar datasets when requested results must include verifiable n, assumptions, units, estimates, uncertainty, code, and source provenance rather than p-values alone.
---

# Design-aware scientific statistics with reproducible evidence

Read the **actual** case and data before choosing an analysis. The current task family uses complete attributed UCI Concrete (1030), Iris (150, explicit bezdek source variant), and Wine (178) snapshots with SQLite databases, but these names and row counts are provenance checks—not a substitute for reading fields, workorders, or `output_contract`.

## Non-negotiable rules

1. Never treat missing, invalid, not measured, or infinite input as zero. Do not silently impute, delete outliers, or deduplicate repeated experimental records.
2. Establish design before testing: independent versus paired/repeated groups, outcome type, unit, row grain, group labels, contrast direction, and whether the task concerns description, association, prediction, or causal effect.
3. Do not choose methods by trying several and retaining the smallest p. The generic `auto` policy is a prespecified robust default, not p-value-driven adaptation.
4. Report the estimand and its direction, valid n, effect magnitude, confidence interval, test statistic, df, raw/adjusted p as applicable, and limitations together. Statistical significance does not establish practical importance, equivalence, or causation.
5. Correct all related post-hoc or correlation p-values within a declared family. Do not imply nominal CIs are multiplicity-adjusted when only p-values use Holm correction.
6. Final `/app/output/result.json` must contain actual `case_id`, every original `output_contract` field, honest status, sources, uncertainty, and change records. Never submit precomputed official answers or invented benchmark gains.

## Resources

- Generic engine: `/skills/weekly-skill/scripts/design_aware_stats.py`
- Fail-closed final validator: `/skills/weekly-skill/scripts/validate_analysis_result.py`
- Complete statistical contract: `/skills/weekly-skill/docs/RULES.md`
- Clearly synthetic interface example: `/skills/weekly-skill/examples/README.md`
- Runtime dependencies: NumPy, pandas, SciPy; Matplotlib when plots are requested. Capture actual versions in the manifest.

Work under `/app/work`, leave `/input` unchanged, and put final results and editable artifacts under `/app/output`. Save an honest partial result early if extraction or analysis may exceed the budget, then improve it. A partial result identifies affected fields and unfinished analyses.

## Procedure

### 1. Read the case contract and inspect the real source

Read `/input/case.json`, `/input/task.md`, data dictionary, workorder, and actual data files. Extract:

- actual `case_id`, every output-contract field and its type;
- requested populations/estimands, variables, groups, contrasts, confidence level, multiplicity scope, plots and acceptable rounding;
- row meaning, natural keys, units, allowed missing tokens, known source variant and expected table/query provenance;
- whether repeated rows are authorized duplicate ingestion artifacts or genuine repeated experiments.

For SQLite, inspect available tables and schema read-only (`sqlite_master`, `PRAGMA table_info`, a bounded preview) before writing the query. Use `mode=ro`; never modify the database. Save the exact table/query and source hash. Query failure is not an empty result. For CSV/PDF materials, inspect the real file and retain source/table/page locators as applicable.

If a field, unit, design or requested output is ambiguous, state the ambiguity and limit the affected analysis. Do not invent a clinical threshold, practical-importance margin, causal design, or grouping.

### 2. Freeze the analysis plan before looking at significance

Write `/app/work/analysis_plan.md` with:

| analysis id | question/estimand | design | fields and units | inclusion/missing rule | groups and contrast | primary method | effect and CI | multiplicity family | diagnostics/plot |
|---|---|---|---|---|---|---|---|---|---|

Select only analyses required by the task. Use `group_order` with every observed group exactly once and set `reference`/`comparison` explicitly for a two-group contrast. Keep direction consistent in tables, plots and prose.

Generic defaults:

- independent numeric two-group mean comparison: Welch t, with comparison−reference mean difference and Welch CI;
- independent numeric three-or-more groups: Welch ANOVA; use pairwise Welch contrasts with Holm p-adjustment if requested;
- ordinal/rank estimand: Mann–Whitney/Kruskal with rank-biserial/epsilon-squared, not a mislabeled mean-based primary effect;
- paired numeric before/after: paired t on after−before differences, with paired mean CI and Cohen $d_z$;
- correlation: Pearson for linear numeric association, Spearman for monotonic/rank association, with pairwise n and declared family adjustment;
- OLS: conditional association only, with residual diagnostics and no causal or out-of-sample claims.

Welch methods do not require equal variances. Shapiro–Wilk and Q-Q plots describe distributional evidence; a nonsignificant normality test does not prove normality, and a significant result alone does not mandate method switching. If the workorder explicitly requires Levene/Bartlett or another assumption test, calculate it with a documented center/alpha and include the result without overwriting the frozen primary method.

### 3. Configure data quality explicitly

Create `/app/work/rules.json` following `docs/RULES.md`. In particular:

- declare every used field's type and unit;
- list actual missing tokens; never add genuine `0` as a sentinel;
- keep `exact_duplicate_action="flag"` unless the workorder explicitly authorizes removal;
- remember `key_columns` only flag duplicates and never auto-collapse samples;
- leave IQR outliers in the analysis; if sensitivity analysis is requested, label its separate rule and compare estimands without selecting the more favorable result;
- set `alpha` once and use it consistently;
- use safe unique analysis IDs and complete typed group ordering.

### 4. Execute and inspect actual outputs

```bash
mkdir -p /app/work /app/output
python3 /skills/weekly-skill/scripts/design_aware_stats.py \
  --rules /app/work/rules.json \
  --output-dir /app/output
```

Prefer a fresh output directory. `--force` is only for a deliberate rerun of this tool's own disposable outputs.

Inspect `data_quality.json`, `data_issues.csv`, `row_audit.csv`, `descriptive.csv`, `inferential.csv`, `analysis_results.json`, `validation.json`, and requested figures. Confirm:

- input rows, excluded exact duplicates and each analysis's valid n reconcile;
- missing/invalid/nonfinite values are visible and no imputation occurred;
- groups and contrast directions match the plan, with no omitted or reused groups;
- test df and CI method match the chosen variance model;
- p-values are finite in $[0,1]$, intervals are ordered, and nonfinite/degenerate cases are null plus an explicit status;
- method-matched effects appear in `inferential.csv`: Hedges g for mean-based two-group comparisons, rank-biserial for Mann–Whitney, epsilon-squared for Kruskal, eta/omega decomposition for ANOVA, and paired $d_z$ for paired t;
- Holm families and unadjusted post-hoc CIs are labeled correctly;
- requested PNGs actually exist, use the same group arrays/order, display units, and are hash-listed;
- OLS has model-level and coefficient rows plus residual plots when requested.

`validation.json.all_checks_passed` establishes internal consistency, not methodological suitability. A successful computation with an insufficient estimand remains a review item.

### 5. Interpret without exceeding the evidence

For each primary conclusion, use this evidence order:

1. **Question and contrast:** which groups/variables and direction, in what unit.
2. **Data basis:** valid n per group/pair/model and consequential exclusions.
3. **Magnitude and precision:** raw estimate, CI, and method-matched effect size; state when an effect CI is approximate or unavailable.
4. **Inference:** named test, statistic, df, p-value, and adjusted p-value/family where applicable.
5. **Diagnostics and limits:** distribution/variance/residual evidence, outliers, missingness, design limitations and unresolved uncertainty.
6. **Practical meaning:** compare with a domain threshold only if supplied by the task or a cited source.

Use calibrated language:

- $p<\alpha$: “在本数据和模型口径下观察到组间差异的统计证据”，随后给出方向和区间；不要写“证明有效”。
- $p\geq\alpha$: “未观察到足够统计证据区分该差异”，不要写“两组相同”或“无效应”；等效性需要专门设计和界值。
- CI 包含零并不自动证明等效；CI 很宽提示估计不精确，不是个体取值范围。
- 大样本的小 p 可伴随很小效应，小样本的大效应也可伴随很宽区间；两者必须同时报告。
- 相关和 OLS 系数是关联，不是因果；$R^2$ 是样本内拟合分解，不是预测性能或机制解释比例。
- 多重比较以校正后 p 和预定义家族为准；不要根据显著性重写主要结局。

Use `summary.md` as generated numeric evidence, but write case-specific interpretation against the actual requested fields rather than dumping all numbers.

### 6. Assemble `result.json` and verify

Retain all standard engine artifacts and any case-specific code/results. Populate the original output contract exactly, adding:

```json
{
  "case_id": "actual case id",
  "status": "completed or completed_with_review_items or partial/failed",
  "sources": [
    {"path": "actual source", "sha256": "actual hash", "locator": "actual SQLite query/table or file locator"}
  ],
  "uncertainty": ["actual limitations, or empty array"],
  "changes": {
    "rules": "rules_resolved.json",
    "data_issues": "data_issues.csv",
    "row_audit": "row_audit.csv"
  }
}
```

The template is not a final answer. Use relative artifact paths that exist beneath `/app/output`. `result.status` must match `analysis_results.status`; result source hashes must include the actual analyzed source. Do not claim `completed` if required analyses are missing or undefined.

Run:

```bash
python3 /skills/weekly-skill/scripts/validate_analysis_result.py \
  --case /input/case.json \
  --output-dir /app/output
```

Require `result_validation.json.all_checks_passed=true`. The validator fails closed on unsupported contracts, missing/wrong file links, missing mandatory artifacts or manifest hashes, path traversal, inconsistent case/status/source hashes, p/CI errors, absent or invalid PNGs, and malformed artifact types. A skipped check is not success.

## Failure handling

| Condition | Required response |
|---|---|
| Empty table or empty analysis subset | Preserve schema, report n=0/insufficient status; do not fabricate estimates |
| Unknown unit or wrong field semantics | Stop affected quantitative interpretation and identify required clarification |
| SQLite connection/table/query failure | Report failed operation and query; never describe it as no observations |
| Excess missingness | Show field/analysis denominators and limits; do not hide complete-case loss |
| Exact or key duplicates | Follow explicit workorder; otherwise flag, especially for genuine repeated Concrete experiments |
| IQR outlier | Retain and report; sensitivity analysis only when requested and separately labeled |
| Zero variance or constant outcome | Return undefined/degenerate status rather than infinite/NaN p-values |
| Too few groups/observations or rank-deficient OLS | Return partial result with affected analysis and n/rank reason |
| Perfect fit | Flag degeneracy; do not claim exceptional scientific performance |
| Unsupported paired/repeated/causal design | Use an appropriate case-specific method or state limitation; do not force independent tests |
| Missing requested output field/material | Mark partial/failed and identify exact gap |

## Boundaries

The generic engine does not provide mixed models, survival analysis, complex survey inference, multiple imputation, equivalence testing, GLMs, machine-learning validation, or causal identification. UCI dataset familiarity does not justify ignoring the case-specific question. Always distinguish measured data, computed statistics, method choices, and interpretation.
