"""图片渲染：Markdown 帮助文档分页 + “群友在上什么课”卡片。

只依赖 Pillow 和中文字体，找不到字体/没装 Pillow 时由调用方退回文本。
图片统一按 2 倍分辨率绘制再缩小，保证文字边缘清晰。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

from .holiday import FESTIVAL_NAMES, SOLAR_TERMS
from .normalize import minutes_of

try:
    from PIL import Image, ImageDraw, ImageFont

    PIL_AVAILABLE = True
except Exception:  # noqa: BLE001
    PIL_AVAILABLE = False
    Image = ImageDraw = ImageFont = None  # type: ignore

SCALE = 2
RENDER_VERSION = "5"

# 两套插画均只通过固定标识选择本地文件。
FESTIVAL_ART = {key: key.replace("_", "-") + ".jpg" for key in FESTIVAL_NAMES}
FESTIVAL_ART_DIR = Path(__file__).resolve().parent / "festival_assets"
LEGACY_ART = {
    "new_year": ("jubilee-new-years-day-mid.png",),
    "lunar_new_year": ("jubilee-lunar-new-year-mid.png",),
    "qingming": ("game-icons-willow-tree.png", "shuqikhor-rain.png"),
    "labor_day": ("jubilee-labor-day-mid.png",),
    "dragon_boat": ("jubilee-dragon-boat-festival-mid.png",),
    "mid_autumn": ("jubilee-mid-autumn-festival-mid.png",),
    "national_day": ("fluentui-fireworks_flat.png", "fluentui-sparkler_color.png"),
}


def festival_key_for_label(label: str) -> str:
    """匹配年度日历中的假期名称，兼容除夕和连休中的农历日期。"""
    for key, names in (
        ("national_day", ("国庆", "十一黄金周")),
        ("mid_autumn", ("中秋",)),
        ("dragon_boat", ("端午",)),
        ("labor_day", ("劳动节", "五一")),
        ("qingming", ("清明",)),
        ("lunar_new_year", ("春节", "除夕", "新春", "正月", "大年", "农历新年")),
        ("new_year", ("元旦",)),
    ):
        if any(name in label for name in names):
            return key
    return next((key for key, name in FESTIVAL_NAMES.items() if name in label), "")


def _festival_art_key(title: str, subtitle: str, note: str) -> str:
    """兼容旧版直接调用渲染器的海报；插件传入明确标识，不走文案匹配。"""
    text = f"{title} {subtitle} {note}"
    # 明确的节名优先于「团圆」「新年」等可能指代多个节日的旧版文案。
    key = festival_key_for_label(text)
    if key:
        return key
    for key, words in (
        ("national_day", ("盛世华章", "山河锦绣")),
        ("mid_autumn", ("团圆", "月饼")),
        ("dragon_boat", ("龙舟", "粽子", "蒲艾")),
        ("qingming", ("雨润",)),
        ("lunar_new_year", ("纳福",)),
        ("new_year", ("新年", "新岁")),
    ):
        if any(word in text for word in words):
            return key
    return ""


def _load_banner_art(key: str, legacy: bool, width: int, height: int):
    """两套本地素材互为后备，旧版透明插画仅占页眉右侧。"""
    files = LEGACY_ART.get(key)
    for use_legacy in (legacy, not legacy):
        if use_legacy and not files:
            continue
        try:
            if not use_legacy:
                with Image.open(FESTIVAL_ART_DIR / FESTIVAL_ART[key]) as src:
                    art = src.convert("RGB")
                art_w = min(width, round(height * art.width / art.height))
                return art.resize((art_w, height), Image.LANCZOS)

            layer = Image.new("RGBA", (round(width * 0.56), height))
            for index, filename in enumerate(files):
                with Image.open(FESTIVAL_ART_DIR / filename) as src:
                    icon = src.convert("RGBA")
                icon = icon.crop(icon.getbbox())
                if len(files) == 1:
                    scale = min(layer.width / icon.width, height / icon.height)
                    icon = icon.resize((round(icon.width * scale), round(icon.height * scale)), Image.LANCZOS)
                    xy = (layer.width - icon.width, height - icon.height)
                else:
                    size = round(height * (0.82 if not index else 0.38))
                    icon.thumbnail((size, size), Image.LANCZOS)
                    x = layer.width - round(height * (0.20 if not index else 1.12)) - icon.width
                    xy = (x, round(height * (0.10 if not index else 0.22)))
                layer.alpha_composite(icon, xy)
            return layer
        except (OSError, ValueError):
            continue
    return None


def _draw_festival_banner(
    image: Any, key: str, height: int, style: dict, dark: bool, background: bool,
) -> None:
    """插画裁在独立的页眉内，左侧向纸色渐隐，不与课程和提醒叠放。"""
    w, h = image.width, _s(height)
    paper = Image.new("RGBA", (w, h), style["page"])
    if key not in FESTIVAL_ART:
        image.paste(paper, (0, 0))
        return
    art = _load_banner_art(key, style["festival_art"] == "legacy", w, h)
    if art is not None:
        if key == "qingming" and art.mode == "RGBA":
            alpha = art.getchannel("A")
            art = Image.new("RGBA", art.size, style["accent"])
            art.putalpha(alpha)
        art_w = art.width
        banner = paper.copy() if art.mode == "RGBA" else image.crop((0, 0, w, h))
        strength = (0.84 if dark else 1.0) * (0.84 if background else 1.0)
        if art.mode == "RGBA":
            art.putalpha(art.getchannel("A").point(lambda a: round(a * strength)))
        else:
            art.putalpha(round(255 * strength))
        banner.alpha_composite(art, (w - art_w, 0))
        start = max(round(w * 0.43), w - art_w)
        length = max(1, min(round(w * 0.20), round(art_w * 0.42)))
        mask = Image.new("L", (w, 1))
        mask.putdata([round(255 * min(1, max(0, (x - start) / length))) for x in range(w)])
        paper.paste(banner, (0, 0), mask.resize((w, h)))
    image.paste(paper, (0, 0))


# Windows / Linux / macOS 常见中文字体
FONT_PAIRS = (
    ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc"),
    ("C:/Windows/Fonts/msyh.ttf", "C:/Windows/Fonts/msyhbd.ttf"),
    ("C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simhei.ttf"),
    ("C:/Windows/Fonts/simsun.ttc", "C:/Windows/Fonts/simsun.ttc"),
    (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    ),
    (
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    ),
    (
        "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
        "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Bold.otf",
    ),
    (
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ),
    (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ),
)

# 节日海报的宋体标题栈，缺失时回退到上面的黑体。
SERIF_FONT_PAIRS = (
    ("C:/Windows/Fonts/simsun.ttc", "C:/Windows/Fonts/simsun.ttc"),
    ("C:/Windows/Fonts/STSONG.TTF", "C:/Windows/Fonts/STSONG.TTF"),
    (
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
    ),
    (
        "/usr/share/fonts/truetype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSerifCJK-Bold.ttc",
    ),
    (
        "/usr/share/fonts/opentype/noto/NotoSerifCJKsc-Regular.otf",
        "/usr/share/fonts/opentype/noto/NotoSerifCJKsc-Bold.otf",
    ),
    (
        "/usr/share/fonts/truetype/arphic/uming.ttc",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
    ),
)

WENKAI_FONT_PAIRS = (
    ("C:/Windows/Fonts/LXGWWenKai-Regular.ttf", "C:/Windows/Fonts/LXGWWenKai-Medium.ttf"),
    ("/usr/share/fonts/truetype/lxgw-wenkai/LXGWWenKai-Regular.ttf",
     "/usr/share/fonts/truetype/lxgw-wenkai/LXGWWenKai-Medium.ttf"),
    ("/usr/share/fonts/lxgw-wenkai/LXGWWenKai-Regular.ttf",
     "/usr/share/fonts/lxgw-wenkai/LXGWWenKai-Medium.ttf"),
)

FONT_STACKS = {
    "sans": FONT_PAIRS,
    "serif": SERIF_FONT_PAIRS,
    "wenkai": WENKAI_FONT_PAIRS,
}

# 数据目录 fonts/ 下优先使用的字体文件名；用户不必改系统字体。
FONT_FILES = {
    "sans": {
        "regular": ("SourceHanSansCN-Regular.otf", "NotoSansCJK-Regular.ttc", "msyh.ttc"),
        "bold": ("SourceHanSansCN-Bold.otf", "NotoSansCJK-Bold.ttc", "msyhbd.ttc"),
    },
    "serif": {
        "regular": ("SourceHanSerifCN-Regular.otf", "NotoSerifCJK-Regular.ttc", "simsun.ttc"),
        "bold": (
            "SourceHanSerifCN-SemiBold.otf",
            "SourceHanSerifCN-Bold.otf",
            "NotoSerifCJK-Bold.ttc",
            "simsun.ttc",
        ),
    },
    "wenkai": {
        "regular": ("LXGWWenKai-Regular.ttf", "LXGWWenKai-Light.ttf"),
        "bold": ("LXGWWenKai-Medium.ttf", "LXGWWenKai-Regular.ttf"),
    },
}

_font_cache: dict[tuple[str, int], Any] = {}
_pair_cache: dict[str, tuple[str, str]] = {}


def _font_family_choice(font_family: str = "auto") -> str:
    choice = str(font_family or "auto").strip().lower()
    return choice if choice in ("auto", "sans", "serif", "wenkai") else "auto"


def _theme_font_family(theme: str, font_family: str, role: str) -> str:
    """默认统一用黑体，手选的宋体或文楷只用于标题。"""
    choice = _font_family_choice(font_family)
    if role == "title" and choice in ("serif", "wenkai"):
        return choice
    return "sans"


@lru_cache(maxsize=64)
def _font_index(path: str) -> int | None:
    """字体集合优先简体中文面。损坏文件及只能画西文的字体跳过。"""
    if not PIL_AVAILABLE or not Path(path).is_file():
        return None
    fallback = None
    faces = 32 if Path(path).suffix.lower() in (".ttc", ".otc") else 1
    for index in range(faces):
        try:
            face = ImageFont.truetype(path, 24, index=index)
            family = face.getname()[0] or ""
            missing = bytes(face.getmask("\uffff"))
            if any(bytes(face.getmask(ch)) == missing for ch in "课表元旦"):
                continue
            if re.search(r"(?:CJK |PingFang |Hiragino Sans )SC\b|简体", family, re.I):
                return index
            if fallback is None:
                fallback = index
        except (OSError, ValueError):
            break
    return fallback


def _font_pair(
    custom: str = "",
    family: str = "auto",
    fonts_dir: str = "",
    role: str = "body",
) -> tuple[str, str]:
    key = f"{custom}|{family}|{fonts_dir}|{role}"
    if key in _pair_cache:
        return _pair_cache[key]
    if custom and _font_index(custom) is not None:
        _pair_cache[key] = (custom, custom)
        return _pair_cache[key]
    family = family if family in FONT_STACKS else "sans"
    if fonts_dir:
        folder = Path(fonts_dir)
        names = FONT_FILES.get(family, FONT_FILES["sans"])
        regular = next(
            (str(folder / name) for name in names["regular"] if _font_index(str(folder / name)) is not None),
            "",
        )
        bold = next(
            (str(folder / name) for name in names["bold"] if _font_index(str(folder / name)) is not None),
            "",
        )
        if not regular:
            regular = bold
        if regular:
            _pair_cache[key] = (regular, bold or regular)
            return _pair_cache[key]
    for regular, bold in FONT_STACKS.get(family, FONT_PAIRS):
        if _font_index(regular) is not None:
            pair = (regular, bold if _font_index(bold) is not None else regular)
            _pair_cache[key] = pair
            return pair
    if family != "sans":
        return _font_pair(custom, "sans", fonts_dir, role)
    _pair_cache[key] = ("", "")
    return _pair_cache[key]


def _theme_font_pairs(
    theme: str = "classic",
    font_path: str = "",
    font_family: str = "auto",
    fonts_dir: str = "",
) -> tuple[str, str, str]:
    """返回 (正文字体, 正文粗体, 标题粗体)。自定义 font_path 优先级最高。"""
    body_family = _theme_font_family(theme, font_family, "body")
    title_family = _theme_font_family(theme, font_family, "title")
    body_regular, body_bold = _font_pair(font_path, body_family, fonts_dir, "body")
    _title_regular, title_bold = _font_pair(font_path, title_family, fonts_dir, "title")
    if not body_regular:
        body_regular, body_bold = _title_regular, title_bold
    return body_regular, body_bold, title_bold or body_bold


def available(font_path: str = "", font_family: str = "auto", fonts_dir: str = "") -> bool:
    if not PIL_AVAILABLE:
        return False
    regular, _, _ = _theme_font_pairs("classic", font_path, font_family, fonts_dir)
    return bool(regular)

STATUS_STYLE = {
    0: ("#6D28D9", "#EDE9FE"),  # 分身中
    1: ("#047857", "#D1FAE5"),  # 进行中
    2: ("#B45309", "#FEF3C7"),  # 翘课中
    3: ("#1D4ED8", "#DBEAFE"),  # 下一节
    4: ("#64748B", "#F1F5F9"),  # 已结束
    5: ("#94A3B8", "#F8FAFC"),  # 无课程
    6: ("#0369A1", "#E0F2FE"),  # 请假中
}

AVATAR_COLORS = (
    "#2563EB", "#7C3AED", "#DB2777", "#EA580C",
    "#059669", "#0891B2", "#4F46E5", "#B45309",
)


def _font(path: str, size: int):
    key = (path, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, size, index=_font_index(path) or 0)
    return _font_cache[key]


def _s(value: float) -> int:
    return int(round(value * SCALE))


def _cleanup(out_dir: Path, pattern: str, keep: int = 60) -> None:
    files = sorted(out_dir.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files[keep:]:
        try:
            path.unlink()
        except OSError:
            pass


def _prune_day_dirs(out_dir: Path, current: str, keep: int = 3) -> None:
    """状态卡片缓存按天分目录，只保留最近几天，避免缓存目录无限增长。"""
    try:
        day_dirs = sorted(
            (
                d
                for d in out_dir.iterdir()
                if d.is_dir() and d.name.isdigit() and len(d.name) == 8
            ),
            key=lambda d: d.name,
        )
        for stale in day_dirs:
            if stale.name == current or len(day_dirs) - day_dirs.index(stale) <= keep:
                continue
            for f in stale.iterdir():
                try:
                    f.unlink()
                except OSError:
                    pass
            try:
                stale.rmdir()
            except OSError:
                pass
    except OSError:
        pass


# ---------------------------------------------------------------- Markdown


_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")
_UNIT_RE = re.compile(r"[A-Za-z0-9_@#./:%+\-]+|\s+|.")


def _segments(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    pos = 0
    for match in _INLINE_RE.finditer(text):
        if match.start() > pos:
            out.append((text[pos : match.start()], "normal"))
        token = match.group(0)
        if token.startswith("**"):
            out.append((token[2:-2], "bold"))
        else:
            out.append((token[1:-1], "code"))
        pos = match.end()
    if pos < len(text):
        out.append((text[pos:], "normal"))
    return out


def _wrap(
    text: str,
    max_width: int,
    size: int,
    regular: str,
    bold: str,
) -> list[list[tuple[str, str]]]:
    fonts = {
        "normal": _font(regular, _s(size)),
        "bold": _font(bold, _s(size)),
        "code": _font(regular, _s(size)),
    }
    lines: list[list[tuple[str, str]]] = []
    current: list[tuple[str, str]] = []
    width = 0.0

    def flush():
        nonlocal current, width
        while current and current[-1][0].isspace():
            current.pop()
        lines.append(current)
        current = []
        width = 0.0

    for piece, style in _segments(text):
        for unit in _UNIT_RE.findall(piece):
            if unit == "\n":
                flush()
                continue
            font = fonts[style]
            unit_w = font.getlength(unit)
            if current and width + unit_w > max_width:
                flush()
                if unit.isspace():
                    continue
            if not current and unit == " ":
                continue
            current.append((unit, style))
            width += unit_w
    if current:
        flush()
    return lines or [[]]


def _merge(line: list[tuple[str, str]]) -> list[tuple[str, str]]:
    merged: list[tuple[str, str]] = []
    for text, style in line:
        if merged and merged[-1][1] == style:
            merged[-1] = (merged[-1][0] + text, style)
        else:
            merged.append((text, style))
    return merged


def _build_items(markdown: str, content_width: int, regular: str, bold: str) -> list[dict]:
    items: list[dict] = []
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    index = 0
    while index < len(lines):
        raw = lines[index]
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("```"):
            index += 1
            code_lines = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code_lines.append(lines[index].rstrip())
                index += 1
            index += 1
            if code_lines:
                wrapped = []
                for code_line in code_lines:
                    wrapped.extend(_wrap(code_line or " ", content_width - 32, 18, regular, bold))
                items.append(
                    {
                        "kind": "code",
                        "lines": wrapped,
                        "size": 18,
                        "line_h": 30,
                        "pad": 14,
                        "height": len(wrapped) * 30 + 28 + 10,
                    }
                )
            continue

        heading = re.match(r"^(#{1,3})\s+(.*)$", stripped)
        if heading:
            level = len(heading.group(1))
            text = heading.group(2).strip()
            size = {1: 36, 2: 28, 3: 23}[level]
            wrapped = _wrap(text, content_width, size, regular, bold)
            items.append(
                {
                    "kind": "heading",
                    "level": level,
                    "lines": wrapped,
                    "size": size,
                    "line_h": int(size * 1.45),
                    "height": len(wrapped) * int(size * 1.45) + (30 if level == 1 else 20),
                    "top": 12 if level == 1 else 20,
                }
            )
            index += 1
            continue

        bullet = re.match(r"^([-*]|\d+\.)\s+(.*)$", stripped)
        if bullet:
            text = bullet.group(2)
            indent = 30
            wrapped = _wrap(text, content_width - indent, 21, regular, bold)
            items.append(
                {
                    "kind": "bullet",
                    "prefix": "•" if bullet.group(1) in ("-", "*") else bullet.group(1),
                    "lines": wrapped,
                    "size": 21,
                    "line_h": 33,
                    "height": len(wrapped) * 33 + 8,
                    "indent": indent,
                }
            )
            index += 1
            continue

        if stripped in ("---", "***", "___"):
            items.append({"kind": "rule", "height": 28})
            index += 1
            continue

        if stripped.startswith(">"):
            text = stripped.lstrip("> ").strip()
            wrapped = _wrap(text, content_width - 16, 20, regular, bold)
            items.append(
                {
                    "kind": "quote",
                    "lines": wrapped,
                    "size": 20,
                    "line_h": 32,
                    "height": len(wrapped) * 32 + 12,
                }
            )
            index += 1
            continue

        if not stripped:
            items.append({"kind": "spacer", "height": 14})
            index += 1
            continue

        # 表格行（帮助文档里尽量不用，但保留基本支持）
        if stripped.startswith("|"):
            if re.fullmatch(r"\|[\s:|-]+\|?", stripped):
                index += 1
                continue
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            text = "   ".join(cells)
            wrapped = _wrap(text, content_width - 16, 18, regular, bold)
            items.append(
                {
                    "kind": "code",
                    "lines": wrapped,
                    "size": 18,
                    "line_h": 29,
                    "pad": 10,
                    "height": len(wrapped) * 29 + 20 + 6,
                }
            )
            index += 1
            continue

        wrapped = _wrap(stripped, content_width, 21, regular, bold)
        items.append(
            {
                "kind": "text",
                "lines": wrapped,
                "size": 21,
                "line_h": 34,
                "height": len(wrapped) * 34 + 6,
            }
        )
        index += 1
    return items


def _draw_lines(
    draw,
    lines: Sequence[list[tuple[str, str]]],
    x: int,
    y: int,
    size: int,
    line_h: int,
    regular: str,
    bold: str,
    color: str,
    code_color: str = "#B91C1C",
) -> int:
    fonts = {
        "normal": _font(regular, _s(size)),
        "bold": _font(bold, _s(size)),
        "code": _font(regular, _s(size)),
    }
    for line in lines:
        cursor = x
        for text, style in _merge(line):
            font = fonts[style]
            fill = code_color if style == "code" else color
            draw.text((cursor, y), text, font=font, fill=fill)
            cursor += font.getlength(text)
        y += _s(line_h)
    return y


def _load_background(path: str, width: int, height: int) -> Any | None:
    """把背景图裁成卡片尺寸（cover 裁切），读不到就返回 None。"""
    if not path:
        return None
    try:
        with Image.open(path) as source:
            bg = source.convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    target_w, target_h = _s(width), _s(height)
    if bg.width <= 0 or bg.height <= 0:
        return None
    ratio = max(target_w / bg.width, target_h / bg.height)
    bg = bg.resize(
        (max(1, int(bg.width * ratio)), max(1, int(bg.height * ratio))),
        Image.LANCZOS,
    )
    left = max((bg.width - target_w) // 2, 0)
    top = max((bg.height - target_h) // 2, 0)
    return bg.crop((left, top, left + target_w, top + target_h))


def _line_height(font) -> int:
    """量一行文字的实际高度（以中英文混合串为准），用于整块垂直居中。"""
    try:
        box = font.getbbox("国Ay")
        return max(box[3] - box[1], 1)
    except Exception:  # noqa: BLE001
        return int(getattr(font, "size", 16) * 1.2)


def _draw_text_block(
    draw: Any,
    x: float,
    center_y: float,
    lines: Sequence[tuple[str, Any, str, float]],
    gap: int = 4,
) -> float:
    """按「整块垂直居中」绘制多行文字，返回块高度。

    lines: [(文本, 字体, 颜色, 最大宽度)]，宽度为 0 表示不截断。
    这样不依赖固定偏移，换字体也不会压到卡片边框。
    """
    prepared = []
    for text, font, fill, max_width in lines:
        text = _strip_unrenderable(font, text)
        shown = _ellipsize(draw, text, font, max_width) if max_width else text
        prepared.append((shown, font, fill, _line_height(font)))
    total = sum(item[3] for item in prepared) + gap * max(len(prepared) - 1, 0)
    top = center_y - total / 2
    for shown, font, fill, height in prepared:
        draw.text((x, top + height / 2), shown, font=font, fill=fill, anchor="lm")
        top += height + gap
    return total


def _contrast_text(image: Any, box: tuple[int, int, int, int], dark: str = "#0F172A", light: str = "#FFFFFF") -> str:
    """按区域平均亮度挑文字颜色，自定义背景图偏暗时用白字。"""
    try:
        region = image.crop(box).convert("L").resize((24, 8))
        values = region.tobytes()  # L 模式每像素一个字节，无需展开为整数列表
        mean = sum(values) / len(values)
    except Exception:  # noqa: BLE001
        return dark
    return dark if mean >= 160 else light


def _save_card(
    image: Any,
    overlay: Any,
    path: Path,
    *,
    width: int,
    height: int,
    background: bool,
    quality: int = 85,
) -> Path:
    """合成图层后落盘：带照片背景的卡片用 JPEG 压体积，纯文字卡用 PNG 保锐度。"""
    merged = Image.alpha_composite(image, overlay).convert("RGB")
    if background:
        quality = max(50, min(int(quality), 95))
        path = path.with_suffix(".jpg")
        merged.resize((width, height), Image.LANCZOS).save(
            path, "JPEG", quality=quality, optimize=True
        )
    else:
        merged.resize((width, height), Image.LANCZOS).save(path, "PNG", optimize=True)
    return path


def _new_page(
    width: int,
    height: int,
    background: str = "",
    background_dim: int = 55,
    dark: bool = False,
    scrim: int = 45,
    bg_color: str = "",
    veil_color: tuple[int, int, int] = (255, 255, 255),
) -> tuple[Any, Any, Any]:
    """创建画布，返回 (底图, 覆盖层, draw)。

    半透明色必须画在独立覆盖层上再合并，PIL 的 draw 直接写像素不会与背景混合。
    """
    size = (_s(width), _s(height))
    bg = _load_background(background, width, height)
    if bg is None:
        base = Image.new("RGBA", size, bg_color or ("#0F172A" if dark else "#FFFFFF"))
    else:
        base = bg.convert("RGBA")
        try:
            dim = max(0, min(int(background_dim), 90))
        except (TypeError, ValueError):
            dim = 55
        if dark:
            # 深色模式用遮罩：先按淡化程度压暗，再叠独立强度的深色遮罩
            from PIL import ImageEnhance

            factor = max(1 - dim / 100 * 0.6, 0.25)
            base = ImageEnhance.Brightness(base).enhance(factor).convert("RGBA")
            alpha = max(0, min(int(scrim), 100)) / 100 * 180
            mask = Image.new("RGBA", size, (8, 12, 24, int(alpha)))
            base = Image.alpha_composite(base, mask)
        else:
            veil = Image.new("RGBA", size, veil_color + (int(dim / 100 * 235),))
            base = Image.alpha_composite(base, veil)
    overlay = Image.new("RGBA", size, (0, 0, 0, 0))
    return base, overlay, ImageDraw.Draw(overlay)


def _draw_page_frame(
    draw,
    width: int,
    height: int,
    title: str,
    page_no: int,
    total: int,
    regular: str,
    bold: str,
) -> None:
    draw.rectangle((0, 0, _s(width), _s(8)), fill="#2563EB")
    draw.text((_s(56), _s(28)), title, font=_font(regular, _s(18)), fill="#64748B")
    draw.line((_s(56), _s(74), _s(width - 56), _s(74)), fill="#E2E8F0", width=_s(1))
    draw.line(
        (_s(56), _s(height - 58), _s(width - 56), _s(height - 58)),
        fill="#E2E8F0",
        width=_s(1),
    )
    draw.text(
        (_s(56), _s(height - 46)),
        "课表 Lite · astrbot_plugin_schedule_lite",
        font=_font(regular, _s(14)),
        fill="#94A3B8",
    )
    label = f"{page_no} / {total}"
    font = _font(bold, _s(14))
    draw.text(
        (_s(width - 56) - font.getlength(label), _s(height - 46)),
        label,
        font=font,
        fill="#94A3B8",
    )


def render_help(
    markdown: str,
    out_dir: str | Path,
    *,
    width: int = 900,
    height: int = 1400,
    font_path: str = "",
    font_family: str = "auto",
    fonts_dir: str = "",
) -> list[Path]:
    """把 Markdown 渲染成多页 PNG，带内容哈希缓存。"""
    if not available(font_path, font_family, fonts_dir):
        return []
    regular, bold, _ = _theme_font_pairs("classic", font_path, font_family, fonts_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256(
        (markdown + f"|{width}x{height}|{RENDER_VERSION}|{regular}|{bold}").encode("utf-8")
    ).hexdigest()[:12]
    manifest = out / f"help-{digest}.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            paths = [out / name for name in data.get("files", [])]
            if paths and all(p.is_file() for p in paths):
                return paths
        except (ValueError, OSError):
            pass

    margin = 56
    content_width = _s(width - margin * 2)
    items = _build_items(markdown, content_width, regular, bold)

    pages: list[tuple[Any, Any, Any]] = []
    image, overlay, draw = _new_page(width, height)
    pages.append((image, overlay, draw))
    y = _s(104)
    bottom = _s(height - 74)
    content_top = y

    def new_page():
        nonlocal image, overlay, draw, y
        image, overlay, draw = _new_page(width, height)
        pages.append((image, overlay, draw))
        y = content_top

    for item in items:
        height_item = _s(item["height"])
        top_margin = _s(item.get("top", 0))
        if y + top_margin + height_item > bottom and y > content_top:
            new_page()
        y += top_margin

        kind = item["kind"]
        if kind == "spacer":
            y += _s(item["height"])
            continue
        if kind == "rule":
            draw.line((_s(margin), y + _s(10), _s(width - margin), y + _s(10)), fill="#E2E8F0", width=_s(1))
            y += _s(item["height"])
            continue

        if kind == "heading":
            level = item["level"]
            color = {1: "#0F172A", 2: "#1E293B", 3: "#334155"}[level]
            if level == 1:
                draw.rectangle((_s(margin), y + _s(6), _s(margin + 6), y + _s(40)), fill="#2563EB")
                x = _s(margin + 20)
            else:
                x = _s(margin)
            y = _draw_lines(draw, item["lines"], x, y, item["size"], item["line_h"], regular, bold, color)
            y += _s(6 if level == 1 else 2)
            continue

        if kind == "bullet":
            prefix_font = _font(bold, _s(21))
            draw.text((_s(margin), y), item["prefix"], font=prefix_font, fill="#2563EB")
            y = _draw_lines(
                draw,
                item["lines"],
                _s(margin + item["indent"]),
                y,
                item["size"],
                item["line_h"],
                regular,
                bold,
                "#334155",
            )
            y += _s(4)
            continue

        if kind == "quote":
            draw.rectangle((_s(margin), y + _s(2), _s(margin + 4), y + _s(item["height"] - 12)), fill="#CBD5E1")
            y = _draw_lines(
                draw,
                item["lines"],
                _s(margin + 18),
                y,
                item["size"],
                item["line_h"],
                regular,
                bold,
                "#64748B",
            )
            y += _s(8)
            continue

        if kind == "code":
            pad = item["pad"]
            box = (
                _s(margin),
                y,
                _s(width - margin),
                y + _s(item["height"] - 6),
            )
            draw.rounded_rectangle(box, radius=_s(8), fill="#F8FAFC", outline="#E2E8F0", width=_s(1))
            _draw_lines(
                draw,
                item["lines"],
                _s(margin + pad),
                y + _s(pad),
                item["size"],
                item["line_h"],
                regular,
                bold,
                "#334155",
                code_color="#334155",
            )
            y += _s(item["height"])
            continue

        y = _draw_lines(
            draw,
            item["lines"],
            _s(margin),
            y,
            item["size"],
            item["line_h"],
            regular,
            bold,
            "#334155",
        )
        y += _s(4)

    total = len(pages)
    for page_no, (_page_image, _page_overlay, page_draw) in enumerate(pages, start=1):
        _draw_page_frame(
            page_draw,
            width,
            height,
            "课表 Lite · 使用手册",
            page_no,
            total,
            regular,
            bold,
        )

    paths: list[Path] = []
    for page_no, (page_image, page_overlay, _draw) in enumerate(pages, start=1):
        path = out / f"help-{digest}-{page_no}.png"
        Image.alpha_composite(page_image, page_overlay).convert("RGB").resize(
            (width, height), Image.LANCZOS
        ).save(path, "PNG", optimize=True)
        paths.append(path)

    manifest.write_text(
        json.dumps({"files": [p.name for p in paths], "digest": digest}, ensure_ascii=False),
        encoding="utf-8",
    )
    # 清掉旧版本页面
    for old in out.glob("help-*.png"):
        if old not in paths:
            try:
                old.unlink()
            except OSError:
                pass
    return paths


# ---------------------------------------------------------------- 群友卡片


_MISSING_GLYPH_CACHE: dict[int, set[str]] = {}


def _strip_unrenderable(font, text: str) -> str:
    """删掉当前字体画不出来的字符（emoji 等），避免出现方框占位符。"""
    if not text:
        return text
    cache = _MISSING_GLYPH_CACHE.setdefault(id(font), set())
    out = []
    for ch in text:
        # 空格本来就没有墨迹，不能把日期、周次、英文课程名之间的间隔删掉。
        if ch.isspace():
            out.append(" ")
            continue
        code = ord(ch)
        # emoji / 符号区：CJK 字体基本没有这些字形，直接删
        if (
            code >= 0x1F000
            or 0x2300 <= code <= 0x23FF
            or 0x2600 <= code <= 0x27BF
            or 0x2B00 <= code <= 0x2BFF
            or 0xFE00 <= code <= 0xFE0F
            or 0x200B <= code <= 0x200F
            or code == 0xFFFD
        ):
            continue
        if ch in cache:
            continue
        try:
            mask = font.getmask(ch, mode="L")
            missing = mask.getbbox() is None
        except Exception:  # noqa: BLE001
            missing = False
        if missing:
            cache.add(ch)
            continue
        out.append(ch)
    return "".join(out)


def _ellipsize(draw, text: str, font, max_width: float) -> str:
    text = _strip_unrenderable(font, text)
    if not text:
        return ""
    if font.getlength(text) <= max_width:
        return text
    ellipsis = "…"
    while text and font.getlength(text + ellipsis) > max_width:
        text = text[:-1]
    return text + ellipsis


def _course_title(name: str) -> str:
    """仅在绘图时为中英文交界补空格，保留课名原值用于匹配、调课与导出。"""
    return re.sub(r"(?<=[A-Za-z])(?=[\u4e00-\u9fff])|(?<=[\u4e00-\u9fff])(?=[A-Za-z])", " ", name)


def _avatar_color(name: str) -> str:
    value = sum(ord(ch) for ch in (name or "?"))
    return AVATAR_COLORS[value % len(AVATAR_COLORS)]


def _draw_avatar(
    overlay: Any,
    draw: Any,
    cx: float,
    cy: float,
    radius: float,
    avatar_path: str,
    name: str,
    bold: str,
) -> bool:
    """画圆形头像；失败时画首字母底色圆。"""
    if avatar_path:
        try:
            with Image.open(avatar_path) as source:
                avatar = source.convert("RGB")
                side = min(avatar.size)
                left = (avatar.width - side) // 2
                top = (avatar.height - side) // 2
                avatar = avatar.crop((left, top, left + side, top + side))
                diameter = int(radius * 2)
                avatar = avatar.resize((diameter, diameter), Image.LANCZOS)
                mask = Image.new("L", (diameter, diameter), 0)
                ImageDraw.Draw(mask).ellipse(
                    (0, 0, diameter - 1, diameter - 1), fill=255
                )
                overlay.paste(avatar, (int(cx - radius), int(cy - radius)), mask)
            return True
        except Exception:  # noqa: BLE001
            pass
    draw.ellipse(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        fill=_avatar_color(name),
    )
    initial = (name or "?")[:1]
    initial_font = _font(bold, _s(radius * 0.9))
    draw.text(
        (cx - initial_font.getlength(initial) / 2, cy - _s(radius * 0.55)),
        initial,
        font=initial_font,
        fill="#FFFFFF",
    )
    return False


def _everyone_blocks(entries: Sequence[dict]) -> list[tuple[str, Any, float]]:
    """把状态列表拆成排版块：重点状态双列格子，已下课/无课压成紧凑网格。

    返回 (kind, payload, 高度权重)：row=0.5（两格并排一行）、chips=0.6、divider=0.4。
    """
    key_rows = [e for e in entries if int(e.get("type", 5)) in (0, 1, 2, 3, 6)]
    ended_rows = [e for e in entries if int(e.get("type", 5)) == 4]
    idle_rows = [e for e in entries if int(e.get("type", 5)) == 5]

    blocks: list[tuple[str, Any, float]] = [("row", e, 0.5) for e in key_rows]
    if ended_rows:
        blocks.append(("divider", f"已下课 · {len(ended_rows)} 人", 0.4))
        for start in range(0, len(ended_rows), 3):
            blocks.append(("chips", ended_rows[start : start + 3], 0.6))
    if idle_rows:
        blocks.append(("divider", f"今日无课 · {len(idle_rows)} 人", 0.4))
        for start in range(0, len(idle_rows), 3):
            blocks.append(("chips", idle_rows[start : start + 3], 0.6))
    return blocks


def _draw_grid_header(
    image, draw, width, title, subtitle, style, theme, festival_key,
    regular, bold, title_bold, dark, background,
) -> None:
    """群友、排行和早八沿用紧凑页眉，保留原有分页容量。"""
    brand = "课表 LITE" if theme in ("fresh", "festival") else "SCHEDULE LITE"
    if style.get("festival_name"):
        _draw_festival_banner(image, festival_key, 134, style, dark, background)
        brand = style["festival_name"]
        if style["festival_caption"]:
            brand += " · " + style["festival_caption"]
        head_color, sub_color, brand_color = style["title"], style["subtitle"], style["accent"]
        text_w = _s(width * 0.55 - 48)
    else:
        draw.rectangle((0, 0, _s(width), _s(8)), fill=style["top_bar"])
        head_color = _contrast_text(
            image, (0, 0, _s(width), _s(150)), style["title"], style["title_on_dark"]
        )
        sub_color = style["subtitle"] if head_color == style["title"] else style["subtitle_on_dark"]
        brand_color = style["brand"] if head_color == style["title"] else style["brand_dark_bg"]
        text_w = _s(width - 96)
    brand_font = _font(bold, _s(17 if style.get("festival_name") else 15))
    draw.text((_s(48), _s(31)), _ellipsize(draw, brand, brand_font, text_w),
              font=brand_font, fill=brand_color, anchor="lm")
    title_font = _font(title_bold, _s(36))
    draw.text((_s(48), _s(73)), _ellipsize(draw, title, title_font, text_w),
              font=title_font, fill=head_color, anchor="lm")
    if subtitle:
        sub_font = _font(regular, _s(18))
        draw.text((_s(48), _s(114)), _ellipsize(draw, subtitle, sub_font, text_w),
                  font=sub_font, fill=sub_color, anchor="lm")


def render_everyone(
    entries: Sequence[dict],
    out_dir: str | Path,
    *,
    title: str = "群友在上什么课？",
    subtitle: str = "",
    footer_note: str = "发送 /课表 查看自己的课表",
    page_size: int = 8,
    width: int = 900,
    font_path: str = "",
    background: str = "",
    background_dim: int = 55,
    dark: bool = False,
    image_quality: int = 85,
    scrim: int = 45,
    theme: str = "classic",
    festival_key: str = "",
    festival_caption: str = "",
    festival_title: str = "",
    festival_art: str = "illustration",
    font_family: str = "auto",
    fonts_dir: str = "",
) -> list[Path]:
    if not available(font_path, font_family, fonts_dir):
        return []
    if not entries:
        entries = [
            {
                "name": "提示",
                "type": 5,
                "label": "还没有数据",
                "main": "本群还没有人导入课表",
                "sub": "发送 /课表 导入 开始使用",
            }
        ]
    regular, bold, title_bold = _theme_font_pairs(theme, font_path, font_family, fonts_dir)
    out = Path(out_dir)
    # 缓存按天分目录：当天查询只看当天这一类，旧目录自动清理
    day_dir = out / time.strftime("%Y%m%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    _prune_day_dirs(out, day_dir.name, keep=3)

    # 已下课/无课压成 3 列小卡，一张图能放下更多人；重点状态也是双列格子
    blocks = _everyone_blocks(entries)
    capacity = max(int(page_size or 8), 15)
    pages: list[list[tuple[str, Any, float]]] = []
    current: list[tuple[str, Any, float]] = []
    used = 0.0
    for block in blocks:
        cost = block[2]
        if current and used + cost > capacity:
            pages.append(current)
            current, used = [], 0.0
        current.append(block)
        used += cost
    if current:
        pages.append(current)

    style = _theme_style(theme, dark, festival_key, festival_caption, festival_title, festival_art)
    status_style = STATUS_STYLE_DARK if dark else STATUS_STYLE
    stamp = time.strftime("%Y%m%d%H%M%S") + f"{int(time.time() * 1000) % 1000:03d}"
    paths: list[Path] = []
    cell_h, cell_gap = 64, 8
    cell_w = (width - 56 - 10) / 2
    divider_h = 40
    chip_h, chip_gap = 56, 8

    for page_no, chunk in enumerate(pages, start=1):
        # 高度按“两格一行”预估：row 两两配对，落单的格子也占一行
        height = 150 + 64
        pending_rows = 0
        for kind, _payload, _cost in chunk:
            if kind == "row":
                if pending_rows:
                    height += cell_h + cell_gap
                    pending_rows = 0
                else:
                    pending_rows = 1
            else:
                if pending_rows:
                    height += cell_h + cell_gap
                    pending_rows = 0
                height += divider_h if kind == "divider" else chip_h + chip_gap
        if pending_rows:
            height += cell_h + cell_gap
        image, overlay, draw = _new_page(
            width,
            height,
            background,
            background_dim,
            dark,
            scrim,
            bg_color=style["page"],
            veil_color=_hex_rgb(style["page"]),
        )

        _draw_grid_header(
            image, draw, width, title, subtitle, style, theme, festival_key,
            regular, bold, title_bold, dark, bool(background),
        )

        y = _s(150)
        pending: list = []

        def flush_rows() -> None:
            """把攒下的重点状态画成一行双列格子（1 或 2 格）。"""
            nonlocal y
            if not pending:
                return
            for index, entry in enumerate(pending):
                sub = str(entry.get("main") or "")
                extra = str(entry.get("sub") or "")
                if extra:
                    sub = f"{sub} · {extra}" if sub else extra
                raw_type = entry.get("type", 5)
                _draw_grid_cell(
                    overlay,
                    draw,
                    28 + index * (cell_w + 10),
                    y,
                    cell_w,
                    cell_h,
                    name=str(entry.get("name") or ""),
                    sub=sub,
                    badge=str(entry.get("label") or ""),
                    # type=0（分身中）是合法值，不能用 or 兜底，否则掉进无课灰色
                    badge_kind=str(int(raw_type if raw_type is not None else 5)),
                    avatar=str(entry.get("avatar") or ""),
                    style=style,
                    status_style=status_style,
                    regular=regular,
                    bold=bold,
                    name_size=17,
                    sub_size=13,
                )
            pending.clear()
            y += _s(cell_h + cell_gap)

        for kind, payload, _cost in chunk:
            if kind == "row":
                pending.append(payload)
                if len(pending) == 2:
                    flush_rows()
                continue
            flush_rows()
            if kind == "divider":
                draw.text((_s(48), y + _s(4)), str(payload), font=_font(bold, _s(18)), fill=style["muted"])
                y += _s(divider_h)
            else:
                chip_w = (width - 56 - 2 * 10) / 3
                for index, entry in enumerate(payload):
                    x = 28 + index * (chip_w + 10)
                    draw.rounded_rectangle(
                        (_s(x), y, _s(x + chip_w), y + _s(chip_h)),
                        radius=_s(12),
                        fill=style["surface"],
                        outline=style["outline"],
                        width=_s(1),
                    )
                    _draw_avatar(
                        overlay, draw,
                        _s(x + 26), y + _s(chip_h // 2), _s(16),
                        str(entry.get("avatar") or ""), entry.get("name", ""), bold,
                    )
                    name_x = x + 52
                    name_w = chip_w - 52 - 10
                    name = _ellipsize(draw, entry.get("name", ""), _font(bold, _s(16)), _s(name_w))
                    draw.text((_s(name_x), y + _s(9)), name, font=_font(bold, _s(16)), fill=style["name"])
                    hours = entry.get("hours")
                    note = f"{hours:.1f} 小时" if isinstance(hours, (int, float)) else "无课"
                    note = _ellipsize(draw, note, _font(regular, _s(12)), _s(name_w))
                    draw.text((_s(name_x), y + _s(31)), note, font=_font(regular, _s(12)), fill=style["sub"])
                y += _s(chip_h + chip_gap)
        flush_rows()

        draw.line(
            (_s(48), _s(height - 52), _s(width - 48), _s(height - 52)),
            fill=style["divider"],
            width=_s(1),
        )
        footer_color = _contrast_text(
            image,
            (0, _s(height - 64), _s(width), _s(height)),
            style["footer"],
            style["footer_on_dark"],
        )
        draw.text((_s(48), _s(height - 40)), footer_note, font=_font(regular, _s(14)), fill=footer_color)
        if len(pages) > 1:
            label = f"{page_no} / {len(pages)}"
            page_font = _font(bold, _s(14))
            draw.text(
                (_s(width - 48) - page_font.getlength(label), _s(height - 40)),
                label,
                font=page_font,
                fill=footer_color,
            )

        path = _save_card(
            image,
            overlay,
            day_dir / f"everyone-{stamp}-{page_no}.png",
            width=width,
            height=height,
            background=bool(background),
            quality=image_quality,
        )
        paths.append(path)

    return paths


# ---------------------------------------------------------------- 单日课表卡片

MARK_STYLE = {
    "skip": ("#B45309", "#FEF3C7"),   # 翘课
    "leave": ("#1D4ED8", "#DBEAFE"),  # 请假
    "moved": ("#6D28D9", "#EDE9FE"),  # 调课
}

# 状态徽章的深色配色（半透明底 + 亮字）
STATUS_STYLE_DARK = {
    0: ("#C4B5FD", (124, 58, 237, 90)),    # 分身中
    1: ("#6EE7B7", (4, 120, 87, 110)),     # 进行中
    2: ("#FCD34D", (180, 83, 9, 110)),     # 翘课中
    3: ("#93C5FD", (29, 78, 216, 110)),    # 下一节
    4: ("#CBD5E1", (100, 116, 139, 110)),  # 已结束
    5: ("#94A3B8", (71, 85, 105, 110)),    # 无课程
    6: ("#93C5FD", (59, 130, 246, 110)),   # 请假中
}

# 卡片整体配色：classic（旧版）/ fresh（日常清爽）/ festival（节日海报）
CLASSIC_CARD_STYLE = {
    False: {
        "surface": (248, 250, 252, 238),
        "outline": (226, 232, 240, 255),
        "name": "#0F172A",
        "main": "#334155",
        "sub": "#94A3B8",
        "time": "#475569",
        "muted": "#64748B",
        "divider": (226, 232, 240, 255),
        "band_fill": (37, 99, 235, 30),
        "band_text": "#1D4ED8",
        "brand": "#2563EB",
        "brand_dark_bg": "#BFDBFE",
        "title": "#0F172A",
        "title_on_dark": "#F8FAFC",
        "subtitle": "#64748B",
        "subtitle_on_dark": "#E2E8F0",
        "footer": "#94A3B8",
        "footer_on_dark": "#E2E8F0",
        "empty": "#64748B",
        "page": "#FFFFFF",
        "accent": "#2563EB",
        "top_bar": "#2563EB",
        "row_fill": (248, 250, 252, 238),
        "row_outline": (226, 232, 240, 255),
    },
    True: {
        "surface": (30, 41, 59, 235),
        "outline": (51, 65, 85, 255),
        "name": "#F8FAFC",
        "main": "#CBD5E1",
        "sub": "#94A3B8",
        "time": "#94A3B8",
        "muted": "#94A3B8",
        "divider": (51, 65, 85, 255),
        "band_fill": (59, 130, 246, 80),
        "band_text": "#DBEAFE",
        "brand": "#93C5FD",
        "brand_dark_bg": "#93C5FD",
        "title": "#F8FAFC",
        "title_on_dark": "#F8FAFC",
        "subtitle": "#94A3B8",
        "subtitle_on_dark": "#94A3B8",
        "footer": "#94A3B8",
        "footer_on_dark": "#94A3B8",
        "empty": "#94A3B8",
        "page": "#0F172A",
        "accent": "#93C5FD",
        "top_bar": "#2563EB",
        "row_fill": (30, 41, 59, 235),
        "row_outline": (51, 65, 85, 255),
    },
}

FRESH_CARD_STYLE = {
    False: {
        "surface": (255, 255, 255, 220),
        "outline": (223, 231, 239, 255),
        "name": "#172534",
        "main": "#334155",
        "sub": "#556579",
        "time": "#556579",
        "muted": "#556579",
        "divider": (223, 231, 239, 255),
        "band_fill": (234, 242, 253, 230),
        "band_text": "#185CAB",
        "brand": "#185CAB",
        "brand_dark_bg": "#9EC6FA",
        "title": "#172534",
        "title_on_dark": "#EFF5FB",
        "subtitle": "#556579",
        "subtitle_on_dark": "#E2E8F0",
        "footer": "#64748B",
        "footer_on_dark": "#E2E8F0",
        "empty": "#556579",
        "page": "#F8FAFD",
        "accent": "#185CAB",
        "top_bar": "#185CAB",
        "row_fill": (255, 255, 255, 220),
        "row_outline": (223, 231, 239, 255),
    },
    True: {
        "surface": (25, 38, 56, 220),
        "outline": (50, 67, 90, 255),
        "name": "#EFF5FB",
        "main": "#D5E1EE",
        "sub": "#ACBED1",
        "time": "#ACBED1",
        "muted": "#ACBED1",
        "divider": (50, 67, 90, 255),
        "band_fill": (35, 59, 88, 230),
        "band_text": "#9EC6FA",
        "brand": "#9EC6FA",
        "brand_dark_bg": "#9EC6FA",
        "title": "#EFF5FB",
        "title_on_dark": "#EFF5FB",
        "subtitle": "#ACBED1",
        "subtitle_on_dark": "#ACBED1",
        "footer": "#ACBED1",
        "footer_on_dark": "#ACBED1",
        "empty": "#ACBED1",
        "page": "#111C2A",
        "accent": "#9EC6FA",
        "top_bar": "#2E5C8A",
        "row_fill": (25, 38, 56, 220),
        "row_outline": (50, 67, 90, 255),
    },
}

FESTIVAL_CARD_STYLE = {
    False: {
        "surface": (255, 249, 240, 215),
        "outline": (223, 209, 191, 255),
        "name": "#332522",
        "main": "#4A3630",
        "sub": "#75615A",
        "time": "#75615A",
        "muted": "#75615A",
        "divider": (223, 209, 191, 255),
        "band_fill": (246, 226, 213, 230),
        "band_text": "#983A2B",
        "brand": "#983A2B",
        "brand_dark_bg": "#F0C28E",
        "title": "#332522",
        "title_on_dark": "#FFF2E0",
        "subtitle": "#75615A",
        "subtitle_on_dark": "#D3B8AA",
        "footer": "#75615A",
        "footer_on_dark": "#D3B8AA",
        "empty": "#75615A",
        "page": "#F6EFE4",
        "accent": "#983A2B",
        "top_bar": "#983A2B",
        "row_fill": (255, 249, 240, 215),
        "row_outline": (223, 209, 191, 255),
    },
    True: {
        "surface": (59, 39, 36, 215),
        "outline": (101, 70, 59, 255),
        "name": "#FFF2E0",
        "main": "#E8D5C8",
        "sub": "#D3B8AA",
        "time": "#D3B8AA",
        "muted": "#D3B8AA",
        "divider": (101, 70, 59, 255),
        "band_fill": (84, 52, 44, 230),
        "band_text": "#F0C28E",
        "brand": "#F0C28E",
        "brand_dark_bg": "#F0C28E",
        "title": "#FFF2E0",
        "title_on_dark": "#FFF2E0",
        "subtitle": "#D3B8AA",
        "subtitle_on_dark": "#D3B8AA",
        "footer": "#D3B8AA",
        "footer_on_dark": "#D3B8AA",
        "empty": "#D3B8AA",
        "page": "#2D1D1B",
        "accent": "#F0C28E",
        "top_bar": "#B86B47",
        "row_fill": (59, 39, 36, 215),
        "row_outline": (101, 70, 59, 255),
    },
}

THEME_STYLES = {
    "classic": CLASSIC_CARD_STYLE,
    "fresh": FRESH_CARD_STYLE,
    "festival": FESTIVAL_CARD_STYLE,
}
CARD_STYLE = CLASSIC_CARD_STYLE


# 按画面取色：浅色纸面、深色纸面、浅色强调、深色强调。
FESTIVAL_PALETTES = {
    "start_of_spring": ("#EFF5EA", "#20382F", "#366147", "#B9DC98"),
    "rain_water": ("#E7F3F7", "#163343", "#235B70", "#A3D8ED"),
    "awakening": ("#F1EFF9", "#2F2949", "#5F487F", "#DFB9E8"),
    "spring_equinox": ("#EFF5FA", "#19374B", "#28577B", "#FFE7A0"),
    "qingming": ("#EAF2ED", "#1A342F", "#306655", "#A9DCC5"),
    "grain_rain": ("#EDF3E4", "#253923", "#465F2A", "#C0DE99"),
    "start_of_summer": ("#E4F5EE", "#103D37", "#166256", "#9ADCCA"),
    "grain_buds": ("#F7F5E2", "#393720", "#68591D", "#E5D791"),
    "grain_in_ear": ("#FCF3DB", "#3D301F", "#774C12", "#FFD692"),
    "summer_solstice": ("#E5F5F7", "#133644", "#096072", "#A3DBDB"),
    "minor_heat": ("#EAF5E9", "#1B3835", "#245F55", "#A4DDCB"),
    "major_heat": ("#FFF1E9", "#40272C", "#9F3C38", "#FFB8A9"),
    "start_of_autumn": ("#F8F2DF", "#363327", "#72551C", "#F6DB8E"),
    "end_of_heat": ("#F9EFE9", "#3F2B36", "#8D4938", "#FBC39F"),
    "white_dew": ("#ECF3F3", "#1B3540", "#385E6F", "#B1D7E2"),
    "autumn_equinox": ("#FFF2DE", "#422C20", "#854219", "#FFD08F"),
    "cold_dew": ("#EEF1F6", "#1E3247", "#375777", "#F3D48C"),
    "frost_descent": ("#FFF0E4", "#402422", "#98361D", "#FFB384"),
    "start_of_winter": ("#F6EFE7", "#342B28", "#774630", "#EFC393"),
    "minor_snow": ("#F1F2F8", "#2D3146", "#74445C", "#EFB8CE"),
    "major_snow": ("#E7EFF8", "#1D2D43", "#395578", "#BDD8F7"),
    "winter_solstice": ("#EDF4F9", "#12283D", "#245477", "#9DD5F8"),
    "minor_cold": ("#F2F4EA", "#29343C", "#505C44", "#F4DA8C"),
    "major_cold": ("#EAF4FC", "#152C48", "#24507F", "#AED9FB"),
    "new_year": ("#EDF2FC", "#172844", "#34579A", "#ABC9FF"),
    "lunar_new_year": ("#FFF2E1", "#401D20", "#A32D21", "#FFCF87"),
    "lantern": ("#FBF0E6", "#242741", "#8D4231", "#FFD393"),
    "labor_day": ("#FFF4E6", "#302A26", "#954514", "#FFC589"),
    "dragon_boat": ("#E7F5EF", "#0F3335", "#08665B", "#82E1C7"),
    "qixi": ("#F7EFF9", "#2D214B", "#704079", "#EBB7F3"),
    "mid_autumn": ("#F1EFF9", "#222343", "#534487", "#F7D491"),
    "national_day": ("#FFF0ED", "#391C29", "#A12336", "#FFBC86"),
    "double_ninth": ("#FAF4DE", "#323026", "#71511F", "#F9D575"),
}


def _mix(first: str, second: str, weight: float) -> tuple[int, int, int]:
    r, g, b = _hex_rgb(first)
    x, y, z = _hex_rgb(second)
    return round(r + (x - r) * weight), round(g + (y - g) * weight), round(b + (z - b) * weight)


def _theme_style(
    theme: str = "classic", dark: bool = False, festival_key: str = "", festival_caption: str = "",
    festival_title: str = "", festival_art: str = "illustration",
) -> dict:
    name = str(theme or "classic").strip().lower()
    style = THEME_STYLES.get(name, CLASSIC_CARD_STYLE)[bool(dark)]
    if name != "festival" or not festival_key:
        return style
    style = {
        **style,
        "festival_name": festival_title or FESTIVAL_NAMES.get(festival_key, "假期"),
        "festival_caption": festival_caption,
        "festival_art": festival_art,
    }
    if festival_key not in FESTIVAL_PALETTES:
        return style
    paper, ink, accent, tint = FESTIVAL_PALETTES[festival_key]
    page, title, accent = (ink, paper, tint) if dark else (paper, ink, accent)
    secondary = _mix(page, title, 0.77)
    line = _mix(page, accent, 0.24) + (255,)
    surface = _mix(page, "#FFFFFF", 0.065 if dark else 0.75) + (232,)
    return {
        **style, "page": page, "title": title, "title_on_dark": paper,
        "brand": accent, "brand_dark_bg": tint, "accent": accent, "top_bar": accent,
        "name": title, "main": title, "time": accent, "sub": secondary, "muted": secondary,
        "empty": title, "subtitle": secondary, "subtitle_on_dark": paper,
        "footer": _mix(paper, ink, 0.77), "footer_on_dark": _mix(ink, paper, 0.82),
        "surface": surface, "row_fill": surface, "divider": line, "outline": line,
        "row_outline": line, "band_fill": _mix(page, accent, 0.12) + (246,), "band_text": accent,
    }


def _hex_rgb(value: str) -> tuple[int, int, int]:
    text = str(value or "").lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except (ValueError, IndexError):
        return (255, 255, 255)


def _render_styled_day_card(
    rows: Sequence[dict],
    out_dir: str | Path,
    *,
    title: str,
    subtitle: str,
    footer_note: str,
    next_note: str,
    empty_text: str,
    width: int,
    font_path: str,
    background: str,
    background_dim: int,
    dark: bool,
    image_quality: int,
    scrim: int,
    theme: str,
    festival_key: str,
    festival_caption: str,
    festival_title: str,
    festival_art: str,
    festival_greeting: str,
    font_family: str,
    fonts_dir: str,
) -> list[Path]:
    """清爽课表 / 节日海报：单列纵向课程列表，背景图与深色模式继续生效。"""
    theme_name = theme if theme in ("fresh", "festival") else "fresh"
    if not available(font_path, font_family, fonts_dir):
        return []
    body_regular, body_bold, title_bold = _theme_font_pairs(
        theme_name, font_path, font_family, fonts_dir
    )
    style = _theme_style(theme_name, dark, festival_key, festival_caption, festival_title, festival_art)
    festival_name = style.get("festival_name")
    out = Path(out_dir)
    day_dir = out / time.strftime("%Y%m%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    _prune_day_dirs(out, day_dir.name, keep=3)

    entries: list[dict] = []
    for row in rows:
        raw_time = str(row.get("time") or "").strip()
        start, end = raw_time, ""
        if "-" in raw_time:
            left, right = raw_time.split("-", 1)
            start, end = left.strip(), right.strip()
        extras = [str(row.get("place") or "").strip(), str(row.get("marks") or "").strip()]
        entries.append(
            {
                "name": str(row.get("name") or "").strip(),
                "start": start,
                "end": end,
                "sub": " · ".join(part for part in extras if part),
                "highlight": str(row.get("highlight") or "").strip(),
            }
        )
    notes = [line.strip() for line in next_note.splitlines() if line.strip()]
    last_end = max((item["end"] for item in entries), key=lambda t: minutes_of(t) or 0, default="")
    margin = round(width * 0.045) if festival_name else 44
    fresh = theme_name == "fresh"
    row_h = 104 if fresh else 96
    gap = 10 if fresh else 0
    banner_h = round(width / 3.6) if festival_name else 0
    rows_start = banner_h + 88 if festival_name else 212
    rows_h = (
        len(entries) * row_h + max(len(entries) - 1, 0) * gap
        if entries
        else 110
    )
    notes_top = rows_start + rows_h + (24 if entries else 16)
    notes_h = (26 + 30 * len(notes) + 16) if notes else 0
    footer_h = 68
    height = notes_top + notes_h + footer_h
    image, overlay, draw = _new_page(
        width,
        height,
        background,
        background_dim,
        dark,
        scrim,
        bg_color=style["page"],
        veil_color=_hex_rgb(style["page"]),
    )
    if festival_name:
        _draw_festival_banner(image, festival_key, banner_h, style, dark, bool(background))
        header_w = _s(width * 0.48 - margin)
        label = festival_caption.removeprefix("节前 · ")
        if not label:
            label = "二十四节气" if festival_key in SOLAR_TERMS and festival_key != "qingming" else ""
        label_font = _font(body_bold, _s(min(18, width * 0.021)))
        label = _ellipsize(draw, label, label_font, header_w - _s(110))
        label_w = label_font.getlength(label) + _s(20) if label else 0
        display = _font(title_bold, _s(min(74, banner_h * 0.30)))
        name_w = header_w - label_w
        name_length = display.getlength(festival_name)
        if name_length > name_w:
            display = _font(title_bold, max(_s(26), int(display.size * name_w / name_length)))
        shown = _ellipsize(draw, festival_name, display, name_w)
        center = _s(banner_h * (0.47 if festival_greeting else 0.55))
        draw.text((_s(margin), center), shown, font=display, fill=style["title"], anchor="lm")
        if label:
            draw.text((_s(margin + 20) + display.getlength(shown), center + display.size * 0.12),
                      label, font=label_font, fill=style["accent"], anchor="lm")
        if subtitle:
            sub_font = _font(body_regular, _s(min(20, width * 0.024)))
            draw.text((_s(margin), _s(banner_h * 0.17)),
                      _ellipsize(draw, subtitle, sub_font, header_w),
                      font=sub_font, fill=style["subtitle"], anchor="lm")
        if festival_greeting:
            wish_font = _font(body_bold, _s(min(24, width * 0.024)))
            length = wish_font.getlength(festival_greeting)
            if length > header_w:
                wish_font = _font(body_bold, max(_s(14), int(wish_font.size * header_w / length)))
            draw.text((_s(margin), _s(banner_h * 0.80)),
                      _ellipsize(draw, festival_greeting, wish_font, header_w),
                      font=wish_font, fill=style["accent"], anchor="lm")

        # 标题与统计共用一行，昵称过长时优先保住课程数和下课时间。
        box = (_s(margin), _s(banner_h + 24), _s(width - margin), _s(rows_start + rows_h))
        draw.rounded_rectangle(box, radius=_s(18), fill=style["row_fill"])
        summary_y = _s(banner_h + 56)
        summary = ""
        if entries:
            summary = f"{len(entries)} 门课程"
            if last_end:
                summary += f"    ·    最后 {last_end} 下课"
        summary_font = _font(body_regular, _s(18))
        title_font = _font(body_bold, _s(23))
        title_w = _s(width - 2 * margin - 70) - summary_font.getlength(summary)
        draw.text((_s(margin + 24), summary_y), _ellipsize(draw, title, title_font, title_w),
                  font=title_font, fill=style["title"], anchor="lm")
        if summary:
            draw.text((_s(width - margin - 24), summary_y), summary,
                      font=summary_font, fill=style["sub"], anchor="rm")
        draw.line((_s(margin + 24), _s(rows_start), _s(width - margin - 24), _s(rows_start)),
                  fill=style["divider"], width=_s(1))
    else:
        draw.rectangle((0, 0, _s(width), _s(8)), fill=style["top_bar"])
        head_color = _contrast_text(
            image, (0, 0, _s(width), _s(150)), style["title"], style["title_on_dark"]
        )
        sub_color = style["subtitle"] if head_color == style["title"] else style["subtitle_on_dark"]
        brand_color = style["brand"] if head_color == style["title"] else style["brand_dark_bg"]
        brand_text = "课表 LITE"
        draw.text((_s(margin), _s(30)), brand_text, font=_font(body_bold, _s(15)), fill=brand_color)
        title_font = _font(title_bold, _s(46))
        title_text = _ellipsize(draw, str(title or ""), title_font, _s(width - margin * 2 - 130))
        draw.text((_s(margin), _s(88)), title_text, font=title_font, fill=head_color, anchor="lm")
        match = re.search(r"\d{4}[/-](\d{1,2})[/-](\d{1,2})", subtitle)
        if match:
            separator = " / " if fresh else "·"
            date_text = separator.join(str(int(part)) for part in match.groups())
            date_font = _font(body_bold, _s(28))
            draw.text((_s(width - margin), _s(88)), date_text,
                      font=date_font, fill=brand_color, anchor="rm")
        if subtitle:
            sub_font = _font(body_regular, _s(18))
            sub_text = _ellipsize(draw, subtitle, sub_font, _s(width - margin * 2))
            draw.text((_s(margin), _s(128)), sub_text, font=sub_font, fill=sub_color)
        if entries:
            draw.text((_s(margin), _s(172)), f"{len(entries)} 门课程",
                      font=_font(body_bold, _s(18)), fill=head_color)
            if last_end:
                draw.text((_s(width - margin), _s(172)), f"最后 {last_end} 下课",
                          font=_font(body_regular, _s(17)), fill=sub_color, anchor="ra")
            line_y = _s(rows_start - (14 if fresh else 12))
            draw.line((_s(margin), line_y, _s(width - margin), line_y),
                      fill=style["divider"] if fresh else style["accent"], width=_s(1 if fresh else 2))
    if not entries:
        empty_font = _font(body_regular, _s(23 if festival_name else 20))
        draw.text(
            (_s(width / 2), _s(rows_start + rows_h / 2)),
            _ellipsize(draw, empty_text, empty_font, _s(width - margin * 2)),
            font=empty_font,
            fill=style["empty"],
            anchor="mm",
        )

    for index, entry in enumerate(entries):
        y = rows_start + index * (row_h + gap)
        if festival_name:
            if index:
                draw.line((_s(margin + 24), _s(y), _s(width - margin - 24), _s(y)),
                          fill=style["divider"], width=_s(1))
            if entry["highlight"] == "now":
                draw.rounded_rectangle((_s(margin + 8), _s(y + 24), _s(margin + 12), _s(y + row_h - 24)),
                                       radius=_s(2), fill=style["accent"])
        elif fresh:
            draw.rounded_rectangle(
                (_s(margin), _s(y), _s(width - margin), _s(y + row_h)),
                radius=_s(16),
                fill=style["row_fill"],
                outline=style["row_outline"],
                width=_s(1),
            )
        else:
            draw.rounded_rectangle(
                (_s(margin), _s(y), _s(width - margin), _s(y + row_h)),
                radius=_s(4),
                fill=style["row_fill"],
            )
            draw.line(
                (_s(margin), _s(y + row_h), _s(width - margin), _s(y + row_h)),
                fill=style["divider"],
                width=_s(1),
            )

        time_x = margin + 22 if fresh else margin + 24
        if fresh:
            start_font = _font(body_bold, _s(27))
            end_font = _font(body_regular, _s(18))
            draw.text(
                (_s(time_x), _s(y + 20)),
                _strip_unrenderable(start_font, entry["start"]),
                font=start_font,
                fill=style["time"],
            )
            if entry["end"]:
                draw.text(
                    (_s(time_x), _s(y + 60)),
                    _strip_unrenderable(end_font, entry["end"]),
                    font=end_font,
                    fill=style["sub"],
                )
        else:
            time_text = f"{entry['start']}—{entry['end']}" if entry["end"] else entry["start"]
            time_font = _font(body_regular, _s(22))
            _draw_text_block(
                draw,
                _s(time_x),
                _s(y) + _s(row_h) / 2,
                [(time_text, time_font, style["time"], _s(174))],
                gap=0,
            )

        badge = ""
        if entry["highlight"] == "now":
            badge = "进行中"
        elif entry["highlight"] == "next":
            badge = "下一节"
        elif index == 0 and entry["start"] and entry["start"] <= "08:00":
            badge = "早八"
        badge_w = 0
        if badge:
            badge_font = _font(body_bold, _s(15))
            pill_w = badge_font.getlength(badge) / SCALE + 24
            badge_w = pill_w + 14
            badge_x = width - margin - 18 - pill_w
            badge_y = y + (22 if fresh else (row_h - 28) / 2)
            draw.rounded_rectangle(
                (_s(badge_x), _s(badge_y), _s(badge_x + pill_w), _s(badge_y + 28)),
                radius=_s(14),
                fill=style["band_fill"],
            )
            draw.text(
                (_s(badge_x + 12), _s(badge_y + 14)),
                badge,
                font=badge_font,
                fill=style["band_text"],
                anchor="lm",
            )

        name_x = margin + 176 if fresh else margin + 218
        name_font = _font(body_bold, _s(27 if fresh else 28))
        name_w = width - name_x - margin - 24 - badge_w
        name_text = _ellipsize(draw, _course_title(entry["name"]), name_font, _s(name_w))
        name_y = y + row_h / 2 - (13 if entry["sub"] else 0)
        draw.text((_s(name_x), _s(name_y)), name_text, font=name_font, fill=style["name"], anchor="lm")
        if entry["sub"]:
            item_font = _font(body_regular, _s(16))
            item_text = _ellipsize(draw, entry["sub"], item_font, _s(name_w))
            draw.text((_s(name_x), _s(y + row_h / 2 + 20)), item_text,
                      font=item_font, fill=style["sub"], anchor="lm")

    if notes:
        y = notes_top
        if fresh or festival_name:
            draw.rounded_rectangle(
                (_s(margin), _s(y), _s(width - margin), _s(y + notes_h)),
                radius=_s(16),
                fill=style["band_fill"],
            )
            text_y = y + 18
        else:
            draw.line(
                (_s(margin), _s(y), _s(width - margin), _s(y)),
                fill=style["accent"],
                width=_s(2),
            )
            draw.line(
                (_s(margin), _s(y + notes_h), _s(width - margin), _s(y + notes_h)),
                fill=style["accent"],
                width=_s(2),
            )
            text_y = y + 14
        for note_index, note in enumerate(notes):
            note_font = _font(body_bold if note_index == 0 else body_regular, _s(20 if note_index == 0 else 17))
            shown = _ellipsize(draw, note, note_font, _s(width - margin * 2 - 36))
            draw.text(
                (_s(margin + (18 if fresh or festival_name else 4)), _s(text_y + note_index * 30)),
                shown,
                font=note_font,
                fill=style["band_text"] if note_index == 0 else style["name"],
            )

    draw.line(
        (_s(margin), _s(height - 54), _s(width - margin), _s(height - 54)),
        fill=style["divider"],
        width=_s(1),
    )
    footer_color = _contrast_text(
        image,
        (0, _s(height - 64), _s(width), _s(height)),
        style["footer"],
        style["footer_on_dark"],
    )
    footer_font = _font(body_regular, _s(14))
    draw.text(
        (_s(margin), _s(height - 40)),
        _ellipsize(draw, footer_note, footer_font, _s(width - margin * 2)),
        font=footer_font,
        fill=footer_color,
    )
    stamp = time.strftime("%Y%m%d%H%M%S") + f"{int(time.time() * 1000) % 1000:03d}"
    path = _save_card(
        image,
        overlay,
        day_dir / f"day-{stamp}-1.png",
        width=width,
        height=height,
        background=bool(background),
        quality=image_quality,
    )
    return [path]


def render_day_card(
    rows: Sequence[dict],
    out_dir: str | Path,
    *,
    title: str = "今日课表",
    subtitle: str = "",
    footer_note: str = "发送 /课表 查看自己的课表",
    next_note: str = "",
    empty_text: str = "今天没有课～",
    width: int = 900,
    font_path: str = "",
    background: str = "",
    background_dim: int = 55,
    dark: bool = False,
    image_quality: int = 85,
    scrim: int = 45,
    theme: str = "classic",
    festival_key: str | None = None,
    festival_caption: str = "",
    festival_title: str = "",
    festival_art: str = "illustration",
    festival_greeting: str = "",
    font_family: str = "auto",
    fonts_dir: str = "",
) -> list[Path]:
    """渲染单日课表卡片。

    默认 ``theme="classic"`` 保持旧双列网格；``fresh`` / ``festival`` 使用单列
    纵向课程卡片，课程名与时间分层，背景图、深色模式和 JPEG 压缩同样生效。
    rows: [{"time": "08:00-09:40", "name": "高等数学", "place": "松1-303",
            "marks": "翘课", "mark_kind": "skip",
            "highlight": "now"|"next"|""}]
    """
    theme_name = str(theme or "classic").strip().lower()
    if theme_name in ("fresh", "festival"):
        if theme_name == "festival" and festival_key is None:
            festival_key = _festival_art_key(title, subtitle, next_note)
        return _render_styled_day_card(
            rows,
            out_dir,
            title=title,
            subtitle=subtitle,
            footer_note=footer_note,
            next_note=next_note,
            empty_text=empty_text,
            width=width,
            font_path=font_path,
            background=background,
            background_dim=background_dim,
            dark=dark,
            image_quality=image_quality,
            scrim=scrim,
            theme=theme_name,
            festival_key=festival_key or "",
            festival_caption=festival_caption,
            festival_title=festival_title,
            festival_art=festival_art,
            festival_greeting=festival_greeting,
            font_family=font_family,
            fonts_dir=fonts_dir,
        )
    cells: list[dict] = []
    for row in rows:
        sub = str(row.get("time") or "")
        place = str(row.get("place") or "")
        marks = str(row.get("marks") or "")
        for extra in (place, marks):
            if extra:
                sub = f"{sub} · {extra}" if sub else extra
        highlight = str(row.get("highlight") or "")
        cells.append(
            {
                "name": _course_title(str(row.get("name") or "")),
                "sub": sub,
                "highlight": highlight,
                "badge": {"now": "进行中", "next": "下一节"}.get(highlight, ""),
                "badge_kind": highlight,
            }
        )
    note_lines = [line for line in next_note.splitlines() if line.strip()]
    return render_grid_card(
        cells,
        out_dir,
        title=title,
        subtitle=subtitle,
        footer_note=footer_note,
        width=width,
        font_path=font_path,
        background=background,
        background_dim=background_dim,
        dark=dark,
        image_quality=image_quality,
        scrim=scrim,
        columns=2,
        cell_h=64,
        rows_per_col=12,
        empty_text=empty_text,
        note_lines=note_lines,
        file_prefix="day",
        theme="classic",
        font_family=font_family,
        fonts_dir=fonts_dir,
    )


# ---------------------------------------------------------------- 双列网格卡片


def _draw_grid_cell(
    overlay: Any,
    draw: Any,
    x: float,
    yy: float,
    cell_w: float,
    cell_h: float,
    *,
    name: str,
    sub: str,
    badge: str = "",
    badge_kind: str = "",
    avatar: str = "",
    highlight: str = "",
    style: dict,
    status_style: dict,
    regular: str,
    bold: str,
    name_bold: str = "",
    name_size: int = 19,
    sub_size: int = 14,
) -> None:
    """双列网格里的一个人物格子：可选头像 + 两行字 + 右上角状态徽章。

    highlight: "now" 蓝框 / "next" 黄框 / "mine" 紫框；
    badge_kind 支持 "now"/"next"/"mine"/"rank" 或直接给状态色号 "0"-"6"。
    """
    outline_color = style["outline"]
    outline_w = 1
    if highlight == "now":
        outline_color, outline_w = "#3B82F6", 2
    elif highlight == "next":
        outline_color, outline_w = "#F59E0B", 2
    elif highlight == "mine":
        outline_color, outline_w = "#7C3AED", 2
    draw.rounded_rectangle(
        (_s(x), yy, _s(x + cell_w), yy + _s(cell_h)),
        radius=_s(14),
        fill=style["surface"],
        outline=outline_color,
        width=_s(outline_w),
    )
    center_y = yy + _s(cell_h) / 2
    text_x = x + 16
    name_w = cell_w - 110
    if avatar:
        _draw_avatar(overlay, draw, _s(x + 32), center_y, _s(18), avatar, name, bold)
        text_x = x + 60
        name_w = cell_w - 60 - 96
    _draw_text_block(
        draw,
        _s(text_x),
        center_y,
        [
            (name, _font(name_bold or bold, _s(name_size)), style["name"], _s(name_w)),
            (
                sub,
                _font(regular, _s(sub_size)),
                style["sub"],
                _s(cell_w - (text_x - x) - 12),
            ),
        ],
        gap=_s(2),
    )
    if badge:
        kind = str(badge_kind or "")
        index = (
            int(kind)
            if kind.isdigit()
            else {"now": 1, "next": 3, "mine": 0, "rank": 3}.get(kind, 5)
        )
        fg, bg_color = status_style.get(index, status_style[5])
        badge_font = _font(bold, _s(15))
        badge_w = badge_font.getlength(badge) / SCALE + 24
        badge_x = x + cell_w - 12 - badge_w
        badge_y = yy + _s(10)
        draw.rounded_rectangle(
            (_s(badge_x), badge_y, _s(badge_x + badge_w), badge_y + _s(28)),
            radius=_s(14),
            fill=bg_color,
        )
        draw.text(
            (_s(badge_x + 12), badge_y + _s(14)),
            badge,
            font=badge_font,
            fill=fg,
            anchor="lm",
        )


def render_grid_card(
    rows: Sequence[dict],
    out_dir: str | Path,
    *,
    title: str = "",
    subtitle: str = "",
    footer_note: str = "",
    width: int = 900,
    font_path: str = "",
    background: str = "",
    background_dim: int = 55,
    dark: bool = False,
    image_quality: int = 85,
    scrim: int = 45,
    columns: int = 2,
    cell_h: int = 62,
    rows_per_col: int = 8,
    empty_text: str = "没有数据",
    note_lines: Sequence[str] = (),
    file_prefix: str = "grid",
    name_size: int = 19,
    sub_size: int = 14,
    theme: str = "classic",
    festival_key: str = "",
    festival_caption: str = "",
    festival_title: str = "",
    festival_art: str = "illustration",
    font_family: str = "auto",
    fonts_dir: str = "",
) -> list[Path]:
    """通用双列（或多列）网格卡片。

    rows: [{"name": "皮卡丘", "sub": "数学 07:30-08:10",
            "badge": "进行中", "badge_kind": "now", "highlight": True}, ...]
    highlight: "now" 蓝框、「进行中」徽章；"next" 黄框、「下一节」徽章。
    """
    if not available(font_path, font_family, fonts_dir):
        return []
    regular, bold, title_bold = _theme_font_pairs(theme, font_path, font_family, fonts_dir)
    out = Path(out_dir)
    day_dir = out / time.strftime("%Y%m%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    _prune_day_dirs(out, day_dir.name, keep=3)

    style = _theme_style(theme, dark, festival_key, festival_caption, festival_title, festival_art)
    status_style = STATUS_STYLE_DARK if dark else STATUS_STYLE
    columns = max(1, min(int(columns or 2), 4))
    cell_h = max(int(cell_h or 62), 44)
    cell_gap, col_gap = 8, 10
    rows_per_col = max(int(rows_per_col or 8), 4)
    per_page = columns * rows_per_col
    footer_h = 64

    chunks = [rows[i : i + per_page] for i in range(0, len(rows), per_page)] or [[]]
    stamp = time.strftime("%Y%m%d%H%M%S") + f"{int(time.time() * 1000) % 1000:03d}"
    paths: list[Path] = []

    notes = [line for line in note_lines if str(line).strip()]
    note_h = (16 + 26 * len(notes)) if notes else 0

    for page_no, chunk in enumerate(chunks, start=1):
        grid_rows = max(math.ceil(len(chunk) / columns), 1)
        height = 150 + grid_rows * (cell_h + cell_gap) - cell_gap + note_h + footer_h
        image, overlay, draw = _new_page(
            width,
            height,
            background,
            background_dim,
            dark,
            scrim,
            bg_color=style["page"],
            veil_color=_hex_rgb(style["page"]),
        )

        _draw_grid_header(
            image, draw, width, title, subtitle, style, theme, festival_key,
            regular, bold, title_bold, dark, bool(background),
        )

        cell_w = (width - 56 - (columns - 1) * col_gap) / columns
        y = _s(150)
        if not chunk:
            draw.text(
                (_s(width / 2), y + _s((cell_h + cell_gap) / 2)),
                _strip_unrenderable(_font(regular, _s(18)), empty_text),
                font=_font(regular, _s(18)),
                fill=style["empty"],
                anchor="mm",
            )
        for index, row in enumerate(chunk):
            col = index % columns
            grid_row = index // columns
            x = 28 + col * (cell_w + col_gap)
            yy = y + _s(grid_row * (cell_h + cell_gap))
            _draw_grid_cell(
                overlay,
                draw,
                x,
                yy,
                cell_w,
                cell_h,
                name=str(row.get("name") or ""),
                sub=str(row.get("sub") or ""),
                badge=str(row.get("badge") or ""),
                badge_kind=str(row.get("badge_kind") or ""),
                avatar=str(row.get("avatar") or ""),
                highlight=str(row.get("highlight") or ""),
                style=style,
                status_style=status_style,
                regular=regular,
                bold=bold,
                name_bold=bold,
                name_size=name_size,
                sub_size=sub_size,
            )

        y = y + grid_rows * _s(cell_h + cell_gap)
        if notes:
            draw.rounded_rectangle(
                (_s(28), y, _s(width - 28), y + _s(note_h - 8)),
                radius=_s(14),
                fill=style["band_fill"],
            )
            note_font = _font(bold, _s(17))
            for note_index, note in enumerate(notes):
                draw.text(
                    (_s(48), y + _s(10 + 26 * note_index + 13)),
                    _ellipsize(draw, note, note_font, _s(width - 120)),
                    font=note_font,
                    fill=style["band_text"],
                    anchor="lm",
                )

        draw.line(
            (_s(48), _s(height - 52), _s(width - 48), _s(height - 52)),
            fill=style["divider"],
            width=_s(1),
        )
        footer_color = _contrast_text(
            image,
            (0, _s(height - footer_h), _s(width), _s(height)),
            style["footer"],
            style["footer_on_dark"],
        )
        draw.text(
            (_s(48), _s(height - 40)),
            footer_note,
            font=_font(regular, _s(14)),
            fill=footer_color,
        )
        if len(chunks) > 1:
            draw.text(
                (_s(width - 48), _s(height - 40)),
                f"{page_no} / {len(chunks)}",
                font=_font(bold, _s(14)),
                fill=footer_color,
                anchor="ra",
            )

        path = _save_card(
            image,
            overlay,
            day_dir / f"{file_prefix}-{stamp}-{page_no}.png",
            width=width,
            height=height,
            background=bool(background),
            quality=image_quality,
        )
        paths.append(path)

    return paths
