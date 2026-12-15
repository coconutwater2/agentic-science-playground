# Synthetic multistep analysis report

This report is generated entirely from the synthetic interface example. It is not an official case result.

## Provenance and data quality

- Input rows: {{ /clean/input_rows }}.
- Cleaned rows: {{ /clean/output_rows }}.
- Quality issues: {{ /clean/issue_total }}.
- Statistical analysis rows: {{ /statistics/quality/analysis_rows_after_exact_deduplication }}.

## Statistical results

The prespecified three-group Welch ANOVA has statistic {{ /statistics/analyses/1/statistic | .6f }} and p = {{ /statistics/analyses/1/p_value | .6e }}. Its eta squared is {{ /statistics/analyses/1/eta_squared | .6f }}. The overall response-predictor Pearson correlation is {{ /statistics/analyses/2/rows/0/estimate | .6f }}, with n = {{ /statistics/analyses/2/rows/0/n }}.

The first boxplot uses {{ /visualization/figures/0/data_rows }} complete mapped observations. The scatter plot uses {{ /visualization/figures/1/data_rows }} observations. These statements are rendered from the stage outputs rather than entered manually.

## Figures

![Synthetic response distributions](steps/visualization/response_boxplot.png)

![Synthetic association](steps/visualization/predictor_response_scatter.png)

![Synthetic group means](steps/visualization/response_mean_bar.png)
