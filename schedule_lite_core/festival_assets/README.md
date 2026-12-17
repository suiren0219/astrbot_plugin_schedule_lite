# 节日主题素材使用与署名

节日海报中的插画只作为低透明底部点缀使用，随插件以静态 PNG 分发，运行时不联网加载、不执行脚本。PNG 由 `SOURCES.md` 所列固定提交的 SVG 预渲染而来，仅做缩放、去底与透明度处理。

## 落地素材

| 节日 | 本地 PNG | 来源 | 许可 |
|---|---|---|---|
| 元旦 | `jubilee-new-years-day-mid.png` | `clark719664/jubilee` | MIT |
| 春节 | `jubilee-lunar-new-year-mid.png` | `clark719664/jubilee` | MIT |
| 清明 | `game-icons-willow-tree.png`（去黑底改色）、`shuqikhor-rain.png` | Game-Icons / `shuqikhor/pixel-icons` | CC BY 3.0 / MIT |
| 劳动节 | `jubilee-labor-day-mid.png` | `clark719664/jubilee` | MIT |
| 端午 | `jubilee-dragon-boat-festival-mid.png` | `clark719664/jubilee` | MIT |
| 中秋 | `jubilee-mid-autumn-festival-mid.png` | `clark719664/jubilee` | MIT |
| 国庆 | `fluentui-fireworks_flat.png`、`fluentui-sparkler_color.png` | `microsoft/fluentui-emoji` | MIT |

## 署名与许可

- `jubilee`：MIT，Copyright (c) 2026 clark719664，见 `licenses/jubilee-MIT.txt`。
- `shuqikhor/pixel-icons`：MIT，Copyright (c) 2023 shuqikhor，见 `licenses/shuqikhor-MIT.txt`。
- `microsoft/fluentui-emoji`：MIT，Copyright (c) Microsoft Corporation，见 `licenses/fluentui-MIT.txt`。
- Game-Icons 的 `willow-tree.svg` 适用 **CC BY 3.0**，作者 **Caro Asercion**。必须署名：**“Icons made by Caro Asercion”**，见 `licenses/game-icons-CC-BY-3.0.txt`。

MIT 素材要求在各副本或重要部分保留版权与许可声明；上述许可文件随插件分发。逐文件 SHA256、固定 commit、安全边界核验记录见 `SOURCES.md`。

## 边界说明

- `jubilee` 依据仓库根 MIT 声明使用，其逐文件艺术权利链未独立核验。
- 清明没有直接命名的专属插画，采用整树柳树图标（去黑底改色）与 MIT 雨滴组合，未声称额外权利。
- 国庆未加入国旗或未经核验的国家标志，仅使用 MIT 烟花素材。
- 所有素材下载时均确认无 `<script>`、无 `<foreignObject>`、无外部 http/https/file/data 引用；只作静态 PNG 使用。
