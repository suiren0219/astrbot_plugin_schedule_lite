"""AstrBot Star 插件：课表 Lite（BLBot 课表功能的独立实现）。

核心在“导入”：Nexio 分享口令/JSON/ICS、WakeUp 分享口令/备份、
iCalendar、拾光课程表 JSON、通用 JSON/CSV 都归一化成同一套数据结构（周次列表 +
星期 + 起止时间），再统一做去重合并、缺时间补全和异常提示。

命令：
  /课表 [明天|周一|9/1] [@某人]     查看课表
  /课表 在上                       群友现在在上什么课
  /课表 排行 [今日|本周|本月|学期] [全部] 课程时长榜
  /课表 导入 <链接/口令/JSON/文件>  导入课表
  /课表 导入 + 引用文件/链接消息    引用导入
  /课表 删除                       删除自己的课表
  /课表 提醒 [分钟|关]             上课提醒（私聊）
  /课表 备注 <课程> [备注]          课程备注
  /课表 翘课                       切换当前/下一节翘课状态
  /课表 作息 [1 08:00-08:45 ...]   查看/修改个人作息
  /课表 请假 [日期/范围] [原因]     登记请假
  /课表 销假 [日期]                取消请假
  /课表 调课 [课程] A B [互换]      调课；撤销 [日期] / 清空
  /课表 调休 [日期] [周几|清]       查看节假日/设置补班
  /课表 帮助

WebUI：AstrBot 插件页的「课表控制台」可增删课表、刷新节假日和修改设置。
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools, register

try:  # AstrBot v4.30.0+ 公共 API
    from astrbot.api.agents import TextPart
except ImportError:
    try:
        from astrbot.core.agent.message import TextPart
    except ImportError:  # pragma: no cover - 极旧版本缺少额外内容块类型
        TextPart = None

PLUGIN_NAME = "astrbot_plugin_schedule_lite"
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))

# 定时节目超过设定时间多久仍允许补发（分钟）。机器人晚启动或短暂离线时
# 当天还能补上，超过窗口就不再补，避免深夜才冒出「早八提醒」。
_BROADCAST_WINDOW_MIN = 180
# 只跨过一周内的连续空课日，避免寒暑假前提前数周送祝福。
_DISMISSAL_LOOKAHEAD_DAYS = 7

# 允许以包或单文件方式加载
try:
    from .schedule_lite_core import render as render_mod
    from .schedule_lite_core.festival_messages import (
        DISMISSAL_GREETINGS, card_greeting, greeting_prompt, validated_wish, with_generated_wish,
    )
    from .schedule_lite_core.holiday import (
        FESTIVALS, HolidayCalendar, fetch_calendar, occasion_name, occasions_on, upcoming_festival,
    )
    from .schedule_lite_core.importers import detect
    from .schedule_lite_core.importers.base import ImportFailure
    from .schedule_lite_core.importers.generic import dumps_export
    from .schedule_lite_core.knowledge import (
        KNOWLEDGE_MARKER,
        build_knowledge_prompt,
        is_help_question,
        should_inject_knowledge,
    )
    from .schedule_lite_core.model import Course, Timetable
    from .schedule_lite_core.normalize import (
        default_sections,
        fmt_minutes,
        get_tz,
        monday_of,
        parse_date,
        parse_day,
        parse_section_text,
        parse_section_times,
        parse_time,
        parse_weeks,
        minutes_of,
    )
    from .schedule_lite_core.service import (
        STATUS_EMOJI,
        RANK_MODE_LABEL,
        STATUS_LABEL,
        day_courses,
        day_entries,
        everyone_entries,
        everyone_report,
        format_day,
        format_rank,
        rank_rows,
        is_abandoned,
        parse_query_date,
        status_now,
        timetables_of_group,
        weekday_cn,
        week_state,
    )
    from .schedule_lite_core.storage import TimetableStore
except ImportError:  # pragma: no cover - AstrBot 以脚本方式加载时
    if PLUGIN_DIR not in sys.path:
        sys.path.insert(0, PLUGIN_DIR)
    from schedule_lite_core import render as render_mod
    from schedule_lite_core.festival_messages import (
        DISMISSAL_GREETINGS, card_greeting, greeting_prompt, validated_wish, with_generated_wish,
    )
    from schedule_lite_core.holiday import (
        FESTIVALS, HolidayCalendar, fetch_calendar, occasion_name, occasions_on, upcoming_festival,
    )
    from schedule_lite_core.importers import detect
    from schedule_lite_core.importers.base import ImportFailure
    from schedule_lite_core.importers.generic import dumps_export
    from schedule_lite_core.knowledge import (
        KNOWLEDGE_MARKER,
        build_knowledge_prompt,
        is_help_question,
        should_inject_knowledge,
    )
    from schedule_lite_core.model import Course, Timetable
    from schedule_lite_core.normalize import (
        default_sections,
        fmt_minutes,
        get_tz,
        monday_of,
        parse_date,
        parse_day,
        parse_section_text,
        parse_section_times,
        parse_time,
        parse_weeks,
        minutes_of,
    )
    from schedule_lite_core.service import (
        STATUS_EMOJI,
        RANK_MODE_LABEL,
        STATUS_LABEL,
        day_courses,
        day_entries,
        everyone_entries,
        everyone_report,
        format_day,
        format_rank,
        rank_rows,
        is_abandoned,
        parse_query_date,
        status_now,
        timetables_of_group,
        weekday_cn,
        week_state,
    )
    from schedule_lite_core.storage import TimetableStore

def _safe_int(value, default: int = 0) -> int:
    try:
        if value is None or isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


GITHUB_URL = "https://github.com/suiren0219/astrbot_plugin_schedule_lite"
ISSUE_URL = f"{GITHUB_URL}/issues"

# 只有「文件名看起来像课表」的附件才会被读取；避免任何人发个 .json/.txt
# 资料就被当成课表解析。显式 /课表 导入 带附件也走同一判断。
TIMETABLE_FILE_EXTS = (".ics", ".json", ".csv", ".wakeup_schedule", ".txt")
TIMETABLE_NAME_KEYWORDS = (
    "课表", "课程", "schedule", "timetable", "calendar", "class",
    "wakeup", "nexio", "拾光", "ical", "course", "ics",
)


ONBOARDING_TEXT = """👋 你还没有绑定课表，先完成第一步：

1. 在课表 App 导出 .ics，或复制分享口令 / 链接
2. 直接把文件、链接或口令发给机器人
3. 也可以发送 /课表 导入 <链接或口令>
4. 导入完成后，发送 /课表 查看今天的课表

绑定后才能查看群友状态、排行和别人的课表；现在可以先看教程：
/课表 帮助 导入    图文导入教程
/课表 帮助         全部分类

导入完成后：
/课表 在上    看群友现在上什么课
/课表 排行    本周课程时长榜（会显示自己的名次）"""

HELP_INDEX_TEXT = f"""📚 课表 Lite 帮助（先看分类）

1. 导入与绑定：/课表 帮助 导入
2. 查询课表：/课表 帮助 查询
3. 翘课 / 请假 / 调课：/课表 帮助 请假
4. 自定义放假（只对自己生效）：/课表 帮助 放假
5. 群友状态与排行：/课表 帮助 状态
6. 提醒 / 隐私 / 修正：/课表 帮助 设置
7. 控制台与定时节目：/课表 帮助 面板
8. 常见问题：/课表 帮助 常见
9. 完整手册：/课表 帮助 全部

发送对应分类后，机器人会发送该分类的图文手册。
遇到问题或想提建议：{ISSUE_URL}"""

HELP_CATEGORIES = {
    "导入": {
        "title": "导入与绑定",
        "headings": ("快速开始", "导入课表"),
        "aliases": ("导入", "绑定", "入门", "开始", "start", "import"),
    },
    "查询": {
        "title": "查询课表",
        "headings": ("查看课表",),
        "aliases": ("查询", "查看", "课表", "query"),
    },
    "请假": {
        "title": "请假 / 调课 / 调休",
        "headings": ("翘课", "请假 / 销假", "调课", "节假日与调休"),
        "aliases": ("请假", "销假", "调课", "调休", "补班", "leave", "adjust"),
    },
    "放假": {
        "title": "自定义放假（只对自己生效）",
        "headings": ("自定义放假", "假期与重要日期倒计时"),
        "aliases": ("放假", "假期", "自定义放假", "holiday", "holidays", "休息"),
    },
    "状态": {
        "title": "群友状态与排行",
        "headings": ("群友在上什么课", "课程时长榜"),
        "aliases": ("状态", "在上", "排行", "群友", "everyone", "rank"),
    },
    "设置": {
        "title": "提醒 / 隐私 / 修正",
        "headings": ("上课提醒", "隐私", "修正数据"),
        "aliases": ("设置", "提醒", "隐私", "修正", "notify", "privacy"),
    },
    "面板": {
        "title": "控制台与定时节目",
        "headings": ("WebUI 控制台", "定时节目", "重要日期倒计时"),
        "aliases": ("面板", "控制台", "后台", "定时", "早八", "panel", "webui"),
    },
    "常见": {
        "title": "常见问题",
        "headings": ("常见问题",),
        "aliases": ("常见", "问题", "faq", "错误"),
    },
}

SUBCOMMANDS = {
    "帮助": "help", "help": "help", "用法": "help", "说明": "help",
    "导入": "import", "import": "import", "添加": "import", "设置": "import",
    "删除": "delete", "del": "delete", "解绑": "delete", "清除": "delete",
    "提醒": "notify", "notify": "notify", "订阅": "notify",
    "备注": "note", "note": "note",
    "排行": "rank", "rank": "rank", "榜": "rank",
    "翘课": "abandon", "abandon": "abandon", "逃课": "abandon",
    "作息": "sections", "节次": "sections", "section": "sections",
    "在上": "everyone", "谁": "everyone", "全员": "everyone", "everyone": "everyone",
    "导出": "export", "export": "export",
    "学期": "term", "开学": "term", "term": "term",
    "请假": "leave", "leave": "leave",
    "销假": "leave_cancel", "leave_cancel": "leave_cancel",
    "调课": "adjust", "adjust": "adjust",
    "调休": "makeup", "makeup": "makeup", "补班": "makeup",
    "倒计时": "countdown", "countdown": "countdown", "考试": "countdown",
    "放假": "holiday", "holiday": "holiday", "假期": "holiday",
}

RANK_MODES = {
    "今日": "today", "今天": "today", "today": "today",
    "本周": "week", "这周": "week", "周": "week", "week": "week",
    "本月": "month", "这月": "month", "这个月": "month", "month": "month",
    "学期": "term", "本学期": "term", "整学期": "term", "term": "term",
}


@register(
    "schedule_lite",
    "suiren0219",
    "课表 Lite：多来源导入、群友状态、请假调课、节假日与 WebUI 控制台",
    "v26.12.23",
)
class ScheduleLitePlugin(Star):
    """课表 Lite：多来源导入课表、群友在上什么课、时长榜、上课提醒。

    发送 /课表 帮助 查看完整指令。
    """

    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.config = config or {}
        self._llm_knowledge_prompt: str | None = None
        self._greeting_cache: dict[tuple[date, str, str], str] = {}
        self._greeting_locks: dict[str, asyncio.Lock] = {}
        self._store: TimetableStore | None = None
        self._lock = asyncio.Lock()
        self._http = None
        self._notify_task: asyncio.Task | None = None
        self._holiday_task: asyncio.Task | None = None
        self._holidays: dict[int, HolidayCalendar] = {}
        self._makeup_text: str | None = None
        self._makeup_values: dict[str, int] = {}
        self._events: list[dict] = []
        self._broadcast_state: dict[str, dict[str, str]] = {}
        self._broadcast_failures: dict[str, dict[str, tuple[str, int]]] = {}
        # 按用户缓存当天的课程快照和分钟级状态，多个群查询可直接复用
        self._day_cache: dict[tuple[int, str, int], list] = {}
        self._status_cache: dict[tuple[int, str, int, bool], dict] = {}
        self._entries_cache: dict[tuple, list[dict]] = {}
        # 按天分桶：换日即预构建当天快照；群成员与群 origin 走索引缓存
        self._group_index: dict[str, list[Timetable]] = {}
        self._origins_cache: dict[str, str] | None = None
        # 群活跃记录：group_id:user_id -> 最近发言时间戳；用于「在上」过滤长期潜水的群友
        self._activity: dict[str, float] = {}
        self._activity_dirty = False
        self._activity_task: asyncio.Task | None = None

    # ---------------------------------------------------------- 生命周期

    async def initialize(self):
        try:
            import aiohttp

            self._http = aiohttp.ClientSession()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{PLUGIN_NAME}] aiohttp 不可用，联网导入会被禁用: {e}")
        if self._scrub_privacy():
            await self._save()
            logger.info(f"[{PLUGIN_NAME}] 已按隐私配置清除历史课表中的教师/地点")
        self._load_events()
        self._load_broadcast_state()
        self._load_activity()
        self._activity_task = asyncio.create_task(self._activity_loop())
        self._load_holiday_cache(self._now().year)
        if self._cfg("holiday_enabled", True):
            self._holiday_task = asyncio.create_task(self._holiday_loop())
        self._register_web_apis()
        # 后台循环同时承担「上课提醒」和三个定时节目，不能只在提醒开关打开时才启动
        self._notify_task = asyncio.create_task(self._notify_loop())
        logger.info(f"[{PLUGIN_NAME}] 已加载，共 {len(self.store.all())} 份课表")

    # ---------------------------------------------------------- 会话生效范围

    def _session_mode(self) -> str:
        mode = str(self._cfg("session_scope_mode", "all") or "all").strip().lower()
        return mode if mode in ("all", "whitelist", "blacklist") else "all"

    def _session_ids(self) -> set[str]:
        """解析会话列表：每行一个群号/会话 ID，支持逗号、分号、空格分隔。"""
        text = str(self._cfg("session_scope_list", "") or "")
        ids: set[str] = set()
        for chunk in re.split(r"[\s,，;；]+", text):
            value = chunk.strip()
            if value:
                ids.add(value)
        return ids

    def _session_allowed(self, event_or_origin) -> bool:
        """判断当前会话是否允许使用插件；定时推送也走这里。"""
        mode = self._session_mode()
        if mode == "all":
            return True
        ids = self._session_ids()
        if not ids:
            # 名单为空时不做限制，避免配置到一半把所有人挡在外面
            return True
        if isinstance(event_or_origin, str):
            origin = event_or_origin
            group_id = ""
        else:
            origin = str(getattr(event_or_origin, "unified_msg_origin", "") or "")
            group_id = str(event_or_origin.get_group_id() or "")
        if group_id and group_id in ids:
            hit = True
        else:
            hit = any(
                token and (token == origin or token in origin)
                for token in ids
            )
        return hit if mode == "whitelist" else not hit

    def _origin_allowed(self, origin: str) -> bool:
        return self._session_allowed(origin)

    @staticmethod
    def _session_blocked_text() -> str:
        return (
            "这个会话没有启用课表 Lite。\n"
            "需要的话请在插件控制台的「设置 → 会话生效范围」里把本群加进白名单，"
            "或改成「全部会话」。"
        )

    async def terminate(self):
        for task_name in ("_notify_task", "_holiday_task", "_activity_task"):
            task = getattr(self, task_name)
            if task:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001
                    pass
                setattr(self, task_name, None)
        try:
            self._save_activity()
        except Exception:  # noqa: BLE001
            pass
        if self._http is not None:
            try:
                await self._http.close()
            except Exception:  # noqa: BLE001
                pass
            self._http = None

    # ---------------------------------------------------------- 配置 / 路径

    @property
    def store(self) -> TimetableStore:
        """延迟到初始化后再取数据目录，避免插件注册前 StarTools 还拿不到插件名。"""
        if self._store is None:
            self._store = TimetableStore(self._data_path())
        return self._store

    @staticmethod
    def _data_path() -> str:
        try:
            return str(StarTools.get_data_dir() / "timetables.json")
        except Exception:  # noqa: BLE001
            return os.path.join("data", "plugin_data", PLUGIN_NAME, "timetables.json")

    def _cfg(self, key: str, default=None):
        try:
            value = self.config.get(key, default)
        except Exception:  # noqa: BLE001
            value = getattr(self.config, key, default)
        return default if value is None else value

    @property
    def _tz(self) -> str:
        return str(self._cfg("timezone", "Asia/Shanghai") or "Asia/Shanghai")

    def _now(self) -> datetime:
        return datetime.now(get_tz(self._tz))

    def _fallback_sections(self):
        """内置默认作息；旧版配置里的作息仍兼容读取。"""
        value = self._cfg("default_section_times", "")
        if isinstance(value, str):
            sections = parse_section_text(value)
        else:
            sections = parse_section_times(value)
        return sections or default_sections()

    def _default_total_weeks(self) -> int:
        try:
            return max(1, min(int(self._cfg("default_total_weeks", 20)), 60))
        except (TypeError, ValueError):
            return 20

    def _font_path(self) -> str:
        return str(self._cfg("font_path", "") or "")

    def _fonts_dir(self) -> str:
        """数据目录 fonts/ 可选字体目录；存在时优先于系统字体。"""
        path = self._plugin_data_dir() / "fonts"
        return str(path) if path.is_dir() else ""

    def _image_font(self) -> str:
        value = str(self._cfg("image_font", "auto") or "auto").strip().lower()
        return value if value in ("auto", "sans", "serif", "wenkai") else "auto"

    def _festival_header(self, day: date, dismissal_key: str) -> tuple[str, str, str]:
        """返回插画标识、实际节名和副标。课名、昵称和备注均不参与选图。"""
        keys = occasions_on(day)
        holiday = self._break_on(day)
        if keys or holiday:
            key = keys[0] if keys else render_mod.festival_key_for_label(holiday) or "holiday"
            name = occasion_name(key, day) if keys else render_mod.FESTIVAL_NAMES.get(key, holiday)
            if not keys and key == "lunar_new_year" and "除夕" in holiday:
                name = "除夕"
            tags = [occasion_name(other, day) for other in keys[1:]]
            # 连休遇上节气、双节时，不能让其中一个节名消失。
            for other in render_mod.FESTIVAL_NAMES.values():
                if other in holiday and other != name and other not in tags:
                    tags.append(other)
            if not keys and not name.endswith(("假期", "假日", "假")):
                tags.append("假期")
            if dismissal_key and dismissal_key != key and dismissal_key not in keys:
                upcoming_name = render_mod.FESTIVAL_NAMES.get(dismissal_key, "假期")
                if upcoming_name not in tags:
                    tags.append(upcoming_name + "将至")
            return key, name, " · ".join(tags)

        # 节前两天可看插画。较早的放学结算只预告本次结算对应的节日。
        limit = _DISMISSAL_LOOKAHEAD_DAYS if dismissal_key else 2
        upcoming = upcoming_festival(day, limit=limit, key=dismissal_key)
        if upcoming:
            target, key = upcoming
            return key, occasion_name(key, target), f"节前 · {target:%m/%d} · 还有 {(target - day).days} 天"

        # 连休可能早于节日本身，缓存中的假期起点不能当成节日日期。
        upcoming_break = self._upcoming_break(day, limit=limit)
        if upcoming_break:
            start, holiday = upcoming_break
            key = self._break_key(start, holiday)
            name = render_mod.FESTIVAL_NAMES.get(key, holiday)
            if key == "lunar_new_year" and "除夕" in holiday:
                name = "除夕"
            return key, name, f"节前 · 假期 {start:%m/%d} 起"
        if dismissal_key:
            return dismissal_key, render_mod.FESTIVAL_NAMES.get(dismissal_key, "假期"), "节前"
        return "", "", ""

    def _image_style(self, day: date | None = None, *, dismissal_key: str = "") -> dict[str, str]:
        """按所查日期选图，独立于祝福、摘要和上课状态。"""
        theme = str(self._cfg("image_theme", "auto") or "auto").strip().lower()
        key = title = caption = ""
        if theme not in ("fresh", "classic"):
            key, title, caption = self._festival_header(day or self._now().date(), dismissal_key)
            theme = "festival" if key or theme == "festival" else "fresh"
        return {
            "theme": theme,
            "festival_key": key,
            "festival_title": title,
            "festival_caption": caption,
            "festival_art": self._cfg("festival_art", "illustration"),
            "font_family": self._image_font(),
            "fonts_dir": self._fonts_dir(),
        }

    def _image_theme(self, day: date | None = None) -> str:
        return self._image_style(day)["theme"]

    def _image_width(self) -> int:
        try:
            return max(720, min(int(self._cfg("image_width", 900)), 1200))
        except (TypeError, ValueError):
            return 900

    def _everyone_page_size(self) -> int:
        try:
            return max(3, min(int(self._cfg("everyone_page_size", 8)), 20))
        except (TypeError, ValueError):
            return 8

    def _plugin_data_dir(self) -> Path:
        return Path(self._data_path()).parent

    # ---------------------------------------------------------- QQ 头像

    def _avatar_enabled(self) -> bool:
        return bool(self._cfg("avatar_enabled", True))

    @staticmethod
    def _qq_number(owner_id: str) -> str:
        digits = re.sub(r"\D", "", str(owner_id or ""))
        return digits if 5 <= len(digits) <= 12 else ""

    def _avatar_url(self, owner_id: str) -> str:
        qq = self._qq_number(owner_id)
        if not qq or not self._avatar_enabled():
            return ""
        return f"https://q1.qlogo.cn/g?b=qq&nk={qq}&s=100"

    @staticmethod
    def _avatar_image_ok(path: Path) -> bool:
        try:
            from PIL import Image

            with Image.open(path) as image:
                image.load()
                return image.width >= 32 and image.height >= 32
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _avatar_sources(qq: str) -> list[str]:
        return [
            f"https://q1.qlogo.cn/g?b=qq&nk={qq}&s=640",
            f"https://thirdqq.qlogo.cn/g?b=qq&nk={qq}&s=640",
            f"https://q.qlogo.cn/headimg_dl?dst_uin={qq}&spec=640",
            f"https://q1.qlogo.cn/g?b=qq&nk={qq}&s=100",
            f"https://thirdqq.qlogo.cn/g?b=qq&nk={qq}&s=100",
        ]

    async def _avatar_paths(self, timetables) -> dict[str, str]:
        """下载并缓存 QQ 头像；失败时静默回退首字母，不阻塞状态查询。"""
        if not self._avatar_enabled():
            return {}
        wanted: dict[str, str] = {}
        for tt in timetables:
            qq = self._qq_number(getattr(tt, "owner_id", ""))
            if qq:
                wanted[str(tt.owner_id)] = qq
        if not wanted:
            return {}
        cache_dir = self._plugin_data_dir() / "cache" / "avatars"
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return {}
        now_ts = self._now().timestamp()
        paths: dict[str, str] = {}
        pending: list[tuple[str, str, Path]] = []
        for owner_id, qq in wanted.items():
            path = cache_dir / f"{qq}.png"
            try:
                stat = path.stat()
                if (
                    stat.st_size > 256
                    and now_ts - stat.st_mtime < 30 * 86400
                    and await asyncio.to_thread(self._avatar_image_ok, path)
                ):
                    paths[owner_id] = str(path)
                    continue
            except OSError:
                pass
            pending.append((owner_id, qq, path))
        if not pending or self._http is None:
            return paths
        try:
            import aiohttp
            from PIL import Image
        except Exception:  # noqa: BLE001
            return paths

        semaphore = asyncio.Semaphore(12)
        headers = {
            "user-agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
            ),
            "referer": "https://qzone.qq.com/",
        }

        async def normalize(data: bytes, path: Path) -> bool:
            def save() -> bool:
                from io import BytesIO

                try:
                    with Image.open(BytesIO(data)) as image:
                        image.load()
                        side = min(image.size)
                        if side < 32:
                            return False
                        left = (image.width - side) // 2
                        top = (image.height - side) // 2
                        square = image.convert("RGB").crop(
                            (left, top, left + side, top + side)
                        )
                        side = min(side, 320)
                        square = square.resize((side, side), Image.LANCZOS)
                        tmp = path.with_suffix(".tmp")
                        square.save(tmp, "PNG")
                        os.replace(tmp, path)
                    return True
                except Exception:  # noqa: BLE001
                    return False

            return await asyncio.to_thread(save)

        async def fetch(owner_id: str, qq: str, path: Path):
            tried: set[str] = set()
            async with semaphore:
                timeout = aiohttp.ClientTimeout(total=8)
                for round_no in range(2):
                    if round_no:
                        await asyncio.sleep(1.5)  # 失败后稍等再重试一轮
                    for url in self._avatar_sources(qq):
                        if round_no and url in tried:
                            continue
                        tried.add(url)
                        try:
                            async with self._http.get(
                                url, headers=headers, timeout=timeout
                            ) as resp:
                                if resp.status != 200:
                                    continue
                                data = await resp.read()
                            if len(data) < 512:
                                continue
                            if await normalize(data, path):
                                paths[owner_id] = str(path)
                                return
                        except Exception as e:  # noqa: BLE001
                            logger.debug(f"[{PLUGIN_NAME}] 获取头像 {qq} 失败: {e}")

        tasks = [asyncio.create_task(fetch(*item)) for item in pending]
        _, still_running = await asyncio.wait(tasks, timeout=12)
        for task in still_running:
            task.cancel()
        if still_running:
            await asyncio.gather(*still_running, return_exceptions=True)
        return paths

    async def _attach_avatars(self, entries: list[dict], timetables) -> list[dict]:
        # entries 可能来自 _entries_cache，必须复制后再写 avatar，避免污染缓存
        return [
            {
                **entry,
                "avatar": avatars.get(str(entry.get("owner_id") or ""), ""),
            }
            for avatars in [await self._avatar_paths(timetables)]
            for entry in entries
        ]

    # ---------------------------------------------------------- 节假日 / 定时节目

    def _events_path(self) -> Path:
        return self._plugin_data_dir() / "events.json"

    @staticmethod
    def _clean_events(raw) -> list[dict]:
        events = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:60]
            day = parse_date(item.get("date"))
            if not name or day is None:
                continue
            events.append({"name": name, "date": day.isoformat()})
        events.sort(key=lambda item: item["date"])
        return events[:100]

    def _load_events(self) -> None:
        try:
            payload = json.loads(self._events_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = []
        self._events = self._clean_events(payload)

    def _save_events(self) -> None:
        path = self._events_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._events, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(path)
        except OSError as exc:
            logger.warning(f"[{PLUGIN_NAME}] 重要日期写入失败: {exc}")

    def _holiday_cache_path(self, year: int) -> Path:
        return self._plugin_data_dir() / "holidays" / f"{year}.json"

    def _holiday_cache_hours(self) -> int:
        try:
            return max(1, min(int(self._cfg("holiday_cache_hours", 24)), 168))
        except (TypeError, ValueError):
            return 24

    def _load_holiday_cache(self, year: int) -> HolidayCalendar | None:
        calendar = HolidayCalendar.load(self._holiday_cache_path(year), year)
        if calendar.days:
            self._holidays[year] = calendar
            return calendar
        return None

    def _makeup_map(self) -> dict[str, int]:
        """全局补班映射，例如 `2026-10-10 周四`，个人设置优先。"""
        text = str(self._cfg("makeup_weekday_map", "") or "").strip()
        if text == self._makeup_text:
            return self._makeup_values
        today = self._now().date()
        values: dict[str, int] = {}
        for line in text.splitlines():
            parts = [p for p in re.split(r"[\s,，;；]+", line.strip()) if p]
            if len(parts) < 2:
                continue
            day = parse_date(parts[0]) or self._parse_cmd_date(parts[0], today)
            weekday = parse_day(parts[1])
            if day is not None and weekday is not None:
                values[day.isoformat()] = weekday
        self._makeup_text = text
        self._makeup_values = values
        return values

    def _calendar_for(self, day: date) -> HolidayCalendar | None:
        makeup = self._makeup_map()
        if self._cfg("holiday_enabled", True):
            calendar = self._holidays.get(day.year)
            if calendar is None:
                calendar = self._load_holiday_cache(day.year)
            if calendar and calendar.days:
                calendar.makeup_weekdays = makeup
                return calendar
        # 手动校历独立于假期缓存，不能据此把某天标成法定放假或补班。
        if makeup:
            return HolidayCalendar(day.year, makeup_weekdays=makeup)
        return None

    def _calendar_days(self, start: date, end: date):
        """逐日提供对应年份的日历；即使没有缓存，每年也只尝试读取一次。"""
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            if not offset or (day.month, day.day) == (1, 1):
                calendar = self._calendar_for(day)
            yield day, calendar

    async def _refresh_holidays(self, year: int, *, force: bool = False) -> None:
        if self._http is None:
            return
        cached = self._holidays.get(year) or self._load_holiday_cache(year)
        if not force and cached and not cached.stale(self._holiday_cache_hours()):
            return
        try:
            calendar = await fetch_calendar(
                self._http,
                year,
                api_url=str(self._cfg("holiday_api_url", "") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            # 未来年份的官方数据通常还没发布，降级为 info 避免整年刷警告
            log = logger.info if year > self._now().year else logger.warning
            log(f"[{PLUGIN_NAME}] {year} 年节假日更新失败: {exc}")
            return
        calendar.save(self._holiday_cache_path(year))
        self._holidays[year] = calendar
        self._day_cache.clear()
        self._status_cache.clear()
        self._entries_cache.clear()
        logger.info(
            f"[{PLUGIN_NAME}] 已更新 {year} 年节假日（来源 {calendar.source}，"
            f"{len(calendar.days)} 天）"
        )

    async def _holiday_loop(self) -> None:
        while True:
            try:
                now = self._now()
                years = {now.year}
                if now.month >= 10:
                    years.add(now.year + 1)
                for year in years:
                    await self._refresh_holidays(year)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{PLUGIN_NAME}] 节假日后台任务失败: {exc}")
            await asyncio.sleep(self._holiday_cache_hours() * 3600)

    def _broadcast_state_path(self) -> Path:
        return self._plugin_data_dir() / "broadcast_state.json"

    def _load_broadcast_state(self) -> None:
        try:
            payload = json.loads(self._broadcast_state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        if isinstance(payload, dict):
            state = payload.get("claims")
            failures = payload.get("failures")
            self._broadcast_state = {
                str(k): v
                for k, v in (state.items() if isinstance(state, dict) else payload.items())
                if isinstance(v, dict)
            }
            if isinstance(failures, dict):
                for kind, bucket in failures.items():
                    if not isinstance(bucket, dict):
                        continue
                    clean = {}
                    for gid, item in bucket.items():
                        if isinstance(item, (list, tuple)) and len(item) == 2:
                            clean[str(gid)] = (str(item[0]), int(item[1]))
                    if clean:
                        self._broadcast_failures[str(kind)] = clean

    def _save_broadcast_state(self) -> None:
        path = self._broadcast_state_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(
                    {
                        "claims": self._broadcast_state,
                        "failures": {
                            kind: {gid: list(item) for gid, item in bucket.items()}
                            for kind, bucket in self._broadcast_failures.items()
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            tmp.replace(path)
        except OSError as exc:
            logger.warning(f"[{PLUGIN_NAME}] 定时节目状态写入失败: {exc}")

    def _day_entries_cached(self, tt: Timetable, day: date, holiday):
        """同一用户的当天课程快照只算一次；写盘或节假日刷新时整体失效。"""
        key = (id(tt), day.isoformat(), id(holiday))
        cached = self._day_cache.get(key)
        if cached is not None:
            return cached
        entries = day_entries(tt, day, holiday)
        if len(self._day_cache) > 512:
            self._day_cache.clear()
        self._day_cache[key] = entries
        return entries

    @staticmethod
    def _local_now(tt: Timetable, now: datetime) -> datetime:
        tz = get_tz(tt.timezone)
        local = now if now.tzinfo is not None else now.replace(tzinfo=tz)
        return local.astimezone(tz)

    def _status_for(self, tt: Timetable, now: datetime) -> dict:
        """按用户 + 分钟缓存状态，多个群在同一分钟查询时直接复用。"""
        local = self._local_now(tt, now)
        day = local.date()
        holiday = self._calendar_for(day)
        show_teacher = self._store_teacher()
        key = (id(tt), local.strftime("%Y%m%d%H%M"), id(holiday), show_teacher)
        cached = self._status_cache.get(key)
        if cached is not None:
            return cached
        entries = self._day_entries_cached(tt, day, holiday)
        status = status_now(
            tt,
            local,
            show_teacher=show_teacher,
            holiday=holiday,
            entries=entries,
        )
        if len(self._status_cache) > 2048:
            self._status_cache.clear()
        self._status_cache[key] = status
        return status

    def _cached_entries(
        self,
        scope: str,
        timetables,
        now: datetime,
        *,
        hide_idle_over: int = 0,
    ) -> list[dict]:
        """先按用户复用状态，再统一排序和隐藏，避免每个群重复算整批人。"""
        signature = tuple(
            (id(tt), self._local_now(tt, now).strftime("%Y%m%d%H%M"))
            for tt in timetables
        )
        key = (signature, hide_idle_over)
        cached = self._entries_cache.get(key)
        if cached is not None:
            return cached
        statuses = [self._status_for(tt, now) for tt in timetables]
        entries = everyone_entries(
            timetables,
            now,
            holiday=self._calendar_for(now.date()),
            hide_idle_over=hide_idle_over,
            statuses=statuses,
        )
        if len(self._entries_cache) > 256:
            self._entries_cache.clear()
        self._entries_cache[key] = entries
        return entries

    def _claim_broadcast(self, kind: str, group_id: str, day: date) -> bool:
        bucket = self._broadcast_state.setdefault(kind, {})
        key = day.isoformat()
        if bucket.get(group_id) == key:
            return False
        bucket[group_id] = key
        self._save_broadcast_state()
        return True

    def _release_broadcast(self, kind: str, group_id: str) -> None:
        """发送失败时退回当天名额，下一轮检查还能重试。"""
        bucket = self._broadcast_state.get(kind)
        if bucket and bucket.pop(group_id, None) is not None:
            self._save_broadcast_state()

    def _note_broadcast_failure(self, kind: str, group_id: str, day: date) -> int:
        """记录当天发送失败次数；换天自动清零。返回累计失败次数。"""
        bucket = self._broadcast_failures.setdefault(kind, {})
        key = day.isoformat()
        value = bucket.get(group_id)
        count = value[1] + 1 if isinstance(value, tuple) and value[0] == key else 1
        bucket[group_id] = (key, count)
        self._save_broadcast_state()
        return count

    def _broadcast_failures_today(self, kind: str, group_id: str, day: date) -> int:
        bucket = self._broadcast_failures.get(kind, {})
        value = bucket.get(group_id)
        if isinstance(value, tuple) and value[0] == day.isoformat():
            return int(value[1])
        return 0

    async def _send_broadcast(
        self,
        kind: str,
        group_id: str,
        day: date,
        origin: str,
        chains: Sequence[MessageChain],
        log_label: str,
    ) -> tuple[bool, int]:
        """按顺序尝试发送（图片 → 文字兜底）。

        返回 (是否送达, 当天累计失败次数)。连续失败 3 次后由调用方保留名额、
        当天不再重试，避免整晚每分钟刷一次警告。
        """
        for chain in chains:
            if chain is None:
                continue
            try:
                await self.context.send_message(origin, chain)
                return True, self._broadcast_failures_today(kind, group_id, day)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{PLUGIN_NAME}] {log_label}发送失败 {group_id}: {exc}")
        failures = self._note_broadcast_failure(kind, group_id, day)
        if failures >= 3:
            logger.warning(
                f"[{PLUGIN_NAME}] {log_label}已连续 {failures} 次发送失败，"
                f"今天不再重试（{group_id}）"
            )
        return False, failures

    def _hide_idle_over(self) -> int:
        try:
            return max(0, min(int(self._cfg("everyone_hide_idle_over", 12)), 200))
        except (TypeError, ValueError):
            return 12

    def _max_file_bytes(self) -> int:
        try:
            return max(64, min(int(self._cfg("max_file_kb", 2048)), 16384)) * 1024
        except (TypeError, ValueError):
            return 2048 * 1024

    def _store_teacher(self) -> bool:
        # 用户要求：教师一律不保存、不显示
        return False

    def _store_location(self) -> bool:
        # 地点允许保存，供导出/后台查看；是否展示由 show_location 决定
        return True

    def _show_location(self) -> bool:
        return bool(self._cfg("show_location", False))

    def _scrub_privacy(self) -> bool:
        """教师一律清掉；地点按展示开关决定是否保留。"""
        keep_teacher = self._store_teacher()
        keep_location = self._store_location()
        if keep_teacher and keep_location:
            return False
        changed = False
        for tt in self.store.all().values():
            for course in tt.courses:
                if not keep_teacher and course.teacher:
                    course.teacher = ""
                    changed = True
                if not keep_location and course.location:
                    course.location = ""
                    changed = True
        return changed

    # ---------------------------------------------------------- 用户 / 群

    @staticmethod
    def _platform(event) -> str:
        try:
            return event.get_platform_id() or event.get_platform_name() or "unknown"
        except Exception:  # noqa: BLE001
            return event.get_platform_name() or "unknown"

    @staticmethod
    def _sender_id(event) -> str:
        uid = event.get_sender_id() or ""
        if not uid:
            # 个别适配器把 user_id 存成 int，get_sender_id() 会返回空字符串，
            # 此时不能退回 session_id（群里就是群号，会让全群共用一个存档）。
            sender = getattr(getattr(event, "message_obj", None), "sender", None)
            raw = getattr(sender, "user_id", "")
            if raw not in (None, ""):
                uid = str(raw)
        return uid or event.get_session_id()

    @staticmethod
    def _sender_name(event) -> str:
        name = event.get_sender_name() or ""
        if not name:
            sender = getattr(getattr(event, "message_obj", None), "sender", None)
            name = str(getattr(sender, "nickname", "") or "")
        return name

    @classmethod
    def _user_key(cls, event) -> str:
        return f"{cls._platform(event)}:{cls._sender_id(event)}"

    @classmethod
    def _target_key(cls, event, target_id: str) -> str:
        return f"{cls._platform(event)}:{target_id}"

    def _own_tt(self, event) -> Timetable | None:
        return self.store.get(self._user_key(event))

    def _touch(self, event, tt: Timetable) -> bool:
        changed = False
        name = self._sender_name(event)
        if name and name != tt.owner_name:
            tt.owner_name = name
            changed = True
        origin = str(getattr(event, "unified_msg_origin", "") or "")
        if tt.remember_group(event.get_group_id() or "", origin):
            changed = True
        return changed

    # ---------------------------------------------------------- 群活跃记录

    def _activity_file(self) -> Path:
        return self._plugin_data_dir() / "group_activity.json"

    def _load_activity(self) -> None:
        try:
            payload = json.loads(self._activity_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        raw = payload.get("seen") if isinstance(payload, dict) else None
        if not isinstance(raw, dict):
            raw = {}
        cutoff = time.time() - 90 * 86400
        self._activity = {
            str(key): float(value)
            for key, value in raw.items()
            if isinstance(value, (int, float)) and float(value) >= cutoff
        }

    def _save_activity(self) -> None:
        if not self._activity_dirty:
            return
        path = self._activity_file()
        cutoff = time.time() - 90 * 86400
        if len(self._activity) > 50000:
            newest = sorted(self._activity.items(), key=lambda item: item[1], reverse=True)
            self._activity = dict(newest[:50000])
        self._activity = {
            key: value for key, value in self._activity.items() if value >= cutoff
        }
        payload = {"version": 1, "seen": self._activity}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            tmp.replace(path)
            self._activity_dirty = False
        except OSError as exc:
            logger.debug(f"[{PLUGIN_NAME}] 群活跃记录写入失败: {exc}")

    async def _activity_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(120)
                if self._activity_dirty:
                    await asyncio.to_thread(self._save_activity)
        except asyncio.CancelledError:
            raise

    def _mark_group_activity(self, group_id: str, user_id: str) -> None:
        group_id = str(group_id or "").strip()
        user_id = str(user_id or "").strip()
        if not group_id or not user_id:
            return
        self._activity[f"{group_id}:{user_id}"] = time.time()
        self._activity_dirty = True

    def _everyone_active_days(self) -> int:
        try:
            days = int(self._cfg("everyone_active_days", 3))
        except (TypeError, ValueError):
            days = 3
        return max(0, min(days, 30))

    def _filter_active_members(self, timetables, group_id: str, now: datetime):
        """只保留最近 N 天在本群发过言的人；没有记录的成员先不隐藏，避免升级后列表突然空掉。"""
        days = self._everyone_active_days()
        if days <= 0 or not group_id:
            return list(timetables), 0
        cutoff = now.timestamp() - days * 86400
        kept = []
        hidden = 0
        for tt in timetables:
            seen = self._activity.get(f"{group_id}:{tt.owner_id}")
            if seen is not None and seen < cutoff:
                hidden += 1
                continue
            kept.append(tt)
        return kept, hidden

    async def _save(self) -> None:
        async with self._lock:
            self.store.save()
        self._day_cache.clear()
        self._status_cache.clear()
        self._entries_cache.clear()
        self._group_index.clear()
        self._origins_cache = None

    # ---------------------------------------------------------- LLM 内置知识

    def _knowledge_prompt(self) -> str:
        if self._llm_knowledge_prompt is None:
            self._llm_knowledge_prompt = ""
            try:
                self._llm_knowledge_prompt = build_knowledge_prompt(self._help_markdown("all"))
            except (OSError, UnicodeError) as exc:
                logger.warning(f"[{PLUGIN_NAME}] 内置知识库读取失败，跳过知识注入: {exc}")
        return self._llm_knowledge_prompt

    @staticmethod
    def _temporary_text_part(text: str):
        if TextPart is None:
            return None
        part = TextPart(text=text)
        for marker_name in ("mark_as_temp", "make_as_temp"):
            marker = getattr(part, marker_name, None)
            if callable(marker):
                marker()
                break
        return part

    @staticmethod
    def _has_knowledge_part(parts) -> bool:
        for part in parts:
            text = part.get("text", "") if isinstance(part, dict) else getattr(part, "text", "")
            if isinstance(text, str) and KNOWLEDGE_MARKER in text:
                return True
        return False

    @filter.on_llm_request()
    async def on_llm_request(self, event: AstrMessageEvent, request: ProviderRequest) -> None:
        if not self._cfg("llm_knowledge_enabled", True) or not self._session_allowed(event):
            return
        if not should_inject_knowledge(event.message_str or request.prompt or "", request.contexts):
            return
        parts = getattr(request, "extra_user_content_parts", None)
        if parts is None:
            parts = []
            try:
                request.extra_user_content_parts = parts
            except (AttributeError, TypeError):
                return
        if self._has_knowledge_part(parts):
            return
        knowledge = self._knowledge_prompt()
        if not knowledge:
            return
        part = self._temporary_text_part(knowledge)
        if part is not None:
            parts.append(part)

    def _llm_help_question(self, event) -> bool:
        return bool(
            self._cfg("llm_knowledge_enabled", True)
            and self._session_allowed(event)
            and is_help_question(event.message_str or "")
        )

    # ---------------------------------------------------------- 命令入口

    @filter.command("课表")
    async def cmd_schedule(self, event):
        if self._llm_help_question(event):
            return
        async for result in self._dispatch(event):
            yield result
        event.stop_event()  # 防止后续兜底 handler 再次执行

    @filter.command("课表导入")
    async def cmd_schedule_import(self, event):
        if self._llm_help_question(event):
            return
        async for result in self._dispatch(event):
            yield result
        event.stop_event()

    @filter.command("课表排行")
    async def cmd_schedule_rank(self, event):
        if self._llm_help_question(event):
            return
        async for result in self._dispatch(event):
            yield result
        event.stop_event()

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def cmd_glued(self, event):
        """兼容“课表明天”“课表导入https://…”“课表排行本周”这类无空格写法。"""
        if event.get_extra("parsed_params") is not None:
            return  # 正式命令已经处理
        if self._llm_help_question(event):
            return
        text = re.sub(r"\s+", " ", (event.message_str or "").strip().lstrip("/").strip())
        # 与 CommandFilter 相同的边界规则：命中本插件注册的指令时交给命令处理器
        if any(
            text == name or text.startswith(name + " ")
            for name in ("课表", "课表导入", "课表排行")
        ):
            return
        if not text.startswith("课表") or len(text) <= 2:
            return
        raw_rest = text[2:]
        if raw_rest[:1].isspace():
            return  # “课表 xxx” 由命令过滤器处理
        rest = raw_rest.strip()
        normalized = None
        for key in sorted(SUBCOMMANDS, key=len, reverse=True):
            if rest.startswith(key):
                normalized = key + " " + rest[len(key) :]
                break
        if normalized is None:
            if not (rest.startswith("@") or rest[:1].isdigit() or parse_query_date(rest) is not None):
                return  # 不像课表指令，放给 LLM
            normalized = rest
        event.stop_event()
        async for item in self._dispatch(event, rest_override=normalized):
            yield item

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def cmd_file_auto_import(self, event):
        """QQ 的文件只能单独成一条消息；裸文件消息自动走导入。

        私聊任意文件都会尝试导入；群聊只认课表类扩展名，避免误导入。
        """
        if event.get_extra("parsed_params") is not None:
            return  # 正式命令已经处理
        comps = self._messages(event)
        if not comps or any(c.__class__.__name__ == "Reply" for c in comps):
            return  # 引用消息由 /课表 导入 显式触发
        file_comps = [c for c in comps if c.__class__.__name__ == "File"]
        if not file_comps:
            return
        text = (event.message_str or "").strip()
        if text.startswith("/课表") or text.startswith("课表"):
            return  # 已由命令路径处理
        filename = str(getattr(file_comps[0], "name", "") or "").lower()
        if not self._looks_like_timetable_file(filename, group=bool(event.get_group_id())):
            return
        if not self._session_allowed(event):
            return  # 会话未启用时静默忽略，避免在无关群里响应文件
        event.stop_event()
        async for item in self._h_import(event, ""):
            yield item

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def cmd_track_group_activity(self, event):
        """静默记录群成员最近发言时间，供 /课表 在上 过滤长期潜水成员。"""
        group_id = event.get_group_id() or ""
        if group_id:
            self._mark_group_activity(group_id, self._sender_id(event))

    async def _dispatch(self, event, rest_override: str | None = None):
        rest = rest_override if rest_override is not None else self._rest(event)
        parts = re.split(r"\s+", rest.strip(), maxsplit=1)
        first = parts[0] if parts else ""
        tail = parts[1] if len(parts) > 1 else ""
        sub = SUBCOMMANDS.get(first.lower()) if first else None

        # 会话生效范围：白名单外/黑名单内直接静默，不回应也不写入数据
        if not self._session_allowed(event):
            if sub == "help" or not sub:
                yield event.plain_result(self._session_blocked_text())
            event.stop_event()
            return

        # 无参操作不能忽略多余文字。即使关闭知识库也不把咨询当成修改。
        if sub in ("delete", "abandon") and tail.strip():
            action = "删除" if sub == "delete" else "翘课"
            yield event.plain_result(f"未修改课表。/课表 {action} 不接受附加文字，发送 /课表 帮助 查看用法。")
            return
        if sub in (
            "leave", "leave_cancel", "holiday", "term", "adjust", "makeup", "sections", "note"
        ) and is_help_question(event.message_str or ""):
            yield event.plain_result("未修改课表。发送 /课表 帮助 查看操作示例。")
            return

        if sub == "help":
            async for item in self._h_help(event, tail.strip()):
                yield item
            return
        if sub == "holiday":
            async for item in self._h_holiday(event, tail.strip()):
                yield item
            return
        if sub == "import":
            async for item in self._h_import(event, tail.strip()):
                yield item
            return
        if sub == "delete":
            async for item in self._h_delete(event):
                yield item
            return
        if sub == "notify":
            async for item in self._h_notify(event, tail.strip()):
                yield item
            return
        if sub == "note":
            async for item in self._h_note(event, tail.strip()):
                yield item
            return
        if sub == "rank":
            async for item in self._h_rank(event, tail.strip()):
                yield item
            return
        if sub == "abandon":
            async for item in self._h_abandon(event):
                yield item
            return
        if sub == "sections":
            async for item in self._h_sections(event, tail.strip()):
                yield item
            return
        if sub == "everyone":
            async for item in self._h_everyone(event):
                yield item
            return
        if sub == "export":
            async for item in self._h_export(event):
                yield item
            return
        if sub == "term":
            async for item in self._h_term(event, tail.strip()):
                yield item
            return
        if sub == "leave":
            async for item in self._h_leave(event, tail.strip()):
                yield item
            return
        if sub == "leave_cancel":
            async for item in self._h_leave_cancel(event, tail.strip()):
                yield item
            return
        if sub == "adjust":
            async for item in self._h_adjust(event, tail.strip()):
                yield item
            return
        if sub == "makeup":
            async for item in self._h_makeup(event, tail.strip()):
                yield item
            return
        if sub == "countdown":
            async for item in self._h_countdown(event):
                yield item
            return

        async for item in self._h_query(event, rest):
            yield item

    @staticmethod
    def _rest(event) -> str:
        text = (event.message_str or "").strip()
        if text.startswith("/"):
            text = text[1:].strip()
        if text.startswith("课表"):
            text = text[2:].strip()
        return text

    # ---------------------------------------------------------- 查询课表

    async def _card_wish(self, event, day: date, style: dict[str, str], local: str) -> str:
        """只提交内置节名与节前标记。同一提供商当天复用同一句，超时保留本地祝福。"""
        name = style["festival_title"]
        if style["festival_key"] not in render_mod.FESTIVAL_NAMES:
            return local

        async def generate():
            provider = await self.context.get_current_chat_provider_id(umo=event.unified_msg_origin)
            if not provider:
                return local
            key = (day, provider, name)
            async with self._greeting_locks.setdefault(provider, asyncio.Lock()):
                if key not in self._greeting_cache:
                    prompt = greeting_prompt(name, style["festival_caption"].startswith("节前"))
                    result = await self.context.llm_generate(chat_provider_id=provider, prompt=prompt)
                    wish = validated_wish(getattr(result, "completion_text", ""))
                    if len(self._greeting_cache) >= 64:
                        self._greeting_cache.pop(next(iter(self._greeting_cache)))
                    self._greeting_cache[key] = wish
                return with_generated_wish(local, self._greeting_cache[key])

        try:
            return await asyncio.wait_for(generate(), timeout=3)
        except Exception as exc:  # 模型或宿主不可用也要照常出课表，日志不写模型内容。
            logger.debug(f"[{PLUGIN_NAME}] 节日祝福使用本地文案（{type(exc).__name__}）")
            return local

    async def _h_query(self, event, rest: str):
        tokens = [t for t in re.split(r"\s+", rest.strip()) if t]
        at_id = self._at_target(event)
        numeric_id = ""
        date_tokens = []
        for token in tokens:
            if token.startswith("@"):
                continue
            is_compact_date = (
                len(token) == 8 and token.isdigit() and token[:2] in ("19", "20")
            )
            if token.isdigit() and len(token) >= 5 and not is_compact_date:
                numeric_id = token
                continue
            date_tokens.append(token)

        target_id = at_id or numeric_id
        self_id = str(event.get_self_id() or "")
        if target_id and target_id == self_id:
            target_id = ""

        group_id = event.get_group_id() or ""
        if target_id:
            # 没有绑定课表的人不能查看别人的课表，先引导完成绑定
            if not self._own_tt(event):
                yield event.plain_result(ONBOARDING_TEXT)
                return
            if not self._cfg("allow_group_query", True):
                yield event.plain_result("本插件已关闭查询他人课表。")
                return
            tt = self.store.get(self._target_key(event, target_id))
            if not tt:
                yield event.plain_result("对方还没有导入课表哦。")
                return
            if (
                group_id
                and not self._cfg("allow_cross_group", False)
                and group_id not in tt.groups
            ):
                yield event.plain_result("对方还没有在本群使用过课表，为保护隐私不能跨群查询。")
                return
            label = tt.owner_name or str(target_id)
        else:
            tt = self._own_tt(event)
            if not tt:
                yield event.plain_result(ONBOARDING_TEXT)
                return
            label = ""
            if self._touch(event, tt):
                await self._save()

        date_text = " ".join(date_tokens).strip()
        now = self._now()
        today = now.date()
        target_date = parse_query_date(date_text, today) if date_text else today
        if target_date is None:
            yield event.plain_result(
                "日期没看懂。可以用：今天、明天、周一、下周三、9/1、2026-09-01"
            )
            return

        now_min = now.hour * 60 + now.minute if target_date == today else None
        hint = ""
        dismissal_key = ""
        holiday_notes = []
        if not label and now_min is not None:
            items = day_entries(tt, today, self._calendar_for(today))
            last_end = max((minutes_of(item.end) or 0 for item in items), default=0)
            if now_min >= last_end:
                hint = self._tomorrow_hint(tt, today)
                # 顺便提一嘴重要日期倒数（四六级等），最多两条
                event_lines = self._upcoming_event_lines(today, within_days=60)
                if event_lines:
                    hint = "\n".join([hint, *event_lines[:2]])
            dismissal_key = self._dismissal_key(tt, today, now_min, items)
        style = self._image_style(target_date, dismissal_key=dismissal_key)
        mode = self._cfg("festival_greeting", "local")
        card_wish = ""
        if dismissal_key and self._cfg("query_holiday_greeting", False):
            # 已选择放学寄语时沿用原来的图内 / 随图发送方式，每次只出现一句祝福。
            message = DISMISSAL_GREETINGS.get(dismissal_key, "假期将至，愿你一路平安，好好休息。")
            if mode == "llm" and style["festival_key"] == dismissal_key:
                message = await self._card_wish(event, today, style, message)
            holiday_notes.append(message)
            if now_min < last_end and not self._cfg("query_holiday_reminder", False):
                hint = self._tomorrow_hint(tt, today, holiday_only=True)
        elif not label and style["festival_key"] and mode != "off" and self._cfg("query_image", True):
            card_wish = card_greeting(
                style["festival_key"], style["festival_title"], style["festival_caption"].startswith("节前"),
            )
            if mode == "llm" and target_date == today:
                card_wish = await self._card_wish(event, today, style, card_wish)
            style["festival_greeting"] = card_wish
        if not label and 0 <= (target_date - today).days <= 2:
            holiday_notes.extend(self._preholiday_notes(tt, today))
        holiday_text = "\n".join(holiday_notes)
        image_note = hint
        if holiday_text and self._cfg("query_holiday_image", False):
            image_note = "\n".join(part for part in (holiday_text, hint) if part)
        # 优先发图片卡片（长课表容易刷屏），关掉开关或生成失败时退回文字
        paths = self._render_day_card(
            tt, target_date, label=label, now_min=now_min, next_note=image_note,
            today=today, dismissal_key=dismissal_key, style=style,
        )
        if paths and await self._send_image_pages(event, paths, title="课表"):
            if holiday_text and not self._cfg("query_holiday_image", False):
                yield event.plain_result(holiday_text)
            return
        text = format_day(
            tt,
            target_date,
            label=label,
            show_teacher=self._store_teacher(),
            show_location=self._show_location(),
            today=today,
            holiday=self._calendar_for(target_date),
            now_min=now_min,
        )
        if card_wish:
            text += "\n\n" + card_wish
        if hint:
            text += "\n\n🌅 " + hint
        if holiday_text:
            text += "\n\n" + holiday_text
        if tt.term_guessed and not label:
            text += (
                "\n\n📅 这份课表的开学日期是按导入当天推算的。"
                "如果周次对不上，发送 /课表 学期 2026-09-07 修正第 1 周周一。"
            )
        yield event.plain_result(text)

    @staticmethod
    def _looks_like_timetable_file(filename: str, *, group: bool = False) -> bool:
        """先按后缀、再按文件名判断是不是课表相关文件。

        - .ics / .wakeup_schedule 本身就是课表格式，直接放行
        - .json / .csv / .txt 太通用，必须文件名带课表关键词才放行
        - 群里更严：无关键词的通用后缀一律不碰
        """
        name = str(filename or "").strip().lower()
        if not name:
            return False
        if not name.endswith(TIMETABLE_FILE_EXTS):
            return False
        if name.endswith((".ics", ".wakeup_schedule")):
            return True
        if any(word in name for word in TIMETABLE_NAME_KEYWORDS):
            return True
        # 群里要求更严格；私聊允许常见的「星期/周次」类导出名兜底
        if group:
            return False
        return any(word in name for word in ("周课表", "课", "表", "term", "week"))

    @staticmethod
    def _messages(event):
        try:
            return event.get_messages() or []
        except Exception:  # noqa: BLE001
            return getattr(getattr(event, "message_obj", None), "message", []) or []

    def _at_target(self, event) -> str:
        self_id = str(event.get_self_id() or "")
        for comp in self._messages(event):
            if comp.__class__.__name__ == "At":
                qq = str(getattr(comp, "qq", "") or "")
                if qq and qq != "all" and qq != self_id:
                    return qq
        return ""

    def _query_half(self, target_date: date) -> int | None:
        """查询“今天”时按半天收窄；查其他日期返回 None，显示全天。"""
        now = self._now()
        if target_date != now.date():
            return None
        return now.hour * 60 + now.minute

    # ---------------------------------------------------------- 群友在上什么课

    async def _h_everyone(self, event):
        tt = self._own_tt(event)
        group_id = event.get_group_id() or ""
        now = self._now()
        if not tt:
            # 未绑定用户不能查看别人的上课状态，先引导绑定
            yield event.plain_result(ONBOARDING_TEXT)
            return
        if not group_id:
            entries = self._cached_entries(f"u:{tt.owner_id}", [tt], now)
            entries = await self._attach_avatars(entries, [tt])
            if self._image_enabled("everyone_image"):
                pages = self._render_everyone(
                    entries,
                    title="你现在的课程",
                    subtitle=f"{now:%Y/%m/%d} {weekday_cn(now.date())} · {now:%H:%M}",
                )
                if pages and await self._send_image_pages(event, pages, title="课表 Lite"):
                    return
            status = status_now(
                tt,
                now,
                show_teacher=self._store_teacher(),
                holiday=self._calendar_for(now.date()),
            )
            emoji = STATUS_EMOJI.get(status["type"], "")
            label = STATUS_LABEL.get(status["type"], "")
            text = f"{emoji} 你 · {label}"
            if status["main"]:
                text += f"\n　{status['main']}"
            if status["sub"]:
                text += f"\n　{status['sub']}"
            yield event.plain_result(text)
            return

        if tt and self._touch(event, tt):
            await self._save()
        visible = self._group_timetables(group_id)
        # 自己刚在本群用过指令，即使没记录过群号也要算进来
        if tt and tt not in visible:
            visible.append(tt)
        self._mark_group_activity(group_id, self._sender_id(event))
        visible, inactive_hidden = self._filter_active_members(visible, group_id, now)
        if tt and tt not in visible:
            visible.append(tt)
        if not visible:
            if inactive_hidden:
                days = self._everyone_active_days()
                yield event.plain_result(
                    f"本群最近 {days} 天没有活跃的课表成员，已隐藏 {inactive_hidden} 人。\n"
                    "可在插件控制台把「群友活跃天数」设为 0 关闭过滤。"
                )
            else:
                yield event.plain_result(
                    "本群还没有人绑定课表。\n"
                    "把 .ics 文件、分享口令或链接直接发给机器人即可加入；"
                    "发送 /课表 帮助 导入 查看图文教程。"
                )
            return

        entries = self._cached_entries(
            f"g:{group_id}", visible, now, hide_idle_over=self._hide_idle_over()
        )
        entries = await self._attach_avatars(entries, visible)
        hidden = max(len(visible) - len(entries), 0)
        hide_notes = []
        if inactive_hidden:
            hide_notes.append(f"{inactive_hidden} 位 {self._everyone_active_days()} 天未发言")
        if hidden:
            hide_notes.append(f"{hidden} 位无课同学")
        footer_note = ""
        if hide_notes:
            footer_note = f"已隐藏 {' · '.join(hide_notes)} · 发送 /课表 查看自己的课表"
        if self._image_enabled("everyone_image"):
            pages = self._render_everyone(
                entries,
                title="群友在上什么课？",
                subtitle=(
                    f"{now:%Y/%m/%d} {weekday_cn(now.date())} · "
                    f"{now:%H:%M} · 共 {len(entries)} 人"
                ),
                footer_note=footer_note,
            )
            if pages and await self._send_image_pages(event, pages, title="群友在上什么课"):
                return
        report = everyone_report(
            visible,
            now,
            show_teacher=self._store_teacher(),
            holiday=self._calendar_for(now.date()),
            hide_idle_over=self._hide_idle_over(),
        )
        if hide_notes:
            report += f"\n\n已隐藏 {' · '.join(hide_notes)}"
        yield event.plain_result(report)

    # ---------------------------------------------------------- 排行

    async def _h_rank(self, event, args: str):
        group_id = event.get_group_id() or ""
        if not group_id:
            yield event.plain_result("排行要在群里用哦。")
            return
        tt = self._own_tt(event)
        if not tt:
            # 未绑定用户不能看别人的排行，先引导绑定
            yield event.plain_result(ONBOARDING_TEXT)
            return
        if self._touch(event, tt):
            await self._save()

        mode = "week"
        full = False
        reverse = False
        for token in re.split(r"\s+", args.strip()):
            if not token:
                continue
            if token in ("全部", "all", "所有人"):
                full = True
            elif token in ("倒数", "倒序", "反序", "最少", "reverse", "asc", "bottom"):
                reverse = True
            elif token in ("正序", "降序", "最多", "top", "desc"):
                reverse = False
            elif token in RANK_MODES:
                mode = RANK_MODES[token]

        visible = self._group_timetables(group_id)
        if tt and tt not in visible:
            visible.append(tt)
        # 3 天不发言同样剔除出排行：只过滤视图，数据本身不动；
        # 再次发言即可恢复。当前发指令的人始终保留。
        visible, inactive_hidden = self._filter_active_members(visible, group_id, self._now())
        if tt and tt not in visible:
            visible.append(tt)
            inactive_hidden = max(inactive_hidden - 1, 0)
        if not visible:
            yield event.plain_result("本群还没有人导入课表哦。")
            return
        now = self._now()
        mode_label = RANK_MODE_LABEL.get(mode, "本周")
        title = f"本群{mode_label}课程时长榜" + ("（倒数）" if reverse else "")
        highlight = tt.owner_id if tt else ""
        data = rank_rows(
            visible,
            mode,
            now,
            full=full,
            holiday=self._calendar_for(now.date()),
            highlight_owner=highlight,
            reverse=reverse,
            # 图片用双列网格，一页 28 人；显式要“全部”时不动上限
            limit=None if full else 28,
        )
        if not data["rows"]:
            yield event.plain_result(f"{mode_label}大家都没有课哦…")
            return
        # 优先发图片卡片，避免几十行文字刷屏；生成失败或关闭图片时退回文本
        subtitle_parts = [f"{now:%m/%d}", f"共 {data['total']} 人"]
        if data["hidden"]:
            subtitle_parts.append(f"显示前 {len(data['rows'])} 名")
        mine = data["mine"]
        shown_ids = {row["timetable"].owner_id for row in data["rows"]}
        mine_in_rows = bool(mine and mine["timetable"].owner_id in shown_ids)
        if mine and not mine_in_rows and len(data["rows"]) >= 28:
            # 给「你」行腾一个位置，保证不论名次在哪都还是单张图
            data = {**data, "rows": data["rows"][:27], "hidden": data["hidden"] + 1}
        targets = [row["timetable"] for row in data["rows"]]
        if mine and not mine_in_rows:
            targets.append(mine["timetable"])
        avatars = await self._avatar_paths(targets)
        card_rows = []
        for row in data["rows"]:
            owner = row["timetable"].owner_name or row["timetable"].owner_id
            is_mine = bool(mine and row["timetable"].owner_id == mine["timetable"].owner_id)
            if is_mine:
                owner += "（你）"
            card_rows.append(
                {
                    "name": owner,
                    "label": f"#{row['rank']}",
                    "main": f"{row['shown']} 小时",
                    "sub": "",
                    "avatar": avatars.get(row["timetable"].owner_id, ""),
                    "mine": is_mine,
                }
            )
        # 自己的名次单独成行：不在展示页里也要追加一行，别让人翻不到
        if mine and not mine_in_rows:
            mine_tt = mine["timetable"]
            rank_label = f"倒数第 {mine['rank']} 名" if reverse else f"第 {mine['rank']} 名"
            card_rows.append(
                {
                    "name": f"你 · {mine_tt.owner_name or mine_tt.owner_id}",
                    "label": f"#{mine['rank']}",
                    "main": f"{mine['shown']} 小时",
                    "sub": rank_label,
                    "avatar": avatars.get(mine_tt.owner_id, ""),
                    "mine": True,
                }
            )
        paths = self._render_rank_card(title, " · ".join(subtitle_parts), card_rows)
        if paths and await self._send_image_pages(event, paths, title=title):
            return
        yield event.plain_result(
            format_rank(
                visible,
                mode,
                now,
                full=full,
                title=title,
                holiday=self._calendar_for(now.date()),
                highlight_owner=highlight,
                reverse=reverse,
            )
        )

    # ---------------------------------------------------------- 导入

    def _guess_raw_ext(self, raw: str) -> str:
        head = (raw or "").lstrip()[:200].upper()
        if "BEGIN:VCALENDAR" in head:
            return ".ics"
        if head.startswith("{") or head.startswith("["):
            return ".json"
        lines = head.splitlines()
        if lines and lines[0].count(",") >= 2:
            return ".csv"
        return ".txt"

    def _archive_raw_import(self, key: str, raw: str) -> str:
        """把导入的原始内容完整存档成文件，路径记到课表上。"""
        raw = (raw or "").strip()
        if not raw:
            return ""
        safe_key = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", key).strip("_") or "user"
        directory = self._plugin_data_dir() / "imports" / safe_key
        try:
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / f"{self._now():%Y%m%d-%H%M%S}{self._guess_raw_ext(raw)}"
            path.write_text(raw, encoding="utf-8")
            files = sorted(directory.glob("*"))
            for old in files[:-20]:
                old.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning(f"[{PLUGIN_NAME}] 原始导入文件存档失败: {exc}")
            return ""
        return path.relative_to(self._plugin_data_dir()).as_posix()

    async def _import_for_user(
        self,
        raw: str,
        *,
        owner_id: str,
        owner_name: str = "",
        key: str = "",
        platform: str = "aiocqhttp",
        group_id: str = "",
        origin: str = "",
    ):
        """聊天和 WebUI 共用的导入入口：解析 → 覆盖旧表 → 落盘。"""
        result = await detect.import_any(
            raw,
            fetch=self._fetch,
            api_fetch=self._fetch_api,
            nexio_share_url=str(self._cfg("nexio_share_url", "") or ""),
            session=self._http,
            fallback_sections=self._fallback_sections(),
            default_total_weeks=self._default_total_weeks(),
            store_teacher=self._store_teacher(),
            store_location=self._store_location(),
            tz=self._tz,
            allow_network=bool(self._cfg("allow_network", True)) and self._http is not None,
        )
        key = (key or f"{platform or 'aiocqhttp'}:{owner_id}").strip()
        old = self.store.get(key)
        tt = Timetable(
            owner_id=owner_id,
            owner_name=owner_name or (old.owner_name if old else ""),
            name=result.name,
            term_start=result.term_start.isoformat(),
            total_weeks=result.total_weeks,
            timezone=self._tz,
            source=result.source,
            imported_at=self._now().isoformat(timespec="seconds"),
            sections=result.sections,
            courses=result.courses,
            term_guessed=bool(result.meta.get("term_start_guessed")),
        )
        removed_notes: list[str] = []
        if old:
            # 再次导入 = 用新课表直接替换旧记录：课程、备注、请假、调课、补班、
            # 翘课状态全部以新导入为准；只保留群绑定和提醒订阅，避免用户还要重新进群/设置提醒。
            tt.notify_minutes = old.notify_minutes
            tt.notify_enabled = old.notify_enabled
            tt.notify_origin = old.notify_origin
            tt.groups = list(old.groups)
            tt.group_origins = dict(old.group_origins)
            result.meta["replaced_existing"] = True
        # 新课表自带请假/调课/补班时一并带上（通用 JSON 换设备迁移）；
        # 老课表的这些记录不再合并进来。
        if result.leaves:
            tt.leaves = list(result.leaves)
        if result.adjustments:
            tt.adjustments = list(result.adjustments)
        if result.makeup_days:
            tt.makeup_days = dict(result.makeup_days)
        if group_id:
            tt.remember_group(group_id, origin)
        raw_source = self._archive_raw_import(key, raw)
        if raw_source:
            tt.raw_source = raw_source
        self.store.put(key, tt)
        await self._save()
        return key, tt, result, removed_notes

    async def _h_import(self, event, payload: str):
        try:
            file_text = await self._attachment_text(event)
        except ImportFailure as e:
            yield event.plain_result(f"❌ 导入失败：{e}")
            return
        raw = file_text or payload
        if not raw:
            try:
                raw = await self._quoted_import_text(event)
            except ImportFailure as e:
                yield event.plain_result(f"❌ 导入失败：{e}")
                return
        if not raw:
            yield event.plain_result(
                "把课表链接、口令、JSON 文本或文件发给我即可；"
                "也可以引用一条包含文件 / 链接 / 口令的消息后发送本命令。\n" + detect.HELP
            )
            return

        try:
            _key, tt, result, removed_notes = await self._import_for_user(
                raw,
                owner_id=self._sender_id(event),
                owner_name=self._sender_name(event),
                key=self._user_key(event),
                group_id=event.get_group_id() or "",
                origin=str(getattr(event, "unified_msg_origin", "") or ""),
            )
        except ImportFailure as e:
            yield event.plain_result(f"❌ 导入失败：{e}")
            return
        except Exception as e:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 导入异常")
            yield event.plain_result(f"❌ 导入失败：{e}")
            return

        distinct = len({c.name for c in tt.courses})
        lines = [
            f"✅ 已导入课表「{tt.name}」",
            f"来源：{result.source}",
            f"学期：{result.term_start:%Y/%m/%d} 起 · 共 {tt.total_weeks} 周",
            f"数据：{distinct} 门课 / {len(tt.courses)} 条安排",
        ]
        if result.merged:
            lines[-1] += f"（自动合并 {result.merged} 条重复）"
        if result.dropped:
            lines[-1] += f"（忽略 {result.dropped} 条异常）"
        if result.meta.get("replaced_existing"):
            lines.append("♻️ 已替换你之前的课表；旧的备注、请假、调课和翘课记录已清空。")
        if tt.sections:
            lines.append(f"作息：{len(tt.sections)} 节")
        for warning in result.warnings[:4]:
            lines.append(f"⚠️ {warning}")
        if len(result.warnings) > 4:
            lines.append(f"⚠️ 另有 {len(result.warnings) - 4} 条提示未显示")
        if removed_notes:
            lines.append(f"ℹ️ 以下课程已不在新表中，备注已清除：{'、'.join(removed_notes[:5])}")
        if result.meta.get("term_start_guessed"):
            lines.append("")
            lines.append("📅 这份课表没有写开学日期，暂时按本周为第 1 周计算。")
            lines.append("请选择第 1 周周一，例如：")
            lines.append("/课表 学期 2026-09-07")
            lines.append("也可以直接发送日期，如 /课表 学期 9/7。")
        lines.append("发送 /课表 查看今天的课表。")
        yield event.plain_result("\n".join(lines))

    async def _file_component_text(self, comp) -> str:
        """把 File 组件读成文本；本消息附件和引用消息共用。"""
        limit = self._max_file_bytes()
        filename = str(getattr(comp, "name", "") or "").lower()
        if filename.endswith((".xlsx", ".xls")):
            raise ImportFailure("暂不支持 Excel，请在表格软件里另存为 CSV 后再发")
        # 不是课表相关的文件名，直接不读：不下载、不解码、不尝试解析
        if not self._looks_like_timetable_file(filename):
            raise ImportFailure("文件名不像课表文件，请把导出的 .ics / 课表.json 等发给机器人")
        try:
            path = str(await asyncio.to_thread(lambda: comp.file) or "")
        except Exception as e:  # noqa: BLE001
            raise ImportFailure(f"读取附件失败：{e}") from e
        url = str(getattr(comp, "url", "") or "")
        if not path and url.startswith(("http://", "https://")):
            return url
        if path.startswith(("http://", "https://")):
            return path
        if not path or not os.path.exists(path):
            raise ImportFailure("附件没有成功下载")
        size = os.path.getsize(path)
        if size > limit:
            raise ImportFailure(f"附件太大（{size / 1024:.0f} KB），上限是 {limit // 1024} KB")
        data = Path(path).read_bytes()
        text = self._decode_bytes(data)
        if text is None:
            raise ImportFailure("附件编码无法识别：Excel 请另存为 CSV，文本请另存为 UTF-8 后重试")
        return text

    async def _attachment_text(self, event) -> str:
        """只读「看起来像课表」的附件；不合格的直接跳过。

        显式 /课表 导入 <口令> 带了个无关附件时，仍要走粘贴的口令，
        所以这里吞掉文件名不合格的 ImportFailure，而不是让整个导入失败。
        """
        for comp in self._messages(event):
            if comp.__class__.__name__ != "File":
                continue
            filename = str(getattr(comp, "name", "") or "").lower()
            if not self._looks_like_timetable_file(filename):
                continue
            return await self._file_component_text(comp)
        return ""

    async def _chain_import_text(self, chain) -> str:
        """从被引用消息的组件链里取课表内容（文本/文件）。"""
        parts = []
        for comp in chain or []:
            name = comp.__class__.__name__ if not isinstance(comp, dict) else ""
            if name == "Plain":
                text = getattr(comp, "message_str", None) or getattr(comp, "text", "") or ""
                parts.append(str(text))
            elif name == "File":
                parts.append(await self._file_component_text(comp))
        return "\n".join(p for p in parts if p.strip())

    async def _platform_quoted_text(self, event, reply_comp) -> str:
        """回复链为空时，用平台 get_msg 接口取被引用消息的内容。"""
        msg_id = str(getattr(reply_comp, "id", "") or "").strip()
        if not msg_id.lstrip("-").isdigit():
            return ""
        bot = getattr(event, "bot", None)
        call_api = getattr(bot, "call_api", None)
        get_msg = getattr(bot, "get_msg", None)
        try:
            if callable(call_api):
                data = await call_api("get_msg", message_id=int(msg_id))
            elif callable(get_msg):
                data = await get_msg(message_id=int(msg_id))
            else:
                return ""
        except Exception:  # noqa: BLE001
            return ""
        segments = data.get("message") if isinstance(data, dict) else None
        if isinstance(segments, str):
            match = re.search(r"\[CQ:file,([^\]]*)\]", segments)
            if not match:
                return re.sub(r"\[CQ:[^\]]+\]", "", segments).strip()
            attrs = dict(
                item.split("=", 1) for item in match.group(1).split(",") if "=" in item
            )
            segments = [{"type": "file", "data": {k: v.lstrip("&amp;") for k, v in attrs.items()}}]
        parts = []
        for seg in segments or []:
            if not isinstance(seg, dict):
                continue
            seg_type = seg.get("type")
            seg_data = seg.get("data") or {}
            if seg_type == "text":
                parts.append(str(seg_data.get("text") or ""))
            elif seg_type == "file":
                limit = self._max_file_bytes()
                filename = str(seg_data.get("name") or seg_data.get("file") or "").lower()
                if filename.endswith((".xlsx", ".xls")):
                    raise ImportFailure("暂不支持 Excel，请在表格软件里另存为 CSV 后再发")
                url = str(seg_data.get("url") or "")
                path = str(seg_data.get("path") or seg_data.get("file") or "")
                if url.startswith(("http://", "https://")):
                    parts.append(url)
                elif path and os.path.exists(path):
                    if os.path.getsize(path) > limit:
                        raise ImportFailure(f"引用的文件太大，上限是 {limit // 1024} KB")
                    text = self._decode_bytes(Path(path).read_bytes())
                    if text is None:
                        raise ImportFailure("引用的文件编码无法识别")
                    parts.append(text)
                else:
                    raise ImportFailure(
                        "引用消息里的文件拿不到下载地址，请把文件单独发给机器人后重新引用，或直接粘贴文件内容"
                    )
        return "\n".join(p for p in parts if p.strip())

    async def _quoted_import_text(self, event) -> str:
        """引用消息导入：chain → 平台接口 → Reply 自带摘要，三级回退。"""
        for comp in self._messages(event):
            if comp.__class__.__name__ != "Reply":
                continue
            chain = getattr(comp, "chain", None) or []
            if chain:
                text = await self._chain_import_text(chain)
                if text.strip():
                    return text
            try:
                text = await self._platform_quoted_text(event, comp)
            except ImportFailure:
                raise
            if text.strip():
                return text
            text = str(getattr(comp, "message_str", "") or "")
            if text.strip():
                return text
        return ""

    def _trusted_hosts(self) -> set[str]:
        """管理员显式配置的服务地址：只放行这些主机的内网访问。"""
        configured = str(self._cfg("nexio_share_url", "") or "").strip()
        if not configured:
            return set()
        parsed = urlparse(configured)
        host = parsed.hostname or ""
        return {host} if host else set()

    async def _check_url(self, url: str) -> None:
        """阻止把机器人当成代理访问内网/元数据地址（SSRF）。

        只对用户提交的链接生效；管理员在配置里显式写下的服务地址
        （如自建 Nexio 口令服务）单独放行，不需要打开全局内网开关。
        """
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ImportFailure("只支持 http/https 链接")
        host = parsed.hostname
        if not host:
            raise ImportFailure("链接里没有主机名")
        if self._cfg("allow_private_network", False):
            return
        if host.lower() in {item.lower() for item in self._trusted_hosts()}:
            return
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            try:
                infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
            except OSError as e:
                raise ImportFailure(f"域名解析失败：{host}") from e
            addresses = []
            for info in infos:
                try:
                    addresses.append(ipaddress.ip_address(info[4][0]))
                except ValueError:
                    continue
        for ip in addresses:
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            ):
                raise ImportFailure("不允许访问内网地址；确实需要请打开 allow_private_network")

    async def _fetch_raw(self, url: str) -> tuple[int, bytes]:
        """下载 URL，返回状态码和原始字节；4xx/5xx 也把响应体带回来给调用方判断。"""
        if self._http is None:
            raise ImportFailure("网络组件未初始化，无法从链接导入")
        limit = self._max_file_bytes()
        import aiohttp

        timeout = aiohttp.ClientTimeout(total=20)
        headers = {
            "user-agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
            )
        }
        current = url
        data = b""
        status = 0
        followed = False
        for _ in range(4):  # 手动跟随重定向，每一跳都做一次内网检查
            await self._check_url(current)
            try:
                async with self._http.get(
                    current, headers=headers, timeout=timeout, allow_redirects=False
                ) as resp:
                    if resp.status in (301, 302, 303, 307, 308):
                        location = resp.headers.get("Location")
                        if not location:
                            raise ImportFailure("链接重定向缺少目标地址")
                        current = urljoin(current, location)
                        followed = True
                        continue
                    status = resp.status
                    data = await resp.content.read(limit + 1)
                    break
            except ImportFailure:
                raise
            except Exception as e:  # noqa: BLE001
                raise ImportFailure(f"链接下载失败：{e}") from e
        if followed and not data:
            raise ImportFailure("链接重定向次数过多，或重定向后没有内容")
        if len(data) > limit:
            raise ImportFailure(f"文件太大，上限 {limit // 1024} KB")
        return status, data

    async def _fetch(self, url: str) -> str:
        status, data = await self._fetch_raw(url)
        if status >= 400:
            raise ImportFailure(f"链接下载失败：HTTP {status}")
        text = self._decode_bytes(data)
        return text if text is not None else data.decode("utf-8", errors="replace")

    async def _fetch_api(self, url: str) -> tuple[int, str]:
        """给 Nexio 等 JSON 口令接口用：错误响应体也要保留，便于显示真实原因。"""
        status, data = await self._fetch_raw(url)
        text = self._decode_bytes(data)
        return status, text if text is not None else data.decode("utf-8", errors="replace")

    @staticmethod
    def _decode_bytes(data: bytes) -> str | None:
        for encoding in ("utf-8-sig", "utf-8", "gbk", "utf-16"):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                continue
        return None

    # ---------------------------------------------------------- 删除 / 备注 / 提醒

    async def _h_delete(self, event):
        tt = self.store.delete(self._user_key(event))
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        await self._save()
        yield event.plain_result(f"已删除课表「{tt.name}」。")

    async def _h_note(self, event, args: str):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        if not args:
            if event.get_group_id():
                yield event.plain_result("备注属于隐私内容，请私聊机器人查看。")
                return
            if not tt.notes:
                yield event.plain_result("你还没有设置过备注。")
                return
            lines = ["当前设置的备注："]
            for course, note in tt.notes.items():
                lines.append(f"「{course}」\n· {note}")
            yield event.plain_result("\n".join(lines))
            return

        name, _, note = args.partition(" ")
        name, note = name.strip(), note.strip()
        names = {c.name for c in tt.courses}
        if name in names:
            matched = name
        else:
            hits = sorted({n for n in names if name and name in n})
            if len(hits) == 1:
                matched = hits[0]
            elif len(hits) > 1:
                yield event.plain_result(f"有多门课程匹配「{name}」：{' / '.join(hits)}，请写具体一点。")
                return
            else:
                yield event.plain_result(f"没有找到课程「{name}」。")
                return

        if note:
            tt.notes[matched] = note
            message = f"已设置「{matched}」的备注。"
        else:
            tt.notes.pop(matched, None)
            message = f"已清除「{matched}」的备注。"
        await self._save()
        yield event.plain_result(message)

    async def _h_notify(self, event, args: str):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("请先导入课表再订阅提醒。")
            return
        if event.get_group_id():
            yield event.plain_result("上课提醒会私聊发送，请私聊机器人使用 /课表 提醒。")
            return

        arg = args.strip()
        if arg in ("关", "关闭", "取消", "disable", "off", "0"):
            tt.notify_enabled = False
            tt.notify_minutes = None
            tt.notify_origin = ""
            await self._save()
            yield event.plain_result("已关闭上课提醒。")
            return

        minutes = 15
        if arg:
            if not arg.isdigit():
                yield event.plain_result("用法：/课表 提醒 [分钟数|关]，分钟数 0~60。")
                return
            minutes = int(arg)
        if not (0 <= minutes <= 60):
            yield event.plain_result("提醒分钟数只能在 0~60 之间。")
            return

        tt.notify_minutes = minutes
        tt.notify_enabled = True
        tt.notify_origin = event.unified_msg_origin
        await self._save()
        yield event.plain_result(f"已开启上课提醒：每节课开始前 {minutes} 分钟私聊你。")

    async def _h_abandon(self, event):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        now = self._now()
        today = now.date()
        now_min = now.hour * 60 + now.minute
        items = day_entries(tt, today, self._calendar_for(today))
        if not items:
            yield event.plain_result("今天没有可翘的课。")
            return

        current = None
        upcoming = None
        for item in items:
            start = minutes_of(item.start)
            end = minutes_of(item.end)
            if start is None or end is None:
                continue
            if start <= now_min < end:
                current = item
                break
            if start > now_min and upcoming is None:
                upcoming = item
        target = current or upcoming
        if target is None:
            yield event.plain_result("今天的课已经结束了，没有可翘的课。")
            return

        same = (
            tt.abandon_date == today.isoformat()
            and tt.abandon_course == target.course.name
            and (not tt.abandon_start or tt.abandon_start == target.start)
        )
        if same:
            tt.abandon_date = ""
            tt.abandon_course = ""
            tt.abandon_start = ""
            message = f"已取消翘课：{target.course.name}。"
        else:
            tt.abandon_date = today.isoformat()
            tt.abandon_course = target.course.name
            tt.abandon_start = target.start
            when = "当前" if current else "下一节"
            message = (
                f"已设置{when}翘课：{target.course.name} "
                f"{target.start}-{target.end}（仅这一节生效）。"
            )
        await self._save()
        yield event.plain_result(message)

    async def _h_sections(self, event, args: str):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        if not args:
            if not tt.sections:
                yield event.plain_result("当前没有作息数据。\n发送 /课表 作息 1 08:00-08:45 逐行添加。")
                return
            lines = ["当前作息（可发 /课表 作息 1 08:00-08:45 … 覆盖）："]
            for section in tt.sections:
                alias = f" {section.alias}" if section.alias else ""
                lines.append(f"{section.index}. {section.start}-{section.end}{alias}")
            yield event.plain_result("\n".join(lines))
            return

        sections = parse_section_text(args)
        if not sections:
            yield event.plain_result(
                "没解析到作息。格式示例：\n/课表 作息\n1 08:00-08:45\n2 08:55-09:40"
            )
            return
        tt.sections = sections
        await self._save()
        yield event.plain_result(f"已更新作息，共 {len(sections)} 节。")

    @staticmethod
    def _help_category(args: str) -> str:
        token = args.strip().lower()
        if not token:
            return ""
        if token in ("全部", "all", "完整", "手册"):
            return "all"
        for key, meta in HELP_CATEGORIES.items():
            if token == key.lower() or token in meta["aliases"]:
                return key
        return ""

    @staticmethod
    def _split_help(markdown: str) -> tuple[str, dict[str, str]]:
        parts = re.split(r"(?m)^##\s+", markdown)
        intro = re.sub(r"(?m)^#\s+.*\n?", "", parts[0], count=1).strip()
        sections: dict[str, str] = {}
        for chunk in parts[1:]:
            title, _, body = chunk.partition("\n")
            title = title.strip()
            if title:
                sections[title] = f"## {title}\n{body.rstrip()}"
        return intro, sections

    def _help_markdown(self, key: str) -> str:
        doc = (Path(PLUGIN_DIR) / "docs" / "help.md").read_text(encoding="utf-8")
        if key == "all":
            return doc
        meta = HELP_CATEGORIES[key]
        intro, sections = self._split_help(doc)
        picked = [sections[title] for title in meta["headings"] if title in sections]
        body = "\n\n".join(picked) if picked else intro
        return (
            f"# 课表 Lite · {meta['title']}\n\n"
            f"{body}\n\n"
            "> 发送 /课表 帮助 返回分类，或 /课表 帮助 全部 查看完整手册。\n"
            f"> 问题反馈 / 提 Issue：{ISSUE_URL}"
        )

    def _web_companion_help_url(self, heading: str = "") -> str:
        """网页伴侣（附属插件）发布的帮助地址；7 天内有效，过期视为已卸载。

        heading 给定时按 help.md 的 `## 标题` 定位到 /help/N（与附属插件
        的分节规则一致：引言是第 1 节，第 N 个 ## 在第 N+1 节）。
        """
        path = self._plugin_data_dir() / "web_companion.json"
        base = ""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if time.time() - float(data.get("updated_at", 0)) > 7 * 86400:
                return ""
            base = str(data.get("base_url", "")).rstrip("/")
        except Exception:  # noqa: BLE001
            return ""
        if not base:
            return ""
        if not heading:
            return f"{base}/help"
        try:
            md = (Path(PLUGIN_DIR) / "docs" / "help.md").read_text(encoding="utf-8")
        except OSError:
            return f"{base}/help"
        index = 0
        for line in md.splitlines():
            if line.startswith("## "):
                index += 1
                if line[3:].strip() == heading:
                    return f"{base}/help/{index + 1}"
        return f"{base}/help"

    async def _h_help(self, event, args: str):
        raw = args.strip()
        token = raw.lower()
        if token in ("文本", "text", "纯文本", "md"):
            try:
                yield event.plain_result(self._help_markdown("all"))
            except OSError:
                yield event.plain_result(HELP_INDEX_TEXT)
            return

        # 装了网页伴侣时优先发链接，群里不再刷帮助长图
        web_help = self._web_companion_help_url() if self._cfg("prefer_web_help", True) else ""
        key = self._help_category(raw)
        if not raw:
            if web_help:
                yield event.plain_result(
                    HELP_INDEX_TEXT + f"\n\n🌐 网页版手册（不刷屏）：{web_help}"
                )
                return
            yield event.plain_result(HELP_INDEX_TEXT)
            return
        if not key:
            if web_help:
                yield event.plain_result(
                    f"没有找到分类「{raw}」。\n\n{HELP_INDEX_TEXT}"
                    f"\n\n🌐 网页版手册（不刷屏）：{web_help}"
                )
                return
            yield event.plain_result(f"没有找到分类「{raw}」。\n\n{HELP_INDEX_TEXT}")
            return
        if web_help:
            if key == "all":
                link = web_help.rsplit("/help", 1)[0] + "/help/all"
                name = "完整手册"
            else:
                link = self._web_companion_help_url(HELP_CATEGORIES[key]["headings"][0])
                name = HELP_CATEGORIES[key]["title"]
            yield event.plain_result(
                f"📖 课表 Lite · {name}（网页版，不刷屏）\n{link}\n"
                "浏览器打开即可；卸载网页伴侣后会恢复图片版帮助。"
            )
            return

        try:
            markdown = self._help_markdown(key)
        except OSError:
            yield event.plain_result(HELP_INDEX_TEXT)
            return
        if not self._image_enabled("help_image"):
            yield event.plain_result(markdown)
            return
        try:
            help_dir = self._plugin_data_dir() / "help"
            help_dir.mkdir(parents=True, exist_ok=True)
            full_doc = (Path(PLUGIN_DIR) / "docs" / "help.md").read_text(encoding="utf-8")
            local_full = help_dir / "help.md"
            try:
                if not local_full.is_file() or local_full.read_text(encoding="utf-8") != full_doc:
                    local_full.write_text(full_doc, encoding="utf-8")
            except OSError:
                pass
            name = "help.md" if key == "all" else f"help-{key}.md"
            local_doc = help_dir / name
            try:
                if not local_doc.is_file() or local_doc.read_text(encoding="utf-8") != markdown:
                    local_doc.write_text(markdown, encoding="utf-8")
            except OSError:
                pass
            pages = render_mod.render_help(
                markdown,
                help_dir,
                width=self._image_width(),
                font_path=self._font_path(),
                font_family=self._image_font(),
                fonts_dir=self._fonts_dir(),
            )
            title = (
                "课表 Lite 使用手册"
                if key == "all"
                else f"课表 Lite · {HELP_CATEGORIES[key]['title']}"
            )
            if pages and await self._send_image_pages(event, pages, title=title):
                return
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{PLUGIN_NAME}] 帮助图片生成失败: {e}")
        yield event.plain_result(markdown)

    def _image_enabled(self, key: str) -> bool:
        return bool(self._cfg(key, True)) and render_mod.available(
            self._font_path(), self._image_font(), self._fonts_dir()
        )

    def _image_background(self) -> str:
        """解析卡片背景图路径：支持绝对路径，也接受数据目录内的相对路径。"""
        raw = str(self._cfg("image_background", "") or "").strip()
        if not raw:
            return ""
        path = Path(raw)
        if not path.is_absolute():
            path = self._plugin_data_dir() / raw
        return str(path) if path.is_file() else ""

    def _image_dark(self) -> bool:
        return bool(self._cfg("image_dark", False))

    def _image_scrim(self) -> int:
        try:
            return max(0, min(int(self._cfg("image_scrim", 45)), 100))
        except (TypeError, ValueError):
            return 45

    def _image_quality(self) -> int:
        try:
            return max(50, min(int(self._cfg("image_quality", 85)), 95))
        except (TypeError, ValueError):
            return 85

    def _background_dim(self) -> int:
        try:
            return max(0, min(int(self._cfg("image_background_dim", 55)), 90))
        except (TypeError, ValueError):
            return 55

    def _render_everyone(
        self, entries, *, title: str, subtitle: str, footer_note: str = ""
    ):
        try:
            cache_dir = self._plugin_data_dir() / "cache" / "everyone"
            return render_mod.render_everyone(
                entries,
                cache_dir,
                title=title,
                subtitle=subtitle,
                footer_note=footer_note or "发送 /课表 查看自己的课表",
                page_size=self._everyone_page_size(),
                width=self._image_width(),
                font_path=self._font_path(),
                background=self._image_background(),
                background_dim=self._background_dim(),
                dark=self._image_dark(),
                scrim=self._image_scrim(),
                image_quality=self._image_quality(),
                **self._image_style(),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{PLUGIN_NAME}] 课表图片生成失败: {e}")
            return []

    def _break_on(self, day: date) -> str:
        """只有放假记录才能用来预告停课，节日名称和补班记录都不算。"""
        calendar = self._calendar_for(day)
        if calendar is None or not calendar.is_off(day):
            return ""
        return " ".join(calendar.label(day).split())[:24] or "假期"

    def _upcoming_break(self, today: date, *, limit: int = 2) -> tuple[date, str] | None:
        """只认本地缓存中的假期起点；下一年使用下一年的缓存。"""
        end = today + timedelta(days=min(limit, (date.max - today).days))
        for start, calendar in self._calendar_days(today, end):
            if calendar and calendar.is_off(start):
                if start == today:
                    return None
                name = " ".join(calendar.label(start).split())[:24] or "假期"
                return start, name
        return None

    @staticmethod
    def _last_lesson(tt: Timetable, day: date, items) -> tuple[int, int] | None:
        """按实际结束时间而非开课顺序找最后一节；请假和已翘的课不结算。"""
        if tt.leave_on(day):
            return None
        periods = []
        for item in items:
            if is_abandoned(tt, item.course, item.start, day):
                continue
            start, end = minutes_of(item.start), minutes_of(item.end)
            if start is not None and end is not None and start < end:
                periods.append((start, end))
        return max(periods, key=lambda period: period[1], default=None)

    @staticmethod
    def _break_key(start: date, name: str) -> str:
        return render_mod.festival_key_for_label(name) or next(iter(occasions_on(start)), "holiday")

    def _dismissal_key(self, tt: Timetable, today: date, now_min: int, items) -> str:
        """末课最后 30 分钟起，可跨过连续空课日；补课或节日当天有课则等那次放学。"""
        last = self._last_lesson(tt, today, items)
        if not last or now_min < max(last[0], last[1] - 30):
            return ""
        limit = min(_DISMISSAL_LOOKAHEAD_DAYS, (date.max - today).days)
        days = list(self._calendar_days(today, today + timedelta(days=limit)))
        occasions = [occasions_on(day) for day, _ in days]
        current = next(iter(occasions[0]), "")
        in_break = False
        for index, (day, calendar) in enumerate(days):
            off = calendar is not None and calendar.is_off(day)
            starts_break = index > 0 and off and not in_break
            in_break = off
            key = next(iter(occasions[index]), "")
            if key not in FESTIVALS and key != "qingming":
                # 只用假期起点预告，不在连休后半段的补课日再送同一份祝福。
                if not starts_break:
                    continue
                key = self._break_key(day, calendar.label(day))

            # 连休可能早于节日，除夕和春节也共用一张图。查到正日为止，不能漏掉调入课。
            target = max((i for i in range(index, len(days)) if key in occasions[i]), default=index)
            for check_day, check_calendar in days[1:target + 1]:
                if self._last_lesson(tt, check_day, day_entries(tt, check_day, check_calendar)):
                    return current if current != key else ""
            return key
        return current

    def _tomorrow_hint(self, tt: Timetable, today: date, *, holiday_only: bool = False) -> str:
        """优先预告调课后的实际课程，不能让放假提示盖过临时补课。"""
        tomorrow = today + timedelta(days=1)
        calendar = self._calendar_for(tomorrow)
        items = day_entries(tt, tomorrow, calendar)
        if not items and calendar is not None and calendar.is_off(tomorrow):
            name = calendar.label(tomorrow) or "法定假日"
            return f"明天放假（{name}），不用早起～"
        if holiday_only:
            return ""
        if not items:
            return "明天没有课，可以睡到自然醒～"
        first = items[0]
        max_start = minutes_of(str(self._cfg("early_max_start", "08:00") or "08:00")) or 480
        label = "明天早八" if (minutes_of(first.start) or 1440) <= max_start else "明天第一节课"
        return f"{label}：{first.start}-{first.end} {first.course.name}"

    def _preholiday_notes(self, tt: Timetable, today: date) -> list[str]:
        """假期开始前 1～2 天查询时，附带前一天的安排；只读取本地缓存。"""
        if not self._cfg("query_holiday_reminder", False):
            return []
        upcoming = self._upcoming_break(today)
        if not upcoming:
            return []
        start, name = upcoming
        eve = start - timedelta(days=1)
        first_day = day_entries(tt, start, self._calendar_for(start))
        if first_day:
            lines = [f"放假准备 · {name} {start:%m/%d} 仍有调课，首节 {first_day[0].start}"]
        else:
            lines = [f"放假准备 · {name} {start:%m/%d} 起放假"]
        prefix = f"{eve:%m/%d} {weekday_cn(eve)}"
        _week, state = week_state(tt, eve)
        if state == "before":
            return lines + [f"{prefix} · 学期尚未开始"]
        if state == "after":
            return lines + [f"{prefix} · 本学期课程已结束"]
        if tt.holiday_on(eve):
            return lines + [f"{prefix} · 已设置个人放假，没有课"]
        items = day_entries(tt, eve, self._calendar_for(eve))
        if not items:
            return lines + [f"{prefix} · 没有课，可提前安排假期"]
        last = max(items, key=lambda item: minutes_of(item.end) or 0)
        leave = " · 已请假" if tt.leave_on(eve) else ""
        lines.append(f"{prefix} · 共 {len(items)} 节，最后 {last.end} 下课{leave}")
        for item in items[:2]:
            marks = []
            if item.moved:
                marks.append("调课")
            if is_abandoned(tt, item.course, item.start, eve):
                marks.append("翘课")
            suffix = f"（{'·'.join(marks)}）" if marks else ""
            course_name = " ".join(item.course.name.split())[:36]
            lines.append(f"{item.start}-{item.end} {course_name}{suffix}")
        if len(items) > 2:
            lines[-1] += f"；另有 {len(items) - 2} 节"
        return lines

    def _render_day_card(
        self,
        tt: Timetable,
        d: date,
        *,
        label: str = "",
        now_min: int | None = None,
        next_note: str = "",
        today: date | None = None,
        dismissal_key: str = "",
        style: dict[str, str] | None = None,
    ):
        """节日即使无课、无附加提示也出图；只有查今天才高亮当前课和下一节。"""
        if not self._image_enabled("query_image"):
            return []
        calendar = self._calendar_for(d)
        items = day_entries(tt, d, calendar)
        style = style or self._image_style(d, dismissal_key=dismissal_key)
        if not items and not next_note and style["theme"] != "festival":
            return []
        # 只在查今天时找当前课和下一节；day_entries 已按开始时间排序
        current_idx = next_idx = -1
        if items and now_min is not None:
            for index, item in enumerate(items):
                start = minutes_of(item.start)
                end = minutes_of(item.end)
                if current_idx < 0 and start is not None and end is not None and start <= now_min < end:
                    current_idx = index
                if start is not None and start > now_min:
                    next_idx = index
                    break
        rows = []
        leave = tt.leave_on(d)
        for index, item in enumerate(items):
            marks = []
            kind = ""
            if item.moved:
                marks.append("调课")
                kind = "moved"
            if leave:
                marks.append("请假")
                kind = "leave"
            if is_abandoned(tt, item.course, item.start, d):
                marks.append("翘课")
                kind = "skip"
            highlight = ""
            if index == current_idx:
                highlight = "now"
            elif index == next_idx:
                highlight = "next"
            rows.append(
                {
                    "time": f"{item.start}-{item.end}",
                    "name": item.course.name,
                    "place": item.course.location if self._show_location() else "",
                    "marks": " · ".join(marks),
                    "mark_kind": kind,
                    "highlight": highlight,
                }
            )
        week, state = week_state(tt, d)
        subtitle = f"{d:%Y/%m/%d} {weekday_cn(d)}"
        if state == "during":
            subtitle += f" · 第 {week} 周"
        if label and style["theme"] != "festival":
            subtitle = f"{label} · {subtitle}"
        footer = "发送 /课表 查看自己的课表"
        if tt.term_guessed:
            footer = "开学日期按导入当天推算，发 /课表 学期 2026-09-07 可修正"
        # 标题跟着查询日期走：/课表 明天 不能再写「今日课表」
        day_delta = (d - (today or self._now().date())).days
        if day_delta == 0:
            day_word = "今日"
        elif day_delta == 1:
            day_word = "明日"
        elif day_delta == -1:
            day_word = "昨日"
        else:
            day_word = f"{d:%m/%d}"
        card_title = f"{day_word}课表"
        if dismissal_key and self._cfg("query_holiday_greeting", False):
            card_title += " · 放学结算"
        if label:
            # 节日页眉只写日期，昵称靠后，截断时也能认出查询的是哪天。
            if style["theme"] == "festival":
                card_title = f"{card_title} · {label}"
            else:
                card_title = f"{label} · {card_title}"
        card_empty = "今天没有课～" if day_delta == 0 else f"{day_word}没有课～"
        if not items:
            if state == "before":
                card_empty = "学期还没开始"
            elif state == "after":
                card_empty = "本学期课程已结束"
            elif tt.holiday_on(d):
                card_empty = "这天已设置个人放假～"
            elif calendar is not None and calendar.is_off(d):
                card_empty = f"{calendar.label(d) or '法定假日'}放假～"
        try:
            cache_dir = self._plugin_data_dir() / "cache" / "day"
            return render_mod.render_day_card(
                rows,
                cache_dir,
                title=card_title,
                subtitle=subtitle,
                footer_note=footer,
                next_note=next_note,
                empty_text=card_empty,
                width=self._image_width(),
                font_path=self._font_path(),
                background=self._image_background(),
                background_dim=self._background_dim(),
                dark=self._image_dark(),
                scrim=self._image_scrim(),
                image_quality=self._image_quality(),
                **style,
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{PLUGIN_NAME}] 课表卡片生成失败: {e}")
            return []

    async def _send_image_pages(self, event, paths, *, title: str = "课表 Lite") -> bool:
        """优先发合并转发（一个节点一张图），平台不支持时退回逐张发送。

        只有一张图时直接发送，不再套合并转发。
        """
        if not paths:
            return False
        try:
            try:
                from astrbot.api.message_components import Image, Node, Nodes
            except ImportError:
                from astrbot.core.message.components import Image, Node, Nodes  # type: ignore
        except ImportError:
            logger.warning(f"[{PLUGIN_NAME}] 当前 AstrBot 版本没有合并转发组件")
            return False

        if len(paths) == 1:
            try:
                await event.send(MessageChain([Image.fromFileSystem(str(paths[0]))]))
                return True
            except Exception as e:  # noqa: BLE001
                logger.info(f"[{PLUGIN_NAME}] 单图直发失败，改走合并转发: {e}")

        try:
            uin = str(event.get_self_id() or "0")
            nodes = [
                Node(content=[Image.fromFileSystem(str(path))], name=title, uin=uin)
                for path in paths
            ]
            await event.send(MessageChain([Nodes(nodes)]))
            return True
        except Exception as e:  # noqa: BLE001
            logger.info(f"[{PLUGIN_NAME}] 合并转发不可用，改为逐张发送: {e}")

        for path in paths:
            try:
                await event.send(MessageChain([Image.fromFileSystem(str(path))]))
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[{PLUGIN_NAME}] 图片发送失败: {e}")
                return False
        return True

    async def _h_export(self, event):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        text = dumps_export(tt)
        if len(text) > 3000:
            yield event.plain_result(
                f"课表较大（{len(text)} 字节），QQ 消息可能发不全。"
                "可在插件数据目录中查看 timetables.json。"
            )
            return
        yield event.plain_result("```json\n" + text + "\n```")

    async def _h_term(self, event, args: str):
        """手动修正学期开始日期（CSV/JSON 没带开学日期时用）。"""
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        if not args:
            term = tt.term_date()
            if term:
                yield event.plain_result(
                    f"当前学期从 {term:%Y/%m/%d}（第 1 周周一）开始。\n"
                    "修正：/课表 学期 2026-09-07"
                )
            else:
                yield event.plain_result("还没有学期开始日期。\n设置：/课表 学期 2026-09-07")
            return
        target = parse_date(args)
        if target is None:
            yield event.plain_result("日期没看懂，示例：/课表 学期 2026-09-07")
            return
        tt.term_start = monday_of(target).isoformat()
        tt.term_guessed = False
        await self._save()
        yield event.plain_result(
            f"已把第 1 周设为 {tt.term_start}（{monday_of(target):%Y/%m/%d}）。\n"
            "发送 /课表 检查日期。"
        )

    # ---------------------------------------------------------- 定时节目 / 周报

    @staticmethod
    def _hhmm(value: str, default: str) -> tuple[int, int]:
        for candidate in (value, default):
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", (candidate or "").strip())
            if not m:
                continue
            hour, minute = int(m.group(1)), int(m.group(2))
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return hour, minute
        return (0, 0)

    def _group_timetables(self, group_id: str) -> list[Timetable]:
        """群成员索引：写盘即失效，避免每次查询都扫描全量用户。"""
        cached = self._group_index.get(group_id)
        if cached is None:
            cached = list(timetables_of_group(self.store.all().values(), group_id))
            self._group_index[group_id] = cached
        return list(cached)

    def _guess_group_origin(self, group_id: str, platform: str = "") -> str:
        """控制台导入或在面板里手填群号时没有会话 ID，按平台习惯推导一个。

        AstrBot 的会话 ID 通常是 `平台:消息类型:目标`，群消息即
        `aiocqhttp:GroupMessage:<群号>`。推导不出来就返回空，避免瞎发。
        """
        gid = str(group_id or "").strip()
        if not gid:
            return ""
        plat = str(platform or "").strip() or str(
            self._cfg("default_platform", "aiocqhttp") or "aiocqhttp"
        )
        if ":" in plat:
            plat = plat.split(":", 1)[0]
        if not re.fullmatch(r"[0-9A-Za-z_.-]{1,32}", plat):
            return ""
        return f"{plat}:GroupMessage:{gid}"

    def _group_origins(self) -> dict[str, str]:
        if self._origins_cache is not None:
            return self._origins_cache
        origins: dict[str, str] = {}
        for tt in self.store.all().values():
            for group_id, origin in tt.group_origins.items():
                if origin and group_id not in origins:
                    origins[group_id] = origin
        # 只有群号、没有会话 ID 的绑定（控制台导入 / 手填群号）也要能推送。
        # 平台从存档键「平台:用户ID」里取，取不到再用配置里的默认平台。
        for key, tt in self.store.all().items():
            platform = str(key).split(":", 1)[0] if ":" in str(key) else ""
            for group_id in tt.groups:
                gid = str(group_id or "").strip()
                if not gid or gid in origins:
                    continue
                guessed = self._guess_group_origin(gid, platform)
                if guessed:
                    origins[gid] = guessed
        self._origins_cache = origins
        return origins

    def _warm_day_bucket(self, day: date) -> None:
        """换日即预构建当天的课程快照，白天首个查询不用现场扫描全量数据。"""
        holiday = self._calendar_for(day)
        for tt in self.store.all().values():
            try:
                self._day_entries_cached(tt, day, holiday)
            except Exception:  # noqa: BLE001
                logger.debug(f"[{PLUGIN_NAME}] 预热 {tt.owner_id} 当天快照失败", exc_info=True)

    def _period_hours(self, tt: Timetable, mode: str, today: date) -> float:
        if mode == "month":
            start = today.replace(day=1)
        else:
            start = today - timedelta(days=today.weekday())
        total = 0
        for day, calendar in self._calendar_days(start, today):
            for _course, start_hm, end_hm in day_courses(tt, day, calendar):
                total += max(
                    (minutes_of(end_hm) or 0) - (minutes_of(start_hm) or 0), 0
                )
        return total / 60.0

    def _render_rank_card(
        self, title: str, subtitle: str, rows: list[dict], *,
        day: date | None = None, dismissal_key: str = "", note: str = "",
    ) -> list:
        """排行榜卡片：双列高密度头像网格，一页最多 28 人，失败退回文本。

        rows: [{"name", "label", "main", "sub", "avatar", "mine"}]
        """
        if not self._image_enabled("everyone_image"):
            return []
        cells = []
        for row in rows:
            main = str(row.get("main") or "")
            sub = str(row.get("sub") or "")
            if main == str(row.get("name") or ""):
                main = ""  # 节假日卡 name/main 同源，格子副行别重复一遍
            if sub:
                main = f"{main} · {sub}" if main else sub
            mine = bool(row.get("mine"))
            badge_kind = "rank"
            if mine:
                badge_kind = "mine"
            elif row.get("type") == 2:
                badge_kind = "next"
            elif row.get("type") == 1:
                badge_kind = "now"
            cells.append(
                {
                    "name": row.get("name", ""),
                    "sub": main,
                    "badge": row.get("label", ""),
                    "badge_kind": badge_kind,
                    "highlight": "mine" if mine else "",
                    "avatar": row.get("avatar", ""),
                }
            )
        try:
            cache_dir = self._plugin_data_dir() / "cache" / "rank"
            return render_mod.render_grid_card(
                cells,
                cache_dir,
                title=title,
                subtitle=subtitle,
                footer_note="",
                width=self._image_width(),
                font_path=self._font_path(),
                background=self._image_background(),
                background_dim=self._background_dim(),
                dark=self._image_dark(),
                scrim=self._image_scrim(),
                image_quality=self._image_quality(),
                columns=2,
                cell_h=60,
                rows_per_col=14,
                name_size=17,
                sub_size=13,
                file_prefix="rank",
                note_lines=[note] if note else [],
                **self._image_style(day, dismissal_key=dismissal_key),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{PLUGIN_NAME}] 排行卡片生成失败: {e}")
            return []

    def _render_grid_card(
        self, title: str, subtitle: str, cells: list[dict], *,
        footer_note: str = "", day: date | None = None,
    ) -> list:
        """双列网格名单卡片（早八推送等场景）：失败返回空列表退回文本。"""
        try:
            cache_dir = self._plugin_data_dir() / "cache" / "grid"
            return render_mod.render_grid_card(
                cells,
                cache_dir,
                title=title,
                subtitle=subtitle,
                footer_note=footer_note,
                width=self._image_width(),
                font_path=self._font_path(),
                background=self._image_background(),
                background_dim=self._background_dim(),
                dark=self._image_dark(),
                scrim=self._image_scrim(),
                image_quality=self._image_quality(),
                columns=2,
                cell_h=64,
                rows_per_col=10,
                **self._image_style(day),
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{PLUGIN_NAME}] 网格卡片生成失败: {e}")
            return []

    def _rank_image_chain(self, paths) -> MessageChain | None:
        if not paths:
            return None
        try:
            try:
                from astrbot.api.message_components import Image
            except ImportError:
                from astrbot.core.message.components import Image  # type: ignore
            return MessageChain([Image.fromFileSystem(str(path)) for path in paths])
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{PLUGIN_NAME}] 排行图片组件构建失败: {e}")
            return None

    def _build_at_chain(self, rows, header: str) -> MessageChain | None:
        """早八推送艾特版：At 组件逐个 @ 同学；构建失败返回 None 退回文本。"""
        try:
            try:
                from astrbot.api.message_components import At, Plain
            except ImportError:
                from astrbot.core.message.components import At, Plain  # type: ignore
            chain = [Plain(f"{header}\n")]
            for tt, item in rows:
                course = item.course
                line = f" {tt.owner_name or tt.owner_id} · {course.name} {item.start}-{item.end}"
                if course.location and self._show_location():
                    line += f" @{course.location}"
                chain.append(At(qq=str(tt.owner_id)))
                chain.append(Plain(line + "\n"))
            return MessageChain(chain=chain)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[{PLUGIN_NAME}] 早八艾特消息构建失败: {e}")
            return None

    def _upcoming_event_lines(self, today: date, within_days: int = 30) -> list[str]:
        lines = []
        for item in self._events:
            try:
                day = date.fromisoformat(item["date"])
            except (KeyError, ValueError):
                continue
            days = (day - today).days
            if 0 <= days <= within_days:
                when = "就是今天" if days == 0 else f"还有 {days} 天"
                lines.append(f"📅 {item['name']} {day:%m/%d} · {when}")
        return lines

    def _broadcast_origins(self) -> dict[str, str]:
        """定时推送可用的群会话，已按会话生效范围过滤。"""
        origins = self._group_origins()
        return {
            group_id: origin
            for group_id, origin in origins.items()
            if self._origin_allowed(origin)
        }

    async def _check_scheduled_broadcasts(self, now: datetime) -> None:
        if not (
            bool(self._cfg("showcase_enabled", False))
            or bool(self._cfg("recap_enabled", False))
            or bool(self._cfg("early_enabled", False))
        ):
            return
        origins = self._broadcast_origins()
        if not origins:
            return
        await self._run_early_push(now, origins)
        await self._run_showcase(now, origins)
        await self._run_recap(now, origins)

    def _in_broadcast_window(self, time_text: str, default_text: str, now_min: int) -> bool:
        """到点后当天补发窗口内都算命中；超过窗口不再补，避免深夜打扰。"""
        hour, minute = self._hhmm(time_text, default_text)
        target = hour * 60 + minute
        return target <= now_min <= target + _BROADCAST_WINDOW_MIN

    async def _run_early_push(self, now: datetime, origins: dict[str, str]) -> None:
        if not bool(self._cfg("early_enabled", False)):
            return
        today = now.date()
        now_min = now.hour * 60 + now.minute
        if not self._in_broadcast_window(
            str(self._cfg("early_time", "21:30") or "21:30"), "21:30", now_min
        ):
            return
        max_start = minutes_of(str(self._cfg("early_max_start", "08:00") or "08:00")) or 480
        use_at = bool(self._cfg("early_at", False))
        tomorrow = today + timedelta(days=1)
        calendar_tomorrow = self._calendar_for(tomorrow)
        tomorrow_off = bool(calendar_tomorrow and calendar_tomorrow.is_off(tomorrow))
        for group_id, origin in origins.items():
            if tomorrow_off:
                continue
            rows = []
            for tt in self._group_timetables(group_id):
                if tt.leave_on(tomorrow):
                    continue
                items = day_entries(tt, tomorrow, calendar_tomorrow)
                if not items:
                    continue
                first = items[0]
                if (minutes_of(first.start) or 1440) > max_start:
                    continue
                rows.append((tt, first))
            if not rows or not self._claim_broadcast("early", group_id, today):
                continue
            rows.sort(key=lambda row: minutes_of(row[1].start) or 0)
            header = (
                f"⏰ 明日早八提醒 · {tomorrow:%m/%d} {weekday_cn(tomorrow)}"
                f" · 共 {len(rows)} 人"
            )
            chains = []
            # 图片版：双列卡片一张发完，不刷屏；生成失败退回文字名单
            image_chain = None
            if self._image_enabled("early_image"):
                cells = []
                for tt, item in rows[:40]:
                    course = item.course
                    sub = f"{course.name} {item.start}-{item.end}"
                    if course.location and self._show_location():
                        sub += f" · {course.location}"
                    cells.append({"name": tt.owner_name or tt.owner_id, "sub": sub})
                paths = self._render_grid_card(
                    "明日早八提醒",
                    f"{tomorrow:%m/%d} {weekday_cn(tomorrow)} · 共 {len(rows)} 人",
                    cells,
                    footer_note="发送 /课表 绑定课表",
                    day=tomorrow,
                )
                image_chain = self._rank_image_chain(paths)
            if image_chain is not None:
                chains.append(image_chain)
            at_chain = self._build_at_chain(rows, header) if use_at else None
            if at_chain is not None:
                chains.append(at_chain)
            if image_chain is None:
                lines = [header]
                for index, (tt, item) in enumerate(rows[:20], 1):
                    course = item.course
                    line = (
                        f"{index}. {tt.owner_name or tt.owner_id} · "
                        f"{course.name} {item.start}-{item.end}"
                    )
                    if course.location and self._show_location():
                        line += f" @{course.location}"
                    lines.append(line)
                chains.append(MessageChain().message("\n".join(lines)))
            delivered, failures = await self._send_broadcast(
                "early", group_id, today, origin, chains, "早八推送"
            )
            if not delivered and failures < 3:
                self._release_broadcast("early", group_id)

    async def _run_showcase(self, now: datetime, origins: dict[str, str]) -> None:
        if not bool(self._cfg("showcase_enabled", False)):
            return
        today = now.date()
        now_min = now.hour * 60 + now.minute
        if not self._in_broadcast_window(
            str(self._cfg("showcase_time", "22:30") or "22:30"), "22:30", now_min
        ):
            return
        try:
            min_minutes = max(30, min(int(self._cfg("showcase_min_minutes", 300)), 1440))
        except (TypeError, ValueError):
            min_minutes = 300
        try:
            min_users = max(1, min(int(self._cfg("showcase_min_users", 2)), 50))
        except (TypeError, ValueError):
            min_users = 2
        calendar = self._calendar_for(today)
        for group_id, origin in origins.items():
            ranked = []
            for tt in self._group_timetables(group_id):
                if tt.leave_on(today):
                    continue
                minutes = sum(
                    max((minutes_of(e) or 0) - (minutes_of(s) or 0), 0)
                    for _c, s, e in day_courses(tt, today, calendar)
                )
                if minutes >= min_minutes:
                    ranked.append((minutes, tt.owner_name or tt.owner_id))
            if len(ranked) < min_users or not self._claim_broadcast("showcase", group_id, today):
                continue
            ranked.sort(reverse=True)
            subtitle = (
                f"{today:%m/%d} · 满 {min_minutes / 60:.0f} 小时以上"
                f" · 共 {len(ranked)} 人"
            )
            paths = self._render_rank_card(
                "🌙 今日满课榜",
                subtitle,
                [
                    {
                        "name": name,
                        "label": f"#{index}",
                        "main": f"{minutes / 60:.1f} 小时",
                        "sub": "",
                    }
                    for index, (minutes, name) in enumerate(ranked[:20], 1)
                ],
                day=today,
            )
            image_chain = self._rank_image_chain(paths)
            lines = ["🌙 今日满课榜", f"{today:%m/%d} · 共 {len(ranked)} 人"]
            for index, (minutes, name) in enumerate(ranked[:10], 1):
                lines.append(f"{index}. {name} · {minutes / 60:.1f} 小时")
            text_chain = MessageChain().message("\n".join(lines))
            delivered, failures = await self._send_broadcast(
                "showcase", group_id, today, origin, [image_chain, text_chain], "满课榜"
            )
            if not delivered and failures < 3:
                self._release_broadcast("showcase", group_id)

    async def _run_recap(self, now: datetime, origins: dict[str, str]) -> None:
        if not bool(self._cfg("recap_enabled", False)):
            return
        today = now.date()
        now_min = now.hour * 60 + now.minute
        try:
            weekday = max(1, min(int(self._cfg("recap_weekday", 5)), 7))
        except (TypeError, ValueError):
            weekday = 5
        if not self._in_broadcast_window(
            str(self._cfg("recap_time", "21:00") or "21:00"), "21:00", now_min
        ):
            return
        # 假期内跳过常规榜，前夜和常规星期重合也只走一次发送流程。
        if self._break_on(today):
            return
        tomorrow = today + timedelta(days=1)
        name = self._break_on(tomorrow)
        if today.isoweekday() != weekday and not name:
            return
        note = f"明天 {tomorrow:%m/%d} 起放假（{name}）" if name else ""
        key = self._break_key(tomorrow, name) if name else ""
        mode = str(self._cfg("recap_mode", "week") or "week")
        if mode not in ("week", "month"):
            mode = "week"
        try:
            top_n = max(1, min(int(self._cfg("recap_top", 5)), 20))
        except (TypeError, ValueError):
            top_n = 5
        label = "本月" if mode == "month" else "本周"
        for group_id, origin in origins.items():
            ranked = []
            for tt in self._group_timetables(group_id):
                hours = self._period_hours(tt, mode, today)
                if hours > 0:
                    ranked.append((hours, tt.owner_name or tt.owner_id))
            if len(ranked) < 2 or not self._claim_broadcast("recap", group_id, today):
                continue
            ranked.sort(reverse=True)
            subtitle = f"截至 {today:%m/%d} · {label}实际在课时长"
            paths = self._render_rank_card(
                f"📊 {label}累计上课榜",
                subtitle,
                [
                    {
                        "name": name,
                        "label": f"#{index}",
                        "main": f"{hours:.1f} 小时",
                        "sub": "",
                    }
                    for index, (hours, name) in enumerate(ranked[:top_n], 1)
                ],
                day=today, dismissal_key=key, note=note,
            )
            image_chain = self._rank_image_chain(paths)
            lines = [f"📊 {label}累计上课榜", f"截至 {today:%m/%d}"]
            for index, (hours, name) in enumerate(ranked[:top_n], 1):
                lines.append(f"#{index} {name} · {hours:.1f} 小时")
            if note:
                lines.append(note)
            text_chain = MessageChain().message("\n".join(lines))
            delivered, failures = await self._send_broadcast(
                "recap", group_id, today, origin, [image_chain, text_chain], "累计榜"
            )
            if not delivered and failures < 3:
                self._release_broadcast("recap", group_id)

    # ---------------------------------------------------------- 请假 / 调课 / 调休

    def _parse_cmd_date(self, text: str, today: date | None = None) -> date | None:
        today = today or self._now().date()
        token = (text or "").strip()
        if not token:
            return None
        m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})", token)
        if m:
            try:
                return date(today.year, int(m.group(1)), int(m.group(2)))
            except ValueError:
                return None
        return parse_query_date(token, today)

    def _take_dates(
        self, tokens: list[str], today: date
    ) -> tuple[list[date], list[str]]:
        dates: list[date] = []
        rest: list[str] = []
        range_re = re.compile(
            r"^\s*(\d{1,4}[/.-]\d{1,2}(?:[/.-]\d{1,4})?)"
            r"\s*(?:到|至|~|～|—|–|-)\s*"
            r"(\d{1,4}[/.-]\d{1,2}(?:[/.-]\d{1,4})?)\s*$"
        )
        for token in tokens:
            if len(dates) < 2:
                match = range_re.match(token)
                if match:
                    first = self._parse_cmd_date(match.group(1), today)
                    second = self._parse_cmd_date(match.group(2), today)
                    if first and second:
                        dates.extend([first, second])
                        continue
                parsed = self._parse_cmd_date(token, today)
                if parsed is not None:
                    dates.append(parsed)
                    continue
                parts = re.split(r"\s*(?:到|至|~|～|—|–)\s*", token)
                if len(parts) == 2:
                    first = self._parse_cmd_date(parts[0], today)
                    second = self._parse_cmd_date(parts[1], today)
                    if first and second:
                        dates.extend([first, second])
                        continue
            rest.append(token)
        return dates, rest

    async def _h_leave(self, event, args: str):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        today = self._now().date()
        tokens = [t for t in re.split(r"\s+", args.strip()) if t]
        dates, rest = self._take_dates(tokens, today)
        if not dates:
            start = end = today
            reason = args.strip()
        else:
            start, end = min(dates), max(dates)
            reason = " ".join(rest).strip()
        if end < start:
            start, end = end, start
        if (end - start).days > 120:
            yield event.plain_result("请假范围太长了，最多 120 天。")
            return
        tt.leaves = [
            item
            for item in tt.leaves
            if not (
                str(item.get("start") or "") <= end.isoformat()
                and str(item.get("end") or item.get("start") or "") >= start.isoformat()
            )
        ]
        tt.leaves.append(
            {"start": start.isoformat(), "end": end.isoformat(), "reason": reason}
        )
        await self._save()
        span = f"{start:%m/%d}" if start == end else f"{start:%m/%d} - {end:%m/%d}"
        yield event.plain_result(
            f"📝 已登记请假：{span}{f'（{reason}）' if reason else ''}。\n"
            "查询和「在上」会优先显示请假；发送 /课表 销假 可取消。"
        )

    async def _h_leave_cancel(self, event, args: str):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        today = self._now().date()
        target = self._parse_cmd_date(args.strip(), today) if args.strip() else today
        if target is None:
            yield event.plain_result("日期没看懂，示例：/课表 销假 9/10")
            return
        key = target.isoformat()
        kept = [
            item
            for item in tt.leaves
            if not (
                str(item.get("start") or "") <= key
                <= str(item.get("end") or item.get("start") or "")
            )
        ]
        if len(kept) == len(tt.leaves):
            yield event.plain_result(f"{target:%m/%d} 没有请假记录。")
            return
        tt.leaves = kept
        await self._save()
        yield event.plain_result(f"已取消 {target:%m/%d} 的请假。")

    def _add_adjustment(
        self,
        tt: Timetable,
        source_day: date,
        target_day: date,
        course_filter: str = "",
        swap: bool = False,
    ) -> tuple[list[dict], int]:
        """把某天的课程快照写入 adjustments；命令和 WebUI 共用。"""
        if source_day == target_day:
            raise ValueError("原日期和目标日期不能是同一天。")
        calendar = self._calendar_for(source_day)
        items = day_entries(tt, source_day, calendar)
        if course_filter:
            items = [item for item in items if course_filter in item.course.name]
        if not items:
            label = f"「{course_filter}」" if course_filter else ""
            raise ValueError(f"{source_day:%m/%d} 没有{label}课程可调。")

        snapshot = [
            {"name": item.course.name, "start": item.start, "end": item.end}
            for item in items
        ]
        target_items = []
        if swap:
            target_calendar = self._calendar_for(target_day)
            target_items = day_entries(tt, target_day, target_calendar)
            if course_filter:
                target_items = [
                    item for item in target_items if course_filter in item.course.name
                ]
        created_at = self._now().isoformat(timespec="seconds")
        tt.adjustments.append(
            {
                "from_date": source_day.isoformat(),
                "to_date": target_day.isoformat(),
                "course": course_filter,
                "courses": snapshot,
                "created_at": created_at,
            }
        )
        if target_items:
            tt.adjustments.append(
                {
                    "from_date": target_day.isoformat(),
                    "to_date": source_day.isoformat(),
                    "course": course_filter,
                    "courses": [
                        {
                            "name": item.course.name,
                            "start": item.start,
                            "end": item.end,
                        }
                        for item in target_items
                    ],
                    "created_at": created_at,
                }
            )
        return snapshot, len(target_items)

    async def _h_adjust(self, event, args: str):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        text = args.strip()
        if text in ("清空", "清除", "重置"):
            count = len(tt.adjustments)
            tt.adjustments = []
            await self._save()
            yield event.plain_result(f"已清空 {count} 条调课记录。")
            return

        today = self._now().date()
        if text.startswith(("撤销", "撤回", "undo")):
            undo_rest = re.sub(r"^(?:撤销|撤回|undo)\s*", "", text, flags=re.I).strip()
            if undo_rest:
                target = self._parse_cmd_date(undo_rest, today)
                if target is None:
                    yield event.plain_result("日期没看懂，示例：/课表 调课 撤销 9/10")
                    return
                key = target.isoformat()
                kept = [
                    item
                    for item in tt.adjustments
                    if item.get("from_date") != key and item.get("to_date") != key
                ]
                removed = len(tt.adjustments) - len(kept)
                if not removed:
                    yield event.plain_result(f"{target:%m/%d} 没有调课记录。")
                    return
                tt.adjustments = kept
                await self._save()
                yield event.plain_result(f"已撤销 {target:%m/%d} 相关的 {removed} 条调课记录。")
                return
            if not tt.adjustments:
                yield event.plain_result("没有可撤销的调课记录。")
                return
            tt.adjustments.pop()
            await self._save()
            yield event.plain_result("已撤销最近一条调课记录。")
            return

        tokens = [t for t in re.split(r"\s+", text) if t]
        swap = any(t in ("互换", "交换", "swap") for t in tokens)
        dates, rest = self._take_dates(
            [t for t in tokens if t not in ("互换", "交换", "swap")], today
        )
        if len(dates) < 2:
            yield event.plain_result(
                "格式：/课表 调课 [课程] 原日期 目标日期 [互换]\n"
                "例：/课表 调课 9/10 9/12（把 9/10 全部课移到 9/12）\n"
                "　　/课表 调课 高等数学 9/10 9/12\n"
                "　　/课表 调课 9/10 9/12 互换\n"
                "撤销：/课表 调课 撤销 [日期]"
            )
            return
        source_day, target_day = dates[0], dates[1]
        course_filter = " ".join(rest).strip()
        try:
            snapshot, swapped = self._add_adjustment(
                tt, source_day, target_day, course_filter, swap
            )
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        await self._save()
        names = "、".join(item["name"] for item in snapshot)
        msg = f"🔁 已把 {source_day:%m/%d} 的 {names} 调到 {target_day:%m/%d}。"
        if swapped:
            msg += f"\n同时把 {target_day:%m/%d} 的 {swapped} 节课换回 {source_day:%m/%d}。"
        yield event.plain_result(msg)

    @staticmethod
    def _holidays_text(tt: Timetable) -> str:
        items = sorted(tt.holidays, key=lambda it: it["start"])
        if not items:
            return "你还没有自定义放假。添加：/课表 放假 12/30 元旦（区间用 12/30-1/1 春节）"
        rows = [f"🏖 我的自定义放假（{len(items)}）"]
        for item in items:
            start = date.fromisoformat(item["start"])
            end = date.fromisoformat(item["end"])
            span = "当天" if start == end else f"{start:%m/%d} – {end:%m/%d}"
            days = (end - start).days + 1
            rows.append(f"· {span}「{item['name']}」" + ("" if days == 1 else f" 共 {days} 天"))
        rows.append("取消：/课表 放假 删除 <日期或名称>")
        return "\n".join(rows)

    @staticmethod
    def _add_tt_holiday(tt: Timetable, start: date, end: date, name: str) -> list[dict]:
        """添加到自己的课表，自动替换区间重叠的旧条目；返回被替换的。"""
        replaced = [
            it for it in tt.holidays
            if not (date.fromisoformat(it["end"]) < start or date.fromisoformat(it["start"]) > end)
        ]
        tt.holidays = [
            it for it in tt.holidays if it not in replaced
        ] + [{"start": start.isoformat(), "end": end.isoformat(), "name": name}]
        return replaced

    def _remove_tt_holiday(self, tt: Timetable, key: str) -> dict | None:
        """按日期（覆盖即匹配）或名称精确删除。"""
        target = parse_query_date(key, self._now().date())
        for idx, item in enumerate(tt.holidays):
            start = date.fromisoformat(item["start"])
            end = date.fromisoformat(item["end"])
            hit = (target is not None and start <= target <= end) or item["name"] == key
            if hit:
                removed = tt.holidays.pop(idx)
                tt.invalidate_index()
                return removed
        return None

    async def _h_holiday(self, event, args: str):
        """自定义放假：/课表 放假 [日期|起-止] 名称；不带参数看列表；删除 <日期/名称> 取消。

        只对自己生效：假期挂在请求者的课表上，不影响群友。
        """
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result(ONBOARDING_TEXT)
            return
        args = (args or "").strip()
        if not args:
            yield event.plain_result(self._holidays_text(tt))
            return

        tokens = [t for t in re.split(r"\s+", args) if t]
        if tokens[0] in ("删除", "删", "取消", "del", "remove", "cancel"):
            key = " ".join(tokens[1:]).strip()
            if not key:
                yield event.plain_result(
                    "用法：/课表 放假 删除 <日期或名称>，例如 /课表 放假 删除 12/30"
                )
                return
            removed = self._remove_tt_holiday(tt, key)
            if removed:
                await self._save()
                yield event.plain_result(
                    f"🏖 已取消假期「{removed['name']}」（{removed['start']} ~ {removed['end']}），"
                    "这些日期恢复按课表上课。"
                )
            else:
                yield event.plain_result(
                    "没有找到匹配的假期。发送 /课表 放假 查看当前列表。"
                )
            return

        # 添加：依次解析日期 token（支持单日 / 两日期 / a-b 区间），剩余为名称
        today = self._now().date()
        start = end = None
        name_tokens: list[str] = []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            # 区间优先：parse_date 对 “11/21-11/22” 这类串会宽松解析成 11/21
            if re.search(r"[-~—]", token):
                m = re.match(r"^([^~—\-]+)\s*[-~—]\s*(.+)$", token)
                if m:
                    left = parse_query_date(m.group(1), today)
                    right = parse_query_date(m.group(2), today)
                    if left and right:
                        start, end = left, right
                        index += 1
                        name_tokens = tokens[index:]
                        break
            parsed = parse_query_date(token, today)
            if parsed is not None:
                if start is None:
                    start = parsed
                    index += 1
                    continue
                if end is None:
                    end = parsed
                    index += 1
                    continue
                # 三个日期以上不太合理，剩余当名称
            name_tokens = tokens[index:]
            break
        if start is None:
            yield event.plain_result(
                "日期没看懂。用法：/课表 放假 12/30 元旦，或 /课表 放假 12/30-1/1 春节"
            )
            return
        if end is None:
            end = start
        if end < start:
            start, end = end, start
        name = "".join(name_tokens).strip() or " ".join(name_tokens).strip()
        if not name:
            yield event.plain_result("缺少假期名称。用法：/课表 放假 12/30 元旦")
            return
        if len(name) > 20:
            yield event.plain_result("假期名称太长了（20 字以内）。")
            return
        if (end - start).days > 60:
            yield event.plain_result("一次最多放 60 天…超过的话请分两次添加。")
            return
        replaced = self._add_tt_holiday(tt, start, end, name)
        tt.invalidate_index()
        await self._save()
        days = (end - start).days + 1
        span = f"{start:%m/%d}" if start == end else f"{start:%m/%d} – {end:%m/%d}"
        lines = [
            f"🏖 已放假「{name}」：{span}" + ("" if days == 1 else f"，共 {days} 天"),
            "期间你的课表按无课处理，早八推送不再提醒你；群友不受影响。",
        ]
        if replaced:
            lines.append("♻️ 已替换重叠的：" + "、".join(f"「{it['name']}」" for it in replaced))
        lines.append(f"取消：/课表 放假 删除 {start:%m/%d}")
        yield event.plain_result("\n".join(lines))

    async def _h_makeup(self, event, args: str):
        tt = self._own_tt(event)
        if not tt:
            yield event.plain_result("你还没有绑定课表。发送 /课表 导入 <文件/链接/口令> 即可，或 /课表 帮助 导入 查看教程。")
            return
        today = self._now().date()
        text = args.strip()
        if not text:
            # 年末需要接上次年的元旦，年初也保留最近三天的记录。
            rows = []
            sources = []
            start = today - timedelta(days=3)
            for day, calendar in self._calendar_days(start, today + timedelta(days=365)):
                if calendar is None or day.isoformat() not in calendar.days:
                    continue
                if calendar.source and calendar.source not in sources:
                    sources.append(calendar.source)
                off = calendar.is_off(day)
                name = calendar.label(day) or ("法定假日" if off else "调休补班")
                sub = f"{day:%Y-%m-%d} {weekday_cn(day)}"
                if not off:
                    weekday = tt.makeup_weekday(day, calendar.makeup_weekdays)
                    sub += f" · 按周{'一二三四五六日'[weekday - 1]}课表"
                rows.append({"name": name, "label": "放假" if off else "补班",
                             "type": 1 if off else 2, "sub": sub})
                if len(rows) == 10:
                    break
            source = "、".join(sources)
            if rows:
                subtitle = f"今天 {today:%m/%d} {weekday_cn(today)}"
                if source:
                    subtitle += f" · 来源 {source}"
                paths = self._render_rank_card("📅 节假日与调休", subtitle, rows, day=today)
                if paths and await self._send_image_pages(event, paths, title="节假日与调休"):
                    return
            lines = ["📅 国务院节假日 / 调休"]
            if not rows:
                lines.append("本地缓存中暂无近期节假日和补班记录。")
            for row in rows:
                lines.append(f"{row['sub']} {row['name']} · {row['label']}")
            if source:
                lines.append(f"数据来源：{source}")
            if tt.makeup_days:
                lines.append("\n你的补班设置：")
                for day, weekday in sorted(tt.makeup_days.items()):
                    lines.append(
                        f"{day} → 按周{'一二三四五六日'[weekday - 1]}课表"
                    )
            global_map = self._makeup_map()
            if global_map:
                lines.append("\n全局补班映射：")
                for day, weekday in sorted(global_map.items()):
                    lines.append(
                        f"{day} → 按周{'一二三四五六日'[weekday - 1]}课表"
                    )
            lines.append("\n设置补班：/课表 调休 9/27 周一")
            yield event.plain_result("\n".join(lines))
            return

        tokens = [t for t in re.split(r"\s+", text) if t]
        target = self._parse_cmd_date(tokens[0], today) if tokens else None
        if target is None:
            yield event.plain_result("日期没看懂，示例：/课表 调休 9/27 周一")
            return
        if len(tokens) >= 2 and tokens[1] in ("清", "取消", "删除"):
            if tt.makeup_days.pop(target.isoformat(), None) is None:
                yield event.plain_result(f"{target:%m/%d} 没有补班设置。")
            else:
                await self._save()
                yield event.plain_result(f"已取消 {target:%m/%d} 的补班设置。")
            return
        weekday = parse_day(tokens[1]) if len(tokens) >= 2 else None
        if weekday is None:
            yield event.plain_result("星期没看懂，示例：/课表 调休 9/27 周一")
            return
        tt.makeup_days[target.isoformat()] = weekday
        await self._save()
        yield event.plain_result(
            f"✅ {target:%Y/%m/%d} 将按周{'一二三四五六日'[weekday - 1]}课表上课。"
        )

    async def _h_countdown(self, event):
        """假期倒计时：优先算最近的法定假期，另外附带控制台维护的重要日期。"""
        today = self._now().date()
        lines = ["🏖 假期倒计时"]

        # 自己的自定义放假（只对自己生效）优先展示
        tt = self._own_tt(event)
        mine = sorted(
            (it for it in tt.holidays if it["end"] >= today.isoformat()),
            key=lambda it: it["start"],
        ) if tt else []
        if mine:
            first = mine[0]
            start = date.fromisoformat(first["start"])
            days = (start - today).days
            when = "就是今天" if days == 0 else f"还有 {days} 天"
            lines.append(f"🏖 {first['name']} · {start:%m/%d}（自己）· {when}")
            if len(mine) > 1:
                lines.append(f"   另有 {len(mine) - 1} 条自定义放假，/课表 放假 查看")

        # 最近的法定假期：跨年扫描节假日缓存，最多看一年
        next_off = None
        next_name = ""
        for offset in range(0, 366):
            day = today + timedelta(days=offset)
            calendar = self._holidays.get(day.year) or self._load_holiday_cache(day.year)
            if calendar is None or not calendar.days:
                continue
            if calendar.is_off(day):
                next_off = day
                next_name = calendar.label(day) or "假期"
                break
        if next_off is not None:
            days = (next_off - today).days
            when = "就是今天" if days == 0 else f"还有 {days} 天"
            lines.append(f"🏮 {next_name} · {next_off:%m/%d} {weekday_cn(next_off)} · {when}")
        else:
            lines.append("🏮 暂时没有查到下一个法定假期，可在控制台刷新节假日缓存。")

        upcoming = [item for item in self._events if item["date"] >= today.isoformat()]
        if upcoming:
            lines.append("")
            lines.append("📅 其他重要日期")
            for item in upcoming[:12]:
                day = date.fromisoformat(item["date"])
                days = (day - today).days
                when = "就是今天" if days == 0 else f"还有 {days} 天"
                lines.append(f"{day:%m/%d} {weekday_cn(day)} · {item['name']} · {when}")
        yield event.plain_result("\n".join(lines))

    # ---------------------------------------------------------- WebUI 控制台

    def _register_web_apis(self) -> None:
        register = getattr(self.context, "register_web_api", None)
        if not callable(register):
            return
        routes = (
            ("overview", self._api_overview, ["GET"], "课表概览"),
            ("timetables", self._api_timetables, ["GET"], "课表列表"),
            ("timetable", self._api_timetable, ["GET"], "课表详情"),
            ("sections", self._api_sections, ["GET"], "默认作息"),
            ("timetable/save", self._api_timetable_save, ["POST"], "新增/保存课表"),
            ("timetable/delete", self._api_timetable_delete, ["POST"], "删除课表"),
            ("import", self._api_import, ["POST"], "导入课表"),
            ("events", self._api_events_get, ["GET"], "重要日期"),
            ("events/save", self._api_events_save, ["POST"], "保存重要日期"),
            ("backup", self._api_backup, ["GET"], "导出全部数据"),
            ("restore", self._api_restore, ["POST"], "恢复备份"),
            ("settings", self._api_settings, ["GET"], "读取设置"),
            ("settings/save", self._api_settings_save, ["POST"], "保存设置"),
            ("background", self._api_background, ["POST"], "上传/清除卡片背景图"),
            ("holidays", self._api_holidays, ["GET"], "节假日"),
            ("holidays/refresh", self._api_holidays_refresh, ["POST"], "刷新节假日"),
            ("live", self._api_live, ["GET"], "当前状态"),
        )
        for route, handler, methods, desc in routes:
            try:
                register(
                    f"/{PLUGIN_NAME}/page/{route}", handler, methods, desc
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[{PLUGIN_NAME}] 注册 Web API {route} 失败: {exc}")

    @staticmethod
    def _web_request():
        try:
            from astrbot.api.web import request
        except Exception:  # noqa: BLE001
            from quart import request
        return request

    @classmethod
    def _query(cls, name: str, default: str = "") -> str:
        req = cls._web_request()
        for attr in ("args", "query"):
            source = getattr(req, attr, None)
            if source is not None and name in source:
                return str(source.get(name) or default)
        return default

    @classmethod
    async def _json_body(cls, default=None):
        fallback = default if default is not None else {}
        req = cls._web_request()
        get_json = getattr(req, "get_json", None)
        if callable(get_json):
            try:
                payload = await get_json(silent=True)
            except TypeError:
                payload = await get_json()
            if payload is not None:
                return payload
        else:
            json_method = getattr(req, "json", None)
            if callable(json_method):
                try:
                    payload = await json_method(default=fallback)
                except TypeError:
                    payload = await json_method()
                if payload is not None:
                    return payload
        body = getattr(req, "body", None)
        return body if body is not None else fallback

    def _ok(self, data):
        return {"status": "ok", "data": data}

    def _err(self, message: str, status_code: int = 400):
        return {"status": "error", "message": message}, status_code

    def _tt_summary(self, key: str, tt: Timetable) -> dict:
        return {
            "key": key,
            "owner_id": tt.owner_id,
            "owner_name": tt.owner_name,
            "avatar": self._avatar_url(tt.owner_id),
            "name": tt.name,
            "term_start": tt.term_start,
            "total_weeks": tt.total_weeks,
            "timezone": tt.timezone,
            "source": tt.source,
            "course_count": len(tt.courses),
            "groups": tt.groups,
            "notify_enabled": tt.notify_enabled,
            "leave_count": len(tt.leaves),
            "adjustment_count": len(tt.adjustments),
            "makeup_count": len(tt.makeup_days),
        }

    async def _api_overview(self):
        try:
            now = self._now()
            today = now.date()
            records = self.store.all()
            timetables = list(records.values())
            calendar = self._calendar_for(today)
            statuses = everyone_entries(
                timetables,
                now,
                holiday=calendar,
                statuses=[self._status_for(tt, now) for tt in timetables],
            )
            counts = {label: 0 for label in STATUS_LABEL.values()}
            for entry in statuses:
                counts[entry["label"]] = counts.get(entry["label"], 0) + 1
            # 群下拉用的选项：群号 + 每群人数（含未绑定群）
            group_counts: dict[str, int] = {}
            for tt in timetables:
                gids = [str(g) for g in tt.groups if g] or [""]
                for gid in dict.fromkeys(gids):
                    group_counts[gid] = group_counts.get(gid, 0) + 1
            group_options = [
                {"id": gid or "__none__", "name": f"群 {gid}" if gid else "未绑定群", "count": n}
                for gid, n in sorted(
                    group_counts.items(),
                    key=lambda item: (item[0] == "", int(item[0]) if item[0].isdigit() else 10**18, item[0]),
                )
            ]
            return self._ok(
                {
                    "users": len(records),
                    "courses": sum(len(tt.courses) for tt in records.values()),
                    "groups": len(self._group_origins()),
                    "group_options": group_options,
                    "today": today.isoformat(),
                    "weekday": weekday_cn(today),
                    "status_counts": counts,
                    "holiday": {
                        "name": calendar.label(today) if calendar else "",
                        "off": calendar.is_off(today) if calendar else False,
                        "workday": calendar.is_workday(today) if calendar else False,
                        "source": calendar.source if calendar else "",
                    },
                    "config": {
                        "store_teacher": False,
                        "store_location": self._store_location(),
                        "show_location": self._show_location(),
                        "everyone_image": self._image_enabled("everyone_image"),
                        "help_image": self._image_enabled("help_image"),
                    },
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] overview API 失败")
            return self._err(str(exc), 500)

    async def _api_timetables(self):
        try:
            query = self._query("q").strip().lower()
            group_id = self._query("group").strip()
            rows = []
            for key, tt in self.store.all().items():
                if query and query not in " ".join(
                    (key, tt.owner_id, tt.owner_name, tt.name)
                ).lower():
                    continue
                # 群聊筛选：空串表示全部；未绑定群用 "__none__" 选出
                if group_id == "__none__":
                    if tt.groups:
                        continue
                elif group_id and group_id not in [str(g) for g in tt.groups]:
                    continue
                rows.append(self._tt_summary(key, tt))
            rows.sort(key=lambda item: (item["owner_name"] or item["key"]))
            return self._ok({"items": rows, "total": len(rows)})
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _api_timetable(self):
        try:
            key = self._query("key").strip()
            tt = self.store.get(key)
            if tt is None:
                return self._err("课表不存在", 404)
            return self._ok({"key": key, **tt.to_dict()})
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    def _course_from_api(self, raw: dict) -> Course | None:
        if not isinstance(raw, dict):
            return None
        name = str(raw.get("name") or "").strip()
        day = _safe_int(raw.get("day"), 0)
        if not name or not 1 <= day <= 7:
            return None
        weeks = parse_weeks(raw.get("weeks")) or []
        if not weeks:
            # 周次留空会让这门课永远不显示，按整学期兜底而不是静默丢弃
            weeks = list(range(1, max(_safe_int(raw.get("total_weeks"), 20), 1) + 1))
        start = parse_time(raw.get("start")) or ""
        end = parse_time(raw.get("end")) or ""
        start_section = _safe_int(raw.get("start_section"), 0) or None
        end_section = _safe_int(raw.get("end_section"), 0) or None
        if start_section and not end_section:
            end_section = start_section
        if not start and not start_section:
            return None
        if start and not end:
            return None
        return Course(
            name=name,
            day=day,
            weeks=weeks,
            start=start,
            end=end,
            start_section=start_section,
            end_section=end_section,
            location=str(raw.get("location") or "").strip(),
            teacher=str(raw.get("teacher") or "").strip(),
        )

    @staticmethod
    def _clean_leaves(raw) -> list[dict]:
        result = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            start = parse_date(item.get("start"))
            if start is None:
                continue
            end = parse_date(item.get("end")) or start
            if end < start:
                start, end = end, start
            result.append(
                {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "reason": str(item.get("reason") or "")[:120],
                }
            )
        return result

    @staticmethod
    def _clean_adjustments(raw) -> list[dict]:
        result = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            source = parse_date(item.get("from_date"))
            target = parse_date(item.get("to_date"))
            if source is None or target is None or source == target:
                continue
            courses = []
            for course in item.get("courses") or []:
                if not isinstance(course, dict):
                    continue
                name = str(course.get("name") or "").strip()
                start = parse_time(course.get("start")) or ""
                end = parse_time(course.get("end")) or ""
                if name and start and end:
                    courses.append({"name": name, "start": start, "end": end})
            if not courses:
                continue
            result.append(
                {
                    "from_date": source.isoformat(),
                    "to_date": target.isoformat(),
                    "course": str(item.get("course") or "").strip(),
                    "courses": courses,
                    "created_at": str(item.get("created_at") or ""),
                }
            )
        return result

    @staticmethod
    def _clean_makeup_days(raw) -> dict[str, int]:
        result = {}
        for key, value in (raw.items() if isinstance(raw, dict) else []):
            day = parse_date(key)
            weekday = _safe_int(value, 0)
            if day is not None and 1 <= weekday <= 7:
                result[day.isoformat()] = weekday
        return result

    @staticmethod
    def _clean_groups(raw) -> tuple[list[str], dict[str, str]]:
        groups = []
        for item in raw if isinstance(raw, list) else []:
            group_id = str(item or "").strip()
            if group_id and group_id not in groups:
                groups.append(group_id)
        return groups[:50], {}

    @staticmethod
    def _api_identity(payload: dict) -> tuple[tuple[str, str, str], str | None]:
        """解析并校验 key / 平台 / 用户 ID。

        返回 ((key, platform, owner_id), 错误文案)；校验通过时错误文案为 None。
        """
        owner_id = str(payload.get("owner_id") or "").strip()
        platform = str(payload.get("platform") or "aiocqhttp").strip() or "aiocqhttp"
        key = str(payload.get("key") or "").strip()
        if not key:
            if not owner_id:
                return ("", "", ""), "owner_id 不能为空"
            key = f"{platform}:{owner_id}"
        # 用户 ID 只允许数字/字母/-/_，特殊字符直接拒绝
        if not re.fullmatch(r"[0-9A-Za-z_-]{1,64}", owner_id):
            return ("", "", ""), "用户 ID 只能包含数字、字母、下划线和短横线"
        if not re.fullmatch(r"[0-9A-Za-z_-]{1,32}", platform):
            return ("", "", ""), "平台名不合法"
        if len(key) > 128 or any(ch in key for ch in "\r\n\t"):
            return ("", "", ""), "key 不合法"
        return (key, platform, owner_id), None

    def _api_base_fields(self, tt: Timetable, payload: dict) -> None:
        """把面板提交的基础字段套到课表副本上；作息清空视为恢复内置默认。"""
        if "sections" in payload:
            tt.sections = (
                parse_section_times(payload.get("sections")) or self._fallback_sections()
            )
        elif not tt.sections:
            tt.sections = self._fallback_sections()
        tt.name = str(payload.get("name") or tt.name or "我的课表")
        tt.owner_name = str(payload.get("owner_name") or tt.owner_name)
        term = parse_date(payload.get("term_start"))
        if term is not None:
            tt.term_start = monday_of(term).isoformat()
        tt.total_weeks = max(1, min(_safe_int(payload.get("total_weeks"), 20), 60))
        tt.timezone = str(payload.get("timezone") or tt.timezone or self._tz)
        tt.source = str(payload.get("source") or tt.source or "控制面板")

    def _api_group_bindings(self, tt: Timetable, payload: dict) -> None:
        """应用面板提交的群绑定与群会话 ID；只出现在 payload 里的键才覆盖。"""
        if "groups" in payload:
            tt.groups, _ = self._clean_groups(payload.get("groups"))
        if "group_origins" in payload:
            raw_origins = payload.get("group_origins")
            tt.group_origins = {
                str(group): str(origin)
                for group, origin in (
                    raw_origins.items() if isinstance(raw_origins, dict) else []
                )
                if str(group).strip() and str(origin).strip()
            }
            if tt.groups:
                tt.group_origins = {
                    group: origin
                    for group, origin in tt.group_origins.items()
                    if group in tt.groups
                }
        if "groups" in payload:
            tt.group_origins = {
                group: origin
                for group, origin in tt.group_origins.items()
                if group in tt.groups
            }

    def _api_new_adjustments(self, tt: Timetable, payload: dict) -> str | None:
        """应用面板新增的调课记录；格式错误返回错误文案，成功返回 None。"""
        for raw in payload.get("new_adjustments") or []:
            if not isinstance(raw, dict):
                continue
            source = parse_date(raw.get("from_date")) or self._parse_cmd_date(
                str(raw.get("from_date") or ""), self._now().date()
            )
            target = parse_date(raw.get("to_date")) or self._parse_cmd_date(
                str(raw.get("to_date") or ""), self._now().date()
            )
            if source is None or target is None:
                return "调课日期格式不对"
            try:
                self._add_adjustment(
                    tt,
                    source,
                    target,
                    str(raw.get("course") or "").strip(),
                    bool(raw.get("swap")),
                )
            except ValueError as exc:
                return str(exc)
        return None

    async def _api_timetable_save(self):
        try:
            payload = await self._json_body()
            if not isinstance(payload, dict):
                return self._err("请求内容不是对象")
            identity, error = self._api_identity(payload)
            if error:
                return self._err(error)
            key, platform, owner_id = identity
            old = self.store.get(key)
            term = parse_date(payload.get("term_start"))
            if term is None:
                return self._err("开学日期格式不对，示例：2026-09-07")
            raw_courses = payload.get("courses")
            if not isinstance(raw_courses, list):
                raw_courses = []
            courses = [
                course
                for course in (self._course_from_api(raw) for raw in raw_courses)
                if course is not None
            ]
            # 在副本上改，校验失败时不会污染内存里的旧课表
            tt = Timetable.from_dict(old.to_dict()) if old else Timetable(
                owner_id=owner_id or key.split(":", 1)[-1]
            )
            if owner_id and owner_id != tt.owner_id:
                # 用户 ID 改动必须同步换存档 key，否则按 id 查不到这份数据
                new_key = f"{platform}:{owner_id}"
                if new_key != key and self.store.get(new_key) is not None:
                    return self._err(f"用户 {owner_id} 已经有课表了，请先删除后再改 ID")
                tt.owner_id = owner_id
                if new_key != key:
                    if old:
                        self.store.delete(key)
                    key = new_key
                    old = self.store.get(key)
            self._api_base_fields(tt, payload)
            # 用户要求：教师一律不保存；地点可以保存，查询默认不显示
            for course in courses:
                course.teacher = ""
            if not self._store_location():
                for course in courses:
                    course.location = ""
            tt.courses = courses
            tt.invalidate_index()

            if "leaves" in payload:
                tt.leaves = self._clean_leaves(payload.get("leaves"))
            if "adjustments" in payload:
                tt.adjustments = self._clean_adjustments(payload.get("adjustments"))
            if "makeup_days" in payload:
                tt.makeup_days = self._clean_makeup_days(payload.get("makeup_days"))
            self._api_group_bindings(tt, payload)
            error = self._api_new_adjustments(tt, payload)
            if error:
                return self._err(error)

            self.store.put(key, tt)
            await self._save()
            return self._ok(self._tt_summary(key, tt))
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 保存课表失败")
            return self._err(str(exc), 500)

    async def _api_sections(self):
        """给控制台的作息编辑框预填内置默认作息。"""
        try:
            return self._ok(
                {
                    "items": [
                        {"index": s.index, "start": s.start, "end": s.end, "alias": s.alias}
                        for s in self._fallback_sections()
                    ]
                }
            )
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _api_timetable_delete(self):
        try:
            payload = await self._json_body()
            key = str((payload or {}).get("key") or "").strip()
            if not key:
                return self._err("key 不能为空")
            deleted = self.store.delete(key)
            if deleted is None:
                return self._err("课表不存在", 404)
            await self._save()
            return self._ok({"deleted": key})
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _api_import(self):
        try:
            payload = await self._json_body()
            if not isinstance(payload, dict):
                return self._err("请求内容不是对象")
            text = str(payload.get("text") or "").strip()
            if not text:
                return self._err("导入内容不能为空")
            owner_id = str(payload.get("owner_id") or "").strip()
            if not owner_id:
                return self._err("请填写用户 ID")
            if not re.fullmatch(r"[0-9A-Za-z_-]{1,64}", owner_id):
                return self._err("用户 ID 只能包含数字、字母、下划线和短横线")
            platform = str(payload.get("platform") or "aiocqhttp").strip() or "aiocqhttp"
            if not re.fullmatch(r"[0-9A-Za-z_-]{1,32}", platform):
                return self._err("平台名不合法")
            key = str(payload.get("key") or "").strip() or f"{platform}:{owner_id}"
            owner_name = str(payload.get("owner_name") or "").strip()
            try:
                key, tt, result, _removed = await self._import_for_user(
                    text,
                    owner_id=owner_id,
                    owner_name=owner_name,
                    key=key,
                    platform=platform,
                )
            except ImportFailure as exc:
                return self._err(str(exc))
            return self._ok(
                {
                    **self._tt_summary(key, tt),
                    "source": result.source,
                    "term_start": tt.term_start,
                    "distinct": len({c.name for c in tt.courses}),
                    "merged": result.merged,
                    "dropped": result.dropped,
                    "replaced_existing": bool(result.meta.get("replaced_existing")),
                    "warnings": list(result.warnings[:4]),
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] WebUI 导入失败")
            return self._err(str(exc), 500)

    async def _api_events_get(self):
        try:
            return self._ok({"items": list(self._events)})
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _api_events_save(self):
        try:
            payload = await self._json_body()
            if not isinstance(payload, dict):
                return self._err("请求内容不是对象")
            self._events = self._clean_events(payload.get("items"))
            self._save_events()
            return self._ok({"items": list(self._events)})
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _api_backup(self):
        try:
            return self._ok(
                {
                    "version": 1,
                    "plugin": PLUGIN_NAME,
                    "exported_at": self._now().isoformat(timespec="seconds"),
                    "users": {
                        key: tt.to_dict() for key, tt in self.store.all().items()
                    },
                    "events": list(self._events),
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 备份导出失败")
            return self._err(str(exc), 500)

    async def _api_restore(self):
        try:
            payload = await self._json_body()
            if not isinstance(payload, dict):
                return self._err("请求内容不是对象")
            # 新备份带 version；老备份没有这个字段，靠 users 结构兼容
            backup_version = payload.get("version")
            if backup_version is not None and _safe_int(backup_version, 0) != 1:
                return self._err(
                    f"备份版本不兼容（文件 version={backup_version}，本插件支持 1）"
                )
            plugin_name = str(payload.get("plugin") or "")
            if plugin_name and plugin_name != PLUGIN_NAME:
                return self._err(f"这不是本插件的备份文件（plugin={plugin_name}）")
            users = payload.get("users")
            if not isinstance(users, dict):
                return self._err("备份内容缺少 users 字段")
            items: dict[str, Timetable] = {}
            skipped = 0
            for key, value in users.items():
                if not isinstance(value, dict):
                    skipped += 1
                    continue
                try:
                    tt = Timetable.from_dict(value)
                except (TypeError, ValueError, KeyError):
                    skipped += 1
                    continue
                if not tt.owner_id:
                    tt.owner_id = str(key)
                items[str(key)] = tt
            if not items:
                return self._err("备份里没有可恢复的课表")
            self.store.replace(items)
            await self._save()
            events = payload.get("events")
            if isinstance(events, list):
                self._events = self._clean_events(events)
                self._save_events()
            return self._ok({"restored": len(items), "skipped": skipped})
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 恢复备份失败")
            return self._err(str(exc), 500)

    _SETTING_KEYS = (        "store_location",
        "show_location",
        "everyone_image",
        "avatar_enabled",
        "query_image",
        "query_holiday_reminder",
        "query_holiday_greeting",
        "query_holiday_image",
        "image_background",
        "image_background_dim",
        "image_scrim",
        "image_quality",
        "image_dark",
        "image_theme",
        "image_font",
        "festival_art",
        "festival_greeting",
        "help_image",
        "prefer_web_help",
        "image_width",
        "everyone_page_size",
        "everyone_hide_idle_over",
        "everyone_active_days",
        "session_scope_mode",
        "session_scope_list",
        "showcase_enabled",
        "showcase_time",
        "showcase_min_minutes",
        "showcase_min_users",
        "recap_enabled",
        "recap_weekday",
        "recap_time",
        "recap_mode",
        "recap_top",
        "holiday_enabled",
        "holiday_api_url",
        "holiday_cache_hours",
        "makeup_weekday_map",
        "early_enabled",
        "early_time",
        "early_max_start",
        "early_at",
        "early_image",
    )

    def _settings_view(self) -> dict:
        defaults = {
            "image_theme": "auto", "image_font": "auto",
            "festival_art": "illustration", "festival_greeting": "local",
        }
        return {
            key: self._cfg(
                key,
                defaults.get(
                    key,
                    False if key.startswith("query_holiday_") else None,
                ),
            )
            for key in self._SETTING_KEYS
        }

    def _set_config_value(self, key: str, value) -> None:
        try:
            self.config[key] = value
        except Exception:  # noqa: BLE001
            setattr(self.config, key, value)
        save_config = getattr(self.config, "save_config", None)
        if callable(save_config):
            save_config()

    async def _api_settings(self):
        try:
            return self._ok(self._settings_view())
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _api_settings_save(self):
        try:
            payload = await self._json_body()
            if not isinstance(payload, dict):
                return self._err("请求内容不是对象")
            bool_keys = {
                "store_location",
                "show_location",
                "everyone_image",
                "avatar_enabled",
                "query_image",
                "query_holiday_reminder",
                "query_holiday_greeting",
                "query_holiday_image",
                "image_dark",
                "help_image",
                "prefer_web_help",
                "showcase_enabled",
                "recap_enabled",
                "holiday_enabled",
                "early_image",
            }
            int_keys = {
                "image_width",
                "everyone_page_size",
                "everyone_hide_idle_over",
                "everyone_active_days",
                "image_background_dim",
                "image_scrim",
                "image_quality",
                "showcase_min_minutes",
                "showcase_min_users",
                "recap_weekday",
                "recap_top",
                "holiday_cache_hours",
            }
            for key in self._SETTING_KEYS:
                if key not in payload:
                    continue
                value = payload[key]
                if key in bool_keys:
                    value = bool(value)
                elif key in int_keys:
                    value = _safe_int(value, _safe_int(self._cfg(key, 0), 0))
                elif key == "recap_mode":
                    value = str(value) if str(value) in ("week", "month") else "week"
                elif key == "session_scope_mode":
                    value = (
                        str(value)
                        if str(value) in ("all", "whitelist", "blacklist")
                        else "all"
                    )
                elif key == "image_theme":
                    value = (
                        str(value)
                        if str(value) in ("auto", "fresh", "festival", "classic")
                        else "auto"
                    )
                elif key == "festival_art":
                    value = "legacy" if value == "legacy" else "illustration"
                elif key == "festival_greeting":
                    value = value if value in ("off", "local", "llm") else "local"
                elif key == "image_font":
                    value = (
                        str(value)
                        if str(value) in ("auto", "sans", "serif", "wenkai")
                        else "auto"
                    )
                else:
                    value = str(value or "")
                try:
                    self.config[key] = value
                except Exception:  # noqa: BLE001
                    setattr(self.config, key, value)
            save_config = getattr(self.config, "save_config", None)
            if callable(save_config):
                save_config()
            self._day_cache.clear()
            self._status_cache.clear()
            self._entries_cache.clear()
            self._makeup_text = None
            return self._ok(self._settings_view())
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _api_background(self):
        """上传/清除卡片背景图；图片存到数据目录 assets/background.png。"""
        try:
            payload = await self._json_body()
            if not isinstance(payload, dict):
                return self._err("请求内容不是对象")
            path = self._plugin_data_dir() / "assets" / "background.png"
            if payload.get("clear"):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
                self._set_config_value("image_background", "")
                return self._ok({"cleared": True, "path": ""})

            raw = payload.get("data")
            if not isinstance(raw, str) or not raw.strip():
                return self._err("没有收到图片数据")
            import base64

            try:
                data = base64.b64decode(raw.split(",", 1)[-1], validate=False)
            except Exception:  # noqa: BLE001
                return self._err("图片数据解码失败")
            if len(data) > 8 * 1024 * 1024:
                return self._err("图片太大，请控制在 8 MB 以内")
            from io import BytesIO

            from PIL import Image

            try:
                with Image.open(BytesIO(data)) as image:
                    image.load()
                    image = image.convert("RGB")
                    if max(image.size) > 2400:
                        image.thumbnail((2400, 2400), Image.LANCZOS)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    image.save(path, "PNG", optimize=True)
            except Exception as exc:  # noqa: BLE001
                return self._err(f"图片无法识别：{exc}")
            rel = path.relative_to(self._plugin_data_dir()).as_posix()
            self._set_config_value("image_background", rel)
            return self._ok({"path": rel, "size": path.stat().st_size})
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 背景图保存失败")
            return self._err(str(exc), 500)

    async def _api_holidays(self):
        try:
            year = _safe_int(self._query("year"), self._now().year)
            calendar = self._holidays.get(year) or self._load_holiday_cache(year)
            if calendar is None:
                return self._ok(
                    {"year": year, "source": "", "updated_at": "", "days": []}
                )
            days = [
                {
                    "date": day,
                    "name": str(item.get("name") or ""),
                    "off": bool(item.get("off")),
                }
                for day, item in sorted(calendar.days.items())
            ]
            return self._ok(
                {
                    "year": year,
                    "source": calendar.source,
                    "updated_at": calendar.updated_at,
                    "days": days,
                }
            )
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _api_holidays_refresh(self):
        try:
            payload = await self._json_body()
            year = _safe_int((payload or {}).get("year"), self._now().year)
            await self._refresh_holidays(year, force=True)
            calendar = self._holidays.get(year) or self._load_holiday_cache(year)
            if calendar is None:
                return self._err("节假日刷新失败，请检查网络或接口地址", 502)
            return self._ok(
                {
                    "year": year,
                    "source": calendar.source,
                    "updated_at": calendar.updated_at,
                    "count": len(calendar.days),
                }
            )
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    async def _live_entries(self, timetables, now: datetime, avatars=None) -> list[dict]:
        entries = self._cached_entries(
            "api",
            timetables,
            now,
            hide_idle_over=self._hide_idle_over(),
        )
        if avatars is None:
            avatars = await self._avatar_paths(timetables)
        else:
            avatars = dict(avatars)
        for tt in timetables:
            url = self._avatar_url(tt.owner_id)
            if url:
                avatars.setdefault(tt.owner_id, url)
        return [
            {**entry, "avatar": avatars.get(entry.get("owner_id", ""), "")}
            for entry in entries
        ]

    async def _api_live(self):
        try:
            group_id = self._query("group").strip()
            now = self._now()
            all_timetables = list(self.store.all().values())
            group_counts: dict[str, int] = {}
            for tt in all_timetables:
                gids = [str(gid) for gid in tt.groups if gid] or [""]
                for gid in dict.fromkeys(gids):
                    group_counts[gid] = group_counts.get(gid, 0) + 1
            group_options = [
                {"id": gid or "__none__", "name": f"群 {gid}" if gid else "未绑定群", "count": n}
                for gid, n in sorted(
                    group_counts.items(),
                    key=lambda item: (item[0] == "", int(item[0]) if item[0].isdigit() else 10**18, item[0]),
                )
            ]
            if group_id:
                timetables = [
                    tt for tt in all_timetables
                    if (not tt.groups if group_id == "__none__"
                        else group_id in [str(g) for g in tt.groups])
                ]
                entries = await self._live_entries(timetables, now)
                return self._ok(
                    {
                        "items": entries,
                        "total": len(entries),
                        "groups": [],
                        "group_options": group_options,
                    }
                )

            # 同一份课表可能绑了多个群，按群分组时会分别出现在每个群里；
            # 没有群记录的课表单独归到「未绑定群」。
            grouped: dict[str, list[Timetable]] = {}
            for tt in all_timetables:
                groups = [str(gid) for gid in tt.groups if gid]
                if not groups:
                    grouped.setdefault("", []).append(tt)
                for gid in dict.fromkeys(groups):
                    grouped.setdefault(gid, []).append(tt)

            def group_order(item):
                gid = item[0]
                return (gid == "", int(gid) if gid.isdigit() else 10**18, gid)

            avatars = await self._avatar_paths(all_timetables)
            payload_groups = []
            for gid, timetables in sorted(grouped.items(), key=group_order):
                items = await self._live_entries(timetables, now, avatars)
                payload_groups.append(
                    {
                        "id": gid,
                        "name": f"群 {gid}" if gid else "未绑定群",
                        "total": len(items),
                        "items": items,
                    }
                )

            flat = await self._live_entries(all_timetables, now, avatars)
            return self._ok(
                {
                    "items": flat,
                    "total": len(flat),
                    "groups": payload_groups,
                    "group_options": group_options,
                }
            )
        except Exception as exc:  # noqa: BLE001
            return self._err(str(exc), 500)

    # ---------------------------------------------------------- 提醒循环

    async def _notify_loop(self):
        last_day = ""
        while True:
            try:
                now = self._now()
                day_key = now.date().isoformat()
                if day_key != last_day:
                    last_day = day_key
                    self._warm_day_bucket(now.date())
                if self._cfg("notify_enabled", True):
                    await self._check_notifications()
                await self._check_scheduled_broadcasts(self._now())
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[{PLUGIN_NAME}] 提醒检查失败: {e}")
            interval = 60
            try:
                interval = max(30, min(int(self._cfg("notify_check_seconds", 60)), 600))
            except (TypeError, ValueError):
                pass
            await asyncio.sleep(interval)

    async def _check_notifications(self):
        now = self._now()
        changed = False
        for _key, tt in list(self.store.all().items()):
            if not tt.notify_enabled or tt.notify_minutes is None or not tt.notify_origin:
                continue
            tz = get_tz(tt.timezone)
            local_now = now.astimezone(tz)
            today = local_now.date()
            now_min = local_now.hour * 60 + local_now.minute
            if tt.leave_on(today):
                continue
            if tt.notified_date != today.isoformat():
                tt.notified_date = today.isoformat()
                tt.notified_keys = []
                changed = True

            for course, start, end in day_courses(
                tt, today, self._calendar_for(today)
            ):
                start_min = minutes_of(start)
                if start_min is None:
                    continue
                delta = start_min - now_min
                if delta < 0 or delta > tt.notify_minutes:
                    continue
                if is_abandoned(tt, course, start, today):
                    continue
                notify_key = f"{course.name}|{start}"
                if notify_key in tt.notified_keys:
                    continue
                note = tt.note_for(course.name)
                lines = [
                    "⏰ 上课提醒",
                    f"{course.name} {start}-{end}",
                ]
                if course.location and self._show_location():
                    lines.append(f"地点：{course.location}")
                if tt.notify_minutes == 0:
                    lines.append("现在开始上课")
                else:
                    lines.append(f"{fmt_minutes(delta)}后开始")
                if note:
                    lines.append(f"📝 {note}")
                try:
                    await self.context.send_message(
                        tt.notify_origin, MessageChain().message("\n".join(lines))
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[{PLUGIN_NAME}] 提醒发送失败 {_key}: {e}")
                    continue
                tt.notified_keys.append(notify_key)
                changed = True
        if changed:
            await self._save()
