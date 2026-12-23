"""节前提示让空课日生成卡片时，日期文案和真实图片也应保持正确。"""

import asyncio
from datetime import date, datetime
from pathlib import Path

import pytest

from schedule_lite_core import render
from schedule_lite_core.festival_messages import DISMISSAL_GREETINGS
from schedule_lite_core.holiday import HolidayCalendar
from schedule_lite_core.model import Course, Timetable
from schedule_lite_core.normalize import get_tz

from .test_plugin_handlers import _Event, _collect, image_plugin


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("empty", "明日没有课～"),
        ("official", "元旦放假～"),
        ("personal", "这天已设置个人放假～"),
        ("before", "学期还没开始"),
        ("after", "本学期课程已结束"),
    ],
)
def test_preholiday_empty_card_describes_queried_day(image_plugin, monkeypatch, state, expected):
    import main

    now = datetime(2026, 12, 30, 9, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(image_plugin, "_now", lambda: now)
    monkeypatch.setattr(image_plugin, "_image_enabled", lambda _key: True)
    target = date(2026, 12, 31)
    tt = Timetable(owner_id="10001", term_start="2026-08-31", total_weeks=20)
    if state == "official":
        image_plugin._holidays[2026] = HolidayCalendar(
            2026, {target.isoformat(): {"name": "元旦", "off": True}}
        )
    elif state == "personal":
        tt.holidays = [{"start": target.isoformat(), "end": target.isoformat(), "name": "校假"}]
    elif state == "before":
        tt.term_start = "2027-02-22"
    elif state == "after":
        tt.total_weeks = 1
    captured = {}

    def capture(rows, out_dir, **kwargs):
        captured.update(kwargs)
        captured["rows"] = rows
        return []

    monkeypatch.setattr(main.render_mod, "render_day_card", capture)
    image_plugin._render_day_card(tt, target, next_note="放假准备 · 元旦 01/01 起放假")
    assert captured["title"] == "明日课表"
    assert captured["rows"] == []
    assert captured["empty_text"] == expected
    assert "今天" not in captured["empty_text"]


@pytest.mark.parametrize(("dark", "width"), [(False, 900), (True, 720)])
def test_preholiday_notes_render_in_real_day_image(image_plugin, monkeypatch, dark, width):
    if not render.available():
        pytest.skip("本机没有可用的中文字体")
    from PIL import Image

    now = datetime(2026, 12, 31, 17, 10, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(image_plugin, "_now", lambda: now)
    image_plugin.config.update(
        query_holiday_reminder=True,
        query_holiday_greeting=True,
        query_holiday_image=True,
        image_dark=dark,
        image_width=width,
    )
    image_plugin._holidays[2027] = HolidayCalendar(
        2027, {"2027-01-01": {"name": "元旦", "off": True}}
    )
    tt = Timetable(
        owner_id="10001",
        term_start="2026-08-31",
        total_weeks=20,
        courses=[
            Course(name="大学英语", day=4, weeks=[18], start="10:00", end="11:40"),
            Course(name="线性代数", day=4, weeks=[18], start="14:00", end="15:40"),
            Course(name="体育", day=4, weeks=[18], start="16:00", end="17:40"),
        ],
    )
    notes = image_plugin._preholiday_notes(tt, now.date())
    painted = {}
    original = render._ellipsize

    def capture(draw, text, font, max_width):
        result = original(draw, text, font, max_width)
        painted[text] = result
        return result

    monkeypatch.setattr(render, "_ellipsize", capture)
    event = _Event("/课表")
    image_plugin.store.put(image_plugin._user_key(event), tt)
    assert asyncio.run(_collect(image_plugin._dispatch(event))) == []
    assert len(event.sent) == 1
    with Image.open(Path(event.sent[0].chain[0].file)) as image:
        image.load()
        assert image.width == width
        assert image.height >= 400
    assert any("共 3 节，最后 17:40 下课" in note for note in notes)
    assert DISMISSAL_GREETINGS["new_year"] in painted
    assert "今日课表 · 放学结算" in painted
    notes = [DISMISSAL_GREETINGS["new_year"], *notes]
    assert all(
        painted.get(note, "").replace(" ", "") == note.replace(" ", "")
        for note in notes
    ), painted
