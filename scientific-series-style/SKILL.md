---
name: scientific-series-style-continuity
description: 用于统一一组科研示意图、流程图或机制图的素材与视觉风格，并增补、替换其中图稿；通过参考图调用生图/图像编辑模型，复用对象素材、图标、配色和字体，同时保留原科学文本、节点、连线和布局方向，交付可编辑 SVG、PNG 预览及可复用配置。不用于无系列关系的单张艺术图、凭空创造科学内容，或可用原始数据精确重绘的数据图表。
---

# Scientific series style continuity

## 1. 目标与优先顺序

按以下优先级处理，任何视觉美化不得越过前面的约束：

1. 保留科学含义、指定对象及数量、全部文字/符号/单位、节点和连线关系；
2. 保留每幅图的布局方向、画布比例及案例指定区域；
3. 正确使用指定素材，并让同一对象跨图复用同一注册素材；
4. 统一对象画法、图标、配色、字体、描边和光照；
5. 交付实际生成的 SVG/PNG 和可复用配置，而非仅给提示词或建议。

生图模型擅长视觉素材，不稳定于精确文字和科学拓扑。不要把含关键文字、公式、节点和连线的整幅科学图交给模型一次性重绘。将图稿拆成**科学结构层**与**视觉素材层**：前者由 SVG 显式维护，后者可生成或编辑后嵌入。

## 2. 读取案例、检查真实输入

1. 读取 `/input/case.json`、`/input/task.md`，记录真实 `case_id`、全部 `output_contract` 字段、文件命名、图幅方向、节点数、素材数量和必须保留的内容。
2. 列出全部输入，不假设官方案例内容。对 SVG 同时读文本结构和实际渲染；对 PNG/JPEG 使用图像查看工具逐张检查。
3. 原始输入只读。将每幅原图复制到 `/app/output/sources/`，计算 SHA-256。中间提示词、裁剪素材和工作文件放 `/app/work`，最终交付放 `/app/output`。
4. 若案例指定参考样式，严格以指定参考为准；不要对多张异风格图自行“多数投票”。参考不明或相互冲突时，记录不确定性并采用案例明确给出的规则，不编造已确认风格。

## 3. 建立科学内容账本

在 `/app/work/series.json` 为每幅图登记：

- `id`、源快照、源哈希、状态；
- SVG/PNG 目标路径、像素宽高、`landscape|portrait|square` 方向；
- `node_count`、`preserve_node_ids`、`preserve_edge_ids`；
- `preserve_text`：所有科学标签、数值、单位、上下标、图题及案例指定文本，按原文记录，不自动翻译或改写；
- 替换/新增区域及允许改变的视觉属性。

SVG 中用稳定标识承载账本：

```xml
<svg data-figure-id="figure_a" data-orientation="landscape"
     viewBox="0 0 1200 800" font-family="DejaVu Sans">
  <g data-role="node" data-node-id="n_input" data-asset-id="cell">...</g>
  <path data-role="edge" data-edge-id="e_input_process" .../>
  <text ...>Input</text>
</svg>
```

文字必须是真实 `<text>`，节点/连线必须是独立 SVG 元素。`preserve_text`、`preserve_node_ids`、`preserve_edge_ids` 三项必须显式填写，不能省略。对已有 SVG，验证器会从源快照自动提取全部文字及其 `tspan` 上下标结构、节点 ID、连线 ID 和路径几何，并核对源方向与宽高比；不能只声明输出自身的结构。新增图使用 `source_role="new_figure_spec"`，其内容账本必须来自案例明确说明。已有图确需增加文字/节点/连线时，分别登记 `allowed_new_text`、`allowed_new_node_ids`、`allowed_new_edge_ids` 并保留原始部分。

不能用覆盖整幅画布的 PNG 加一层空 SVG 冒充可编辑图。光栅原图需要可编辑交付时，应忠实重建文字、节点和连线，并在 `uncertainty` 中说明无法自动确认的部分。

## 4. 注册素材与样式

### 4.1 素材注册表

在 `/app/work/asset_map.json` 中为每种对象建立唯一 `asset_id`，记录：

- `path`：最终输出中的实际素材文件；
- `sha256`：实际字节哈希；
- `semantic`：对象科学语义，不用“图标1”等无语义名称；
- `source`：`input`、`generated` 或 `derived`；
- 必要的裁剪、背景去除、调色等后处理；
- `figure_assets`：`figure_id → node_id → asset_id` 的对应关系。

同一对象跨图复用同一 `asset_id` 和同一素材字节，不为每幅图分别生成相似但不同的版本。需要不同视角或状态时建立新 ID，并说明与原对象的关系。指定对象数量由节点映射核对，不能仅看提示词。

### 4.2 样式合同

在 `/app/work/style.json` 固定：

- 六位十六进制 `allowed_colors` 及背景、主色、辅色、强调色、文本色；
- 实际可用主字体、回退字体、标题/标签字号和最小字号；
- 主描边、图标描边、线帽和线连接；
- 视角、光照、阴影、图标画法、背景与边距；
- 每图画布、方向和必须保留的布局约束。

颜色从指定样式或明确规则提取；不得假装从低分辨率位图确认了精确品牌色或字体。字体不可识别时使用环境中实际存在的回退字体并记录。生成素材的颜色可有自然采样误差，但 SVG 结构色必须来自 `allowed_colors`。

## 5. 调用生图/图像编辑模型

使用运行环境实际提供的 `generate_image` 或等价工具。调用前确保参考文件已经存在并已查看；不要猜路径。

### 5.1 适用分工

- **已有 SVG**：优先直接编辑 SVG 的颜色、字体和可复用矢量组件，不必为生图而生图。
- **需要新对象或替换画法**：生成独立对象素材，再嵌入 SVG 科学结构。
- **仅有光栅参考对象**：以原对象和指定风格参考调用编辑模式，保留语义，移除无关背景/文字。
- **案例明确要求整图风格迁移**：可使用原图加样式参考进行编辑，但仍须逐字、逐节点复核；要求可编辑 SVG 时，最终科学结构仍须显式重建。

### 5.2 每次调用的完整提示词

一次写清：

```text
对象：要生成的单个科学对象及其必要结构；
参考：哪些参考图提供对象语义，哪些只提供视觉风格；
画法：flat vector / 其他案例指定媒介，统一描边与几何简化程度；
视角与光照：front / side / isometric，flat lighting / 指定光照；
配色：明确主色、辅色、描边色；
构图：single object、居中、足够留白、透明或白色背景、square 等实际比例；
排除项：no text, no letters, no numbers, no extra objects, no shadow（若样式无阴影）。
```

编辑模式把每张需要修改或参考的图放入 `reference_images`；描述哪些特征保留、哪些改变。不要复制风格参考中的无关科学对象、标签或水印。

### 5.3 生成后处理与证据

- 打开实际输出，核对对象结构、数量、视角、配色和多余内容。错误只重生成该素材，不重绘整套图。
- 生成文件出现工具附加的非科学水印带时，可仅裁剪该明确区域；在注册表和生成记录中写明，不得把处理后文件称为未经修改的原始模型输出。
- 需要透明背景时实际检查 alpha；模型输出白底不能声称已透明。
- 将最终素材复制到 `/app/output/assets/` 并更新真实哈希。
- 在 `generation_manifest.json` 记录每次调用的 `asset_id`、`generate|edit|reuse|derive`、实际工具、参考文件、提示词、输出、状态和后处理。参考文件必须复制到输出树（通常 `/app/output/sources/`）并使用相对路径；编辑调用至少有一个真实参考。每种注册素材必须有对应成功记录，生成型素材必须有 `generate/edit`，输入复用型必须有 `reuse/derive`。失败调用记录错误，不伪造结果。
- 不在提示词或记录中写入 token、账号、路径密码或其他凭证。

## 6. 组装可编辑系列图

1. 保持科学内容账本中的节点、连线、文字和方向；仅为避免重叠做必要布局微调，不改变关系。
2. 矢量素材优先内联为 SVG 矢量组件：节点保留 `data-asset-id`，实际几何容器另标 `data-vector-asset="同一ID"`。其 `path/circle/rect` 等几何必须与注册 SVG 素材一致，只允许按样式合同改变颜色、描边及外层变换。外层仅使用 `translate(...) scale(...)`，平移非负、缩放为正且缩放后的完整素材留在画布内；禁止零缩放、矩阵及祖先节点附加变换。
3. PNG/JPEG 素材以 Base64 data URI 内嵌 `<image>`，同时标 `data-asset-id`。内嵌字节必须与注册素材哈希一致；宽高为正且完整图像位于画布内，不使用自身或祖先 transform。不要依赖 CairoSVG 可能无法加载的外链图像。
4. 所有文字用 `<text>`，字体和字号来自样式合同。文字及其祖先不得带 transform，使用画布绝对数值 x/y，锚点必须位于画布内；连线及其祖先同样不得带 transform，源路径几何保持展平后的坐标。公式、希腊字母、上下标和单位逐字检查，不让模型重新排字。
5. 禁止整幅背景位图承载节点/文字；局部照片或复杂机制素材可作为已注册节点素材，但不能借此隐藏额外科学对象。
6. 各图使用相同图题层级、标签字号、描边、留白和背景，不因单图内容多少随意换风格。

## 7. 渲染与逐图视觉复核

依赖：Python、Pillow、CairoSVG。缺少 CairoSVG 时用 `python -m pip install cairosvg`；安装失败则报告，不伪造 PNG。

将完成的 `series.json` 复制到输出根目录后运行：

```bash
python /skills/weekly-skill/scripts/render_series.py \
  --series /app/output/series.json \
  --output-root /app/output
```

脚本按声明尺寸从真实 SVG 生成 PNG，写 `render_manifest.json`，记录渲染器版本和 SVG/PNG 哈希。已有文件需明确 `--force` 才覆盖。失败图只保留 `status=failed` 和 `error`，渲染器跳过其 SVG/PNG，使其余成功图仍能形成诚实的 `partial` 交付。

随后必须打开每幅 PNG，最好并排比较：

- 所有图标是否实际显示，而非空白、破损或外链丢失；
- 是否出现多余/缺失对象、错误节点、错误文字、裁切、重叠或水印；
- 同类对象的形状、视角、颜色和描边是否一致；
- 字体层级、背景、方向和留白是否一致；
- 栅格素材在最终尺寸是否清晰。

发现空白图像时先检查外链资源，改为哈希验证的 data URI。文字错误直接修 SVG，不靠再次生图“碰运气”。每次修改 SVG/素材后重新渲染并更新哈希。

## 8. 最终输出与 result.json

标准输出结构：

```text
/app/output/
├── case.json
├── result.json
├── series.json
├── style.json
├── asset_map.json
├── generation_manifest.json
├── render_manifest.json
├── series_validation.json
├── sources/
├── assets/
├── figures/
└── previews/
```

`result.json` 先满足原案例全部 `output_contract` 字段。采用标准合同时：

```json
{
  "case_id": "ACTUAL_CASE_ID",
  "status": "completed_with_review_items",
  "series_config": "series.json",
  "style_config": "style.json",
  "asset_map": "asset_map.json",
  "generation_manifest": "generation_manifest.json",
  "render_manifest": "render_manifest.json",
  "figures": ["figures/figure_a.svg", "figures/figure_b.svg"],
  "previews": ["previews/figure_a.png", "previews/figure_b.png"],
  "sources": [{"locator": "ACTUAL_INPUT", "role": "original figures"}],
  "uncertainty": ["ACTUAL_LIMITATION"],
  "changes": [{"step": "style_unification", "detail": "ACTUAL_CHANGE"}]
}
```

所有路径相对 `/app/output`，不引用 `/app/work` 或本机临时文件。若案例使用不同字段名，保留其原字段并将相同真实产物映射过去。

状态：`completed` 表示全部完成且无复核项；`completed_with_review_items` 表示全部交付但有明确限制；部分图失败为 `partial`，全部失败为 `failed`。失败图在 `series.json` 中写错误，不以旧图或占位图补数。生图工具不可用且任务确实需要生成时，不得将矢量复用结果冒充已完成的模型生成。

## 9. 最终机器校验

```bash
python /skills/weekly-skill/scripts/validate_series.py \
  --output-dir /app/output
```

校验器检查原合同字段（包括标量字段）、case/status、源快照及源文字/节点/连线/方向、素材哈希和实际显示几何、生成记录及参考文件、SVG 颜色/字体/文字可见性、内嵌素材、PNG 格式，并从 SVG 独立重渲染逐字节核对预览。任何失败都会将 `series_validation.json` 覆写为 `all_checks_passed=false`，避免旧成功报告残留。

必须取得 `all_checks_passed=true`，但这只表示已实现的结构和一致性检查通过，不能替代实际 PNG 的科学内容与风格复核，也不代表官方得分。

## 10. 时间与失败控制

先生成一项代表性素材并确认风格，再扩展全套，避免整套返工。尽早写内容账本、素材表和样式合同。预留至少约五分之一预算用于最终渲染、逐图检查和合同校验。预算不足时保留已完成图和真实 `partial` 状态，不提交未生成的路径。
