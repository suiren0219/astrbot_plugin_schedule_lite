# 节日主题素材使用与署名

当前页眉使用 33 张独立的 AI 生成无字 JPEG，按主题标识将下划线改为连字符命名。
二十四节气包含清明和冬至，另外九张为元旦、春节、元宵、劳动节、端午、七夕、中秋、国庆和重阳。
冬至原图为 1800 × 500，其余 32 幅从八幅四格原画裁出，分别为 1200 × 600。深浅模式与自定义背景共用同一份插画。图片只在本地读取，不联网。

## 旧版插画及许可

下表中的 PNG 由 `SOURCES.md` 记录的第三方 SVG 预渲染而来。安装包和源码归档包含七套旧版插画用到的九张 PNG 及来源、署名和许可。在控制台选择「旧版插画」可优先使用这七套图。其他节气与节日沿用 JPEG 插画，两套素材可在文件缺失时互相补位。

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
- 第三方 SVG 下载时均确认无 `<script>`、无 `<foreignObject>`、无外部 http/https/file/data 引用；只作静态 PNG 使用。
