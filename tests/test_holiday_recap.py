"""固定时钟下的累计榜：只在真正的假期前夜附带群提醒。"""

import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from schedule_lite_core import render
from schedule_lite_core.holiday import HolidayCalendar
from schedule_lite_core.normalize import get_tz

from .test_plugin_handlers import _scheduled_plugin


def _recap(tmp_path, eve, **settings):
    plugin, ctx = _scheduled_plugin(tmp_path, {"recap_enabled": True, "everyone_image": False, **settings})
    now = datetime.fromisoformat(f"{eve}T21:00").replace(tzinfo=get_tz("Asia/Shanghai"))
    monday = now.date() - timedelta(days=now.weekday())
    for tt in plugin.store.all().values():
        tt.term_start = monday.isoformat()
        tt.courses[0].day = 1
        tt.invalidate_index()
    return plugin, ctx, now


def _run(plugin, now):
    asyncio.run(plugin._check_scheduled_broadcasts(now))


@pytest.mark.parametrize("eve,name,mode", [
    ("2026-12-31", "元旦", "week"),       # 周五起放假，跨年读取明年的缓存
    ("2026-04-30", "劳动节", "month"),    # 周四提前结算
    ("2026-09-30", "国庆节", "week"),     # 周四起放假，周五在连休中
    ("2027-04-02", "清明节", "week"),     # 周五本身就是假期前一天
])
def test_recap_only_on_eve_even_across_new_year(tmp_path, eve, name, mode):
    plugin, ctx, now = _recap(tmp_path, eve, recap_mode=mode)
    start = now.date() + timedelta(days=1)
    calendar = HolidayCalendar(start.year, {
        (start + timedelta(days=i)).isoformat(): {"name": name, "off": True} for i in range(3)
    })
    calendar.save(plugin._holiday_cache_path(start.year))
    _run(plugin, now - timedelta(days=1))
    _run(plugin, now - timedelta(minutes=1))
    assert ctx.sent == []
    _run(plugin, now)
    assert len(ctx.sent) == 1
    origin, chain = ctx.sent[0]
    assert origin == "test:group:g1"
    assert ("本月" if mode == "month" else "本周") + "累计上课榜" in chain.text
    assert f"截至 {now:%m/%d}" in chain.text and "6.0 小时" in chain.text
    assert chain.text.count(f"明天 {start:%m/%d} 起放假（{name}）") == 1
    _run(plugin, now + timedelta(minutes=1))
    plugin._broadcast_state.clear()
    plugin._load_broadcast_state()
    for offset in range(4):
        _run(plugin, now + timedelta(days=offset))
    assert len(ctx.sent) == 1


@pytest.mark.parametrize("case", ["weekend", "makeup", "disabled", "no_cache", "custom"])
def test_recap_regular_weekday_not_a_break(tmp_path, case):
    eve = "2026-12-31" if case in ("disabled", "no_cache") else "2026-12-10"
    plugin, ctx, now = _recap(tmp_path, eve)
    if case == "disabled":
        plugin.config["holiday_enabled"] = False
        plugin._holidays[2027] = HolidayCalendar(2027, {"2027-01-01": {"name": "元旦", "off": True}})
    elif case == "makeup":
        plugin._holidays[2026] = HolidayCalendar(2026, {
            "2026-12-11": {"name": "元旦补班", "off": False},
            "2026-12-12": {"name": "元旦补班", "off": False},
        })
    elif case == "custom":
        plugin.config["recap_weekday"] = 4
    for offset in (0, 1, 2):
        _run(plugin, now + timedelta(days=offset))
    assert len(ctx.sent) == 1
    text = ctx.sent[0][1].text
    expected = now if case == "custom" else now + timedelta(days=1)
    assert f"截至 {expected:%m/%d}" in text and "放假" not in text


@pytest.mark.parametrize("case", ["disabled", "one_member", "blocked"])
def test_no_extra_holiday_broadcast(tmp_path, case):
    plugin, ctx, now = _recap(tmp_path, "2026-04-30")
    plugin._holidays[2026] = HolidayCalendar(2026, {"2026-05-01": {"name": "劳动节", "off": True}})
    if case == "disabled":
        plugin.config["recap_enabled"] = False
    elif case == "one_member":
        plugin.store.get("test:2").groups.clear()
    else:
        plugin.config.update(session_scope_mode="blacklist", session_scope_list="g1")
    _run(plugin, now)
    assert ctx.sent == []


@pytest.mark.parametrize("delivery", ["image", "render_failed", "send_failed"])
def test_eve_recap_image_and_text_share_the_reminder(tmp_path, monkeypatch, delivery):
    plugin, ctx, now = _recap(tmp_path, "2026-12-31", everyone_image=True, image_width=720)
    plugin._holidays[2027] = HolidayCalendar(2027, {"2027-01-01": {"name": "元旦", "off": True}})
    expected = "明天 01/01 起放假（元旦）"
    if delivery == "image":
        if not render.available():
            pytest.skip("本机没有可用的中文字体")
        seen = []
        original = render.ImageDraw.ImageDraw.text

        def capture(self, xy, text, *args, **kwargs):
            seen.append(text)
            return original(self, xy, text, *args, **kwargs)

        monkeypatch.setattr(render.ImageDraw.ImageDraw, "text", capture)
    else:
        monkeypatch.setattr(plugin, "_image_enabled", lambda key: True)

        def fake_render(*args, **kwargs):
            if delivery == "render_failed":
                raise OSError("模拟渲染失败")
            return ["rank.png"]

        async def send(origin, chain):
            if not isinstance(chain.chain[0], str):
                raise OSError("模拟图片发送失败")
            ctx.sent.append((origin, chain))

        monkeypatch.setattr(render, "render_grid_card", fake_render)
        monkeypatch.setattr(ctx, "send_message", send)
    _run(plugin, now)
    assert len(ctx.sent) == 1
    chain = ctx.sent[0][1]
    if delivery == "image":
        assert len(chain.chain) == 1 and Path(chain.chain[0].file).is_file()
        assert any("元旦" in text and "节前" in text for text in seen)
        assert seen.count(expected) == 1
    else:
        assert "累计上课榜" in chain.text and chain.text.count(expected) == 1


def test_cross_year_week_hours_respect_december_calendar(tmp_path):
    plugin, _ctx, _now = _recap(tmp_path, "2027-01-01")
    plugin._holidays[2026] = HolidayCalendar(2026, {"2026-12-28": {"name": "校历测试", "off": True}})
    assert plugin._period_hours(plugin.store.get("test:1"), "week", date(2027, 1, 1)) == 0
