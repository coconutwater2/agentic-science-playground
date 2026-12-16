# 合成中英双语文字修正示例

本目录是完全自建的接口样例，不是 `case-G04R01` 至 `case-G04R04` 的输入或答案。

原 SVG 含两处目标错误：`Temprature` 和 `m/s^2`，另有必须保留的圆形、箭头及 `Control group` 注释。案例只要求一个中英双语版本，输出为：

- `温度` / `Temperature`；
- `加速度` / `Acceleration (m·s⁻²)`。

## 运行

```bash
example_out=$(mktemp -d)
python examples/build_example.py "$example_out"
python scripts/render_labels.py \
  --layout "$example_out/layout.json" \
  --output-root "$example_out"
python scripts/validate_labels.py \
  --output-dir "$example_out"
```

依赖为 Python、Pillow、CairoSVG，以及 layout 中实际声明的 Noto Sans CJK SC 和 DejaVu Sans 字体。字体路径在其他环境中需按 `fc-match` 的真实结果调整。

`generation.example.json` 的调用数组为空，因为该 SVG 示例直接替换文本，不声称调用生图模型。光栅任务若使用模型清理背景，必须记录实际生成/编辑调用，并仅合成目标区域；不能直接把整张模型输出当成非目标保留证明。

运行后生成 `figures/bilingual.svg`、`previews/bilingual.png`、渲染 manifest 和标签核对报告。提交包不包含这些二进制预览。
