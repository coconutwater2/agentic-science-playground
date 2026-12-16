---
name: "evidence-linked-academic-ppt"
description: "将实际论文或科研材料重组为使用指定 master/layout 的可编辑学术 PPT，保留逐页证据定位、图表编号、数值单位和讲解备注，并导出 PDF/PNG 复核。适用于论文答辩、组会和学术报告的案例输入含 PDF、模板或起始 PPT 时；不用于脱离来源撰写科学结论、科研绘图美化或通用营销演示。"
---

# 证据门控的论文转学术 PPT

先建立论文证据与页面主张的对应，再生成演示文件。不得按论文段落顺序直接切页，不得提交预制案例答案。完整字段见 [docs/CONTRACT.md](docs/CONTRACT.md)。

## 输入与依赖

读取 `/input/case.json`、`task.md` 及其实际 PDF、PPTX/POTX 模板或起始演示文件。确认 `case_id`、听众、时长、页数上限或精确页数、语言、模板/软件版本和 `output_contract`。所有结论只来自实际材料。

- Python：`python-pptx==1.0.2`、`PyMuPDF==2.2`、Pillow。
- 系统：LibreOffice、`pdftoppm`；需要时调用案例提供的 OCR、PDF 渲染和字体发现工具。
- ReportLab 仅用于自建合成示例，不是正式案例依赖。
- 依赖缺失时先安装已声明版本；安装或授权不可用时保存诚实 partial/failed，不声称已导出。

## 1. 先保存可审计状态

在 `/app/work` 工作，在 `/app/output` 交付。读取案例后立即写 `case.json` 和 `result.json` 初稿，保留所有原 output contract 字段。每次实质修改更新 `changes`，记录来源、页码、模板、工具版本和未决问题。

输入加密、论文不可读、模板缺失或页数约束冲突时，区分材料缺失、无法判断和运行失败；先保存失败原因，不用默认模板或虚构内容冒充完成。

## 2. 提取论文，不猜测内容

```bash
python3 /skills/weekly-skill/scripts/extract_pdf.py \
  --pdf /app/work/paper.pdf --output /app/output/evidence_text.json
```

- 对每页检查文本、页数和图像状态。`needs_ocr` 页调用案例 OCR 工具，将该页改为 `status: ocr` 并记录 `ocr.tool/artifact/sha256`，artifact 为实际页级 UTF-8 OCR 文本；案例须给出可复跑的 `ocr_command`，验证器会重新渲染页并重跑。原生文本页禁止改标 OCR；没有可复跑命令时不得以 OCR 证据完成，只能报告 partial。
- 阅读摘要、结尾、图表标题和结果段落，识别研究问题、论文自身方法、主要实验结果、限制和结论。
- 区分本文实验、他人工作、方法说明、示意图和讨论。标题或图号只作定位，事实以原文和实际图件为准。

## 3. 建立证据账本

为每条将上页的事实创建唯一证据 ID，记录 `source/page/locator/quote/nature`；图表另记 `reference`。

- `quote` 必须是指定 PDF 页的连续原文，允许空白规范化；不能拼接不同页制造证据。
- 保留数值、单位、样本条件、比较对象和原文限定词。不得增强因果、性能或显著性表述。
- 实验结果用 `experiment`，相关研究用 `related_work`，流程示意用 `illustration`，限制用 `limitation/discussion`。
- 图表无法提取时保留页级文本证据并说明缺失，不生成替代数据图。

## 4. 先写页级计划

写 `/app/output/deck_plan.json`，结构按契约。页序围绕“问题 → 方法 → 关键证据 → 限制 → 结论”，而不是论文章节顺序。

每页只保留一个可陈述的主张，标题直接表达该主张。正文使用可讲述的短要点，通常不超过 3 个；主次证据不挤在同一层。固定页数下优先保留贡献与关键证据，把补充细节放备注。

- 每页 `evidence_ids` 支撑标题主张；每个 bullet 另有自己的 `evidence_ids` 和 `claim_type`。
- 标题或要点中的每个数值必须能在对应 quote 中找到；单位与条件随数值保留。
- 每页备注包含 `transition`、`emphasis`、`backup_evidence_ids`：说明如何进入下一页、需要强调的条件及被追问时的证据，不复述页面文字。
- 计划页数不得超过案例上限；若要求精确页数，必须一致。

## 5. 在实际模板内排版

记录模板真实 SHA-256 和布局名称。只使用实际 `slide_layouts` 中存在的布局，不另建替代 master，不覆盖模板主题、配色或页脚规则。

- `template` 模式：在指定 master/layout 上新建计划页。
- `adapt_starting_deck` 模式：复用起始 PPT 的现有页和布局，只改目标标题/正文及本工具命名的 `VISUAL`、`EVIDENCE_FOOTER`；其他保留文字逐项写入 `preserved_text` 并分类，装饰背景列入 `preserved_decorative_shapes`，检查与生成内容的碰撞。
- 只有案例/计划明确允许时才用 `default_font`、页级字体字号或几何框覆盖模板；否则继承实际占位符的格式和位置。多个正文候选时明确 `body_placeholder_idx`。
- 标题和正文必须是可编辑文本。不要整页栅格化，不用自动缩小字号解决溢出；缩短文字、调整允许区域或更换真实布局。
- 根据模板占位符确定 `body_box_inches/footer_box_inches`，避免标题、正文、图件和证据页脚重叠。
- 图件从声明的 PDF 页和坐标裁切，保留图号/图注及必要坐标轴。图片在原比例下居中适配，禁止拉伸。
- 字体必须真实安装并在计划中给出实际字体文件路径；缺字或替换时记录并重新渲染。

## 6. 构建、导出、独立验证

```bash
python3 /skills/weekly-skill/scripts/build_deck.py \
  --plan /app/output/deck_plan.json --output-root /app/output
python3 /skills/weekly-skill/scripts/render_deck.py \
  --deck /app/output/deck.pptx --output-root /app/output
python3 /skills/weekly-skill/scripts/validate_deck.py --output-dir /app/output
```

已有输出只有明确允许重建时才加 `--force`。构建器生成 `deck_manifest.json`；渲染器生成 `render_manifest.json`；验证器生成 `evidence_audit.json`。任一检查非零退出时先修复，不保留旧的成功审计。

验证包括动态契约及字段类型、从实际 PDF 重新取证或 OCR 工件、数值与单位、证据性质、页级映射、备注、模板、可编辑文本、保留内容、字体、元素边界、超长 token 和估算溢出、图片原裁片及宽高比。验证器还在临时目录重新渲染 PPTX，比较 PDF 像素，并重新栅格化 PDF 比较全部 PNG。估算排版不是 Office 的完整排版引擎，因此还必须逐页查看 PNG：检查裁切、字体替换、可读性、图文对应、页序和讲解时间。

## 7. 完成 result.json

按原案例字段填写实际文件相对路径；通常包含 `deck_plan/evidence_text/deck_manifest/render_manifest/presentation/pdf/previews/evidence_map`，以及 `case_id/status/sources/uncertainty/changes`。

- `completed`：证据、可编辑文件、导出和逐页复核均完成，无已知未决项。
- `completed_with_review_items`：产物齐全但仍有明确人工复核或语义限制，逐条写入 uncertainty。
- `partial`：保存已完成的计划或演示，说明缺哪些页、图、导出或复核；计划中同时标 `status: partial`。
- `failed`：无法形成演示时保留案例、来源、失败原因和修改记录，不创建虚假空壳。

不得声称已运行未执行的渲染、人工目视或基础 Agent 对照，不填写未测 benchmark 分数。

## 最小示例与边界

[examples/README.md](examples/README.md) 提供完全合成的 3 页论文、5 页演示计划和真实 PPTX→PDF→PNG 调用。它不是官方案例答案。审计能发现引用与版面结构错误，但不能自动证明科学解释、叙事质量或相对基础 Agent 的增益；这些仍需逐页科学审阅和平台对照。
