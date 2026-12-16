# 文字修正与双语排版合同

## 1. 输入与版本

`case.json` 是真实 `case_id`、语言版本和 `output_contract` 的唯一依据。输出副本保留原字段，并将输入给定的准确内容逐项复制为 `requested_language_versions` 和 `correct_labels[label_id][language_mode]` 文本数组；验证器据此核对版本和 layout，防止两者同时写错仍自洽通过。`layout.json` 的 `versions` 只能包含案例要求的版本。`zh`、`en`、`bilingual` 分别表示中文、英文和双语；不能因便于检查而增加版本。

每幅源图复制到 `sources/` 并登记实际 SHA-256。画布尺寸必须与源图一致。`target_label_ids` 仅含允许修改的目标，目标之外的文字和图形不属于可编辑范围。

## 2. 标签与行

每个标签包含：

- `id`：与源 SVG 的 `data-label-id` 或光栅目标区域对应；
- `box=[x,y,width,height]`：像素标签框；
- `align=start|middle|end`；
- `fill`、明确 `background_color`、`line_height`；
- `lines`：按显示顺序排列的精确文本行。

行字段为 `text`、`language`、`font_family`、`font_path`、`font_size`。文本区分大小写并逐字符比较，不做空白归一化。中文行必须含 CJK，英文行必须含拉丁字母且不含 CJK，数字/符号行不得含中文。

双语默认每标签按指定顺序包含一对 `zh` 和 `en`。豁免只用于案例明确的数字/符号，不用于省略术语翻译。

## 3. 布局约束

标签框完整位于画布内，任意两个标签框不相交，且不与 `protected_regions` 相交。Pillow 用实际 `font_path` 和字号测量每行宽度及 glyph 上下边界；字形不得超出标签框，相邻行 bbox 至少间隔 2 px。字号低于 12 px 或字体不存在均失败。文字与背景必须为六位颜色且对比度至少 3:1，`none`、透明填充和低对比度均失败。

文本位置由标签框、对齐、字号和行序确定，验证器逐属性核对实际 SVG，不允许只在配置中写正确文字而图稿不同。

## 4. SVG 保留证明

源 SVG 中每个目标 `data-label-id` 必须恰好出现一次。成图只有一个 `data-label-layer=labels`，其中每个目标 ID 恰好出现一次，每行是带语言和字体属性的真实 `<text>`。标签层只允许无附加属性的目标组和文本行，不接受额外矩形、图片、样式、隐藏或变换属性。

验证器从源图删除目标标签，从成图删除新标签层及版本标识，再进行 XML 规范化比较。任何非目标元素、属性、颜色或文字变化都会失败。

## 5. 光栅保留证明

`base` 指向清理后的 PNG，`target_regions` 是允许变化的矩形。目标区数量须等于目标标签数，单区不超过画布 35%、合计不超过 50%，不得与保护区相交，并须与修正标签框相交。源图与底图必须同尺寸；目标区域外 RGBA 四通道逐点一致，包含 alpha 保护。

最终 SVG 只允许一个 `data-raster-base=true` 的 PNG data URI，其解码字节哈希必须等于底图文件。这样可防止直接把整张模型编辑图当作原图保留。目标区域内部仍需视觉检查残留旧字和修复伪影。

## 6. 生成证据

`generation_manifest.json` 含相同 `case_id` 和 `calls`。成功调用必须有真实工具、`generate|edit|reuse|derive`、输出文件和参考数组；生成/编辑需要非空提示词，编辑至少一个真实参考文件。后处理必须如实记录。纯 SVG 修正允许空调用数组，不表示调用过模型。

## 7. 渲染与核对

```bash
python scripts/render_labels.py --layout /app/output/layout.json --output-root /app/output
python scripts/validate_labels.py --output-dir /app/output
```

`render_manifest.json` 必须覆盖全部要求版本，匹配 layout 哈希和 CairoSVG 版本。成功版本记录实际 SVG/PNG 路径与哈希。验证器重新从 SVG 渲染 PNG 并逐字节比较，另检查 PNG 格式和尺寸。

`label_audit.json` 记录每个版本、每条实际文本、语言、字号、标签框、精确匹配和非目标保留结果。失败或导入异常会写 `all_checks_passed=false`，不保留旧成功结论。

## 8. 结果状态与限制

`result.json` 先满足原合同全部字段，另定位标准 layout、生成/渲染 manifest、图稿和预览。`sources`、`uncertainty`、`changes` 为数组。部分版本失败为 `partial`，全部失败为 `failed`，版本级 review 必须传递到整体状态。

验证器不判断术语翻译是否符合领域惯例，因为翻译只能来自案例给定内容；也不能仅凭标签框证明所有字形边缘、视觉间距和复杂背景修复自然。因此必须打开实际 PNG 逐图复核。
