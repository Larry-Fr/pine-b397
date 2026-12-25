# scientific-figure-series-unifier

玻尔比赛北化分站《科研绘图·系列图的素材与风格统一》（`challenge-c6011c12`）参赛 Skill 作品（v5）。

## 文件结构

- `SKILL.md`：Skill 主入口规范（YAML frontmatter + 轻量化四步流）
- `FORMAT.md`：异构契约适配、声明式双配置骨架、`roles` 绑定与状态判定
- `SUBMISSION.md`：作品说明（好任务 / 好作品 / 好效果及本地实测对照）
- `references/svg_style_rules.md`：共享符号 `add_symbol`（含授权装饰色映射）、位图内联与生图复用规则
- `scripts/fig_kit.py`：100% Python 标准库微工具 CLI（`inspect` / `audit`）
- `scripts/series_contract.py`：契约拆解、`required_files` 必交清单闭环与逐阶段核对
- `scripts/svg_assets.py`：SVG 符号隔离、授权装饰色映射、实例展开与 `data-role` 配色校验
- `scripts/media_probe.py`：100% Python 标准库 PNG/SVG/CSS 与渲染探针支持模块
