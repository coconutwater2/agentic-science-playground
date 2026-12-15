# 可视化配置与核验规则

## 1. 数据源和行级规则

`source.format=csv` 支持 `path`、`encoding`、`delimiter`；相对路径以规则文件目录为基准。`source.format=sqlite` 要求 `table` 或 `query` 二选一。表名经双引号转义，查询只允许单条 `SELECT/WITH`，连接 URI 使用 `mode=ro`。

可选 `source.sha256` 固定输入版本；实际 SHA-256 不符即失败。源文件与规则文件不得位于输出目录内。每次运行保留 `raw_source.<suffix>` 和 `raw_rules.json`。

`columns` 声明 `numeric` 或 `category` 及可选 `unit`。`missing_tokens` 与列级 `missing_tokens` 在数值转换前识别；非法数值、无穷值分别记录，不插补。`analysis_data.csv` 保留 `__source_record__`：CSV 首行数据为 2，SQLite 查询首行为 1。

精确重复基于除源记录外的原始整行。`flag` 保留，`drop` 仅删除后续精确副本。IQR 围栏在精确去重后的分析行上计算，只写问题记录，不触发删点。

## 2. 通用绘图字段

每个 `plots[]` 需要：

- `id`：匹配 `^[A-Za-z_][A-Za-z0-9_]*$`，用于安全文件名；
- `type`：六种支持图型之一；
- `panel`：可选 A–Z 或 A0–Z9 风格面板标记；
- `title`、`x_label`、`y_label`：可选显示文本；默认轴标题来自字段与单位；
- `group_order`：可选完整类别顺序，不能漏组、重复或引入不存在的组；
- `x_scale`、`y_scale`：`linear` 或 `log`；对数轴所有相关值必须为正；
- `x_min/x_max/y_min/y_max`：可选视图范围，范围外观测数写入警告；
- `width_mm/height_mm/dpi/font_size/formats`：覆盖导出默认值。

默认导出 85 × 65 mm、300 dpi、9 pt、PNG/PDF/SVG。PNG 保持实际画布尺寸并检查元数据和完整解码；PDF 使用 TrueType 字体嵌入设置，并用 `pdffonts` 检查；SVG 保留文本并解析 XML。无法调用 `pdffonts` 时字体状态为 null，图状态为 `completed_with_review_items`。

## 3. 散点图与折线图

```json
{"id":"xy", "type":"scatter", "x":"cement", "y":"strength", "group_by":"class", "fit_line":false}
```

`scatter` 和 `line` 均接受 `group_by`。每组使用不同颜色与 marker；折线另用 line style。折线按 x、`__source_record__` 稳定排序。`line` 可设 `x_type=datetime` 和 `datetime_format`，解析失败即报错，不把无序类别隐式转成时间。

`fit_line=true` 仅计算整体一元 OLS：$y=\beta_0+\beta_1x$。需要至少 3 行且 x 方差非零。汇总账本记录截距、斜率和样本内 $R^2$；y 方差为零时 $R^2$ 为 null/NA 并警告。拟合不表示因果关系，也不提供预测区间或残差诊断。

## 4. 箱线图与直方图

`boxplot` 需要分类 `x` 和数值 `y`。箱体为线性分位数 Q1/中位数/Q3，须和离群点采用 Matplotlib `boxplot` 默认定义；账本另记录 n、最小值和最大值。IQR 质量标记不改变输入。

`histogram` 需要数值 `x`，可选 `group_by`。`bins` 默认为 10，也可给整数或边界数组；所有组共用全数据边界。`density=false` 记录计数，`true` 记录密度。账本逐组给出左右边界和高度。

## 5. 柱状图与误差线

```json
{"id":"means", "type":"bar", "x":"class", "y":"strength", "aggregate":"mean", "error":"ci95"}
```

`aggregate` 为 `mean`、`median`、`sum`、`count` 或 `none`。`none` 要求每类恰好一行；`count` 明确统计类别行数，不要求 y 非缺失，轴标为 Count of rows。柱长起点始终为零；非零显式基线产生警告，零基线柱图禁止对数 y 轴。

`error` 为 `none`、`sd`、`se`、`ci95`，且非 `none` 仅允许 `aggregate=mean`。对每组有效观测 $x_i$：

$$
\bar{x}=\frac{1}{n}\sum_i x_i,\qquad s=\sqrt{\frac{\sum_i(x_i-\bar{x})^2}{n-1}}
$$

- `sd`：$s$，表示观测离散程度；
- `se`：$s/\sqrt{n}$；
- `ci95`：$t_{0.975,n-1}s/\sqrt{n}$，为均值的双侧 95% t 区间半宽。

$n<2$ 时误差为 null 并警告。不得把 SD 称为 CI，也不得把这些误差套用于中位数、和或计数。

## 6. 相关热图

```json
{"id":"corr", "type":"correlation_heatmap", "variables":["cement","slag","strength"], "method":"pearson"}
```

`method` 为 `pearson` 或 `spearman`。每个单元独立排除该对缺失值并记录 n；n<3 或零方差产生 NA。色标固定 [-1,1]，显示两位数值，Pearson 标为 r，Spearman 标为 ρ。相关不表示因果。

## 7. 可读性与映射

默认颜色为 Okabe–Ito。散点/折线以 marker/线型提供冗余编码，箱线/柱状以 hatch 提供冗余编码。超过 6 类警告；超过 8 类默认失败。只有明确 `allow_many_categories=true` 才允许重复映射，并记录重新设计的警告。

字体文件、字体 SHA-256、绘图脚本 SHA-256、Python/NumPy/pandas/SciPy/Matplotlib/Pillow 版本均写入 manifest。SVG 元数据日期与 PDF 创建/修改日期固定为空，SVG hash salt 固定，以支持重复运行的逐文件比较。

## 8. 输出账本与状态

每幅成功图具有：

- `<id>.png/.pdf/.svg`；
- `figure_data/<id>_source.csv`：该图实际使用的源行；
- `figure_data/<id>_summary.csv`：分箱、五数摘要、汇总/误差、拟合或相关；
- `visual_mappings`：颜色、marker、线型、hatch 和 n；
- 独立图注和坐标/导出元数据。

其他文件包括质量表、行审计、问题表、分析表、原始快照、规则快照、图注、内部校验和复算 manifest。

`completed` 表示全部图成功且无复核项；`completed_with_review_items` 表示全部图成功但有质量/可读性/字体检查事项；`partial` 表示至少一幅成功且至少一幅失败；`failed` 表示没有成功图。失败记录必须包含错误且无导出文件，不能将部分输出包装成完整成功。

## 9. 不适用与人工确认

本引擎不自动选择统计检验、不生成显著性星号、不提供多面板自动网格、双轴、饼图、地理比例尺或图片后期处理。任务要求这些元素时，需使用有数据依据的扩展流程并保留同等证据。

类别很多、长标签、复杂中文排版、双轴需求、显著性标记和截断坐标都需要实际渲染复核。若输入缺少单位、误差语义或目标尺寸，必须记录假设或请求人工确认，而不是默认为科学事实。
