# 模板适配与谱系审计契约

## 1. 输入角色

- **目标模板**：成稿必须继承的 PPTX/POTX 母版、布局、主题和页面尺寸。若运行工具仅支持 PPTX，先将 POTX 合法转换为 PPTX 并记录转换，不改内容。
- **起始演示稿**：需要迁移或批量适配的现有内容；不是目标模板，除非案例明确说明二者相同。
- **论文/科研材料**：科学事实依据。旧稿文字本身不能替代原论文证据。

不得根据文件名猜测角色。读取实际 `case.json`、任务说明和 PPTX 结构后确定。

## 2. 布局映射记录

跨模板适配前，在 `/app/work/layout_mapping.json` 逐页记录：

| 字段 | 含义 |
|-|-|
| `source_slide` / `source_layout` | 旧稿页码与原布局 |
| `source_shapes` | 被迁移的标题、正文、表格、图件、备注形状 ID/名称 |
| `target_layout` | 目标模板中真实存在的布局名称 |
| `title_placeholder_idx` / `body_placeholder_idx` | 实际目标占位符索引 |
| `content_box_inches` / `visual_box_inches` | 在目标版心内的允许区域 |
| `font_mapping` / `color_mapping` | 原字体/颜色到目标主题规则的对应及理由 |
| `omissions` / `uncertainty` | 无法迁移或需复核的内容，不得静默丢弃 |

目标缺布局时选择语义最接近的真实布局并记录理由；缺占位符时只有在案例允许时才用受控文本框，否则标为 partial。不得新建“看起来相似”的母版冒充指定模板。

## 3. 模板指纹

```bash
python scripts/template_audit.py fingerprint \
  --file /app/output/sources/target.pptx \
  --out /app/work/target_fingerprint.json
```

指纹包括：

- PPTX 文件 SHA-256、页面尺寸、真实布局名称/partname 和占位符几何；
- slide master、slide layout 及其关系部件；
- 仅由幻灯片 master 实际引用的 theme 部件。

添加演讲备注可能新增 notes-master 的独立 theme；这不视为改动幻灯片模板。任何目标 master/layout/相关 theme 的缺失或字节变化都构成谱系错误。

## 4. 成稿审计

```bash
python scripts/template_audit.py audit \
  --template /app/output/sources/target.pptx \
  --deck /app/output/deck.pptx \
  --plan /app/output/deck_plan.json \
  --strict --out /app/output/template_audit.json
```

检查项目：

- 目标与成稿页面尺寸一致，master/layout/theme 谱系完全相同；
- 每页使用目标真实布局，且与计划布局一致；
- 全部形状在页面内，标题位于标题占位符；
- 字体文件存在、字体已安装，字号可解析；标题/正文过小产生警告；
- 图片按可见裁切区域计算原始宽高比，与页面形状比例一致；有效分辨率低于阈值产生警告；
- 同一布局的标题几何在整册保持一致，默认容差 0.03 英寸；
- 计划页数/页数上限与成稿一致。

参数：`--image-tolerance 0.02`、`--title-tolerance 0.03`、`--min-dpi 120`。案例有明确阈值时以案例为准。

`status: pass` 表示上述机械检查通过，不证明科学内容、配色美感或原生 PowerPoint 渲染完全一致。`pass_with_warnings` 需要逐项处理或解释；`error` 不得作为已完成适配交付。

## 5. 旧稿内容提取

```bash
python scripts/deck_content.py \
  --deck /app/output/sources/source.pptx \
  --out /app/work/source_content
```

`content.json` 保存逐页文本/run 格式、表格单元格、图片字节哈希和裁切、可读取的图表系列、备注及布局；图片写入 `assets/`。`content.md` 供 Agent 规划。提取结果只是内容清单，不是科学证据，也不授权改写数值。

## 6. 与严格证据/渲染流程组合

模板审计不能替代：

1. `extract_pdf.py` + 严格 `deck_plan.json` 的页级证据；
2. `build_deck.py` 的实际模板构建或同谱系起始稿适配；
3. `render_deck.py` 的真实 PDF/PNG 和哈希；
4. `validate_deck.py` 的 quote、数字单位、证据类型、可编辑性、溢出和独立重渲染检查；
5. 每张最终 PNG 的科学和视觉复核。

实际案例 output contract 不适用严格默认字段时，不强行添加无关结构；保留原字段，用 `deck_tool.py` 和本审计完成适配，并在结果中引用真实的证据、渲染与模板检查文件。
