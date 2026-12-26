# 页级计划与验证契约

## 1. 输入

运行时读取 `/input/case.json`、`task.md` 和实际论文、模板或起始 PPT。不得根据资源名称推断论文内容。`case.json` 可规定：

- `case_id`、`slide_limit` 或精确的 `slide_count`；
- `required_slide_kinds`；
- 听众、时长、模板和语言约束；
- `output_contract.required/properties`。

`deck_plan.json` 必须复制实际 `case_id`，记录 `audience`、`minutes`、`slide_limit`、模板路径与 SHA-256、论文路径与 SHA-256、字体绝对运行时路径、证据表和页表。示例哈希占位符只由 `build_example.py` 在生成合成输入后替换。

## 2. 证据表

每个 `evidence` 项包含：

| 字段 | 含义 |
|-|-|
| `id` | 全案例唯一的证据 ID |
| `source` | `sources` 中的键；示例为 `paper` |
| `page` | 从 1 开始的实际 PDF 页码 |
| `locator` | 页码加章节、图、表或段落定位 |
| `quote` | 该页真实存在的连续原文，允许空白规范化 |
| `nature` | `experiment`、`related_work`、`method`、`illustration`、`limitation` 或 `discussion` |
| `reference` | 图/表编号；有 `visual` 时必填，且必须出现在 quote 中 |

OCR 页必须标明 OCR 来源。`evidence_text.json` 的 OCR 页使用 `status: "ocr"`，并提供 `ocr.tool/artifact/sha256`；artifact 是该页实际 UTF-8 OCR 文本。案例还必须给出 `ocr_command` 字符串数组，支持 `{page_image}` 和 `{page}` 占位符，验证器重新渲染该页并重跑命令，要求 stdout 与 artifact 一致。原生文本页禁止改标 OCR；没有可复跑命令时 OCR 证据不通过，只能 partial。补充 PDF 的证据可在该项提供同类 `ocr` 记录。提取失败的页面不能编造 quote。示意图只标 `illustration`，不能因为出现在结果章节就改标 `experiment`。

## 3. 页表

每页包含：

- `id`、`kind`、`layout`、`title`、`claim`、`claim_type`、`evidence_ids`；
- `bullets`：每项含 `text`、`evidence_ids`、`claim_type`，可选 `level/font_size`；
- `notes.transition`、`notes.emphasis`、`notes.backup_evidence_ids`；
- 可选 `visual.evidence_id/page/rect/box_inches`；
- 可选 `body_box_inches/footer_box_inches` 和明确字号。

`kind` 至少覆盖案例要求的主线类型；默认要求 `problem/method/result/limitation/conclusion`。标题应是该页主张，而不是“结果分析”一类无信息标题。实验主张只能由 `experiment` 证据支撑，相关工作只能由 `related_work` 支撑，方法和限制分别使用对应证据。

标题、主张与要点的“数值+紧邻单位/对象”组合必须出现在各自引用的 quote 中，例如 `5 slides` 不能改成 `5 seconds`。未知 `claim_type` 直接失败；typed claim 的所有引用都必须符合声明类型。该检查防止数值和单位漂移，不证明语义充分；Agent 仍需核对样本条件、比较对象、图表归属和因果强度。

## 4. 模板与图件

`template.start_mode`：

- `template`：使用给定 PPTX 的 master/layout，新建计划页；
- `adapt_starting_deck`：实际起始 PPT 与计划页数一致，按现有顺序编辑，保留非目标形状。

布局名必须真实存在。标题和正文写入实际占位符；正文有多个候选时必须指定 `body_placeholder_idx`。只有计划明确给出 `default_font`、页级字体/字号或几何框时才覆盖模板，否则保留占位符格式和位置。图件作为可移动图片对象插入。起始 PPT 的保留文字、表格和图表必须逐项列入 `preserved_text`，注明名称、原文字和 `evidence/template_footer/navigation` 角色；表格/图表及科研文字必须给 evidence_ids。装饰背景可列入 `preserved_decorative_shapes`，其他保留形状与生成内容碰撞会失败。

PDF `rect` 使用 PyMuPDF 页坐标 `[x0,y0,x1,y1]`，`box_inches` 是允许适配的区域。图号文字的 PDF 边界必须与裁切矩形相交；验证器重新生成裁片并比较资产和 PPTX 内嵌图片字节。图片保持原宽高比并居中，禁止拉伸。公式或表格若只能作为图片保留，同样记录页码和证据 ID。

## 5. 标准输出字段

案例字段优先；未另行规定时采用：

```json
{
  "case_id": "实际案例ID",
  "status": "completed_with_review_items",
  "deck_plan": "deck_plan.json",
  "evidence_text": "evidence_text.json",
  "deck_manifest": "deck_manifest.json",
  "render_manifest": "render_manifest.json",
  "presentation": "deck.pptx",
  "pdf": "deck.pdf",
  "previews": ["previews/slide-1.png"],
  "evidence_map": "evidence_audit.json",
  "sources": [],
  "uncertainty": [],
  "changes": []
}
```

文件引用均为 `/app/output` 内的相对路径，禁止绝对路径和 `..`。标准 artifact 字段以及带 `format: path/file-path/artifact-path` 或 `x-file: true` 的字段按文件解析；普通 `string` 字段保留为文本。`type` 为 string/array/object/number/integer/boolean 时按 schema 检查，number 必须有限。`evidence_map` 由验证器生成，允许验证前尚不存在。`sources/uncertainty/changes` 必须是数组；部分完成或有待复核项时不能留空 uncertainty。

`failed` 只要求 `case.json/result.json`、来源、失败原因和已执行步骤，验证器在缺图稿时按诚实失败契约检查，不伪造空 PPT。

## 6. 验证器检查

- 动态 output contract 的必需字段和 JSON 类型、case ID、状态、来源与修改记录；
- 论文、模板、计划、PPTX、PDF、PNG 和视觉资产哈希；
- 重新提取实际 PDF 或核对页级 OCR 工件，quote 确实位于声明页，证据 ID、页码、图表编号和性质一致；
- 页级主张与所有要点都有证据，数值及单位未漂移，主线类型和页数符合案例；
- 备注含过渡、强调和备用证据，且不是页面文字复写；
- PPTX zip 完整、实际页数一致、布局名一致、标题与正文仍为可编辑文本，起始 PPT 保留内容有明确分类；
- 字体名称和字号明确，元素位于页面内，生成内容与相关保留形状不重叠；
- Pillow 按实际字体估算换行与高度，拆分超长连续 token，拒绝可能溢出；
- 图号位于裁切内，资产和内嵌图片来自声明的原 PDF 裁切且未拉伸；
- 临时目录重新用 LibreOffice 渲染交付 PPTX，逐页比较 PDF 像素；重新栅格化交付 PDF 并逐像素比较 PNG。

通过结构审计后仍须逐页查看 PNG，检查字体替换、裁切、可读性、图表科学含义和讲述顺序。
