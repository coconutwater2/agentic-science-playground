# 最小合成示例

所有示例仅验证接口与工具链，不使用组织方案例，也不代表正式科学结论。

## 1. 严格证据演示

`build_example.py` 生成 3 页英文合成 PDF、16:9 PPTX 模板和 5 页严格证据计划，并替换实际 SHA-256。

```bash
OUT="$(mktemp -d)"
python3 examples/build_example.py "$OUT"
python3 scripts/extract_pdf.py --pdf "$OUT/sources/paper.pdf" --output "$OUT/evidence_text.json"
python3 scripts/build_deck.py --plan "$OUT/deck_plan.json" --output-root "$OUT"
python3 scripts/render_deck.py --deck "$OUT/deck.pptx" --output-root "$OUT"
python3 scripts/validate_deck.py --output-dir "$OUT"
```

预期生成 5 页 PPTX/PDF/PNG，8 条证据定位到实际合成论文页。该流程需要 PyMuPDF。

## 2. 跨模板整册适配

`build_template_audit_example.py` 只使用 python-pptx 和 Pillow，生成 10×7.5 英寸旧稿、13.333×7.5 英寸目标模板及 3 页正向适配稿。

```bash
OUT="$(mktemp -d)"
python3 examples/build_template_audit_example.py "$OUT"
python3 scripts/deck_content.py --deck "$OUT/source.pptx" --out "$OUT/extracted"
python3 scripts/template_audit.py fingerprint --file "$OUT/target.pptx" --out "$OUT/target_fingerprint.json"
python3 scripts/template_audit.py audit \
  --template "$OUT/target.pptx" --deck "$OUT/adapted.pptx" \
  --plan "$OUT/plan.json" --strict --out "$OUT/template_audit.json"
python3 scripts/deck_tool.py render --deck "$OUT/adapted.pptx" --out "$OUT/rendered"
```

预期旧稿 2 页内容成功提取；正向审计 0 错误、0 警告；真实导出 3 页 PDF 和 3 张 PNG。使用 `source.pptx` 作为 `--template` 会触发负向谱系错误。示例中的 2.75 units 只用于测试内容保持，不是科学结果。

依赖：`python-pptx>=1.0,<2`、`PyMuPDF>=1.24,<3`、Pillow、LibreOffice、Poppler 和 fontconfig；合成 PDF 由 PyMuPDF 生成，无需 ReportLab。
