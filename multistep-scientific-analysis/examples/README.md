# 合成多步骤调用示例

本目录全部数据和结果说明均为合成接口样例，不是组织方正式案例、白板或基准答案。

`input.csv` 含 20 行、3 个合成组、1 个缺失响应和 1 条重复 `record_id`。plan 串联清洗、三组 Welch ANOVA、Pearson 相关、三类图和报告数字回填。

```bash
mkdir -p /tmp/multistep-example
python scripts/run_analysis_pipeline.py \
  --plan examples/plan.json \
  --output-dir /tmp/multistep-example
cp examples/case.json /tmp/multistep-example/case.json
cp examples/result.example.json /tmp/multistep-example/result.json
python scripts/validate_pipeline_result.py \
  --output-dir /tmp/multistep-example
```

最终示例包含：

- `steps/clean/cleaned.csv`：19 行清洗表；
- `steps/statistics/`：描述统计、Welch ANOVA、相关和诊断；
- `steps/visualization/`：3 幅图、9 个导出及逐图账本；
- `report.md`：11 个自动数值绑定；
- `pipeline_results.json`、`run_manifest.json`：阶段状态和完整血缘。

恢复检查点：

```bash
python scripts/run_analysis_pipeline.py \
  --plan examples/plan.json \
  --output-dir /tmp/multistep-example --resume
```

`result.example.json` 仅对应本合成合同。实际任务必须根据 `/input/case.json` 修改 case、合同字段、状态、来源、不确定性和变更记录。若报告未完成，应指向 `report_failure.json` 而不是旧 `report.md`。
