# 合成调用示例

本目录全部数据均为合成接口样例，不是组织方正式案例、白板或基准答案。

`input.csv` 含 20 行、3 个合成组、1 个缺失响应和 1 条后续精确重复。`rules.json` 演示六类图、单位、分组、日期、面板和导出设置。

```bash
mkdir -p /tmp/visualization-example
python scripts/publication_figures.py \
  --rules examples/rules.json \
  --output-dir /tmp/visualization-example
cp examples/case.json /tmp/visualization-example/case.json
```

随后按实际 `case.json` 的 `output_contract` 创建 `result.json`。`result.example.json` 仅展示本合成合同的标准字段；复制时必须改成实际 case、状态、来源、不确定性和变更记录。

```bash
cp examples/result.example.json /tmp/visualization-example/result.json
python scripts/validate_visualization_result.py \
  --output-dir /tmp/visualization-example
```

成功运行生成 6 张 PNG、6 份 PDF、6 份 SVG，以及每图的源记录和汇总账本。图注位于 `captions.md`，图级结构位于 `visualization_results.json`，文件与代码 provenance 位于 `run_manifest.json`。

示例使用 DejaVu Sans；中文或特殊字符应按 `SKILL.md` 发现并声明真实字体。若输出目录已有产物，使用新目录，或确认输入不在输出树内后再加 `--force`。
