---
name: "scientific-bilingual-label-layout"
description: "用于科研图文字纠错、单位与科学符号修正、长标签重排及中英双语版本制作。依据输入给定的准确文本和术语表，调用生图/编辑模型清理必要的标签背景，以可核对文本层完成排版，同时保持非目标图形、颜色和指示关系，交付 SVG、PNG、标签核对报告及 result.json。不用于自行翻译未确认术语、创造科学内容、重绘数据图表或生成案例未要求的语言版本。"
---

# Scientific bilingual label correction and layout

## 1. 不可违反的优先级

1. 只使用案例给定的正确文字和中英对照，不自行翻译、删去限定语或“修正”科学含义；
2. 只生成要求的语言版本，保持数字、单位、上下标、希腊字母和符号精确；
3. 非目标图形、颜色、节点、连线和指示关系不变；
4. 标签完整可读，不重叠、不超框、不遮挡关键图形；
5. 交付实际 SVG/PNG、标签核对结果和原合同要求的 `result.json`，而非只给建议。

生图模型不擅长可靠排字。最终正确文字必须由 SVG `<text>` 承载；模型只用于必要的背景清理或局部素材编辑。不要通过反复整图生成来碰文字正确率。

## 2. 读取案例与固定输入

1. 读取 `/input/case.json`、`/input/task.md` 和资源清单，记录真实 `case_id`、全部 `output_contract` 字段、目标语言版本、字体规则、标签位置和指定文本。在输出副本 `case.json` 中保留原字段，并逐项复制为 `requested_language_versions` 与 `correct_labels[label_id][language_mode]` 的精确文本数组；验证器以这些案例字段而非 Agent 自拟 layout 为正确性依据。
2. 逐张查看原图。SVG 同时检查 XML；光栅图记录实际像素尺寸。不得猜测四套正式案例的内容。
3. 原图只读，将每幅输入复制到 `/app/output/sources/` 并计算 SHA-256。中间文件放 `/app/work`，最终产物放 `/app/output`。
4. 给每个待改标签建立稳定 `label_id`，关联原文字、目标对象、正确文本、目标语言和允许调整的区域。目标之外的文字也列入非目标保留范围，不因提示词是中文就擅自翻译。

## 3. 建立 layout.json

以 `examples/layout.example.json` 为模板，在 `/app/work/layout.json` 固定：

- `canvas`：原图像素宽高；
- `source`：输出树内源快照相对路径、实际哈希和格式；
- `target_label_ids`：只包含案例授权修改的标签；
- SVG 源不需要底图；光栅源另设 `base` 和 `target_regions`；
- `protected_regions`：不得被文字覆盖的关键图形矩形；
- `versions`：仅案例要求的 `zh`、`en` 或 `bilingual` 版本及输出路径；
- 每个标签的 `box`、`align`、`fill`、明确 `background_color`、`line_height` 和逐行 `lines`。

每行记录：

```json
{
  "text": "Temperature",
  "language": "en",
  "font_family": "DejaVu Sans",
  "font_path": "/actual/available/font.ttf",
  "font_size": 34
}
```

`font_path` 是运行环境实际字体，不是交付文件路径。用 `fc-match` 和字体列表确认中文覆盖；中文主字体和英文字体遵循案例，未指定时可用实际安装的 Noto Sans CJK SC 与 DejaVu Sans。不得声称安装了未检查的字体。

## 4. 文字和语言规则

### 4.1 精确替换

- 对照输入逐字符复制目标文本，包括大小写、空格、连字符、括号、上下标和单位。
- 优先使用 Unicode 上下标或案例指定的 SVG 结构，如 `m·s⁻²`；不得改成近似拼写。
- 不将 `mg` 改为 `g`，不删去“相对”“校正后”等科学限定语。
- 数字或纯符号行可标 `number`/`symbol`，中英版本均允许；中文行需含中文，英文行需含拉丁字母且不得含中文。

### 4.2 语言版本

- `zh` 版本目标行只允许 `zh/symbol/number`；
- `en` 版本目标行只允许 `en/symbol/number`；
- `bilingual` 默认每个目标标签含一对中文和英文，并按 `zh-en` 或案例指定的 `en-zh` 顺序；
- 数字、符号等豁免必须显式 `bilingual_exempt=true`，且符合案例，不能借豁免省略术语；
- 不额外输出“方便对照”的另一语言版本。

### 4.3 换行与字号

- 中英文分层或分行，中文主行与英文副行字号层级遵循案例；未指定时保持同级可读，不让英文过小。
- 英文优先在词间换行，中文在语义边界换行；数字与单位、化学式、变量及上下标不得拆散。
- 先调整标签框和行数，再微调位置；不得为塞入原框而删掉文字或无限缩小字号。
- 脚本用 Pillow 实际字体测量每行宽度及字形上下边界，检查相邻行真实 bbox 至少留 2 px、字形不超出标签框、画布边界、标签框两两重叠和保护区重叠。`fill` 与 `background_color` 必须为六位颜色且对比度至少 3:1，禁止 `none` 或透明文字。最小字号低于 12 px 直接失败；实际案例若要求更大字号，以案例为准。

## 5. 保留非目标内容

### 5.1 SVG 原图

1. 在工作副本中为旧目标标签添加 `data-label-id`，每个 ID 恰好出现一次。
2. 渲染器只移除这些目标元素，保留其他 XML 结构，并追加唯一 `data-label-layer="labels"`。
3. 新文字放入标签层，每行含 `data-label-id`、`data-language`、实际字体、字号、颜色和计算位置。标签层只允许无额外属性的目标 `<g>` 及其中 `<text>`，禁止矩形、图片、样式或隐藏/变换属性，防止用文字层遮挡非目标图形。
4. 验证器分别从原图删除目标标签、从成图删除新标签层后做 XML 规范化比较；任何非目标文本、形状、连线或属性变化都会失败。

### 5.2 光栅原图

1. 标出恰好覆盖旧标签的 `target_regions`，不要把关键图形纳入。目标区数量与目标标签一致，单区不超过画布 35%、合计不超过 50%，不得进入保护区，且须与对应修正标签框相交；不能用整画布区域规避像素保护。
2. 背景简单时直接用原背景色修复目标区域；背景复杂时可调用图像编辑模型：

   ```text
   Remove only the specified old labels [exact text]. Leave clean background in
   those regions. Preserve every other object, color, position and relationship.
   Do not add text, objects or watermarks.
   ```

   将原图放入 `reference_images`，记录真实工具和提示词。
3. 模型可能改变尺寸或重绘非目标区域。不得直接使用整张编辑输出。将其对齐到原画布后，**只裁取目标区域并合成回原图**；区域外必须保留原始像素。
4. 将对齐后的清理底图存为 `/app/output/assets/base.png`。验证器逐通道比较源图与底图的 RGBA，目标矩形之外有任何颜色或 alpha 变化都会失败。
5. 最终 SVG 将清理底图作为唯一内嵌 PNG 背景，再添加真实文本层。PNG 预览由最终 SVG 渲染。

## 6. 生成/编辑证据

在 `/app/output/generation_manifest.json` 记录：

```json
{
  "case_id": "ACTUAL_CASE_ID",
  "calls": [{
    "operation": "edit",
    "tool": "generate_image",
    "reference_assets": ["sources/original_raw.png"],
    "prompt": "ACTUAL_COMPLETE_PROMPT",
    "output": "assets/base.png",
    "status": "completed",
    "postprocess": "ACTUAL_ALIGNMENT_AND_TARGET_ONLY_COMPOSITE"
  }]
}
```

- 参考和输出必须是输出树内真实文件，编辑调用至少一个参考。
- 模型输出若经裁剪、缩放或区域合成，如实写 `postprocess`，不能把合成底图称为未经修改的模型原图。
- 工具附加的非科学水印带可明确裁剪并记录；不得把裁后文件冒充原始输出。
- 纯 SVG 直接修正可 `calls=[]`，不虚构生图调用。失败调用记录 `status=failed` 和错误。
- 不记录账号、token、密码或 API Key。

## 7. 渲染实际版本

依赖：Python、Pillow、CairoSVG。缺 CairoSVG 时用 `python -m pip install cairosvg`，失败则如实报告。

将布局复制到 `/app/output/layout.json` 后：

```bash
python /skills/weekly-skill/scripts/render_labels.py \
  --layout /app/output/layout.json \
  --output-root /app/output
```

渲染器检查字体实测宽度、行数、标签框和保护区，生成每个要求版本的 SVG/PNG，并写 `render_manifest.json`。已有文件只有明确 `--force` 才覆盖。失败版本保留 `status=failed` 和 `error`，成功版本继续形成诚实 `partial` 交付。

## 8. 逐图视觉复核

必须打开每个实际 PNG：

- 逐字核对中文、英文、数字、单位和上下标；
- 检查换行、间距、对齐和字号层级；
- 检查文字是否裁切、重叠、遮挡图形或超出画布；
- 对照原图检查非目标对象、颜色、箭头和非目标注释；
- 光栅图检查目标区域接缝、残留旧字和新增伪影；
- 确认没有生成未要求的语言版本。

字体宽度与标签框检查不能完全证明字形不裁切或视觉美观，目视复核不可省略。修改后重新渲染并更新哈希。

## 9. result.json 与标签核对报告

标准输出：

```text
/app/output/
├── case.json
├── result.json
├── layout.json
├── generation_manifest.json
├── render_manifest.json
├── label_audit.json
├── sources/
├── assets/       # 光栅任务需要
├── figures/
└── previews/
```

标准 `result.json` 示例：

```json
{
  "case_id": "ACTUAL_CASE_ID",
  "status": "completed_with_review_items",
  "layout": "layout.json",
  "render_manifest": "render_manifest.json",
  "generation_manifest": "generation_manifest.json",
  "label_audit": "label_audit.json",
  "figures": ["figures/bilingual.svg"],
  "previews": ["previews/bilingual.png"],
  "sources": [{"locator": "ACTUAL_INPUT", "role": "original figure"}],
  "uncertainty": ["ACTUAL_LIMITATION"],
  "changes": [{"step": "label_correction", "detail": "ACTUAL_CHANGE"}]
}
```

先满足原案例全部字段；字段名不同则映射同一真实产物，所有交付路径相对输出目录。`completed` 表示全部要求版本完成且无复核项；`completed_with_review_items` 需明确 uncertainty；部分版本失败为 `partial`，全部失败为 `failed`。不得用旧图或占位图补数。

## 10. 最终校验

```bash
python /skills/weekly-skill/scripts/validate_labels.py \
  --output-dir /app/output
```

校验器独立检查合同、源哈希、生成证据、精确文本和语言顺序、字体实测布局、标签层、非目标 XML/像素、PNG 格式尺寸，并从最终 SVG 重渲染逐字节比对预览。随后写 `label_audit.json`，列出每个版本和实际文本行。

必须取得 `all_checks_passed=true`。失败或依赖导入失败会覆写标签报告为 `all_checks_passed=false`，防止旧成功残留。机器通过不替代逐图科学内容与视觉复核，也不代表官方得分。
