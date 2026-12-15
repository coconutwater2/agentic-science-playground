# `design_aware_stats.py` 规则与统计口径

版本 1.0。脚本面向已经明确研究问题、字段语义和设计结构的 CSV 或 SQLite 数据。它执行确定性计算，不根据 p 值自动挑选“显著”方法，也不替代研究设计判断。

## 调用与依赖

```bash
python3 /skills/weekly-skill/scripts/design_aware_stats.py \
  --rules /app/work/rules.json \
  --output-dir /app/output
```

运行依赖为 Python 3、NumPy、pandas、SciPy；请求图形时还需要 Matplotlib。实际版本写入 `run_manifest.json`。Statsmodels 仅用于开发期独立数值核对，不是运行依赖。

已有生成文件会触发拒绝。`--force` 仅清理本工具已知产物、旧 manifest 中位于输出根目录的文件和旧原始快照，不删除 `result.json` 或未知文件。正式复跑优先使用新的空目录。

## 顶层配置

```json
{
  "schema_version": "1.0",
  "case_id": "actual case id",
  "source": {},
  "missing_tokens": [""],
  "exact_duplicate_action": "flag",
  "key_columns": [],
  "alpha": 0.05,
  "columns": {},
  "analyses": [],
  "uncertainty": []
}
```

`alpha` 同时控制均值差、均值、Hedges g、配对 $d_z$ 和相关系数区间；置信水平为 $100(1-\alpha)\%$。每个 `analysis.id` 必须唯一并匹配 `^[A-Za-z_][A-Za-z0-9_]*$`，因为 ID 用于安全的图形文件名。

## 数据源与字段

### CSV

```json
{
  "format": "csv",
  "path": "/app/work/source.csv",
  "encoding": "utf-8-sig",
  "delimiter": ",",
  "sha256": "optional expected hash"
}
```

编码、分隔符和缺失标记必须来自实际文件或工单，不进行编码猜测。CSV 的 `source_record` 是表头后的 2 起始记录定位，不等同于含引号换行时的物理行号。

### SQLite

```json
{
  "format": "sqlite",
  "path": "/input/actual.sqlite",
  "table": "actual_table"
}
```

或使用一个 `query` 替代 `table`：

```json
{
  "format": "sqlite",
  "path": "/input/actual.sqlite",
  "query": "SELECT * FROM measurements ORDER BY record_id"
}
```

数据库以 `mode=ro` 打开，只允许一个只读 `SELECT`/`WITH` 查询。`table` 与 `query` 必须二选一。查询文本、数据库路径和字节哈希均进入证据文件。数据库连接失败、表缺失或查询失败不会被解释为零行。

### 字段声明

```json
{
  "group": {"type": "category", "role": "independent group"},
  "response": {"type": "numeric", "unit": "MPa", "role": "outcome"},
  "ordinal_score": {"type": "numeric", "ordinal": true, "unit": "score"}
}
```

所有分析字段必须存在于数据中。数值字段使用显式类型转换；非法文本、正负无穷和缺失分别记录为 `INVALID_NUMERIC`、`NONFINITE_NUMERIC` 和 `MISSING`，然后作为未解析缺失排除出相关计算。不会用 0、均值、中位数或模型进行插补。

## 数据质量口径

- `exact_duplicate_action="flag"` 为默认值；只有明确工单才能设为 `drop`，此时仅删除后续完全相同的原始行。
- 精确重复在数值转换前判定，因此原始文本 `01` 与 `1` 不会仅因数值相同而被合并。
- `key_columns` 仅提供主键重复和缺失标记，不自动按键去重。UCI Concrete 中相同配比/龄期记录可能是真实重复实验，不能因整行相似就擅自删除。
- 数值字段以线性分位数计算 $Q_1,Q_3$ 和 $IQR$，围栏为 $[Q_1-1.5IQR,Q_3+1.5IQR]$。越界仅记录 `OUTLIER_IQR`，永不自动删除、盖帽或改变原值。
- 每个分析使用自身所需字段的完整观测；每个分组、变量对或回归都单独报告 $n$，不能沿用输入总行数冒充有效样本量。

## 描述统计 `describe`

```json
{
  "id": "response_by_group",
  "type": "describe",
  "variables": ["response"],
  "group_by": "group"
}
```

省略 `variables` 时分析所有声明为数值的字段。省略 `group_by` 时输出总体行；指定时输出各观测组行。字段包括有效 $n$、缺失数、均值、样本标准差（$n-1$）、标准误、均值 t 区间、最小值、线性 $Q_1$/中位数/$Q_3$、最大值、IQR、偏度、超额峰度和 Shapiro–Wilk 结果。

Shapiro 只在 $3\leq n\leq5000$ 且分布非恒定的情况下计算。它是分布诊断之一，不是自动切换检验的开关。均值区间是估计均值的区间，不是个体观测范围。

## 独立组比较 `compare`

```json
{
  "id": "species_comparison",
  "type": "compare",
  "variable": "petal_length",
  "group_by": "species",
  "group_order": ["setosa", "versicolor", "virginica"],
  "method": "auto",
  "post_hoc": "welch_t",
  "plot": true
}
```

### 组别与方向

- `group_order` 若提供，必须唯一且与观测组集合完全一致；漏组、额外组或重复组会中止，防止把三组分析静默变成两组。
- 若省略，按类型和值确定性排序，不依赖未加 `ORDER BY` 的 SQLite 返回顺序。
- 内部保留类型，数值 `1` 与文本 `"1"` 不会合并；若显示标签因此冲突则要求先显式重编码。
- 两组时 `reference` 与 `comparison` 决定差值方向：**comparison − reference**。缺省为排序后的第二组减第一组。所有均值差、Hedges g 和秩双列相关均遵循该方向。

### 方法

- `auto`：数值独立两组使用 Welch t；声明 `ordinal=true` 的两组使用 Mann–Whitney；三个及以上数值组使用 Welch ANOVA。
- 可显式指定 `welch_t`、`student_t`、`mannwhitney`、`oneway`、`welch_anova` 或 `kruskal`。两组和多组方法不能混用。
- Student t 的 p 值、自由度和均值差区间都使用 pooled variance；Welch t 使用 Welch–Satterthwaite 自由度和区间，二者不混搭。
- Welch ANOVA 使用组大小/组方差加权和校正分母自由度。任一组方差为零时不伪造有限结果。
- `oneway` 为普通单因素方差分析；`kruskal` 为 Kruskal–Wallis 秩检验。非参数检验不是“小样本正态性失败后的自动替代品”，须与研究问题和估计目标一致。

### 效应量与区间

- 两组始终给出原始量纲均值差及相应 t 区间；零方差导致区间不可定义时保留空值并标记状态。
- `cohens_d` 使用 pooled SD；`hedges_g` 使用小样本修正 $J=1-3/[4(n_1+n_2)-9]$。g 的区间为明确标注的大样本正态近似。
- Mann–Whitney 主效应为秩双列相关 $2U/(n_1n_2)-1$；均值差和 Hedges g 只是补充，不会在校平表中替代秩效应。
- 普通 ANOVA 给出 $\eta^2$ 和未截断的 $\omega^2$；Welch ANOVA 的原始 $\eta^2$ 为描述性分解。Kruskal 主效应为 $\epsilon^2=(H-k+1)/(N-k)$。
- `post_hoc` 支持 `welch_t` 或 `mannwhitney`，对该分析全部两两对比的 p 值作 Holm 校正。事后区间仍为单次名义区间，**未作多重性校正**，不能与 Holm 决策当作完全等价的不确定性指标。

箱线图直接使用检验的相同数组、组别和顺序，标签含有效 $n$。

## 相关分析 `correlation`

```json
{
  "id": "feature_correlations",
  "type": "correlation",
  "variables": ["x1", "x2", "y"],
  "methods": ["pearson", "spearman"]
}
```

每个变量对使用成对完整观测并报告 $n$。Pearson 给出 $r$，Spearman 给出 $\rho$；区间采用 Fisher-z 近似，$n\leq3$ 或 $|r|=1$ 时明确标为不可定义。Spearman 区间在小样本或有大量并列秩时近似程度有限。

每种方法在自己的全部变量对家族内分别进行 Holm 校正。相关不代表因果，相关区间不是预测区间。

## 配对分析 `paired`

```json
{
  "id": "pre_post",
  "type": "paired",
  "column_a": "before",
  "column_b": "after",
  "method": "paired_t"
}
```

差值固定为 `column_b - column_a`，使用完整配对，报告差值描述、均值 t 区间、配对 t 检验和 Cohen $d_z=\bar d/s_d$ 及其大样本近似区间。

通用引擎不输出 Wilcoxon 的均值差/t 区间替代物。若工单要求 Wilcoxon，应另写案例专用流程，明确 Hodges–Lehmann 位置估计、其区间和符号秩效应，不能沿用本模块的配对 t 口径。

## OLS 回归 `regression`

```json
{
  "id": "strength_model",
  "type": "regression",
  "x": ["cement", "slag", "age"],
  "y": "strength",
  "plot": true
}
```

使用全部预测变量和结局的完整观测。输出截距/系数、标准误、t、自由度、p 值、系数区间、标准化 beta、模型 F、$R^2$、调整 $R^2$ 和残差诊断。解释变量与结局单位必须另在结果中说明。

- 秩亏或 $n$ 不足时返回明确状态，不计算伪精确系数。
- 解释量为零且残差平方和为正时，模型 $F=0,p=1$；完美/数值完美拟合与常数结局标为退化，不能伪造无限 F。
- `plot=true` 生成残差—拟合图和正态 Q-Q 图。Shapiro 不能替代对线性、同方差、影响点和模型结构的检查。
- 系数是给定其他变量后的条件关联；$R^2$ 不是因果解释比例，也不是未执行训练/测试划分时的泛化性能。

## 产物与状态

标准产物包括：

- 原始字节快照、分析数据、逐行去重审计和逐字段问题账本；
- `descriptive.csv`、`inferential.csv`、`analysis_results.json`；
- `data_quality.json`、`rules_resolved.json`、`summary.md`；
- 请求的 PNG、回归诊断明细、内部 `validation.json` 和含版本/哈希的 `run_manifest.json`。

描述、相关、事后检验等嵌套失败会汇入 `warnings`、`uncertainty` 和总状态。`completed_with_review_items` 表示计算产物存在但有缺失、异常或不可定义结果需要复核，不等于全部统计目标都已满足。

## 不适用情况

本引擎不自动处理混合效应/重复测量、生存分析、复杂抽样、多重插补、等效性检验、广义线性模型、预测建模或因果识别。遇到这些设计时，应使用与研究问题匹配的案例专用方法，不得把观测当成独立样本硬套本模块。
