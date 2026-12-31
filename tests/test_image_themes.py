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
    # 预告按所查日期计算，跨年也可提前两天看到元旦。
    for day, countdown in [(30, 2), (31, 1)]:
        style = plugin._image_style(date(2026, 12, day))
        assert style["theme"] == "festival" and style["festival_key"] == "new_year"
        assert style["festival_title"] == "元旦"
        assert style["festival_caption"] == f"节前 · 01/01 · 还有 {countdown} 天"
    assert plugin._image_theme(date(2027, 1, 1)) == "festival"
    assert plugin._image_theme(date(2027, 1, 2)) == "festival"
    assert plugin._image_theme(date(2027, 1, 4)) == "fresh"

    plugin.config["image_theme"] = "fresh"
    assert plugin._image_theme(date(2027, 1, 1)) == "fresh"
    plugin.config["image_theme"] = "festival"
    assert plugin._image_theme(date(2026, 12, 29)) == "festival"
    plugin.config["image_theme"] = "classic"
    assert plugin._image_theme(date(2027, 1, 1)) == "classic"

    plugin.config["image_theme"] = "auto"
    plugin.config["holiday_enabled"] = False
    assert plugin._image_style(date(2026, 12, 30))["festival_key"] == "new_year"
    assert plugin._image_style(date(2027, 1, 1))["festival_key"] == "new_year"
    assert plugin._image_theme(date(2027, 1, 2)) == "fresh"
    plugin._holidays.clear()
    plugin.config["holiday_enabled"] = True
    assert plugin._image_style(date(2027, 1, 1))["festival_key"] == "new_year"
    assert plugin._image_theme(date(2027, 1, 2)) == "fresh"


def test_image_font_config_validation_and_defaults(image_plugin):
    assert image_plugin._image_font() == "auto"
    image_plugin.config["image_font"] = "serif"
    assert image_plugin._image_font() == "serif"
    image_plugin.config["image_font"] = "unknown"
    assert image_plugin._image_font() == "auto"


def test_festival_art_selection_and_local_assets():
    expected = {
        "冬至": "winter_solstice",
        "新岁序开": "new_year",
        "新年快乐": "new_year",
        "农历新年": "lunar_new_year",
        "国庆团圆": "national_day",
        "新春纳福": "lunar_new_year",
        "雨润清明": "qingming",
        "五一好时光": "labor_day",
        "端午安康": "dragon_boat",
        "月满人团圆": "mid_autumn",
        "山河锦绣": "national_day",
    }
    for title, key in expected.items():
        assert render._festival_art_key(title, "", "") == key
        assert (render.FESTIVAL_ART_DIR / render.FESTIVAL_ART[key]).is_file()
    assert render._festival_art_key("普通标题", "", "") == ""
    assert len(set(render.FESTIVAL_ART.values())) == 33
    assert render.FESTIVAL_ART.keys() == render.FESTIVAL_PALETTES.keys()
    licenses = render.FESTIVAL_ART_DIR / "licenses"
    for name in ("jubilee-MIT.txt", "game-icons-CC-BY-3.0.txt", "shuqikhor-MIT.txt", "fluentui-MIT.txt"):
        assert (licenses / name).exists(), f"缺少许可文件：{name}"
    sources = (render.FESTIVAL_ART_DIR / "SOURCES.md").read_text(encoding="utf-8")
    assert "Icons made by Caro Asercion" in sources


@pytest.mark.parametrize("key", sorted(render.FESTIVAL_ART))
def test_festival_art_does_not_cover_courses(tmp_path, monkeypatch, key):
    from PIL import Image, ImageChops

    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    options = dict(theme="festival", festival_key=key, width=720, next_note="明日第一节课：08:00")
    with_art = render.render_day_card(_rows(), tmp_path / "art", **options)[0]
    monkeypatch.setattr(render, "FESTIVAL_ART_DIR", tmp_path / "missing")
    no_art = render.render_day_card(_rows(), tmp_path / "plain", **options)[0]
    with Image.open(with_art) as image, Image.open(no_art) as plain:
        # 素材损坏或缺失时保留同一份课表，只允许页眉内的像素不同（含缩放边缘）。
        assert image.size == plain.size
        diff = ImageChops.difference(image, plain).getbbox()
        assert diff and diff[2] > image.width // 2
        assert diff[3] <= round(image.width / 3.6) + 3


def test_theme_font_family_mapping():
    assert render._theme_font_family("fresh", "auto", "title") == "sans"
    assert render._theme_font_family("fresh", "auto", "body") == "sans"
    assert render._theme_font_family("festival", "auto", "title") == "sans"
    assert render._theme_font_family("festival", "serif", "title") == "serif"
    assert render._theme_font_family("festival", "serif", "body") == "sans"
    assert render._theme_font_family("festival", "auto", "body") == "sans"
    assert render._theme_font_family("fresh", "wenkai", "title") == "wenkai"
    assert render._theme_font_family("fresh", "wenkai", "body") == "sans"
    assert render._theme_font_family("festival", "sans", "title") == "sans"


def test_fonts_dir_takes_precedence(tmp_path):
    from shutil import copyfile

    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    fonts = tmp_path / "fonts"
    fonts.mkdir()
    copyfile(render._font_pair()[0], fonts / "SourceHanSerifCN-SemiBold.otf")
    regular, bold = render._font_pair("", "serif", str(fonts), "title")
    assert regular == str(fonts / "SourceHanSerifCN-SemiBold.otf")
    assert bold == regular


def test_unusable_font_does_not_disable_fallback(tmp_path):
    broken = tmp_path / "SourceHanSansCN-Regular.otf"
    broken.write_bytes(b"not a font")
    assert render._font_index(str(broken)) is None
    assert render._font_pair(str(broken), "sans", str(tmp_path)) == render._font_pair()


def test_font_collection_uses_simplified_face(monkeypatch, tmp_path):
    class Face:
        def __init__(self, index):
            self.index = index

        def getname(self):
            return ("Noto Sans CJK " + ("JP", "KR", "SC")[self.index], "Regular")

        def getmask(self, ch):
            return ch.encode()

    path = tmp_path / "NotoSansCJK-Regular.ttc"
    path.touch()
    monkeypatch.setattr(render.ImageFont, "truetype", lambda path, size, index: Face(index))
    assert render._font(str(path), 24).index == 2


def test_legacy_art_and_jpeg_are_mutual_fallbacks(tmp_path, monkeypatch):
    from shutil import copyfile

    assets = render.FESTIVAL_ART_DIR
    monkeypatch.setattr(render, "FESTIVAL_ART_DIR", tmp_path)
    key = "new_year"
    legacy = render.LEGACY_ART[key][0]
    current = render.FESTIVAL_ART[key]
    assert render._load_banner_art(key, False, 720, 200) is None
    copyfile(assets / legacy, tmp_path / legacy)
    assert render._load_banner_art(key, False, 720, 200).mode == "RGBA"
    copyfile(assets / current, tmp_path / current)
    assert render._load_banner_art(key, True, 720, 200).mode == "RGBA"
    assert render._load_banner_art(key, False, 720, 200).mode == "RGB"
    (tmp_path / legacy).write_bytes(b"broken")
    assert render._load_banner_art(key, True, 720, 200).mode == "RGB"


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
    assert "元旦" in seen and "节日主题" not in "\n".join(seen)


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

    # 只验证渲染参数，模拟渲染器时也要隔离系统字体探测。
    monkeypatch.setattr(plugin_main.render_mod, "available", lambda *args, **kwargs: True)
    monkeypatch.setattr(plugin_main.render_mod, "render_day_card", fake_day)
    monkeypatch.setattr(plugin_main.render_mod, "render_everyone", fake_everyone)
    monkeypatch.setattr(plugin_main.render_mod, "render_grid_card", fake_grid)
    plugin.config["image_font"] = "serif"
    plugin.config["query_image"] = True
    from schedule_lite_core.model import Course

    tt.courses.append(Course(name="普通课", day=2, weeks=[18], start="10:00", end="11:40"))
    plugin._render_day_card(tt, date(2026, 12, 30))
    assert captured["day"]["theme"] == "festival"
    assert captured["day"]["festival_title"] == "元旦"
    assert captured["day"]["font_family"] == "serif"
    plugin._render_day_card(tt, date(2026, 12, 31), dismissal_key="new_year")
    assert captured["day"]["theme"] == "festival"
    assert captured["day"]["festival_key"] == "new_year"
    assert captured["day"]["festival_caption"] == "节前 · 01/01 · 还有 1 天"
    plugin._render_day_card(tt, date(2026, 12, 29))
    assert captured["day"]["theme"] == "fresh"
    plugin._render_everyone([], title="群友", subtitle="")
    assert captured["everyone"]["theme"] == "festival"
    assert captured["everyone"]["festival_key"] == "new_year"
    plugin._render_grid_card("标题", "副标题", [], day=date(2027, 1, 1))
    assert captured["grid"]["theme"] == "festival"
    assert captured["grid"]["festival_key"] == "new_year"


def test_missing_fonts_preserve_dismissal_text(holiday_query, monkeypatch):
    plugin, _tt, event = holiday_query
    now = plugin._now().replace(day=31, hour=17, minute=10)
    monkeypatch.setattr(plugin, "_now", lambda: now)
    monkeypatch.setattr(render, "_font_pair", lambda *args, **kwargs: ("", ""))
    plugin.config.update(query_image=True, image_font="serif", query_holiday_greeting=True,
                         query_holiday_image=True, query_holiday_reminder=True)

    result = asyncio.run(_collect(plugin._h_query(event, "")))
    assert not event.sent and len(result) == 1
    assert "体育" in result[0] and "放假准备" in result[0]
    assert result[0].count("元旦快乐") == 1


def test_image_theme_settings_save_and_validate(image_plugin):
    import astrbot.api.web as web

    assert image_plugin._settings_view()["image_theme"] == "auto"
    assert image_plugin._settings_view()["image_font"] == "auto"
    assert image_plugin._settings_view()["festival_art"] == "illustration"
    assert image_plugin._settings_view()["festival_greeting"] == "local"
    web.request.body = {"image_theme": "festival", "image_font": "wenkai",
                        "festival_art": "legacy", "festival_greeting": "llm"}
    result = asyncio.run(image_plugin._api_settings_save())
    assert result["status"] == "ok"
    view = asyncio.run(image_plugin._api_settings())["data"]
    assert view["image_theme"] == "festival" and view["image_font"] == "wenkai"
    assert view["festival_art"] == "legacy" and view["festival_greeting"] == "llm"

    web.request.body = dict.fromkeys(web.request.body, "bad")
    asyncio.run(image_plugin._api_settings_save())
    view = asyncio.run(image_plugin._api_settings())["data"]
    assert view["image_theme"] == "auto" and view["image_font"] == "auto"
    assert view["festival_art"] == "illustration" and view["festival_greeting"] == "local"
