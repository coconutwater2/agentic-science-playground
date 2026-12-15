---
name: checkpointed-multistep-scientific-analysis
description: 用于科研 CSV/SQLite 数据的导入、清洗、统计、可视化与报告数字自动回填，尤其适用于要求跨阶段哈希血缘、失败隔离、检查点恢复和可复跑报告的多步骤分析。不要用于仅需单张图、单次统计检验、论文写作或没有实际数据文件的问答。
---

# Checkpointed multistep scientific analysis

## 1. 目标与交付边界

在同一输出目录中执行真实链路：

```text
只读导入 → 清洗 → 统计分析和/或可视化 → 报告数字回填 → 跨阶段验证
```

后续阶段必须读取上游实际产物，不得把同一原始文件分别手算后拼接。每个阶段保留规则、输入哈希、结果、状态、日志和 manifest；报告数字只能由 JSON Pointer 从当前阶段 JSON 回填。

本 Skill 适用于结构化 CSV 和 SQLite。清洗支持字段映射、类型/单位、缺失、范围与主键重复；统计支持描述、独立组比较、相关、配对和 OLS；可视化支持散点、箱线、直方图、汇总柱、折线和相关热图。复杂实验设计、因果推断、多面板自动排版和论文写作不在通用规则内。

## 2. 读取真实案例与输出合同

1. 读取 `/input/case.json`、`/input/task.md`、数据字典和实际材料，确认真实 `case_id`、全部 `output_contract` 字段、单位、任务边界和所需产物。
2. 检查 CSV 编码/分隔符或 SQLite 表结构。不得根据 Concrete、Iris、Wine 标签补造字段、样本量或结论。
3. 在 `/app/work` 编写 plan、各阶段规则和报告模板。原始 plan、源文件、原始规则及模板必须位于 `/app/output` 之外。
4. 优先先运行完整链路，再复制实际 `case.json` 到输出目录并写 `result.json`。输出目录若非空，脚本会拒绝普通运行，防止意外覆盖。

即使失败也要保留结构化状态。全局失败写 `pipeline_failure.json` 并撤销旧成功合同；阶段失败写阶段记录和 `pipeline_results.json`；报告失败写 `report_failure.json`，不得保留旧 `report.md` 冒充当前结果。

## 3. 冻结多步骤 plan

以 `examples/plan.json` 为模板：

```json
{
  "schema_version": "1.0",
  "case_id": "ACTUAL_CASE_ID",
  "source": {"format": "sqlite", "path": "/input/data.db", "table": "observations"},
  "steps": [
    {"id": "clean", "type": "clean", "rules": "clean.json"},
    {"id": "statistics", "type": "statistics", "rules": "statistics.json",
     "depends_on": ["clean"],
     "source_from": {"step": "clean", "artifact": "cleaned.csv"}},
    {"id": "visualization", "type": "visualization", "rules": "visualization.json",
     "depends_on": ["clean"],
     "source_from": {"step": "clean", "artifact": "cleaned.csv"}}
  ],
  "report": {"template": "report.template.md",
             "depends_on": ["clean", "statistics", "visualization"]}
}
```

规则：

- `clean`、`statistics`、`visualization` 阶段 ID 必须安全、唯一，且不能使用保留名 `00_import` 或 `pipeline`。
- 所有依赖必须是已经排列在前面的真实阶段；前向依赖和循环直接拒绝。
- `source_from.step` 必须同时列入 `depends_on`，其 artifact 必须在上游当前 manifest 中且哈希一致。不得用目录中遗留文件作为上游。
- 无 `source_from` 的阶段读取隐式导入 CSV。SQLite 仅允许单条 `SELECT/WITH` 或一个表名，使用 `mode=ro`，保留数据库快照和查询文本。
- CSV 分隔符可为单字符或 `tab`，导入时统一规范化。清洗原规则中的 `column_map`、`row_id_field` 等字段会保留。
- 统计与可视化的 `columns` 必须使用清洗后的字段名；清洗已删除重复时，下游通常设 `exact_duplicate_action=flag`，避免重复执行另一套删除口径。

## 4. 阶段分析要求

### 清洗

先声明字段类型、缺失 token、非法值、单位转换、有效范围和重复键。缺失不插补；IQR 只标记。只有任务明确授权时才删除后续精确重复，保留原始行、变更和行审计。

### 统计

根据真实设计预设分析，不按 Shapiro 结果选购检验。独立数值组默认 Welch；报告估计方向、有效 n、效应量、区间和多重性。相关与 OLS 不作因果解释。详细接口参照 `examples/statistics.json`。

### 可视化

图型必须匹配数据结构。每图保留源记录和汇总账本、图注、单位、n、误差定义和映射。位图至少 300 dpi，另导出 PDF/SVG。必须打开实际 PNG 检查类别标签、裁切、色标、误差线和可读性，不能只检查文件存在。

## 5. 报告数字回填

报告模板使用 RFC 6901 JSON Pointer 指向当前阶段结果：

```markdown
- 输入行数：{{ /clean/input_rows }}。
- 清洗行数：{{ /clean/output_rows }}。
- Welch ANOVA：F={{ /statistics/analyses/1/statistic | .6f }}，
  p={{ /statistics/analyses/1/p_value | .6e }}。
- 图中有效行数：{{ /visualization/figures/0/data_rows }}。

![Response distributions](steps/visualization/response_boxplot.png)
```

指针以 `/` 开头；数组索引只能是 `0` 或无前导零的非负整数。`/a/~1b` 表示键 `a/b`，`~0` 表示 `~`。模板中的数组位置必须与规则中的分析/图顺序一致。

- 不加格式时，浮点数使用 12 位有效数字；可用 `.6f`、`.6e` 等 Python 格式。
- 缺失指针、非法格式、残留 `{{...}}` 或缺失本地图链接会使报告失败，不写入猜测值。
- 图注自动追加；图片和链接使用相对输出根目录的路径。
- 报告和绑定先写候选文件，成功后才原子发布。`report_bindings.json` 记录每个指针、原值、格式和渲染文本。

## 6. 执行、恢复与状态

依赖：NumPy、pandas、SciPy、Matplotlib、Pillow；清洗器还使用 Python 标准库。`pdffonts` 可用时检查 PDF 字体嵌入，不可用必须记录复核项。

```bash
python /skills/weekly-skill/scripts/run_analysis_pipeline.py \
  --plan /app/work/plan.json \
  --output-dir /app/output
```

恢复未完成运行：

```bash
python /skills/weekly-skill/scripts/run_analysis_pipeline.py \
  --plan /app/work/plan.json \
  --output-dir /app/output --resume
```

恢复前逐一验证导入元数据/哈希、阶段规则、源文件、脚本指纹、关键 manifest 文件、全部阶段产物哈希和主结果状态。任何不符都重新执行该阶段，而不是复用旧结果。完整重跑用 `--force`；不要与 `--resume` 同时使用。

状态含义：

- `completed`：全部成功且无复核项；
- `completed_with_review_items`：全部成功但存在质量、字体或分析复核项；
- `partial`：至少一个实质阶段成功，另有失败/跳过或报告未完成；
- `failed`：没有实质阶段成功。

`partial` 返回码为 0 以保留后续处理空间；整体 `failed` 返回 1；全局配置/导入错误返回 2。返回码不替代 JSON 状态。

## 7. 最终 result.json

按原 `output_contract` 写字段，以下为合成示例的标准映射：

```json
{
  "case_id": "ACTUAL_CASE_ID",
  "status": "completed_with_review_items",
  "cleaned_data": "steps/clean/cleaned.csv",
  "pipeline_results": "pipeline_results.json",
  "report": "report.md",
  "reproducibility_manifest": "run_manifest.json",
  "sources": [{"locator": "ACTUAL_SOURCE", "sha256": "ACTUAL_HASH"}],
  "uncertainty": ["ACTUAL_LIMITATION"],
  "changes": [{"stage": "clean", "detail": "ACTUAL_RULE_AND_ROW_EFFECT"}]
}
```

若报告未完成，指向 `report_failure.json` 并说明缺失范围，不得引用旧 `report.md`。没有清洗阶段时按真实产物调整合同，不创建空文件凑字段。所有路径必须是输出目录内的相对路径。

## 8. 最终独立校验

```bash
python /skills/weekly-skill/scripts/validate_pipeline_result.py \
  --output-dir /app/output
```

校验器重新检查合同、全局失败标记、根/阶段 manifest、导入元数据、直接依赖、源血缘、阶段指纹、关键产物、跨阶段行数、状态，以及报告模板独立重渲染和本地资源链接。

必须取得 `all_checks_passed=true`。它表示当前交付通过已实现的结构与数值一致性检查，不表示官方评分或替代实际图形与科学解释复核。
