# 交付与复用

`output_contract` 和题面优先，尤其是输出根目录、状态枚举、路径基准、文件名及旧图是否需要交回。以下是契约留白时的示例。

## 识别契约

- 字段列表或 `required_fields` 只规定相应字段。值为说明文字时按语义填写，备选状态中选一个。模板字典照其层级，`figures` 也可能叫 `generated_artifacts` 或 `unified_figures`。
- JSON Schema 按 `required`、`properties`、数组 `items`、枚举和实际适用分支填写。封闭对象不可多写键。工具仅检查常用子集，另核对引用、条件分支、格式及自定义约束。已有完整校验器可直接使用。
- 按要求使用 `style_manifest`、`asset_to_stage_mapping`、合并的 `reusable_config` 或其他名称。元数据相对 `result.json`，图内路径相对 SVG。探测器兼容工作目录回退，交付不能依赖回退成功。

## 默认示例

假设原稿中的阶段 `sample` 使用 `cell`。此处的尺寸、色值和字体仅演示字段，请从实际参考取值。

`result.json`

```json
{
  "case_id":"demo", "status":"success",
  "figures":[{"id":"a","svg":"figures/a.svg"}],
  "style_config":"style_config.json", "asset_mapping":"asset_mapping.json",
  "sources":["draft/a.svg","parts/cell.svg"], "limits":[], "uncertainty":[]
}
```

`style_config.json` 要让下一张图能直接复用颜色用途、版式锚点、字体层级、描边、对象比例和箭头规则。不同方向可分别记录版式。生图时补充参考来源、`prompt_style_lock` 及实际参数。

```json
{
  "canvas":{"width":800,"height":480,"background":"#FFFFFF","orientation":"LR"},
  "palette":{"ink":"#173A42","liquid":"#167B72","panel":"#E4F3F5"},
  "roles":{"label":{"fill":["#173A42","#B91C1C"]},"value":{"fill":"#167B72"}},
  "fonts":{"family":"Noto Sans CJK SC, Arial, sans-serif","sizes":{"title":26,"body":18,"note":15}},
  "layout":{"title_xy":[32,48],"content_bounds":[32,76,768,440]},
  "stroke":{"connector_width":2,"radius":8,"arrow":"flow"}
}
```
> `roles` 可选，支持单值、多合法值列表及 `exempt_ids`/`element_styles`；审计仅在显式跨互斥角色颜色互换时阻断，局部例外色、`<g>` 继承色与未标注图稿绝不误杀。

`asset_mapping.json` 的 `source` 指向输入原件，`file` 指向随交付携带的可复用副本。同名素材容易混淆时，给副本记录实际 `sha256`，审计会核对文件内容。坐标和旋转按需记录，写清基准。表内不要复制整幅图的拓扑。

```json
{
  "assets":{"cell":{"source":"parts/cell.svg","file":"assets/cell.svg","symbol_id":"cell-v1","mode":"svg_symbol"}},
  "figures":{"a":{"svg":"figures/a.svg","orientation":"LR","expected_node_count":1,
    "used_assets":{"cell":1},"preserved_texts":["样品","5 μL"],
    "placements":[{"id":"sample","asset_id":"cell","center":[400,220],"size":[64,64],"rotation_deg":0}]}}
}
```

## 状态和限制

- 默认完成用 `success`，契约要求 `ok` 等其他值时照用。只有要求预览时才需要 `png`，先在草稿登记路径，生成后核对实际文件。
- 缺指定材料、必需工具或导出失败时用允许的部分完成状态，如 `partial`。只对实际缺失的图号和阶段标缺口。未能生成的预览按契约省略、置空或说明，保留已有 SVG 和真实路径。
- 有冲突、复核未通过或修复耗尽时用允许的待核或失败状态，如 `needs_review`。在 `limits`、`uncertainty` 或指定字段中写明影响、已核的事实和未核的部分。契约未允许的诊断文件留工作目录。
- 退出码 0 可能包含已声明缺件的豁免。几何估算、颜色命中、标签及引用检查不能替代对原稿和成图的核对。
