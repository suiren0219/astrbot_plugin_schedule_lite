"""图片美术主题、字体风格、背景图保留和控制台设置回归。"""

import asyncio
from datetime import date

import pytest

from schedule_lite_core import render
from schedule_lite_core.holiday import HolidayCalendar
from schedule_lite_core.model import Timetable

from .test_plugin_handlers import _Event, _collect, image_plugin, plugin
from .test_preholiday_query import holiday_query


def test_auto_theme_switches_festival_around_holiday(holiday_query):
    plugin, _tt, _event = holiday_query
    assert plugin._image_theme(date(2026, 12, 29)) == "fresh"
    assert plugin._image_theme(date(2026, 12, 30)) == "festival"
    assert plugin._image_theme(date(2026, 12, 31)) == "festival"
    assert plugin._image_theme(date(2027, 1, 1)) == "festival"
    assert plugin._image_theme(date(2027, 1, 4)) == "fresh"

    plugin.config["image_theme"] = "fresh"
    assert plugin._image_theme(date(2027, 1, 1)) == "fresh"
    plugin.config["image_theme"] = "festival"
    assert plugin._image_theme(date(2026, 12, 29)) == "festival"
    plugin.config["image_theme"] = "classic"
    assert plugin._image_theme(date(2027, 1, 1)) == "classic"

    plugin.config["image_theme"] = "auto"
    plugin.config["holiday_enabled"] = False
    assert plugin._image_theme(date(2027, 1, 1)) == "fresh"
    plugin._holidays.clear()
    plugin.config["holiday_enabled"] = True
    assert plugin._image_theme(date(2027, 1, 1)) == "fresh"


def test_image_font_config_validation_and_defaults(image_plugin):
    assert image_plugin._image_font() == "auto"
    image_plugin.config["image_font"] = "serif"
    assert image_plugin._image_font() == "serif"
    image_plugin.config["image_font"] = "unknown"
    assert image_plugin._image_font() == "auto"


def test_festival_art_selection_and_local_assets():
    expected = {
        "新岁序开": "new_year",
        "新春纳福": "lunar_new_year",
        "雨润清明": "qingming",
        "五一好时光": "labor_day",
        "端午安康": "dragon_boat",
        "月满人团圆": "mid_autumn",
        "山河锦绣": "national_day",
    }
    for title, key in expected.items():
        assert render._festival_art_key(title, "", "") == key
        files, alpha = render.FESTIVAL_ART[key]
        assert 0 < alpha < 1
        for filename in files:
            path = render.FESTIVAL_ART_DIR / filename
            assert path.is_file(), f"缺少节日素材：{path}"
    assert render._festival_art_key("普通标题", "", "") == ""
    licenses = render.FESTIVAL_ART_DIR / "licenses"
    for name in ("jubilee-MIT.txt", "game-icons-CC-BY-3.0.txt", "shuqikhor-MIT.txt", "fluentui-MIT.txt"):
        assert (licenses / name).exists(), f"缺少许可文件：{name}"
    sources = (render.FESTIVAL_ART_DIR / "SOURCES.md").read_text(encoding="utf-8")
    assert "Icons made by Caro Asercion" in sources


def test_festival_art_does_not_cover_courses(tmp_path):
    from PIL import Image

    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    paths = render.render_day_card(
        _rows(), tmp_path / "art",
        title="端午安康", subtitle="2026/12/31 周四",
        theme="festival", width=900,
    )
    with Image.open(paths[0]) as image:
        # 课程区位于画面中部，素材只在页脚两侧；取中部像素确认未被素材底色覆盖。
        mid = image.convert("RGB").crop((100, 260, 700, 520))
        colors = mid.getcolors(maxcolors=1_000_000) or []
        assert len(colors) > 8


def test_theme_font_family_mapping():
    assert render._theme_font_family("fresh", "auto", "title") == "sans"
    assert render._theme_font_family("fresh", "auto", "body") == "sans"
    assert render._theme_font_family("festival", "auto", "title") == "serif"
    assert render._theme_font_family("festival", "auto", "body") == "sans"
    assert render._theme_font_family("fresh", "wenkai", "title") == "wenkai"
    assert render._theme_font_family("fresh", "wenkai", "body") == "sans"
    assert render._theme_font_family("festival", "sans", "title") == "sans"


def test_fonts_dir_takes_precedence(tmp_path):
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    (fonts / "SourceHanSerifCN-SemiBold.otf").write_bytes(b"placeholder")
    regular, bold = render._font_pair("", "serif", str(fonts), "title")
    assert regular == str(fonts / "SourceHanSerifCN-SemiBold.otf")
    assert bold == regular


def test_theme_palettes_keep_contrast():
    for theme in ("fresh", "festival"):
        light = render._theme_style(theme, False)
        dark = render._theme_style(theme, True)
        assert light["title"] != light["page"]
        assert dark["title"] != dark["page"]
        # 浅色背景使用深色标题，深色背景使用浅色标题
        light_bg = render.Image.new("RGB", (40, 40), render._hex_rgb(light["page"]))
        dark_bg = render.Image.new("RGB", (40, 40), render._hex_rgb(dark["page"]))
        assert render._contrast_text(light_bg, (0, 0, 40, 40), light["title"], light["title_on_dark"]) == light["title"]
        assert render._contrast_text(dark_bg, (0, 0, 40, 40), dark["title"], dark["title_on_dark"]) == dark["title_on_dark"]


def _rows():
    return [
        {"time": "08:00-09:40", "name": "高等数学", "place": "A101", "marks": "", "mark_kind": "", "highlight": ""},
        {"time": "14:00-15:40", "name": "大学英语", "place": "", "marks": "请假", "mark_kind": "leave", "highlight": "next"},
    ]


@pytest.mark.parametrize("theme", ["fresh", "festival"])
@pytest.mark.parametrize("dark", [False, True])
def test_styled_day_card_renders_and_keeps_background(tmp_path, theme, dark):
    from PIL import Image

    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    bg = tmp_path / "bg.png"
    Image.new("RGB", (800, 600), (30, 60, 120)).save(bg, "PNG")
    plain = render.render_day_card(
        _rows(), tmp_path / "plain",
        title="明日课表", subtitle="2026/12/31 周四 · 第 18 周",
        next_note="放假准备 · 元旦 01/01 起放假\n提前祝你元旦快乐",
        theme=theme, dark=dark,
    )
    with_bg = render.render_day_card(
        _rows(), tmp_path / "bg",
        title="明日课表", subtitle="2026/12/31 周四 · 第 18 周",
        next_note="放假准备 · 元旦 01/01 起放假\n提前祝你元旦快乐",
        theme=theme, dark=dark, background=str(bg), background_dim=40,
    )
    assert len(plain) == 1 and plain[0].suffix == ".png"
    assert len(with_bg) == 1 and with_bg[0].suffix == ".jpg"
    with Image.open(with_bg[0]) as image:
        image.load()
        assert image.width == 900
        assert image.height >= 400
    assert plain[0].read_bytes() != with_bg[0].read_bytes()


def test_styled_day_card_draws_course_badges_and_notes(tmp_path, monkeypatch):
    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    seen = []
    original = render.ImageDraw.ImageDraw.text

    def spy(self, xy, text, *args, **kwargs):
        seen.append(str(text))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(render.ImageDraw.ImageDraw, "text", spy)
    render.render_day_card(
        _rows(), tmp_path / "fresh",
        title="明日课表", subtitle="2026/12/31 周四 · 第 18 周",
        next_note="放假准备 · 元旦 01/01 起放假\n提前祝你元旦快乐",
        theme="fresh",
    )
    text = "\n".join(seen)
    assert "2 门课程" in text
    assert "最后 15:40 下课" in text
    assert "高等数学" in text and "大学英语" in text
    assert "08:00" in text and "09:40" in text
    assert "早八" in text and "下一节" in text
    assert "放假准备" in text and "元旦快乐" in text
    assert "请假" in text

    seen.clear()
    render.render_day_card(
        _rows(), tmp_path / "festival",
        title="明日课表", subtitle="2026/12/31 周四 · 第 18 周",
        next_note="放假准备 · 元旦 01/01 起放假",
        theme="festival",
    )
    assert "节日主题" in "\n".join(seen)


def test_render_everyone_and_grid_accept_theme(tmp_path):
    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    entries = [
        {"name": "张三", "type": 1, "label": "进行中", "main": "高等数学", "sub": "08:00-09:40"},
        {"name": "李四", "type": 4, "label": "已结束", "main": "已上完", "sub": "", "hours": 2.0},
    ]
    for theme in ("fresh", "festival"):
        paths = render.render_everyone(entries, tmp_path / f"everyone-{theme}", theme=theme, dark=True)
        assert paths and paths[0].is_file()
        grids = render.render_grid_card(
            [{"name": "张三", "sub": "08:00-09:40", "badge": "早八", "badge_kind": "now"}],
            tmp_path / f"grid-{theme}", title="明日早八提醒", theme=theme,
        )
        assert grids and grids[0].is_file()


def test_plugin_passes_theme_and_font_to_renderers(holiday_query, monkeypatch):
    import main as plugin_main

    plugin, tt, _event = holiday_query
    captured = {}

    def fake_day(rows, out_dir, **kwargs):
        captured["day"] = kwargs
        return []

    def fake_everyone(entries, out_dir, **kwargs):
        captured["everyone"] = kwargs
        return []

    def fake_grid(rows, out_dir, **kwargs):
        captured["grid"] = kwargs
        return []

    monkeypatch.setattr(plugin_main.render_mod, "render_day_card", fake_day)
    monkeypatch.setattr(plugin_main.render_mod, "render_everyone", fake_everyone)
    monkeypatch.setattr(plugin_main.render_mod, "render_grid_card", fake_grid)
    plugin.config["image_font"] = "serif"
    plugin.config["query_image"] = True
    from schedule_lite_core.model import Course

    tt.courses.append(Course(name="普通课", day=2, weeks=[18], start="10:00", end="11:40"))
    plugin._render_day_card(tt, date(2026, 12, 30))
    assert captured["day"]["theme"] == "festival"
    assert captured["day"]["font_family"] == "serif"
    plugin._render_day_card(tt, date(2026, 12, 29))
    assert captured["day"]["theme"] == "fresh"
    plugin._render_everyone([], title="群友", subtitle="")
    assert captured["everyone"]["theme"] == "festival"
    plugin._render_grid_card("标题", "副标题", [])
    assert captured["grid"]["theme"] == "festival"


def test_image_theme_settings_save_and_validate(image_plugin):
    import astrbot.api.web as web

    assert image_plugin._settings_view()["image_theme"] == "auto"
    assert image_plugin._settings_view()["image_font"] == "auto"
    web.request.body = {"image_theme": "festival", "image_font": "wenkai"}
    result = asyncio.run(image_plugin._api_settings_save())
    assert result["status"] == "ok"
    view = asyncio.run(image_plugin._api_settings())["data"]
    assert view["image_theme"] == "festival" and view["image_font"] == "wenkai"

    web.request.body = {"image_theme": "bad", "image_font": "bad"}
    asyncio.run(image_plugin._api_settings_save())
    view = asyncio.run(image_plugin._api_settings())["data"]
    assert view["image_theme"] == "auto" and view["image_font"] == "auto"
