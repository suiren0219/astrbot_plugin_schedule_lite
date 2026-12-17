"""查询时的节前摘要、祝福和图片回退回归，使用固定日期与本地缓存。"""

import asyncio
from datetime import date, datetime

import pytest

from schedule_lite_core.holiday import HolidayCalendar
from schedule_lite_core.model import Course, Timetable
from schedule_lite_core.normalize import get_tz

from .test_plugin_handlers import _collect, _Event, plugin


@pytest.fixture()
def holiday_query(plugin, monkeypatch):
    now = datetime(2026, 12, 30, 7, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(plugin, "_now", lambda: now)
    plugin._holidays[2026] = HolidayCalendar(
        2026, {"2026-10-01": {"name": "国庆节", "off": True}}
    )
    plugin._holidays[2027] = HolidayCalendar(
        2027,
        {f"2027-01-0{day}": {"name": "元旦", "off": True} for day in (1, 2, 3)},
    )
    tt = Timetable(
        owner_id="10001",
        owner_name="测试同学",
        term_start="2026-08-31",
        total_weeks=20,
        courses=[
            Course(name="当天课程", day=3, weeks=[18], start="08:00", end="09:40"),
            Course(name="大学英语", day=4, weeks=[18], start="10:00", end="11:40",
                   teacher="不公开教师", location="不公开教室"),
            Course(name="线性代数", day=4, weeks=[18], start="14:00", end="15:40"),
            Course(name="体育", day=4, weeks=[18], start="16:00", end="17:40"),
        ],
    )
    plugin.store.put("test:10001", tt)
    return plugin, tt, _Event("/课表")


@pytest.mark.parametrize("day,expected", [
    (date(2026, 12, 29), False),
    (date(2026, 12, 30), True),
    (date(2026, 12, 31), True),
    (date(2027, 1, 1), False),
    (date(2027, 1, 2), False),
    (date(2027, 1, 4), False),
])
def test_preholiday_window_crosses_year(holiday_query, day, expected):
    plugin, tt, _event = holiday_query
    plugin.config["query_holiday_reminder"] = True
    notes = "\n".join(plugin._preholiday_notes(tt, day))
    assert bool(notes) is expected
    if expected:
        assert "元旦 01/01 起放假" in notes
        assert "12/31 周四" in notes
        assert "共 3 节，最后 17:40 下课" in notes
        assert "大学英语" in notes and "线性代数" in notes
        assert "体育" not in notes
        assert "另有 1 节" in notes
        assert "不公开" not in notes


@pytest.mark.parametrize("reminder,greeting", [(False, False), (True, False), (False, True), (True, True)])
def test_preholiday_flags_are_independent(holiday_query, reminder, greeting):
    plugin, tt, _event = holiday_query
    plugin.config.update(query_holiday_reminder=reminder, query_holiday_greeting=greeting)
    notes = "\n".join(plugin._preholiday_notes(tt, date(2026, 12, 30)))
    assert ("放假准备" in notes) is reminder
    assert ("元旦快乐" in notes) is greeting


def test_preholiday_default_and_unavailable_calendar(holiday_query):
    plugin, tt, _event = holiday_query
    assert plugin._preholiday_notes(tt, date(2026, 12, 30)) == []
    plugin.config.update(query_holiday_reminder=True, query_holiday_greeting=True)
    plugin.config["holiday_enabled"] = False
    assert plugin._preholiday_notes(tt, date(2026, 12, 30)) == []
    plugin.config["holiday_enabled"] = True
    plugin._holidays.clear()
    assert plugin._preholiday_notes(tt, date(2026, 12, 30)) == []


def test_preholiday_reads_next_year_disk_cache(holiday_query):
    plugin, tt, _event = holiday_query
    plugin.config["query_holiday_reminder"] = True
    plugin._holidays.pop(2027).save(plugin._holiday_cache_path(2027))
    assert "元旦" in "\n".join(plugin._preholiday_notes(tt, date(2026, 12, 30)))
    assert 2027 in plugin._holidays


def test_preholiday_applies_adjustments_and_leave_without_reason(holiday_query):
    plugin, tt, _event = holiday_query
    plugin.config["query_holiday_reminder"] = True
    tt.adjustments = [
        {"from_date": "2026-12-31", "to_date": "2026-12-30", "course": "大学英语"},
        {"from_date": "2026-12-29", "to_date": "2026-12-31",
         "courses": [{"name": "临时课程", "start": "09:00", "end": "10:00"}]},
    ]
    tt.leaves = [{"start": "2026-12-31", "end": "2026-12-31", "reason": "私密原因"}]
    notes = "\n".join(plugin._preholiday_notes(tt, date(2026, 12, 30)))
    assert "大学英语" not in notes
    assert "09:00-10:00 临时课程（调课）" in notes
    assert "共 3 节，最后 17:40 下课 · 已请假" in notes
    assert "私密原因" not in notes


@pytest.mark.parametrize("state,expected", [
    ("personal", "已设置个人放假，没有课"),
    ("empty", "没有课，可提前安排假期"),
    ("before", "学期尚未开始"),
    ("after", "本学期课程已结束"),
])
def test_preholiday_describes_no_class_days(holiday_query, state, expected):
    plugin, tt, _event = holiday_query
    plugin.config["query_holiday_reminder"] = True
    if state == "personal":
        tt.holidays = [{"start": "2026-12-31", "end": "2026-12-31", "name": "校假"}]
    elif state == "empty":
        tt.courses = []
    elif state == "before":
        tt.term_start = "2027-02-22"
    else:
        tt.total_weeks = 1
    notes = "\n".join(plugin._preholiday_notes(tt, date(2026, 12, 30)))
    assert expected in notes
    assert "大学英语" not in notes


def test_preholiday_qingming_greeting(holiday_query):
    plugin, tt, _event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    plugin._holidays[2027] = HolidayCalendar(
        2027, {"2027-04-03": {"name": "清明节", "off": True}}
    )
    notes = "\n".join(plugin._preholiday_notes(tt, date(2027, 4, 1)))
    assert "清明" in notes and "平安" in notes
    assert "快乐" not in notes


@pytest.mark.parametrize("query,expected", [
    ("", True), ("明天", True), ("后天", True), ("昨天", False), ("下周三", False),
])
def test_query_only_adds_preholiday_notes_to_nearby_dates(holiday_query, query, expected):
    plugin, _tt, event = holiday_query
    plugin.config["query_holiday_reminder"] = True
    out = asyncio.run(_collect(plugin._h_query(event, query)))
    assert ("放假准备" in "\n".join(out)) is expected


def test_other_timetable_does_not_get_personal_preholiday_notes(holiday_query):
    plugin, _tt, event = holiday_query
    plugin.config.update(query_holiday_reminder=True, query_holiday_greeting=True)
    plugin.store.put("test:10002", Timetable(owner_id="10002", owner_name="其他同学"))
    out = asyncio.run(_collect(plugin._h_query(event, "10002")))
    assert "其他同学" in out[0]
    assert "放假准备" not in out[0] and "元旦快乐" not in out[0]


@pytest.mark.parametrize("embedded", [False, True])
@pytest.mark.parametrize("delivery", ["success", "render_failed", "send_failed"])
def test_query_image_notes_and_text_fallback(holiday_query, monkeypatch, embedded, delivery):
    plugin, _tt, event = holiday_query
    plugin.config.update(query_image=True, query_holiday_reminder=True,
                         query_holiday_greeting=True, query_holiday_image=embedded)
    now = datetime(2026, 12, 30, 22, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(plugin, "_now", lambda: now)
    plugin._events = [{"name": "期末考试", "date": "2027-01-08"}]
    captured = {}

    def capture(tt, day, **kwargs):
        captured.update(kwargs)
        return [] if delivery == "render_failed" else ["day.png"]

    async def send_images(event, paths, **kwargs):
        captured["sent"] = True
        return delivery == "success"

    monkeypatch.setattr(plugin, "_render_day_card", capture)
    monkeypatch.setattr(plugin, "_send_image_pages", send_images)
    out = asyncio.run(_collect(plugin._h_query(event, "")))
    assert "明天第一节课" in captured["next_note"]
    assert "期末考试" in captured["next_note"]
    assert ("放假准备" in captured["next_note"]) is embedded
    if delivery == "success" and embedded:
        assert out == []
    else:
        assert len(out) == 1
        assert "放假准备" in out[0] and "元旦快乐" in out[0]
        if delivery != "success":
            assert "当天课程" in out[0] or "今天上午的课已经上完" in out[0]
            assert "期末考试" in out[0]
    if delivery == "render_failed":
        assert "sent" not in captured


def test_preholiday_settings_save_and_read_bool(holiday_query):
    import astrbot.api.web as web

    plugin, _tt, _event = holiday_query
    keys = ("query_holiday_reminder", "query_holiday_greeting", "query_holiday_image")
    assert all(plugin._settings_view()[key] is False for key in keys)
    for enabled in (True, False):
        web.request.body = dict.fromkeys(keys, enabled)
        result = asyncio.run(plugin._api_settings_save())
        assert result["status"] == "ok"
        view = asyncio.run(plugin._api_settings())["data"]
        assert all(view[key] is enabled and plugin.config[key] is enabled for key in keys)
