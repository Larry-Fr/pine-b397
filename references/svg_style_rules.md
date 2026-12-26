# 可替换的 SVG 组件

## 导入给定矢量素材

在生成脚本里直接使用标准库 ElementTree。对每个 SVG 建立一份 `defs`，按实际使用的素材 ID 导入一次。示例中的相对输入路径以输入目录为基准。

```python
import sys
from pathlib import Path
import xml.etree.ElementTree as ET
sys.path.insert(0, "/skills/weekly-skill/scripts")
from svg_assets import add_symbol

ET.register_namespace("", "http://www.w3.org/2000/svg")
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
root = ET.Element("{http://www.w3.org/2000/svg}svg", viewBox="0 0 800 480", width="800", height="480")
defs = ET.SubElement(root, "defs")
sid = add_symbol(defs, Path("/input/parts/cell.svg"), "cell", symbol_id="cell-v1")
g = ET.SubElement(root, "g", {"data-node-id":"sample"})
ET.SubElement(g, "use", {"href":"#"+sid, "data-asset-id":"cell",
                          "x":"368","y":"188","width":"64","height":"64"})
```

补齐文字和连接后用 `ET.ElementTree(root).write(path, encoding="utf-8")` 保存。仅在已确认旧 ID 时指定 `symbol_id`，默认使用 `inspect` 的稳定 `safe_prefix`。把返回值记入映射。

- 函数保留原 `viewBox`（含非零原点）和根样式，隔离内部 ID、`href`、`url(#…)`、类名，展开简单类、ID 或标签选择器并解析 CSS `var()`。无 `viewBox` 时按绝对宽高及 96 像素每英寸换算。原件不改。
- 允许统一外部图标装饰色时，传 `color_map` 与 `preserve_colors`（支持 `#hex`/`rgb()`/`hsl()`/命名色并同步改写渐变 `<stop stop-color>`）；可用 `fit_symbol_use(parent, sid, aid, x, y, w, h, vb)` 等比居中放置防拉伸。
- 对已有 SVG 原地统一风格可用 `python3 -B /skills/weekly-skill/scripts/style_apply.py restyle --src <in.svg> --dst <out.svg> --style <style_config.json>`（自动剥离内联 CSS、保护 `heatmap`/`legend`/`axis` 等科学编码色不变且统一字体）；新增结构化流程图可用 `style_apply.py compose`。
- 复杂选择器、外部依赖、重复 ID、缺尺寸等须回看原件。函数拒绝时，先在副本展开样式或打包依赖，再按相同规则手工合并。检查渐变、裁切、蒙版和嵌套引用。不要用近似图标代替。
- 以中心定位时左上角为中心减去半尺寸。旋转绕中心进行，文字保持正向。已知绝对坐标时勿再套原稿父级变换。用同一 `viewBox` 比例缩放。方向性器件核对接入口。
- 一个 `data-node-id` 对应一个真实阶段，`data-asset-id` 放在实际实例上。旧图未标注时对照原件复核。有向直线可写 `data-from` 和 `data-to` 对应阶段号，工具会用放置中心提示方向疑点。抑制线、双向尺寸线、引线和无向连接保留语义。

## 位图和生成素材

位图相对 SVG 写入 `<image href="../assets/cell.png" data-asset-id="cell" …/>`。以题面为准，允许时用 `--inline-assets` 内联不超过 256 KB 的图片，其他图保留相对引用并随包交付。同名不同图保留源目录结构，映射始终记录原来源。不要在提示词中搬运编码。

需要生图时，按实际接口传入参考或原图，固定视角、线宽、色板、光照、比例、背景和允许改变的对象。先生成一个无字独立组件，核对轮廓、特征和方向，再以同一文件在各图复用。整图风格迁移只有题面要求时才做，保留原构图并单独叠加可编辑标注。记录真实工具、输入、参数和复用位置。缺指定素材时不得自行生成冒充。
