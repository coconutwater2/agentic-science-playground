# Academic PPT Template Adaptation

一个面向 Agent 的学术 PPT 模板与整册格式适配 Skill。它将旧稿内容迁移、目标模板真实继承、页级科学证据和最终渲染检查组合为可复跑流程。

## 核心能力

- 区分目标模板、起始稿和论文来源，提取旧稿文字、表格、图片、图表与备注；
- 记录逐页布局/占位符映射，按目标版心重排全部页面；
- 比较 slide master、slide layout 及其实际引用 theme 的部件哈希，验证真实谱系；
- 检查页面尺寸、目标布局、形状边界、字体安装/字号、图片比例/有效分辨率和同布局标题一致性；
- 保留页级 quote、数字单位和图件来源，生成原生可编辑 PPTX；
- 导出真实 PDF/PNG，并独立检查证据、文本溢出、原图裁片和重渲染绑定；
- 支持受控局部编辑、文本/像素 diff 和非覆盖式回退。

## 资源

- `SKILL.md`：默认执行流程和异常处理；
- `docs/TEMPLATE_CONTRACT.md`：模板映射、指纹与审计接口；
- `docs/CONTRACT.md`：严格科学证据和输出接口；
- `scripts/deck_content.py`、`template_audit.py`：本题专用提取与审计；
- 其余 `scripts/`：PDF、构建、渲染、严格验证和版本工具；
- `examples/`：明确标注为合成接口示例，不含正式案例答案。

## 依赖

Python 3、`python-pptx>=1.0,<2`、`PyMuPDF>=1.24,<3`、Pillow、LibreOffice、Poppler 和 fontconfig。严格 PDF/渲染流程需要完整依赖；`deck_content.py` 与 `template_audit.py` 只需要 Python/PPTX 相关依赖和字体发现工具。

## 最小调用

```bash
export SKILL_DIR=/skills/weekly-skill
python "$SKILL_DIR/scripts/template_audit.py" fingerprint \
  --file /app/output/sources/target.pptx --include-slides \
  --out /app/work/target_fingerprint.json
python "$SKILL_DIR/scripts/deck_content.py" \
  --deck /app/output/sources/source.pptx --out /app/work/source_content
# Agent 根据实际证据和 layout_mapping.json 编写计划并构建整册。
python "$SKILL_DIR/scripts/template_audit.py" audit \
  --template /app/output/sources/target.pptx --deck /app/output/deck.pptx \
  --plan /app/output/deck_plan.json --strict \
  --out /app/output/template_audit.json
python "$SKILL_DIR/scripts/render_deck.py" \
  --deck /app/output/deck.pptx --output-root /app/output
python "$SKILL_DIR/scripts/validate_deck.py" --output-dir /app/output
```

实际案例契约不适用严格默认字段时，保留原字段并使用 `deck_tool.py` 的通用构建/渲染路径，不添加无关答案层。无论路径如何，都必须打开每张最终 PNG 做科学和视觉复核。

## 可复跑合成示例

```bash
OUT="$(mktemp -d)"
python examples/build_template_audit_example.py "$OUT"
python scripts/deck_content.py --deck "$OUT/source.pptx" --out "$OUT/extracted"
python scripts/template_audit.py audit \
  --template "$OUT/target.pptx" --deck "$OUT/adapted.pptx" \
  --plan "$OUT/plan.json" --strict --out "$OUT/template_audit.json"
python scripts/deck_tool.py render --deck "$OUT/adapted.pptx" --out "$OUT/rendered"
```

预期：2 页旧稿成功提取；3 页适配稿真实继承目标模板，审计 0 错误/0 警告；导出 3 页 PDF 和 3 张 PNG。示例只验证软件接口，不代表科学汇报质量。

## 本地验证范围

本轮使用 10×7.5 英寸旧稿和 13.333×7.5 英寸目标模板，实际完成：

- 正向谱系审计通过，0 错误、0 警告；
- 以旧稿充当错误目标时，审计拒绝并报告页面尺寸/布局差异；
- 人为拉伸一张图片并移动一个标题后，审计报告 1 个比例错误和 1 个一致性警告；
- 修正备注新增 notes theme 的误判后，打包示例从头复跑通过；
- 正向成稿真实导出 3 页 PDF/PNG，并已逐页查看。

未使用平台隐藏案例，未声称相对基础 Agent 的质量/效率提升或官方得分。
