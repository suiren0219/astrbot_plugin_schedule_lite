# 节庆素材核验清单（assets-manifest）

> 本清单由「素材只读核验与安全下载」任务产出，供主线程后续代码落地使用。
> 所有文件均以原始字节保存于本 staging 目录，**未做任何编辑、转换或二次加工**。
> 获取方式：仅使用 `gh api repos/<owner>/<repo>/contents/<path>?ref=<commit>` 只读下载，未执行任何下载代码或脚本。
> 核验日期：2026-12-17。

## 一、来源与许可汇总

| 来源仓库 | 固定 commit | 许可证 | 版权声明 | 署名/归属要求 |
|---|---|---|---|---|
| clark719664/jubilee | `6fff7b53a5631731ad7df0c75f01baff13feb046` | MIT | Copyright (c) 2026 clark719664 | 保留版权与许可声明（MIT 第 1 条） |
| game-icons/icons | `82d948812bfe3f269ef8f731dcdb07b08160edc4`（见下方说明） | CC BY 3.0 | 作者 Caro Asercion（ contributor 目录名） | 衍生作品中注明 `"Icons made by Caro Asercion"` |
| shuqikhor/pixel-icons | `92a2d8ff3e9149b87404ec099a27fb90d7399bb9` | MIT | Copyright (c) 2023 shuqikhor | 保留版权与许可声明（MIT 第 1 条） |
| microsoft/fluentui-emoji | `1ffb34c752ecf5d402f04cfb4b392c77f57c54bc` | MIT | Copyright (c) Microsoft Corporation | 保留版权与许可声明（MIT 第 1 条） |

### 许可证文本核对结论

- **jubilee / LICENSE**：标准 MIT 全文，版权行 `Copyright (c) 2026 clark719664`。已核对，许可证与用途相符。
- **game-icons / license.txt**：开头声明「Icons provided under the Creative Commons 3.0 BY or CC0 if mentioned below」，并列出各贡献者；`Caro Asercion` 在贡献者列表中且**未被标注为 CC0**，因此 `caro-asercion/willow-tree.svg` 适用 **CC BY 3.0**。文件末尾明确要求：*Please, include a mention "Icons made by {author}" in your derivative work.* → 落地时须标注 `"Icons made by Caro Asercion"`。另附非强制建议（可发信 delapouite@gmail.com 或推特 @GameIcons），非许可条件。
- **shuqikhor / LICENSE**：标准 MIT 全文，版权行 `Copyright (c) 2023 shuqikhor`。已核对。
- **fluentui / LICENSE**：标准 MIT 全文，版权行 `Copyright (c) Microsoft Corporation.`。已核对。

## 二、逐文件明细

说明：`安全边界` 三列依次为「含 `<script>` / 含 `<foreignObject>` / 含外部引用(http|https|file|data 的 href、xlink:href、url())」，全部为 `否` 表示素材不含可执行或远程加载内容，可直接作为静态资源使用。

### 1. clark719664/jubilee（MIT）

| 本地文件 | 原路径 | 字节 | SHA256 | 安全边界 |
|---|---|---|---|---|
| `jubilee/new-years-day-mid.svg` | `src/art/scenes/new-years-day/mid.svg` | 24524 | `3e08e68d56d54381ba6d3e64d6e940548528865e9ccd9675153d335d63e3ee05` | 否 / 否 / 否 |
| `jubilee/lunar-new-year-mid.svg` | `src/art/scenes/lunar-new-year/mid.svg` | 55968 | `e006045a9dad75980ac253f942b5d18079a28c40b202fd6b75e3d75493e4827e` | 否 / 否 / 否 |
| `jubilee/labor-day-mid.svg` | `src/art/scenes/labor-day/mid.svg` | 18893 | `20fe596cfca73e1b460fb2db5eec0065e3f9465930a013cdc8de89618f01aedb` | 否 / 否 / 否 |
| `jubilee/dragon-boat-festival-mid.svg` | `src/art/scenes/dragon-boat-festival/mid.svg` | 27421 | `9e7eceb4eafb3c063cf4660b67418c428d8913b17cb5f44d50766a250f996b41` | 否 / 否 / 否 |
| `jubilee/mid-autumn-festival-mid.svg` | `src/art/scenes/mid-autumn-festival/mid.svg` | 30859 | `f42c912519b035cc72efd6644656e0069bd8da4e7a2ce1777ad38a66115fa396` | 否 / 否 / 否 |
| `jubilee/LICENSE.txt` | `LICENSE` | 1068 | `c2f57b1e04e1becaa3b2e841567207226db9088d1b8052fc0054a8c0993f06b8` | — |

说明：任务点名的 5 个 `mid.svg` 在固定 commit 中**全部存在**，原路径与给定一致，无缺失、无替代。

### 2. game-icons/icons（CC BY 3.0）

| 本地文件 | 原路径 | 字节 | SHA256 | 安全边界 |
|---|---|---|---|---|
| `game-icons/willow-tree.svg` | `caro-asercion/willow-tree.svg` | 1563 | `66436b1f8ab60f17a61fab1a26956816f0e93005588222ce70836cb32642ec5c` | 否 / 否 / 否 |
| `game-icons/license.txt` | `license.txt` | 1421 | `fac95252798668fab5ea2cb08338f2ebc6bf894a72b19a15af1ca62f0a6d2e79` | — |

说明：任务未给出固定 commit，核验时探测 HEAD = `82d948812bfe3f269ef8f731dcdb07b08160edc4`，下载即固定到该 commit（可复现）。作者 Caro Asercion；须署名 `"Icons made by Caro Asercion"`。

### 3. shuqikhor/pixel-icons（MIT）

| 本地文件 | 原路径 | 字节 | SHA256 | 安全边界 |
|---|---|---|---|---|
| `shuqikhor/zongzi.svg` | `icons/zongzi.svg` | 478 | `9fc3b310978b12c8d207886cd1bf5a4910460d3b4e3369a289f72ad798758f6e` | 否 / 否 / 否 |
| `shuqikhor/mooncake-whole.svg` | `icons/mooncake-whole.svg` | 861 | `747b21045908ad33cfe2875c93359da014c0367bfef1b62f92167955c8aa619a` | 否 / 否 / 否 |
| `shuqikhor/mooncake-slice.svg` | `icons/mooncake-slice.svg` | 483 | `fa259a8b7ad078a2e1148118f7d98ad4ebb615ebdb4b3009dd8536538c087eda` | 否 / 否 / 否 |
| `shuqikhor/rabbit-grey.svg` | `icons/rabbit-grey.svg` | 734 | `176970e6e8fde2d71a0ad2461b4b8fd3d8f90e1369389c62f6460e377829610d` | 否 / 否 / 否 |
| `shuqikhor/rabbit-white.svg` | `icons/rabbit-white.svg` | 520 | `747d14938d3c0e4e68cc72551c92417f56a2ab5677e659e9a700056a0d5d4e7a` | 否 / 否 / 否 |
| `shuqikhor/rain.svg` | `icons/rain.svg` | 538 | `8f80d87fcd2a8db47bd71b828472a5062e2e985f44f2b3fc6027ac22e720fdc0` | 否 / 否 / 否 |
| `shuqikhor/LICENSE.txt` | `LICENSE` | 1066 | `18d061630f8b5943b20de90cc1508435d1ad43909f986799699ab838bc18e0b0` | — |

说明：按「真粽子、月饼、兔子、雨」主题精确选取并下载以上 6 个文件。粽子=`zongzi`，月饼=`mooncake-whole` + `mooncake-slice`，兔子=`rabbit-grey` + `rabbit-white`，雨=`rain`。仓库中另有 `siumai1/2/3.svg`（烧卖）等相近图标，未纳入。全部在固定 commit 中存在。

### 4. microsoft/fluentui-emoji（MIT）

| 本地文件 | 原路径 | 字节 | SHA256 | 安全边界 |
|---|---|---|---|---|
| `fluentui/fireworks_color.svg` | `assets/Fireworks/Color/fireworks_color.svg` | 17067 | `788bb762523cd906bc260eda50fd5baa42908cac28996ae3b182474109d4f130` | 否 / 否 / 否 |
| `fluentui/fireworks_flat.svg` | `assets/Fireworks/Flat/fireworks_flat.svg` | 5898 | `317e235cc20b99cb06f2c5f28ba30292e9eadfd2093b97903d2c4a5cfc551125` | 否 / 否 / 否 |
| `fluentui/red_paper_lantern_color.svg` | `assets/Red paper lantern/Color/red_paper_lantern_color.svg` | 9532 | `eff9f0bed276d36d2dd223fd09f95b061bae22899237d488154a0aaeda22e01e` | 否 / 否 / 否 |
| `fluentui/red_paper_lantern_flat.svg` | `assets/Red paper lantern/Flat/red_paper_lantern_flat.svg` | 1084 | `8aa35e020bff355e7816ea4fb6bc8d2ece5f56131c53adf07dc25774b04d1326` | 否 / 否 / 否 |
| `fluentui/red_envelope_color.svg` | `assets/Red envelope/Color/red_envelope_color.svg` | 12355 | `19f4ce31862ee7bacaabce36e30b8a9d621b79e8317ff4f2af12012b5c76f0ff` | 否 / 否 / 否 |
| `fluentui/red_envelope_flat.svg` | `assets/Red envelope/Flat/red_envelope_flat.svg` | 3110 | `d390a3aab558bd7e45742bc488db8444d550893a47e084e7dde636d8d1e35741` | 否 / 否 / 否 |
| `fluentui/sparkler_color.svg` | `assets/Sparkler/Color/sparkler_color.svg` | 17859 | `dfa28a7726d17cb171631e753f2a2392dbc404c21774d89904d5a9762773eca2` | 否 / 否 / 否 |
| `fluentui/LICENSE.txt` | `LICENSE` | 1141 | `c2cfccb812fe482101a8f04597dfc5a9991a6b2748266c47ac91b6a5aae15383` | — |

说明：按「烟花/灯笼/红包等」主题精确选取并下载以上 7 个文件：烟花=`Fireworks`（Color/Flat）、灯笼=`Red paper lantern`（Color/Flat）、红包=`Red envelope`（Color/Flat）、手持烟花/仙女棒=`Sparkler`（Color）。该仓库每个图标通常提供 Color / Flat / High Contrast 三种风格，本次仅落地 Color 与 Flat，未取 High Contrast。全部在固定 commit 中存在。

## 三、异常与注意

- **缺失文件**：无。任务点名的 jubilee 5 个节日 `mid.svg`、game-icons `willow-tree.svg`、shuqikhor 6 个主题图标、fluentui 主题图标均在指定 commit 中存在并成功下载。
- **game-icons 未指定固定 commit**：任务未给出 commit，本次以其探测时 HEAD `82d948812bfe3f269ef8f731dcdb07b08160edc4` 固定并下载，保证可复现。若主线程需与特定历史版本对齐，可再指定 commit 重新核验。
- **安全边界**：全部 SVG 均未发现 `<script>`、`<foreignObject>` 或指向 http/https/file/data 的外部引用；未发现远程加载或可执行内容，可作为静态资源安全落地。
- **署名落地提醒**：MIT 三项（jubilee / shuqikhor / fluentui）须在成品中保留各自版权与许可声明；CC BY 3.0 的 `willow-tree.svg` 须显式标注 `"Icons made by Caro Asercion"`。

## 三·补 请求 URL 安全约束合规复核

针对补充的硬性约束（仅允许 http/https；发请求前校验 host，拒绝 localhost/回环/私有/保留地址；固定 commit 若重定向到私网须停止）复核结论：

- **下载通道**：全部素材通过 `gh api repos/<owner>/<repo>/contents/<path>?ref=<sha>` 获取，目标主机固定为 `api.github.com`（HTTPS），无自定义 host、无 `127.0.0.1`、无回环/私有/保留地址参与。未使用 curl 执行脚本，未执行任何下载代码。
- **主机解析校验**：`api.github.com` → `20.205.243.168`，`raw.githubusercontent.com` / `objects.githubusercontent.com` → `185.199.108.[133-111]`（实际均为 185.199.108~111.133），`github.com` → `140.82.112.3`，全部为公网单播地址，无私有/回环/保留/链路本地地址。
- **重定向链校验**：对同一 API 用 `gh api -i` 检查响应头，直接 `HTTP/2.0 200 OK`、`Content-Type: application/json`，无 `Location` 跳转；另用独立 `urllib` 加载器（显式只允许 http/https、对每个重定向 host 解析后拒绝私网/回环/保留地址）复核，全程无重定向、无被拦截跳板。素材 content 以 base64 内联返回，未触发 objects.githubusercontent.com 二次跳转。
- **固定 commit 无异常**：四个 commit 均未出现指向私网的重定向；下载在首个 200 响应即完成。
- **预览页 127.0.0.1 未参与**：未访问、未下载、未作为任何请求目标，仅为（本任务不接触的）用户本机合成预览地址。

## 四、staging 目录文件清单

```
D:/projects/astrbot/schedule-lite-festival-assets-staging/
├── assets-manifest.md
├── _probe/                         # 核验用临时文件（文件树 JSON、检查报告），非交付素材
│   ├── jubilee.tree.json
│   ├── gameicons.tree.json
│   ├── shuqikhor.tree.json
│   ├── fluentui.tree.json
│   ├── report.json
│   └── *.err                       # 均为空文件（无错误）
├── jubilee/
│   ├── new-years-day-mid.svg
│   ├── lunar-new-year-mid.svg
│   ├── labor-day-mid.svg
│   ├── dragon-boat-festival-mid.svg
│   ├── mid-autumn-festival-mid.svg
│   └── LICENSE.txt
├── game-icons/
│   ├── willow-tree.svg
│   └── license.txt
├── shuqikhor/
│   ├── zongzi.svg
│   ├── mooncake-whole.svg
│   ├── mooncake-slice.svg
│   ├── rabbit-grey.svg
│   ├── rabbit-white.svg
│   ├── rain.svg
│   └── LICENSE.txt
└── fluentui/
    ├── fireworks_color.svg
    ├── fireworks_flat.svg
    ├── red_paper_lantern_color.svg
    ├── red_paper_lantern_flat.svg
    ├── red_envelope_color.svg
    ├── red_envelope_flat.svg
    ├── sparkler_color.svg
    └── LICENSE.txt
```

交付素材文件合计：SVG 19 个 + LICENSE 4 份 = 23 个文件（均有字节数、SHA256、安全边界记录如上）。
