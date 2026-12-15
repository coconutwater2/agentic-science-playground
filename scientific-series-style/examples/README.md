# 合成系列图接口示例

本目录是完全自建的合成样例，不是 `case-0101` 至 `case-0104` 的输入或答案。两幅原始 SVG 各有 3 个节点、2 条连线和不同配色；统一后保留全部节点、连线、图题和标签，共用圆形单元与六边形过程单元两种矢量素材。

## 运行

```bash
example_out=$(mktemp -d)
python examples/build_example.py "$example_out"
python scripts/render_series.py \
  --series "$example_out/series.json" \
  --output-root "$example_out"
python scripts/validate_series.py \
  --output-dir "$example_out"
```

依赖为 Python、Pillow 和 CairoSVG。构建器只生成纯文本 SVG 与配置，不调用生图模型；`generation.example.json` 因此如实使用 `reuse` 和 `input-copy`，不把矢量编辑描述成模型生成。

## 文件分工

- `input_svg/`：原始异风格合成图；
- `assets/`：可复用文本 SVG 素材；
- `series.example.json`：科学内容账本和交付路径；
- `style.example.json`：统一配色、字体、描边与渲染规则；
- `asset_map.example.json`：素材哈希和逐节点映射；
- `generation.example.json`：复用型证据记录；
- `case.json`、`result.example.json`：合成合同与结果映射。

运行后由脚本生成 `figures/`、`previews/` 和 `render_manifest.json`，验证器写 `series_validation.json`。提交包不包含这些二进制测试结果。

真实任务若需生成新对象，应使用 SKILL.md 的参考图生图流程，将最终 PNG/JPEG 以 data URI 内嵌 SVG，并记录真实工具、参考、提示词和后处理。不能直接沿用本示例的对象语义、节点数或样式。
