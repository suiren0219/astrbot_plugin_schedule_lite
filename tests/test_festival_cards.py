"""节日出图只按查询日期判断，与法定放假、课程、节前文案互相独立。"""

import asyncio
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from schedule_lite_core import render
from schedule_lite_core.festival_messages import (
    CARD_GREETINGS, DISMISSAL_GREETINGS, card_greeting, validated_wish, with_generated_wish,
)
from schedule_lite_core.holiday import FESTIVALS, SOLAR_TERMS, HolidayCalendar, is_winter_solstice, occasions_on
from schedule_lite_core.model import Course, Timetable
from schedule_lite_core.normalize import get_tz
from schedule_lite_core.service import day_entries

from .test_plugin_handlers import _Event, _collect, image_plugin


SOLSTICE = date(2026, 12, 22)


def test_offline_dates_match_card_assets():
    dates = json.loads(Path(render.__file__).with_name("season_dates.json").read_text(encoding="utf-8"))
    assert set(dates) == {str(y) for y in range(2000, 2051)}
    assert len(SOLAR_TERMS) == 24 and len(FESTIVALS) == 9
    assert set(DISMISSAL_GREETINGS) == set(render.FESTIVAL_ART) == set(SOLAR_TERMS) | set(FESTIVALS)
    assert len(set(DISMISSAL_GREETINGS.values())) == 33
    assert CARD_GREETINGS.keys() == render.FESTIVAL_ART.keys()
    assert len(set(CARD_GREETINGS.values())) == 33
    names = {v: k for k, v in render.FESTIVAL_NAMES.items()}
    for year, records in dates.items():
        assert set(records) == set(names) - {"元旦", "劳动节", "国庆"}
        terms = [records[name] for name in SOLAR_TERMS.values()]
        assert len(set(terms)) == 24 and terms == sorted(terms)
        assert [int(term[:2]) for term in terms] == [i // 2 + 1 for i in range(24)]
        for name, md in records.items():
            assert names[name] in occasions_on(date.fromisoformat(f"{year}-{md}"))
    assert occasions_on(date(2026, 2, 16)) == ("lunar_new_year",)  # 除夕
    assert occasions_on(date(2028, 5, 28)) == ("dragon_boat",)
    assert not occasions_on(date(2028, 6, 27))  # 闰五月初五
    assert not occasions_on(date(2051, 12, 22))
    assert occasions_on(date(2051, 1, 1)) == ("new_year",)


@pytest.mark.parametrize("day,primary,secondary", [
    (date(2027, 8, 8), "qixi", "start_of_autumn"),
    (date(2027, 10, 8), "double_ninth", "cold_dew"),
    (date(2020, 10, 1), "national_day", "mid_autumn"),
    (date(2019, 2, 4), "lunar_new_year", "start_of_spring"),
])
def test_two_occasions_one_card_and_greeting(image_plugin, monkeypatch, day, primary, secondary):
    assert occasions_on(day) == (primary, secondary)
    style = image_plugin._image_style(day)
    assert style["festival_key"] == primary
    assert style["festival_caption"] == render.FESTIVAL_NAMES[secondary]
    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    now = datetime(day.year, day.month, day.day, 17, 10, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(image_plugin, "_now", lambda: now)
    image_plugin.config.update(query_holiday_greeting=True, query_holiday_image=True, image_width=720)
    event = _Event("/课表")
    tt = Timetable(owner_id="10001", term_start=(day - timedelta(days=day.weekday())).isoformat(),
                   courses=[Course(name="实验课", day=day.isoweekday(), weeks=[1], start="16:00", end="17:40")])
    image_plugin.store.put(image_plugin._user_key(event), tt)
    seen = []
    original = render.ImageDraw.ImageDraw.text

    def capture(self, xy, text, *args, **kwargs):
        seen.append(str(text))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(render.ImageDraw.ImageDraw, "text", capture)
    assert asyncio.run(_collect(image_plugin._dispatch(event))) == []
    assert len(event.sent) == 1 and len(event.sent[0].chain) == 1
    expected_name = "除夕" if day == date(2019, 2, 4) else render.FESTIVAL_NAMES[primary]
    assert expected_name in seen
    assert any(render.FESTIVAL_NAMES[secondary] in line for line in seen)
    assert not any(t in CARD_GREETINGS.values() for t in seen)
    assert [t for t in seen if t in DISMISSAL_GREETINGS.values()] == [DISMISSAL_GREETINGS[primary]]


@pytest.mark.parametrize("query,day,hour,minute,expected", [
    ("", 22, 0, 0, False), ("", 22, 12, 0, False), ("", 22, 17, 9, False),
    ("今天", 22, 17, 10, True), ("", 22, 17, 40, True), ("", 22, 23, 59, True),
    ("昨天", 23, 17, 30, False), ("明天", 21, 17, 30, False), ("10002", 22, 18, 0, False),
])
def test_solstice_greeting_for_own_dismissal_only(image_plugin, monkeypatch, query, day, hour, minute, expected):
    now = datetime(2026, 12, day, hour, minute, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(image_plugin, "_now", lambda: now)
    image_plugin.config.update(query_holiday_greeting=True, query_image=False, holiday_enabled=False)
    tt = Timetable(owner_id="10001", term_start="2026-08-31", total_weeks=20, courses=[
        Course(name="早课", day=2, weeks=[17], start="08:00", end="09:40"),
        Course(name="实验", day=2, weeks=[17], start="14:00", end="17:40"),
        Course(name="重叠课程", day=2, weeks=[17], start="15:00", end="16:00"),
    ])
    event = _Event(f"/课表 {query}".strip())
    image_plugin.store.put("test:10001", tt)
    image_plugin.store.put("test:10002", Timetable(owner_id="10002", owner_name="同学",
                           term_start=tt.term_start, total_weeks=20, courses=tt.courses))
    text = "\n".join(asyncio.run(_collect(image_plugin._dispatch(event))))
    assert text.count(DISMISSAL_GREETINGS["winter_solstice"]) == int(expected)
    assert "放假准备" not in text


@pytest.mark.parametrize("year,day", [(2000, 21), (2017, 22), (2021, 21), (2025, 21),
                                     (2026, 22), (2027, 22), (2028, 21), (2050, 22)])
def test_winter_solstice_is_one_day_only(year, day):
    assert [d for d in range(20, 24) if is_winter_solstice(date(year, 12, d))] == [day]
    assert not is_winter_solstice(date(year, 11, day))
    assert not is_winter_solstice(date(2051, 12, 22))


@pytest.mark.parametrize("enabled", [False, True])
def test_solstice_is_not_a_day_off_or_a_preholiday(image_plugin, enabled):
    image_plugin.config.update(holiday_enabled=enabled, query_holiday_reminder=True,
                               query_holiday_greeting=True, query_holiday_image=True)
    tt = Timetable(owner_id="10001", term_start="2026-08-31", total_weeks=20,
                   courses=[Course(name="线性代数", day=2, weeks=[17], start="08:00", end="09:40")])
    assert not image_plugin._holidays
    for delta in (-2, -1, 0, 1):
        target = SOLSTICE + timedelta(days=delta)
        style = image_plugin._image_style(target)
        assert style["theme"] == ("fresh" if delta else "festival")
        assert style["festival_key"] == ("" if delta else "winter_solstice")
        assert image_plugin._preholiday_notes(tt, target) == []
    assert [entry.course.name for entry in day_entries(tt, SOLSTICE, image_plugin._calendar_for(SOLSTICE))] == ["线性代数"]
    assert not image_plugin._holidays


@pytest.mark.parametrize("label,key", [
    ("元旦", "new_year"), ("春节", "lunar_new_year"), ("除夕", "lunar_new_year"),
    ("大年初二", "lunar_new_year"), ("清明节", "qingming"), ("五一劳动节", "labor_day"),
    ("端午", "dragon_boat"), ("中秋节", "mid_autumn"), ("国庆节", "national_day"),
    ("国庆节、中秋节", "national_day"), ("未知假日", "holiday"), ("", "holiday"),
])
def test_calendar_chooses_art_even_without_notes(image_plugin, label, key):
    start = date(2027, 1, 11)
    image_plugin._holidays[2027] = HolidayCalendar(2027, {
        "2027-01-11": {"name": label, "off": True},
        "2027-01-12": {"name": label, "off": True},
        "2027-01-13": {"name": "元旦补班", "off": False},
    })
    assert image_plugin._image_theme(start - timedelta(days=3)) == "fresh"
    for delta in (-2, -1):
        style = image_plugin._image_style(start + timedelta(days=delta))
        assert style["festival_key"] == key
        assert "01/11" in style["festival_caption"]
    for delta in (0, 1):
        assert image_plugin._image_style(start + timedelta(days=delta))["festival_key"] == key
    assert image_plugin._image_theme(start + timedelta(days=2)) == "fresh"


def test_break_start_is_not_the_festival_date(image_plugin):
    image_plugin._holidays[2027] = HolidayCalendar(2027, {
        "2027-04-03": {"name": "清明节", "off": True},
        "2027-10-08": {"name": "国庆节", "off": True},
    })
    style = image_plugin._image_style(date(2027, 4, 1))
    assert style["festival_title"] == "清明"
    assert "假期 04/03 起" in style["festival_caption"]
    assert "还有 2 天" not in style["festival_caption"]
    overlap = image_plugin._image_style(date(2027, 10, 8))
    assert overlap["festival_title"] == "重阳"
    assert overlap["festival_caption"] == "寒露 · 国庆"
    assert image_plugin._image_style(date(2027, 2, 5))["festival_title"] == "除夕"
    assert image_plugin._image_style(date(2027, 2, 6))["festival_title"] == "春节"


@pytest.mark.parametrize("mode", ["fresh", "classic", "festival", "auto"])
def test_explicit_theme_takes_priority(image_plugin, mode):
    image_plugin.config["image_theme"] = mode
    style = image_plugin._image_style(SOLSTICE)
    if mode in ("fresh", "classic"):
        assert style["theme"] == mode and not style["festival_key"]
    else:
        assert style["theme"] == "festival" and style["festival_key"] == "winter_solstice"
    assert image_plugin._image_style(date(2026, 12, 23))["festival_key"] == ""


@pytest.mark.parametrize("query,now_day,title,has_course", [
    ("", 22, "今日课表", True), ("明天", 21, "明日课表", True),
    ("昨天", 23, "昨日课表", False), ("2026-12-22", 28, "12/22课表", True),
])
def test_solstice_query_reaches_image_send(image_plugin, monkeypatch, query, now_day, title, has_course):
    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    now = datetime(2026, 12, now_day, 8, 10, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(image_plugin, "_now", lambda: now)
    event = _Event(f"/课表 {query}".strip())
    courses = [Course(name="高等数学", day=2, weeks=[17], start="08:00", end="09:40",
                      teacher="隐私教师", location="隐私地点")] if has_course else []
    tt = Timetable(owner_id="10001", term_start="2026-08-31", total_weeks=20, courses=courses)
    image_plugin.store.put(image_plugin._user_key(event), tt)
    seen = []
    original = render.ImageDraw.ImageDraw.text

    def capture(self, xy, text, *args, **kwargs):
        seen.append(str(text))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(render.ImageDraw.ImageDraw, "text", capture)
    assert asyncio.run(_collect(image_plugin._dispatch(event))) == []
    assert len(event.sent) == 1
    path = Path(event.sent[0].chain[0].file)
    with render.Image.open(path) as image:
        image.load()
        assert image.width == 900
    text = "\n".join(seen)
    assert "冬至" in text and title in text and "2026/12/22" in text
    assert ("高等数学" if has_course else "昨日没有课") in text
    assert ("进行中" in text) == (now_day == 22 and has_course)
    assert seen.count(CARD_GREETINGS["winter_solstice"]) == 1
    assert "放假" not in text and "隐私" not in text


def test_no_image_still_returns_solstice_courses(image_plugin, monkeypatch):
    image_plugin.config["query_image"] = False
    event = _Event("/课表 昨天")
    monkeypatch.setattr(image_plugin, "_now", lambda: datetime(2026, 12, 23, 9))
    tt = Timetable(owner_id="10001", term_start="2026-08-31", total_weeks=20,
                   courses=[Course(name="大学英语", day=2, weeks=[17], start="10:00", end="11:40")])
    image_plugin.store.put(image_plugin._user_key(event), tt)
    result = asyncio.run(_collect(image_plugin._dispatch(event)))
    assert not event.sent and "大学英语" in result[0] and "放假" not in result[0]


def test_calendar_not_user_content_selects_the_banner(image_plugin, monkeypatch):
    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    now = datetime(2026, 12, 22, 9, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(image_plugin, "_now", lambda: now)
    image_plugin.config["image_width"] = 720
    image_plugin._holidays[2027] = HolidayCalendar(2027, {
        "2027-01-01": {"name": "元旦", "off": True},
    })
    tt = Timetable(owner_id="10002", term_start="2026-08-31", total_weeks=20, courses=[
        Course(name="设计实践", day=2, weeks=[17], start="08:00", end="12:00"),
        Course(name="大学英语", day=2, weeks=[17], start="09:00", end="10:00"),
    ])
    seen = []
    original = render.ImageDraw.ImageDraw.text

    def capture(self, xy, text, *args, **kwargs):
        seen.append(str(text))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(render.ImageDraw.ImageDraw, "text", capture)
    label = "元旦与端午" * 12
    assert image_plugin._render_day_card(tt, now.date(), label=label, next_note="中秋主题作业")
    assert "冬至" in seen and "元旦" not in seen and "中秋" not in seen
    assert "2026/12/22 周二 · 第 17 周" in seen
    assert any(t.startswith("今日课表") and t.endswith("…") for t in seen)
    assert any("最后 12:00 下课" in t for t in seen)
    seen.clear()
    assert image_plugin._render_day_card(tt, date(2027, 1, 1))
    assert "元旦" in seen and "元旦放假～" in seen
    seen.clear()
    image_plugin.config["image_theme"] = "festival"
    assert image_plugin._render_day_card(tt, date(2026, 12, 24), label=label, next_note="春节")
    assert "冬至" not in seen and "端午" not in seen and "元旦" not in seen
    assert "课表 LITE" in seen and not any("节日主题" in t for t in seen)


def test_early_push_uses_tomorrows_festival(image_plugin, monkeypatch):
    now = datetime(2026, 12, 21, 21, 31, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(image_plugin, "_now", lambda: now)
    image_plugin.config.update(early_enabled=True, early_image=True)
    image_plugin.store.put("test:10001", Timetable(
        owner_id="10001", term_start="2026-08-31", total_weeks=20, groups=["g1"],
        courses=[Course(name="大学英语", day=2, weeks=[17], start="08:00", end="09:40")],
    ))
    captured = []

    def capture(rows, out_dir, **kwargs):
        captured.append((kwargs["festival_key"], rows[0]["sub"]))
        return []

    async def send(*args):
        return True, 0

    monkeypatch.setattr(image_plugin, "_image_enabled", lambda key: True)
    monkeypatch.setattr(image_plugin, "_send_broadcast", send)
    monkeypatch.setattr(render, "render_grid_card", capture)
    asyncio.run(image_plugin._run_early_push(now, {"g1": "test:group:g1"}))
    assert captured == [("winter_solstice", "大学英语 08:00-09:40")]


@pytest.mark.parametrize("dark,width", [(False, 720), (True, 1200)])
def test_solstice_background_and_grid_images(tmp_path, dark, width):
    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    bg = tmp_path / "bg.png"
    options = dict(theme="festival", festival_key="winter_solstice", dark=dark,
                   width=width, background=str(bg), background_dim=30)
    edges = []
    for color in ("#C05119", "#2764C2"):
        render.Image.new("RGB", (240, 320), color).save(bg)
        path = render.render_day_card([], tmp_path / color, **options)[0]
        with render.Image.open(path) as im:
            assert im.format == "JPEG" and im.width == width
            edges.append(im.getpixel((8, im.height - 80)))
    assert edges[0] != edges[1]
    for card in (render.render_everyone, render.render_grid_card):
        paths = card([], tmp_path / card.__name__, title="课表", **options)
        with render.Image.open(paths[0]) as im:
            assert im.width == width and im.format == "JPEG"
            im.verify()


@pytest.mark.parametrize("width,dark", [(720, True), (900, True), (1200, False)])
def test_new_year_banner_with_tomorrow_class(image_plugin, monkeypatch, width, dark):
    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    image_plugin._now = lambda: datetime(2026, 12, 30, 22)
    image_plugin.config.update(image_width=width, image_dark=dark, holiday_enabled=False)
    tt = Timetable(owner_id="10001", term_start="2026-08-31", total_weeks=20, courses=[
        Course(name="MATLAB基础与应用", day=3, weeks=[18], start="10:25", end="12:00"),
        Course(name="大学英语", day=4, weeks=[18], start="08:00", end="09:40"),
    ])
    event = _Event("/课表")
    image_plugin.store.put(image_plugin._user_key(event), tt)
    seen = []
    original = render.ImageDraw.ImageDraw.text

    def capture(self, xy, text, *args, **kwargs):
        seen.append(text)
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(render.ImageDraw.ImageDraw, "text", capture)
    assert asyncio.run(_collect(image_plugin.cmd_schedule(event))) == []
    assert len(event.sent) == 1
    assert "元旦" in seen and "01/01 · 还有 2 天" in seen
    assert "2026/12/30 周三 · 第 18 周" in seen
    assert "MATLAB 基础与应用" in seen and tt.courses[0].name == "MATLAB基础与应用"
    assert "明天早八：08:00-09:40 大学英语" in seen
    assert seen.count(card_greeting("new_year", "元旦", True)) == 1
    assert "放假" not in "".join(seen)


@pytest.mark.parametrize("reply", [None, "", "愿你明天放假啦", "愿你端午有好运", "愿你" * 40,
                                   "愿你平安顺遂\n明天不上课", "<think>思考</think>愿你一路顺风"])
def test_reject_unusable_wish(reply):
    assert validated_wish(reply) == ""
    assert with_generated_wish("本地祝福", validated_wish(reply)) == "本地祝福"


def test_llm_uses_only_builtin_occasion_and_reuses_wish(image_plugin, monkeypatch):
    image_plugin._now = lambda: datetime(2026, 12, 30, 7)
    image_plugin.config.update(festival_greeting="llm", image_width=720)
    tt = Timetable(owner_id="10001", term_start="2026-08-31", courses=[
        Course(name="私有课程", day=3, weeks=[18], start="10:25", end="12:00", location="秘密教室"),
    ])
    image_plugin.store.put("test:10001", tt)
    image_plugin.store.put("test:10002", Timetable(owner_id="10002", owner_name="其他同学"))
    prompts = []
    origins = []
    wish = "愿你新岁所遇所求都如你所愿"

    async def provider(*, umo):
        origins.append(umo)
        return "test-provider"

    async def generate(*, chat_provider_id, prompt):
        prompts.append((chat_provider_id, prompt))
        await asyncio.sleep(0)
        return SimpleNamespace(completion_text=wish)

    image_plugin.context = SimpleNamespace(get_current_chat_provider_id=provider, llm_generate=generate)
    monkeypatch.setattr(render, "available", lambda *args: False)

    async def pair():
        return await asyncio.gather(*(_collect(image_plugin.cmd_schedule(_Event("/课表"))) for _ in range(2)))

    for result in asyncio.run(pair()):
        assert len(result) == 1 and result[0].count(f"预祝元旦快乐，{wish}。") == 1
        assert "私有课程" in result[0]
    assert origins == ["test:friend:10001", "test:friend:10001"]
    assert len(prompts) == 1 and prompts[0][0] == "test-provider"
    prompt = prompts[0][1]
    assert "元旦将至" in prompt
    assert not any(s in prompt for s in ("私有课程", "秘密教室", "10001", "张三", "10:25", "/课表"))
    for query in ("昨天", "明天", "2026-12-22", "10002"):
        text = "".join(asyncio.run(_collect(image_plugin.cmd_schedule(_Event(f"/课表 {query}")))))
        assert wish not in text
        if query == "10002":
            assert "元旦快乐" not in text
    image_plugin.config["festival_greeting"] = "off"
    assert "元旦快乐" not in "".join(asyncio.run(_collect(image_plugin.cmd_schedule(_Event("/课表")))))
    assert len(origins) == 2


@pytest.mark.parametrize("failure", ["empty", "invalid", "exception", "timeout"])
def test_failed_model_keeps_one_local_wish(image_plugin, monkeypatch, failure):
    image_plugin._now = lambda: datetime(2027, 1, 1, 9)
    image_plugin.config["festival_greeting"] = "llm"
    image_plugin.store.put("test:10001", Timetable(owner_id="10001", term_start="2026-08-31"))
    calls = []

    async def provider(*, umo):
        return "test-provider"

    async def generate(**kwargs):
        calls.append(kwargs)
        if failure == "exception":
            raise RuntimeError("模型不可用")
        if failure == "timeout":
            await asyncio.sleep(60)
        return SimpleNamespace(completion_text="" if failure == "empty" else "明天不用上课！")

    image_plugin.context = SimpleNamespace(get_current_chat_provider_id=provider, llm_generate=generate)
    monkeypatch.setattr(image_plugin, "_render_day_card", lambda *args, **kwargs: [])
    result = asyncio.run(_collect(image_plugin.cmd_schedule(_Event("/课表"))))
    assert len(calls) == 1 and len(result) == 1
    assert result[0].count(CARD_GREETINGS["new_year"]) == 1
    assert "明天不用上课" not in result[0]
