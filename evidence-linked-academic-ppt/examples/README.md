# 最小合成示例

本示例仅验证接口与工具链，不使用组织方案例，也不代表正式科学结论。`build_example.py` 在运行时生成一个 3 页英文合成 PDF、一个 16:9 合成 PPTX 模板，并替换计划中的真实 SHA-256。

在提交目录执行：

```bash
OUT="$(mktemp -d)"
python3 examples/build_example.py "$OUT"
python3 scripts/extract_pdf.py --pdf "$OUT/sources/paper.pdf" --output "$OUT/evidence_text.json"
python3 scripts/build_deck.py --plan "$OUT/deck_plan.json" --output-root "$OUT"
python3 scripts/render_deck.py --deck "$OUT/deck.pptx" --output-root "$OUT"
python3 scripts/validate_deck.py --output-dir "$OUT"
```

预期生成 5 页可编辑 PPTX、5 页 PDF 和 5 张 PNG；8 个证据项均定位到实际合成论文页。第 3 页从 PDF 裁取 Fig. 1，保持宽高比和图注，并将它标为 `illustration`。

依赖：`python-pptx>=1.0,<2`、`PyMuPDF>=1.24,<3`、Pillow、LibreOffice、`pdftoppm`；合成 PDF 也由 PyMuPDF 生成，无需 ReportLab。示例结果中的 `completed_with_review_items` 明确保留“合成结构测试不能估计真实汇报质量”的不确定性。
