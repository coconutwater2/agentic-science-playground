# 系列图配置与验证合同

## 1. 配置关系

`result.json` 将以下文件连成一个案例：

- `series.json`：每幅图的科学内容、方向、尺寸和交付状态；
- `style.json`：全系列唯一视觉规则；
- `asset_map.json`：对象语义、素材文件和逐节点对应关系；
- `generation_manifest.json`：真实模型调用或复用/派生记录；
- `render_manifest.json`：由渲染脚本生成的实际 SVG/PNG 哈希；
- `figures/`、`previews/`：可编辑图稿和实际预览。

配置均含相同 `case_id`。所有交付路径相对输出根目录，禁止绝对路径、`..` 和指向输出树之外的引用。

## 2. series.json

每幅成功图至少包含：

```json
{
  "id": "figure_a",
  "status": "completed",
  "svg": "figures/figure_a.svg",
  "png": "previews/figure_a.png",
  "width_px": 1200,
  "height_px": 800,
  "orientation": "landscape",
  "node_count": 3,
  "preserve_node_ids": ["n_input", "n_process", "n_output"],
  "preserve_edge_ids": ["e_input_process", "e_process_output"],
  "preserve_text": ["Input", "Process", "Output"],
  "source_snapshot": "sources/figure_a.svg",
  "source_sha256": "ACTUAL_SHA256"
}
```

`preserve_text` 应覆盖输出中的全部科学文字，而非只选几个标签；三个 preservation 字段均不可省略。对已有 SVG，验证器直接从源快照提取完整文字多重集合、`tspan` 的上下标/位移结构、节点、连线和路径 `d`，并核对方向及宽高比。源图有而输出缺失、输出自行增加或连线改几何都会失败。确属案例授权的新增内容必须显式写入 `allowed_new_text`、`allowed_new_node_ids` 或 `allowed_new_edge_ids`。

若原图无显式节点/连线概念，应按案例要求定义对象节点；不要把装饰性元素虚增为科学节点。新增图使用 `source_role="new_figure_spec"`。失败图使用 `status=failed` 和 `error`，不声明不存在的 SVG/PNG。

## 3. style.json

`palette.allowed_colors` 是 SVG 结构允许出现的全部六位颜色；`background`、`primary`、`secondary`、`accent`、`text` 等角色指向其中颜色。`fonts` 包含实际 `primary`、`fallbacks`、`min_size_px` 及层级字号。`stroke` 和 `rendering` 固定线宽、线帽、图标画法、视角、光照与阴影。

验证器检查 SVG 属性及内联 style 中的颜色和字体，命名颜色等非合同形式同样拒绝。为避免无法审计的级联规则，`<style>`、外部 CSS、`<use>` 和动画元素不进入本最小合同；使用元素属性、内联样式和显式矢量组件。生成栅格素材的内部像素不能由 SVG 颜色扫描完全验证，必须结合视觉复核。

## 4. asset_map.json

```json
{
  "case_id": "ACTUAL_CASE_ID",
  "assets": [{
    "asset_id": "cell",
    "path": "assets/cell.png",
    "sha256": "ACTUAL_SHA256",
    "semantic": "specific scientific object",
    "source": "generated"
  }],
  "figure_assets": {
    "figure_a": {"n_input": "cell", "n_output": "cell"}
  }
}
```

`asset_id` 使用 ASCII 字母/数字/下划线且不以数字开头。相同对象的跨图复用由相同 ID 和相同哈希体现。派生素材需记录后处理。`figure_assets` 中每个节点必须在 SVG 存在，其 `data-asset-id` 必须与映射一致；节点还必须实际包含对应内嵌 `<image>` 或标有 `data-vector-asset` 的矢量几何。矢量几何的标签及坐标属性须与注册 SVG 一致，不能只保留空节点和素材文件。成功交付中每个注册素材都必须实际显示。

## 5. generation_manifest.json

每个成功调用记录：

```json
{
  "asset_id": "cell",
  "operation": "edit",
  "tool": "generate_image",
  "reference_assets": ["ACTUAL_REFERENCE"],
  "prompt": "ACTUAL_COMPLETE_PROMPT",
  "output": "assets/cell.png",
  "status": "completed",
  "postprocess": "ACTUAL_POSTPROCESS_OR_OMIT"
}
```

成功调用的 `asset_id` 必须注册，`output` 必须与注册路径相同。每种注册素材必须有成功记录；`source=generated` 必须含 `generate/edit`，`source=input` 必须含 `reuse/derive`，`source=derived` 必须含 `derive/edit`。生成/编辑提示词不得为空，编辑必须有参考。所有 `reference_assets` 必须是输出树内真实存在的相对文件。复用输入和纯矢量派生也记录，但工具如实写 `input-copy`、`SVG-edit` 等，不声称调用了生图模型。失败调用写 `status=failed` 和 `error`。

## 6. SVG 结构要求

- 根元素有 `data-figure-id`、`data-orientation` 和匹配声明尺寸的 `viewBox`；
- 节点为 `data-role=node`，具有唯一 `data-node-id`；
- 保留连线为 `data-role=edge` 和对应 `data-edge-id`；
- 科学文字保留为真实 `<text>`，文字/tspan 锚点位于画布内，文字及祖先不使用 transform；连线及祖先也不使用 transform，避免在相同 `d` 上暗藏平移/旋转；
- 映射节点有 `data-asset-id`；
- 栅格 `<image>` 有自身或祖先的 `data-asset-id`，并以 Base64 data URI 内嵌；
- 内嵌解码字节的 SHA-256 等于注册素材哈希；
- 局部矢量组件以 `data-vector-asset` 显式内联，几何与注册 SVG 一致；容器仅允许有界平移和正缩放，禁止零缩放及祖先变换；位图宽高为正并完整位于画布内。禁止外部 `<use>`、CSS、裁剪/遮罩和动画绕过检查。

这些规则防止空白图标、丢失外链和“整幅位图伪装可编辑 SVG”。矢量组件直接内联时，节点映射和源素材哈希仍必须保留。

## 7. 渲染与验证命令

```bash
python scripts/render_series.py --series /app/output/series.json --output-root /app/output
python scripts/validate_series.py --output-dir /app/output
```

渲染器拒绝静默覆盖，除非 `--force`。失败图不访问 SVG/PNG 字段，只写失败渲染记录。`render_manifest.json` 必须覆盖全部图、匹配当前 `series.json` 哈希和 CairoSVG 版本；成功图的哈希必须与最终文件一致。验证器会从最终 SVG 独立重渲染并逐字节比对 PNG，同时检查真实 PNG 格式和尺寸，因此复制另一幅预览或仅更新自报哈希不能通过。修改任何 SVG 或素材后重新渲染。

验证器对原 `output_contract` 的全部字段逐一检查，支持 `case_id`、`status` 等标量及文件数组，并额外定位五个标准配置、`figures` 和 `previews`。`sources`、`uncertainty`、`changes` 必须是数组。部分图失败时结果必须为 `partial`；全部失败为 `failed`，允许无素材的全失败结果；不能将缺图声明为完成。图级 review 状态必须传递到整体结果，review 状态必须有非空 uncertainty。任何校验失败都会覆写 `series_validation.json` 为 `all_checks_passed=false`。

## 8. 验证边界

机器校验不能证明科学语义正确、生成图标与参考对象足够相似或主观风格完全统一。它也不能识别栅格素材内部新增的小文字或错误结构。因此最终必须打开所有 PNG 做视觉复核，并在 `uncertainty` 记录字体识别、低分辨率源图、复杂公式或无法自动核对的内容。
