---
name: evidence-linked-scientific-figures
description: 用于科研 CSV/SQLite 数据的可复核可视化、图注、逐图数据账本与发表级导出；当任务要求散点图、箱线图、直方图、柱状图、折线图、相关热图、300 dpi/矢量输出或图中元素与源数据核对时使用。不要用于论文写作、图像后期美化或未提供结构化数据的社会统计。
---

# Evidence-linked scientific figures

## 1. 目标与边界

从实际输入生成可独立复核的图件，而不只描述“建议画什么图”。每幅成功图件必须同时交付：实际图形、绘图代码/配置、独立图注、源记录账本、汇总账本、颜色/形状映射和导出检查。

本 Skill 处理结构化 CSV 和只读 SQLite，支持 `scatter`、`boxplot`、`histogram`、`bar`、`line`、`correlation_heatmap`。不自动绘制饼图、3D 图、双轴图、面积编码比较或统计显著性标记；任务确需这些表达时，先说明其估计量与数据依据，不能用装饰性符号代替计算。

## 2. 先读取实际案例与合同

1. 读取 `/input/case.json`、`/input/task.md`、数据字典和实际材料，确认 `case_id`、所有 `output_contract` 字段、单位、分析目的和目标尺寸。
2. 复制 `/input/case.json` 到 `/app/output/case.json`，保留合同原文。工作文件放在 `/app/work`。
3. 找到实际 CSV/SQLite；不得依据 Concrete、Iris、Wine 标签补造字段、数值或结论。检查表结构和代表性记录，SQLite 必须只读。
4. 确定每幅图的视觉映射、有效样本规则、单位、误差定义、坐标尺度、面板编号和导出规格。配置未明确的单位或统计语义不得猜测。

即使发生失败，也尽早写出诚实的 `result.json` 和部分产物，再诊断修复。最终 `result.json` 必须使用实际 `case_id`，包含原合同全部字段，以及 `status`、`sources`、`uncertainty`、`changes`。

## 3. 冻结数据与绘图规则

从 `examples/rules.json` 复制结构到 `/app/work/rules.json`，按实际字段修改。核心配置：

```json
{
  "schema_version": "1.0",
  "case_id": "ACTUAL_CASE_ID",
  "source": {"format": "csv", "path": "/input/data.csv"},
  "missing_tokens": [""],
  "exact_duplicate_action": "flag",
  "columns": {
    "group": {"type": "category"},
    "value": {"type": "numeric", "unit": "ACTUAL_UNIT"}
  },
  "export": {
    "width_mm": 85,
    "height_mm": 65,
    "dpi": 300,
    "font_family": "DejaVu Sans",
    "font_size": 9,
    "formats": ["png", "pdf", "svg"]
  },
  "plots": [
    {"id": "value_by_group", "type": "boxplot", "x": "group", "y": "value", "panel": "A"}
  ]
}
```

- 源文件和规则文件必须位于输出目录之外；脚本拒绝可能威胁输入的 `--force` 布局。
- `exact_duplicate_action` 只有 `flag` 和 `drop`。只有任务规则明确授权时才选 `drop`；精确重复在数值转换前判定。
- 缺失值不插补。普通图仅排除该图必需映射缺失的行；相关热图逐对使用完整观测。IQR 仅标记，不自动删点。
- `group_order` 若给出，必须恰好覆盖全部实际组；默认数值类别按数值排序，其他类别按带类型键稳定排序。
- 类别显示标签冲突、分析 ID 路径字符、未知图型、非正值对数轴均失败关闭。

详细字段见 `docs/RULES.md`。

## 4. 图型选择

| 数据与目的 | 首选 | 关键约束 |
|---|---|---|
| 两个数值变量的关系 | `scatter` | 点逐一保留源记录；分组同时使用颜色和形状；拟合线仅在请求时添加 |
| 无序组的连续分布 | `boxplot` | 保留离群点；报告每组 n；需要分布形状时增加直方图 |
| 单变量或分组分布 | `histogram` | 所有组共享分箱边界；明确 count 或 density |
| 少数类别的汇总比较 | `bar` | 柱长从零开始；无序类别不用饼图；均值误差仅使用匹配的 SD/SE/t-CI |
| 真正有序时间/序列 | `line` | 按 x 与源记录稳定排序；日期使用显式格式；不把无序类别连成趋势线 |
| 数值变量相关结构 | `correlation_heatmap` | 固定 [-1,1] 色标，显示数值，逐对报告 n；常量或 n<3 为 NA |

不要用双 Y 轴掩盖量纲差异。需要不同量纲时分面或分别出图。超过 6 类发出可读性复核；超过 8 类默认拒绝重复使用同一套颜色/标记映射，优先筛选或分面。

## 5. 字体与可读性检查

1. 默认字体为 DejaVu Sans；中文、希腊字母或特殊符号必须先检查真实字体，不得假设系统有 CJK 字体。
2. 可用 `fc-list :lang=zh family file` 或 `fc-list family file` 发现实际字体，再将真实文件写入 `export.font_path`。不得伪造安装状态。
3. 脚本检查实际字体文件和图内所需字符的 glyph；缺字时该图明确失败，不以方框字冒充成功。
4. 单栏可从 85 mm 宽开始，双栏按任务要求设置；字号至少 7 pt，建议 8–10 pt；DPI 不得低于 300。
5. 颜色采用 Okabe–Ito 调色板；散点/折线叠加形状或线型，箱线/柱状叠加填充纹理。热图按背景明暗切换注释文字颜色。

## 6. 执行与强制重跑

依赖：NumPy、pandas、SciPy、Matplotlib、Pillow。先检查导入；缺失时使用 `python -m pip` 安装。`pdffonts` 用于独立检查 PDF 字体嵌入，缺失时记录“未检查”并将图状态提升为复核，不能声称已验证嵌入。

```bash
python /skills/weekly-skill/scripts/publication_figures.py \
  --rules /app/work/rules.json \
  --output-dir /app/output
```

脚本不覆盖既有产物。需要重跑时优先使用新目录；确需原地重跑才加 `--force`。它仅清理当前规则及旧 manifest 中符合已知命名模式的产物，不使用通配符删除原始数据，不删除未知文件。

单图失败会记录该图错误、清理其残留并保留其他成功图：部分成功为 `partial`，全部失败为 `failed`。全局输入/配置失败返回非零并写 `run_failure.json`；仍需由 Agent 写最终合同结果。

## 7. 必须审阅实际渲染图

逐幅打开 PNG，不得只检查“文件存在”。核对：

- 点、柱、箱、线、热图单元与源数据/汇总账本；
- 分类刻度确实为原类别而非 0、1、2；
- 轴标目、单位、图例、样本量、面板字母、色标范围；
- 线性/对数尺度、显式坐标范围是否遮蔽观测；
- 误差线确为配置中的 SD、SE 或 95% CI；
- 文字未被裁切，深底色上的注释可读，缩放到目标栏宽仍可辨。

如有任务提供的显著性结果，只能在图注中如实说明其检验、方向、校正和对应组；本通用引擎不自动添加星号，不能编造显著性。

## 8. 图注与结构化结果

脚本生成 `captions.md` 和 `visualization_results.json`。图注包含图型、有效 n、分组 n、缺失规则、拟合/汇总/误差定义、色标或分箱说明、源哈希和账本定位。图注可以独立阅读，但不把相关或 OLS 写成因果。

按原 `output_contract` 写 `/app/output/result.json`。标准合同示例：

```json
{
  "case_id": "ACTUAL_CASE_ID",
  "status": "completed_with_review_items",
  "visualization_results": "visualization_results.json",
  "captions": "captions.md",
  "reproducibility_manifest": "run_manifest.json",
  "sources": [{"locator": "ACTUAL_INPUT", "sha256": "ACTUAL_HASH"}],
  "uncertainty": ["ACTUAL_LIMITATION"],
  "changes": [{"step": "data_quality", "detail": "ACTUAL_RULE_AND_COUNT"}]
}
```

如原字段不同，优先原字段；额外字段可保留。路径必须是输出目录内的相对文件路径。`uncertainty` 和 `changes` 不得复制示例文字替代实际记录。

## 9. 最终验证

```bash
python /skills/weekly-skill/scripts/validate_visualization_result.py \
  --output-dir /app/output
```

校验器检查合同字段、状态、路径、源/规则/脚本/字体 provenance、manifest 哈希、PNG 完整解码与 DPI/尺寸、PDF 字体状态、SVG XML、逐图源行，以及重算的柱图汇总/误差、直方图、箱线图、OLS 和逐对相关。

必须取得 `all_checks_passed=true` 后结束。它表示交付在结构和已实现的科学一致性检查上通过，不表示官方分数或所有视觉判断均已自动化；实际 PNG 人工/Agent 审阅仍是必需步骤。
