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
def test_preholiday_flags_are_independent(holiday_query, monkeypatch, reminder, greeting):
    plugin, tt, event = holiday_query
    plugin.config.update(query_holiday_reminder=reminder, query_holiday_greeting=greeting)
    notes = "\n".join(plugin._preholiday_notes(tt, date(2026, 12, 30)))
    assert ("放假准备" in notes) is reminder
    assert "元旦快乐" not in notes
    now = datetime(2026, 12, 31, 17, 10, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(plugin, "_now", lambda: now)
    text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
    assert ("放假准备" in text) is reminder
    assert ("元旦快乐" in text) is greeting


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


def test_makeup_list_uses_next_year_cache_and_actual_weekday(holiday_query, monkeypatch):
    plugin, tt, _ = holiday_query
    calendar = plugin._holidays.pop(2027)
    calendar.days["2027-01-09"] = {"name": "元旦调休", "off": False}
    calendar.source = "年度日历"
    calendar.save(plugin._holiday_cache_path(2027))
    tt.makeup_days["2027-01-09"] = 4
    plugin.config["makeup_weekday_map"] = "2027-01-09 周一"
    captured = []

    def rank_card(title, subtitle, rows, **kwargs):
        captured.extend(rows)
        return []

    monkeypatch.setattr(plugin, "_render_rank_card", rank_card)
    text, = asyncio.run(_collect(plugin.cmd_schedule(_Event("/课表 调休"))))
    assert [row["name"] for row in captured] == ["元旦", "元旦", "元旦", "元旦调休"]
    assert captured[-1]["label"] == "补班"
    assert captured[-1]["sub"] == "2027-01-09 周六 · 按周四课表"
    assert "2027-01-01 周五 元旦 · 放假" in text and "年度日历" in text
    assert "2026-10-01" not in text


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


def test_preholiday_qingming_greeting(holiday_query, monkeypatch):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    plugin._holidays[2027] = HolidayCalendar(
        2027, {"2027-04-03": {"name": "清明节", "off": True}}
    )
    now = datetime(2027, 4, 2, 16, 20, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(plugin, "_now", lambda: now)
    tt.term_start = "2027-03-29"
    tt.courses = [Course(name="大学英语", day=5, weeks=[1], start="15:00", end="16:40")]
    notes = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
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
    now = datetime(2026, 12, 31, 18, tzinfo=get_tz("Asia/Shanghai"))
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
    assert "明天放假（元旦）" in captured["next_note"]
    assert "期末考试" in captured["next_note"]
    assert captured["dismissal_key"] == "new_year"
    assert ("放假准备" in captured["next_note"]) is embedded
    assert captured["next_note"].count("元旦快乐") == int(embedded)
    if delivery == "success" and embedded:
        assert out == []
    else:
        assert len(out) == 1
        assert "放假准备" in out[0] and out[0].count("元旦快乐") == 1
        if delivery != "success":
            assert "体育" in out[0]
            assert "期末考试" in out[0]
    if delivery == "render_failed":
        assert "sent" not in captured


@pytest.mark.parametrize("day,hour,minute,expected", [
    (30, 23, 59, False), (31, 0, 1, False), (31, 11, 40, False), (31, 15, 40, False),
    (31, 17, 9, False), (31, 17, 10, True), (31, 17, 40, True), (31, 22, 30, True),
])
def test_dismissal_is_the_last_school_day(holiday_query, monkeypatch, day, hour, minute, expected):
    plugin, _tt, event = holiday_query
    plugin.config.update(query_holiday_greeting=True, query_holiday_reminder=True)
    now = datetime(2026, 12, day, hour, minute, tzinfo=get_tz("Asia/Shanghai"))
    monkeypatch.setattr(plugin, "_now", lambda: now)
    text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
    assert "放假准备" in text
    assert text.count("元旦快乐") == int(expected)
    for query in ("明天", "后天", "昨天"):
        out = asyncio.run(_collect(plugin._h_query(event, query)))
        assert "元旦快乐" not in "\n".join(out)


@pytest.mark.parametrize("state", ["leave", "personal", "no_lessons", "moved_out"])
def test_no_classes_before_break_moves_greeting_back_one_day(holiday_query, monkeypatch, state):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    if state == "leave":
        tt.leaves = [{"start": "2026-12-31", "end": "2026-12-31", "reason": "个人安排"}]
    elif state == "personal":
        tt.holidays = [{"start": "2026-12-31", "end": "2026-12-31", "name": "校假"}]
    elif state == "no_lessons":
        tt.courses = tt.courses[:1]
    else:
        tt.adjustments = [{"from_date": "2026-12-31", "to_date": "2027-01-04", "course": ""}]
    for day, hour, minute, expected in [(30, 9, 9, 0), (30, 9, 10, 1), (31, 19, 0, 0), (1, 17, 0, 0)]:
        now = datetime(2026, 12, day, hour, minute) if day > 1 else datetime(2027, 1, 1, hour)
        monkeypatch.setattr(plugin, "_now", lambda: now)
        text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
        assert text.count("元旦快乐") == expected
        assert "放假准备" not in text


def test_moved_short_evening_class_shifts_dismissal(holiday_query, monkeypatch):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    tt.adjustments = [{"from_date": "2026-12-29", "to_date": "2026-12-31",
                       "courses": [{"name": "晚课", "start": "20:00", "end": "20:15"}]}]
    for hour, minute, expected in [(17, 40, 0), (19, 45, 0), (20, 0, 1), (20, 15, 1)]:
        now = datetime(2026, 12, 31, hour, minute)
        monkeypatch.setattr(plugin, "_now", lambda: now)
        text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
        assert text.count("元旦快乐") == expected
    tt.abandon_date, tt.abandon_course, tt.abandon_start = "2026-12-31", "晚课", "20:00"
    monkeypatch.setattr(plugin, "_now", lambda: datetime(2026, 12, 31, 17, 10))
    assert "元旦快乐" in "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))


@pytest.mark.parametrize("day,expected", [(24, False), (25, True), (28, True), (29, True)])
def test_last_lesson_before_new_year_across_empty_days(holiday_query, monkeypatch, day, expected):
    plugin, tt, event = holiday_query
    plugin.config.update(query_holiday_greeting=True, query_holiday_reminder=True)
    now = datetime(2026, 12, day, 17, 10)
    monkeypatch.setattr(plugin, "_now", lambda: now)
    tt.courses = [Course(name="实验", day=now.isoweekday(), weeks=[17 if day < 28 else 18],
                         start="16:00", end="17:40")]
    text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
    assert text.count("元旦快乐") == int(expected)
    assert "放假准备" not in text and "明天放假" not in text


@pytest.mark.parametrize("source", ["official", "personal", "global", "moved", "weekend", "empty"])
def test_weekend_lessons_decide_when_to_greet(holiday_query, monkeypatch, source):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    tt.term_start = "2027-03-29"
    tt.courses = [Course(name="常规课", day=5, weeks=[1], start="16:00", end="17:40")]
    days = {"2027-04-05": {"name": "清明节", "off": True}}
    if source == "official":
        days["2027-04-04"] = {"name": "清明补班", "off": False}
        plugin.config["makeup_weekday_map"] = "2027-04-04 周一"
        tt.makeup_days["2027-04-04"] = 5
    elif source == "personal":
        tt.makeup_days["2027-04-04"] = 5
    elif source == "global":
        plugin.config["makeup_weekday_map"] = "2027-04-04 周五"
    elif source == "moved":
        tt.adjustments = [{"from_date": "2027-04-01", "to_date": "2027-04-04",
                           "courses": [{"name": "调入课", "start": "16:00", "end": "17:40"}]}]
    elif source == "weekend":
        tt.courses.append(Course(name="周日课", day=7, weeks=[1], start="16:00", end="17:40"))
    plugin._holidays[2027] = HolidayCalendar(2027, days)
    for day, minute in [(2, 9), (2, 10), (3, 10), (4, 9), (4, 10), (5, 10)]:
        now = datetime(2027, 4, day, 17, minute)
        monkeypatch.setattr(plugin, "_now", lambda: now)
        text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
        expected = day == (2 if source == "empty" else 4) and minute == 10
        assert text.count("清明时节") == int(expected), (day, minute, text)
        assert ("明天放假（清明节）" in text) == (day == 4 and (expected or source == "empty"))


@pytest.mark.parametrize("source", ["personal", "global"])
def test_makeup_without_annual_cache_blocks_early_greeting(holiday_query, monkeypatch, source):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    plugin._holidays.clear()
    tt.term_start = "2027-06-01"
    tt.courses = [Course(name="实验", day=5, weeks=[1, 2], start="14:00", end="16:00")]
    if source == "personal":
        tt.makeup_days["2027-06-06"] = 5
    else:
        plugin.config["makeup_weekday_map"] = "2027-06-06 周五"
    for day in (4, 6):
        now = datetime(2027, 6, day, 15, 30)
        monkeypatch.setattr(plugin, "_now", lambda: now)
        text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
        assert "实验" in text and ("按周五课表" in text) == (day == 6)
        assert text.count("端午安康") == int(day == 6)
        assert "放假" not in text


@pytest.mark.parametrize("festival_class", [False, True])
def test_lesson_on_non_holiday_festival_waits_for_its_own_dismissal(holiday_query, monkeypatch, festival_class):
    plugin, tt, event = holiday_query
    plugin.config.update(query_holiday_greeting=True, query_holiday_reminder=True)
    tt.term_start = "2026-08-17"
    tt.courses = [Course(name="周一课", day=1, weeks=[1], start="09:00", end="10:00")]
    if festival_class:
        tt.courses.append(Course(name="七夕课堂", day=3, weeks=[1], start="09:00", end="10:00"))
    for day in (17, 18, 19):
        now = datetime(2026, 8, day, 9, 50)
        monkeypatch.setattr(plugin, "_now", lambda: now)
        text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
        assert text.count("七夕快乐") == int(day == (19 if festival_class else 17))
        assert "放假" not in text


def test_lesson_moved_onto_break_takes_priority(holiday_query, monkeypatch):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    tt.adjustments = [{"from_date": "2026-12-28", "to_date": "2027-01-01",
                       "courses": [{"name": "临时补课", "start": "08:00", "end": "09:40"}]}]
    monkeypatch.setattr(plugin, "_now", lambda: datetime(2026, 12, 31, 18))
    text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
    assert "临时补课" in text and "明天放假" not in text and "元旦快乐" not in text
    monkeypatch.setattr(plugin, "_now", lambda: datetime(2027, 1, 1, 9, 10))
    text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
    assert text.count("元旦快乐") == 1


@pytest.mark.parametrize("makeup_days,last_day", [([], 2), ([4], 4), ([3, 4, 5], 5)])
def test_break_before_festival_waits_for_last_adjustment(holiday_query, monkeypatch, makeup_days, last_day):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    tt.term_start = "2027-03-29"
    tt.courses = [Course(name="常规课", day=5, weeks=[1], start="16:00", end="17:40")]
    plugin._holidays[2027] = HolidayCalendar(2027, {
        f"2027-04-0{day}": {"name": "清明节", "off": True} for day in (3, 4, 5)
    })
    tt.adjustments = [{"from_date": "2027-04-01", "to_date": f"2027-04-0{day}",
                       "courses": [{"name": "补课", "start": "16:00", "end": "17:40"}]}
                      for day in makeup_days]
    for day in (2, 3, 4, 5):
        now = datetime(2027, 4, day, 17, 10)
        monkeypatch.setattr(plugin, "_now", lambda: now)
        text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
        assert text.count("清明时节") == int(day == last_day), (day, text)


def test_preholiday_summary_warns_about_first_day_lesson(holiday_query):
    plugin, tt, _event = holiday_query
    plugin.config["query_holiday_reminder"] = True
    tt.adjustments = [{"from_date": "2026-12-28", "to_date": "2027-01-01",
                       "courses": [{"name": "临时补课", "start": "08:00", "end": "09:40"}]}]
    notes = "\n".join(plugin._preholiday_notes(tt, date(2026, 12, 31)))
    assert "元旦" in notes and "01/01" in notes and "08:00" in notes
    assert "起放假" not in notes


def test_adjustment_after_new_year_does_not_repeat_greeting(holiday_query, monkeypatch):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    tt.adjustments = [{"from_date": "2026-12-28", "to_date": "2027-01-02",
                       "courses": [{"name": "补课", "start": "08:00", "end": "09:40"}]}]
    for now, expected in [(datetime(2026, 12, 31, 17, 10), 1), (datetime(2027, 1, 2, 9, 10), 0)]:
        monkeypatch.setattr(plugin, "_now", lambda: now)
        text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
        assert text.count("元旦快乐") == expected


def test_lunar_new_year_class_delays_shared_eve_greeting(holiday_query, monkeypatch):
    plugin, tt, event = holiday_query
    plugin.config["query_holiday_greeting"] = True
    tt.term_start = "2027-02-01"
    tt.courses = [Course(name="实验", day=day, weeks=[1], start="09:00", end="10:00")
                  for day in (5, 6)]
    for day in (5, 6):
        monkeypatch.setattr(plugin, "_now", lambda: datetime(2027, 2, day, 9, 30))
        text = "\n".join(asyncio.run(_collect(plugin._h_query(event, ""))))
        assert text.count("新春快乐") == int(day == 6)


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
