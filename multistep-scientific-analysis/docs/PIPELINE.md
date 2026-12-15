# 多步骤编排、血缘与验证规则

## 1. 目录与输入安全

原始 plan、源数据、阶段原始规则和报告模板必须位于输出目录之外。脚本生成 `_resolved_rules/` 时使用相对上游路径，因此完整输出可移动后复核。

隐式导入位于 `steps/00_import/`：

- CSV：`source.csv` 是原始字节副本，保留编码和单字符分隔符；`tab` 统一为制表符。
- SQLite：数据库以 `mode=ro` 打开，仅允许一个表名或单条 `SELECT/WITH`；保留 `raw_source.<suffix>`、`query.sql` 和抽取的 `source.csv`。

`import_manifest.json` 记录源文件 SHA-256、源规则 SHA-256、导入 CSV SHA-256、格式、编码、分隔符和全部导入产物哈希。恢复时先验证这些元数据；只有全部一致才复用。新导入在候选目录完成后再发布，失败不会先删除最后有效导入。

## 2. 阶段 DAG 与产物血缘

每个阶段声明 `id`、`type`、`rules`，按需声明 `depends_on` 和 `source_from`。

- 依赖必须已知且排在当前阶段之前；不接受前向依赖或循环。
- `source_from.step` 必须是直接依赖；artifact 不允许绝对路径或 `..`。
- 上游 artifact 必须在该上游当前 manifest 中，并满足 SHA-256。目录中仅有同名文件不够。
- `00_import` 和 `pipeline` 为保留 ID，避免目录及报告上下文覆盖。
- 阶段可以分支。例如统计和可视化都依赖同一清洗表，统计失败不必阻止可视化，但依赖统计的报告会被跳过。

## 3. 检查点与恢复

成功阶段保存 `checkpoint.json`：

- 当前状态、返回码；
- 上游 artifact 相对路径和 SHA-256；
- 解析后规则及其 SHA-256；
- 由规则字节、上游哈希和阶段脚本哈希共同计算的 fingerprint；
- 是否通过恢复复用。

`--resume` 只有在 fingerprint 一致、主结果状态一致、关键文件列入 manifest 且所有 manifest 产物哈希一致时才复用。关键文件至少为：

| 阶段 | 必需 manifest 文件 |
|---|---|
| clean | `quality_report.json`、`validation.json`、`cleaned.csv` |
| statistics | `analysis_results.json`、`validation.json`、`analysis_data.csv` |
| visualization | `visualization_results.json`、`validation.json`、`captions.md` |

任一检查失败都重跑该阶段。`--force` 是完整重跑，不能与 `--resume` 同用。未知文件不属于可恢复证据。

## 4. 报告绑定语义

模板占位符：

```text
{{ /stage/json/pointer | .6f }}
```

不加 `|format` 时：整数和字符串按原值，浮点数以 `.12g`，布尔为 `true/false`，null 为 `NA`，对象/数组转为 JSON。格式使用 Python format 语法。

JSON Pointer 按 RFC 6901 解码 `~0`、`~1`。数组索引仅允许 `0` 或 `[1-9][0-9]*`；`01` 和非 ASCII 数字不合法。指针 `/` 指向空字符串键，不表示整个文档。不可用路径、越界索引、格式错误和残留占位符均失败。

`report_bindings.json` 保存模板哈希、报告哈希及每次替换的 pointer、value、format、rendered。报告中的本地链接必须指向输出目录内实际文件。候选报告、绑定和模板通过检查后才替换正式文件。

## 5. 失败与陈旧产物处理

- 单个子进程失败：记录失败阶段，阻断其依赖，继续可独立完成的分支。
- 缺失规则、非法上游、结果读取异常等单阶段异常：同样写入结构化失败记录，不丢弃此前成功阶段。
- 报告失败/跳过：删除当前 canonical `report.md`、`report_bindings.json` 和模板快照，写 `report_failure.json`，防止旧报告混入新 manifest。
- 全局配置/导入失败：写 `pipeline_failure.json`，撤销旧 `pipeline_results.json`、根 manifest、校验、旧结果与报告，但保留可用于诊断和后续恢复的阶段文件及最后有效导入。
- 后续成功运行会移除旧 `pipeline_failure.json` 和 `report_failure.json`。

独立校验器遇到 `pipeline_failure.json` 必须失败，不得继续验证旧成功包。

## 6. 跨阶段一致性

校验器重新计算：

1. 根 manifest 和每个成功阶段 manifest 的所有 artifact 哈希；
2. 导入源规则、格式、编码、分隔符、原始文件和导入 CSV 哈希；
3. 每阶段实际上游路径、上游 manifest 声明、规则哈希、脚本哈希与 fingerprint；
4. 主结果状态与检查点状态；
5. 统计/可视化 `quality.input_rows` 与各自实际输入 CSV 行数，而不是某个全局清洗行数；
6. 整体状态、阶段成功/失败和报告状态；
7. 报告由模板和当前上下文独立重渲染后的完整文本及绑定列表。

修改结果后即使同步更新根 manifest，也无法绕过阶段哈希、指纹或报告重渲染，除非同时伪造整条证据链；因此交付还应保留平台原生执行轨迹。

## 7. 输出结构

```text
/app/output/
├── pipeline_results.json
├── validation.json
├── run_manifest.json
├── raw_plan.json
├── report.md
├── report_bindings.json
├── report_template.md
├── _resolved_rules/
└── steps/
    ├── 00_import/
    ├── clean/
    ├── statistics/
    └── visualization/
```

失败报告使用 `report_failure.json`。全局失败使用 `pipeline_failure.json`。`result.json` 和 `case.json` 由 Agent 按实际合同补充，路径保持相对。

## 8. 统计和可视化口径

统计引擎预设 Welch/Student、Mann–Whitney、Welch/普通 ANOVA、Kruskal–Wallis、Pearson/Spearman、配对 t 和 OLS，报告效应量、区间、Holm 校正和诊断；无自动 IQR 删除或 Shapiro 驱动的方法切换。

可视化引擎输出源/汇总账本、300 dpi PNG、PDF/SVG、字体检查、独立图注和视觉映射。柱状图的 SD/SE/t-CI 仅用于均值；计数柱明确为行计数；热图逐对完整观测；相关和 OLS 不作因果解释。

## 9. 适用限制

当前编排器不接受任意外部命令作为阶段，这是为了避免未声明依赖和不可复现副作用。需要新阶段时，应提供确定性脚本、明确的输入/输出合同和同级 manifest/校验。多表 join、复杂层级模型、自动显著性标记、多面板网格和交互式网页报告不在当前最小实现内。
