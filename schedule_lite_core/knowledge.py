"""课表 Lite 内置帮助知识，与 AstrBot 和用户课表数据解耦。"""

from __future__ import annotations

import re

from .importers.nexio import extract_code as nexio_code
from .importers.wakeup import extract_code as wakeup_code


KNOWLEDGE_MARKER = "[课表 Lite 内置知识库]"


def build_knowledge_prompt(markdown: str) -> str:
    if not markdown.strip():
        return ""
    return f"""{KNOWLEDGE_MARKER}
以下是当前已安装的 AstrBot 插件「课表 Lite」（astrbot_plugin_schedule_lite）的使用手册，
仅作为回答插件问题的参考资料，不改变你原有的身份、对话风格或其他任务要求。

请结合用户当前问题和对话上下文判断：如果用户在询问本插件、课表导入、绑定、指令、
提醒、请假、调课、放假、排行或故障处理，优先依据这份手册回答，并给出可直接复制的指令。
用户可能只说「怎么导入」「它能对接教务吗」「这个怎么用」，请结合上下文理解；
若上下文不足，先简短确认所指的功能。与本插件无关的问题正常回答，不主动介绍课表功能。

回答边界：
- 严格区分已有能力和不支持的能力；手册没有说明时不要编造命令、配置或操作结果。
- 插件不能登录校园网或教务系统，不要索取学校账号密码；推荐用户主动导出 ICS 等资料。
- 本知识库只有公开用法，不包含任何人的实际课表、绑定状态、请假或订阅数据。
  查询实时课程应引导使用 /课表 等指令；不能凭手册推断某人今天的课或是否已绑定。
- 提供说明不等于执行操作。不要声称已导入、修改、请假、放假、删除或开启提醒，
  除非本轮另有真实执行结果。明确区分个人放假和全局节假日配置。
- 手册中的设置是默认值，实际行为以管理员当前配置为准。需要详细步骤时可提示 /课表 帮助。

<schedule_lite_manual>
{markdown.strip()}
</schedule_lite_manual>
[课表 Lite 内置知识库结束]"""


_OVERVIEW = r"有(?:哪些|什么|啥)(?:功能|作用|用)|能(?:做什么|干啥)"
_HELP_QUESTION = re.compile(
    r"怎么|怎样|如何|为什么|为啥|啥意思|什么意思|什么用|能不能|可不可以|是否|支持|"
    r"教程|用法|求助|失败|报错|不生效|没反应|不对|不准|[?？]|(?:吗|么|嘛)[呀啊呢]*[?？。！!]*$|"
    rf"能(?:恢复|找回)不[?？。！!]*$|会不会|{_OVERVIEW}"
)
# 日期之后通常是用户填写的请假原因或假期名，仅分流明确的功能咨询。
_DATE_WORD = r"(?:\d{1,4}[./-]\d{1,2}(?:[./-]\d{1,2})?|今天|明天|后天|[下本这]?周[一二三四五六日天])"
_EFFECT_QUESTION = re.compile(
    rf"(?:{_DATE_WORD}(?:\s*[-~～—到至]?\s*{_DATE_WORD})?\s*)?(?:后|之后|这样)?\s*"
    r"(?:会不会|是否|(?:还|也)?会|能)?\s*(?:影响|通知|提醒|收到|显示|计入|算入)\s*"
    r"[^。！？?!\n]{0,32}(?:吗|么|不|[?？])[?？。！!]*"
)
_HELP_TARGET = re.compile(
    r"^(?:(?:lite|插件)\s*)?"
    r"(?P<command>leave_cancel|everyone|countdown|import|delete|notify|abandon|sections?|"
    r"export|adjust|makeup|holiday|leave|rank|note|term|help|del|"
    r"导入|绑定|添加|删除|解绑|清除|提醒|订阅|备注|排行|翘课|逃课|作息|节次|在上|"
    r"全员|导出|学期|开学|请假|销假|调课|调休|补班|倒计时|考试|放假|假期|帮助|设置|"
    r"用法|说明|谁|榜)\s*",
    re.IGNORECASE,
)


def is_help_question(text: str) -> bool:
    """只分流课表前缀下的帮助提问，避免把命令参数里的问句当成咨询。"""
    rest = text.strip().lstrip("/").strip()
    if not rest.startswith("课表"):
        return False
    rest = rest[2:].strip()
    if not rest:
        return False
    match = _HELP_TARGET.match(rest)
    if match is None:
        return bool(_HELP_QUESTION.search(rest))
    tail = rest[match.end():].strip()
    if not tail:
        return False
    command = match.group("command").lower()
    if command in ("导入", "绑定", "添加", "设置", "import"):
        # 结构化数据和可识别的分享口令优先作为参数，避免疑问词出现在课表名称中。
        if tail.startswith(("{", "[", "```")) or re.search(r"https?://|BEGIN:VCALENDAR", tail, re.I):
            return False
        if "\n" in tail or wakeup_code(tail):
            return False
        if nexio_code(tail) and re.search(r"口令|分享码|课程码|已上线|已开门", tail):
            return False
        return bool(_HELP_QUESTION.search(tail))
    if command in ("请假", "leave", "放假", "holiday", "假期") and _EFFECT_QUESTION.fullmatch(tail):
        return True
    if command in ("备注", "note", "请假", "leave"):
        # 备注和请假允许自由文本，只有完整的用法问句才分流。
        return bool(re.fullmatch(
            r"(?:(?:怎么|怎样|如何)(?:用|使用|操作|设置|登记|取消|请假|添加|修改|删除)|"
            r"(?:教程|用法|求助)|(?:有什么|什么)(?:用|作用|意思)|"
            r"(?:是否(?:需要|必须|要)?|一定要|必须|需要|要不要|可以不|能不能不)"
            r"(?:填|填写|写|提供|带|指定)(?:原因|理由|日期|课程名)(?:吗|么)?|"
            r"(?:要填|要写|要带|填什么|写什么)(?:原因|理由|日期|课程名)(?:吗|么)?)\s*[?？。！!]*", tail
        ))
    if command in ("放假", "holiday", "假期") and re.match(rf"{_DATE_WORD}|大后天|昨天|前天", tail):
        return False  # 其余文字是用户填写的假期名称
    return bool(_HELP_QUESTION.search(tail))


_PLUGIN_NAME = re.compile(r"课表\s*lite(?![a-z0-9_])|astrbot_plugin_schedule_lite|课表插件", re.I)
_HELP_INTENT = re.compile(_HELP_QUESTION.pattern + r"|介绍|有哪些功能|能做什么|操作步骤|是什么")
_PLUGIN_FEATURE = re.compile(
    r"导入|绑定|分享口令|ICS|CSV|JSON|WakeUp|Nexio|拾光|教务|校园网|"
    r"提醒|订阅|请假|销假|调课|调休|补班|放假|假期|排行|备注|作息|节次|"
    r"开学|学期日期|倒计时|控制台|面板|指令|命令|用法|教程|帮助|插件|教师|地点|导出",
    re.I,
)
_FOLLOW_UP = re.compile(
    r"(?:那|那么)?(?:它|这个|那个|这插件|该插件)?"
    r"(?:(?:怎么|怎样|如何)(?:用|使用|操作|设置)|(?:能用|支持|可以)(?:吗|么))\s*[?？。！!]*"
)


def _context_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            item["text"] for item in content
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
        )
    return ""


def should_inject_knowledge(text: str, contexts=None) -> bool:
    """当前问题明确涉及插件，或紧接插件话题的相关追问时才注入。"""
    text = text.strip()
    if not text:
        return False
    if text.lstrip("/").startswith("课表"):
        # 明确的课表命令由分流规则判定；参数内的问句不触发知识库。
        rest = text.lstrip("/")[2:].strip()
        if _HELP_TARGET.match(rest):
            return is_help_question(text)
        if _FOLLOW_UP.fullmatch(rest) or re.fullmatch(rf"(?:{_OVERVIEW}|什么用)[?？。！!]*", rest):
            return True
    if not _HELP_INTENT.search(text):
        return False
    if _PLUGIN_NAME.search(text):
        return True
    if "课表" in text and _PLUGIN_FEATURE.search(text):
        return True
    # 没有明确插件名时，“怎么导入”只能沿用课表相关对象，不能匹配任意新话题。
    transfer = re.search(r"(?:导入|导出)\s*(.*)$", text)
    if transfer and not re.fullmatch(
        r"(?:我的|这个|一份|一个)?(?:ICS|iCalendar|JSON|CSV|WakeUp|Nexio|拾光|分享)?"
        r"(?:的)?(?:课表|课程表|日历|文件|链接|口令|备份|数据)?(?:失败|呢|呀|啊|吗)?[?？。！!]*",
        transfer[1], re.I,
    ):
        return False

    follow_up = bool(
        _FOLLOW_UP.fullmatch(text)
        or re.match(
            r"^(?:那|那么)?[,，\s]*(?:它|这个插件|该插件|这插件|这个功能|这个)\s*"
            r"(?:能|可|会|有|是|支持|怎么|怎样|如何|为什么|导入|绑定|提醒|请假|放假|调课|调休|排行)",
            text,
        )
        or re.match(
            r"^(?:那|那么)?[,，\s]*(?:(?:怎么|怎样|如何|为什么|能不能|可以|支持)\s*)?"
            r"(?:导入|绑定|提醒|订阅|请假|销假|调课|调休|补班|放假|排行|备注|作息|节次|"
            r"倒计时|控制台|面板|导出|对接教务|对接学校教务)", text
        )
    )
    if not follow_up:
        return False

    # 只看最近一轮用户/助手交流；更早的话题不延续到新问题，工具内容不作为依据。
    recent = []
    for message in reversed((contexts or [])[-4:]):
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            continue
        recent.append(_context_text(message.get("content")))
        if message["role"] == "user" or len(recent) == 2:
            break
    return any(
        _PLUGIN_NAME.search(previous)
        or ("课表" in previous and _PLUGIN_FEATURE.search(previous))
        for previous in recent
    )
