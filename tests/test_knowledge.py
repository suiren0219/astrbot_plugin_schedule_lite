"""内置知识库验收：请求内容、问答分流、数据操作与打包完整性。"""

import asyncio
import json
import runpy
from pathlib import Path

import pytest

from .test_plugin_handlers import _Event, _collect, _generic_import_payload, plugin
from schedule_lite_core.knowledge import KNOWLEDGE_MARKER


def _knowledge_text(request) -> str:
    for part in request.extra_user_content_parts:
        text = part.get("text", "") if isinstance(part, dict) else getattr(part, "text", "")
        if KNOWLEDGE_MARKER in text:
            return text
    return ""


@pytest.mark.parametrize("system_prompt", ["你是群聊助手，请简洁回答。", "  原有提示\n\n", "", None])
def test_knowledge_preserves_request_and_injects_manual_once(plugin, system_prompt):
    from astrbot.api.provider import ProviderRequest

    contexts = [{"role": "user", "content": "我在用课表 Lite"}]
    request = ProviderRequest(
        prompt="它能直接对接学校教务吗？", system_prompt=system_prompt, contexts=contexts
    )
    original_contexts = request.contexts
    event = _Event("它能直接对接学校教务吗？", group="g1")
    asyncio.run(plugin.on_llm_request(event, request))
    asyncio.run(plugin.on_llm_request(event, request))

    assert request.system_prompt == system_prompt
    assert len(request.extra_user_content_parts) == 1
    part = request.extra_user_content_parts[0]
    assert getattr(part, "_no_save", False) is True
    knowledge = _knowledge_text(request)
    assert knowledge.count(KNOWLEDGE_MARKER) == 1
    assert plugin._help_markdown("all").strip() in knowledge
    assert "/课表 提醒 15" in knowledge
    assert "只对自己生效" in knowledge
    assert "不登录教务系统" in knowledge
    assert "不要声称已导入" in knowledge
    assert "不包含任何人的实际课表" in knowledge
    assert request.prompt == "它能直接对接学校教务吗？"
    assert request.contexts is original_contexts
    assert request.contexts == contexts
    assert plugin._store is None
    assert not event.stopped
    assert event.sent == []


def test_knowledge_caches_manual_until_plugin_reload(plugin, monkeypatch):
    from astrbot.api.provider import ProviderRequest

    calls = []

    def read_manual(key):
        calls.append(key)
        return "# 课表 Lite 使用手册\n\n/课表 提醒 15"

    monkeypatch.setattr(plugin, "_help_markdown", read_manual)
    for _ in range(2):
        request = ProviderRequest(prompt="课表怎么导入？")
        asyncio.run(plugin.on_llm_request(_Event(), request))
        assert "/课表 提醒 15" in _knowledge_text(request)
        assert request.system_prompt == ""
    assert calls == ["all"]


@pytest.mark.parametrize("failure", [FileNotFoundError("手册缺失"), UnicodeError("编码错误")])
def test_missing_manual_leaves_llm_request_usable(plugin, monkeypatch, failure):
    from astrbot.api.provider import ProviderRequest

    calls = []

    def unavailable(key):
        calls.append(key)
        raise failure

    monkeypatch.setattr(plugin, "_help_markdown", unavailable)
    for _ in range(2):
        request = ProviderRequest(prompt="课表怎么导入？", system_prompt="原有提示")
        asyncio.run(plugin.on_llm_request(_Event(), request))
        assert request.system_prompt == "原有提示"
        assert request.extra_user_content_parts == []
    assert calls == ["all"]


@pytest.mark.parametrize(
    "config,group,expected",
    [
        ({"llm_knowledge_enabled": False}, "g1", False),
        ({"session_scope_mode": "whitelist", "session_scope_list": "g1"}, "g1", True),
        ({"session_scope_mode": "whitelist", "session_scope_list": "g1"}, "g2", False),
        ({"session_scope_mode": "blacklist", "session_scope_list": "g1"}, "g1", False),
        ({"session_scope_mode": "blacklist", "session_scope_list": "g1"}, "g2", True),
    ],
)
def test_knowledge_obeys_switch_and_session_scope(plugin, config, group, expected):
    from astrbot.api.provider import ProviderRequest

    plugin.config.update(config)
    request = ProviderRequest(prompt="课表怎么导入？", system_prompt="原有提示")
    asyncio.run(plugin.on_llm_request(_Event(group=group), request))
    assert (KNOWLEDGE_MARKER in _knowledge_text(request)) is expected
    assert request.system_prompt == "原有提示"
    assert (plugin._llm_knowledge_prompt is not None) is expected


@pytest.mark.parametrize(
    "handler,text",
    [
        ("cmd_schedule", "课表 怎么导入"),
        ("cmd_schedule", "/课表 提醒 怎么设置"),
        ("cmd_schedule", "/课表 放假 怎么用"),
        ("cmd_schedule", "/课表 能对接学校教务系统吗？"),
        ("cmd_schedule_import", "/课表导入 怎么用"),
        ("cmd_schedule_rank", "/课表排行 怎么用"),
        ("cmd_glued", "课表怎么导入"),
        ("cmd_glued", "课表导入怎么用"),
        ("cmd_glued", "课表提醒怎么设置"),
        ("cmd_glued", "课表放假怎么用"),
        ("cmd_glued", "课表放假会影响全群吗？"),
        ("cmd_schedule", "/课表 放假 会影响全群吗？"),
        ("cmd_schedule", "/课表 删除 以后还能恢复吗？"),
        ("cmd_glued", "课表删除以后还能恢复吗？"),
        ("cmd_schedule", "/课表 删除 今天删了还能恢复吗？"),
        ("cmd_glued", "课表删除明天还能恢复吗？"),
        ("cmd_schedule", "课表请假会影响提醒吗？"),
        ("cmd_schedule", "/课表 放假 明天 会影响全群吗？"),
        ("cmd_schedule", "/课表 翘课 今天这样会影响提醒吗？"),
        ("cmd_schedule", "/课表 请假 一定要填原因吗？"),
        ("cmd_schedule", "/课表 LEAVE 一定要填原因吗？"),
        ("cmd_glued", "课表排行为什么没有我"),
    ],
)
def test_help_questions_reach_host_llm_without_data_operations(plugin, handler, text):
    event = _Event(text, group="g1")
    output = asyncio.run(_collect(getattr(plugin, handler)(event)))
    assert output == []
    assert event.sent == []
    assert not event.stopped
    assert plugin._store is None


@pytest.mark.parametrize("import_command,note_command,leave_command", [
    ("导入", "备注", "请假"),
    ("import", "note", "leave"),
    ("IMPORT", "NOTE", "LEAVE"),
])
def test_ordinary_commands_and_question_words_in_data_still_execute(
    plugin, import_command, note_command, leave_command
):
    # 真实命令入口导入、备注和请假；参数中的疑问词不能使数据操作被吞掉。
    event = _Event(f"/课表 {import_command} " + _generic_import_payload("怎么学习？"), group="g1")
    output = asyncio.run(_collect(plugin.cmd_schedule(event)))
    assert any("已导入课表" in str(item) for item in output)
    assert event.stopped

    for text, expected in [
        (f"/课表 {note_command} 高等数学 为什么要带教材？", "备注"),
        (f"/课表 {leave_command} 9/10 为什么身体不舒服？", "请假"),
        ("/课表 明天", ""),
    ]:
        event = _Event(text, group="g1")
        output = asyncio.run(_collect(plugin.cmd_schedule(event)))
        assert output
        assert any(expected in str(item) for item in output)
        assert event.stopped
    timetable = plugin.store.get("test:10001")
    assert timetable.notes["高等数学"] == "为什么要带教材？"
    assert timetable.leaves[-1]["reason"] == "为什么身体不舒服？"


@pytest.mark.parametrize("text,value", [
    ("/课表 请假 需要去医院确认复诊日期", "需要去医院确认复诊日期"),
    ("/课表 备注 需要日期 带教材", "带教材"),
])
def test_statement_parameters_are_saved_without_becoming_help(plugin, text, value):
    payload = json.loads(_generic_import_payload())
    payload["courses"][0]["name"] = "需要日期"
    event = _Event("/课表 导入 " + json.dumps(payload, ensure_ascii=False), group="g1")
    asyncio.run(_collect(plugin.cmd_schedule(event)))

    event = _Event(text, group="g1")
    output = asyncio.run(_collect(plugin.cmd_schedule(event)))
    assert output
    assert event.stopped
    timetable = plugin.store.get("test:10001")
    if "请假" in text:
        assert timetable.leaves[-1]["reason"] == value
    else:
        assert timetable.notes["需要日期"] == value


@pytest.mark.parametrize("handler,text", [
    ("cmd_schedule", "/课表 学期 2026-09-07 这样填对吗？"),
    ("cmd_glued", "课表学期2026-09-07这样填对吗？"),
    ("cmd_schedule", "/课表 TERM 2026-09-07这样填对吗？"),
    ("cmd_schedule", "/课表 开学 2026-09-07 可以吗"),
    ("cmd_glued", "课表删除后还能恢复不"),
    ("cmd_glued", "课表请假会影响提醒吗？"),
    ("cmd_schedule", "/课表 LEAVE 明天 会影响提醒吗"),
    ("cmd_schedule", "/课表 放假 明天 会影响全群吗？"),
    ("cmd_schedule", "/课表 放假 12/12-12/13 会影响别人吗？"),
])
def test_questions_do_not_change_existing_timetable(plugin, handler, text, monkeypatch):
    event = _Event("/课表 导入 " + _generic_import_payload(), group="g1")
    asyncio.run(_collect(plugin.cmd_schedule(event)))
    timetable = plugin.store.get("test:10001")
    timetable.term_start = "2026-03-02"
    before = timetable.to_dict()
    saved = []

    async def save():
        saved.append(True)

    monkeypatch.setattr(plugin, "_save", save)
    event = _Event(text, group="g1")
    assert asyncio.run(_collect(getattr(plugin, handler)(event))) == []
    assert not event.stopped
    assert saved == []
    assert plugin.store.get("test:10001") is timetable
    assert timetable.to_dict() == before


@pytest.mark.parametrize("handler,text", [
    ("cmd_glued", "课表删除后还能恢复不"),
    ("cmd_schedule", "/课表 del 这门课"),
    ("cmd_schedule", "/课表 翘课 明天"),
    ("cmd_glued", "课表请假会影响提醒吗？"),
    ("cmd_schedule", "/课表 放假 明天 会影响全群吗？"),
    ("cmd_schedule", "/课表 学期 2026-10-05 这样填对吗？"),
])
def test_question_guards_without_knowledge(plugin, handler, text, monkeypatch):
    plugin.config["llm_knowledge_enabled"] = False
    asyncio.run(_collect(plugin.cmd_schedule(_Event("/课表 导入 " + _generic_import_payload()))))
    before = plugin.store.get("test:10001").to_dict()
    monkeypatch.setattr(plugin, "_save", lambda: pytest.fail("咨询不能保存课表"))
    event = _Event(text)
    reply = asyncio.run(_collect(getattr(plugin, handler)(event)))
    assert event.stopped and "未修改课表" in reply[0]
    assert plugin.store.get("test:10001").to_dict() == before


def test_explicit_delete_still_removes_timetable(plugin):
    asyncio.run(_collect(plugin.cmd_schedule(_Event("/课表 导入 " + _generic_import_payload()))))
    assert plugin.store.get("test:10001")
    reply = asyncio.run(_collect(plugin.cmd_schedule(_Event("/课表 删除"))))
    assert "已删除课表" in reply[0]
    plugin.store.reload()
    assert plugin.store.get("test:10001") is None


@pytest.mark.parametrize("text", [
    "/课表 学期 2026-09-07", "/课表 开学 2026-09-07", "/课表 TERM 2026-09-07",
])
def test_term_date_commands_still_update(plugin, text):
    event = _Event("/课表 导入 " + _generic_import_payload(), group="g1")
    asyncio.run(_collect(plugin.cmd_schedule(event)))
    timetable = plugin.store.get("test:10001")
    timetable.term_start = "2026-03-02"
    event = _Event(text, group="g1")
    assert asyncio.run(_collect(plugin.cmd_schedule(event)))
    assert event.stopped
    assert timetable.term_start == "2026-09-07"


@pytest.mark.parametrize("text,contexts,expected", [
    ("课表怎么导入？", [], True),
    ("课表 Lite 有哪些功能？", [], True),
    ("介绍一下课表 Lite", [], True),
    ("课表有什么用？", [], True),
    ("课表有什么功能", [], True),
    ("课表删除后还能恢复不", [], True),
    ("课表请假会影响提醒吗？", [], True),
    ("/课表 放假 明天 会影响全群吗？", [], True),
    ("/课表 放假 明天 校庆", [], False),
    ("课表放假会影响全群吗？", [], True),
    ("怎么导入 ICS？", [{"role": "user", "content": "我在用课表 Lite"}], True),
    ("怎么导入 Python 模块？", [{"role": "user", "content": "我在用课表 Lite"}], False),
    ("怎么导入联系人？", [{"role": "user", "content": "课表 Lite 怎么用？"}], False),
    ("请问课表插件能对接教务系统吗？", [], True),
    ("/课表 导入 ICS 支持吗？", [], True),
    ("课表怎么导入？", [{"role": "user", "content": "聊聊天气"}], True),
    ("明天天气如何？", [], False),
    ("Python 怎么导入 json？", [], False),
    ("今天学校放假吗？", [], False),
    ("它能对接教务吗？", [], False),
    ("怎么导入？", [], False),
    ("", [], False),
    ("我的课表真难看", [], False),
    ("我明天上什么课？", [], False),
    ("/课表 明天", [], False),
    ("/课表 帮助 导入", [], False),
    ("/课表 学期 2026-09-07", [], False),
    ("/课表 提醒 15", [], False),
    ("/课表 备注 高等数学 为什么要带教材？", [], False),
    ("/课表 请假 9/10 为什么身体不舒服？", [], False),
    ("/课表 IMPORT " + _generic_import_payload("怎么学习？"), [], False),
    ("/课表 导入 https://example.com/课程.ics?name=怎么学习", [], False),
    ("/课表 导入 如何课表已上线", [], False),
    ("它能对接教务吗？", [{"role": "user", "content": "我在用课表 Lite"}], True),
    ("怎么导入？", [{"role": "assistant", "content": "课表 Lite 支持 ICS 导入。"}], True),
    ("这个怎么用？", [{"role": "user", "content": "课表 Lite"}], True),
    ("它支持 ICS 吗？", [{"role": "user", "content": [
        {"type": "text", "text": "课表 Lite 怎么用？"},
        {"type": "image_url", "image_url": {"url": "https://example.com/课表Lite.png"}},
    ]}], True),
    ("明天天气如何？", [{"role": "user", "content": "课表 Lite"}], False),
    ("Python 怎么导入 JSON？", [{"role": "user", "content": "课表 Lite"}], False),
    ("这个 Python 插件如何导入？", [{"role": "user", "content": "课表 Lite"}], False),
    ("怎么导入？", [
        {"role": "user", "content": "课表 Lite 怎么用？"},
        {"role": "assistant", "content": "支持 ICS。"},
        {"role": "user", "content": "现在聊 Python"},
        {"role": "assistant", "content": "你想了解什么？"},
    ], False),
    ("怎么导入？", [{"role": "tool", "content": "课表 Lite"}], False),
    ("怎么导入？", [{"role": "system", "content": "课表 Lite"}], False),
])
def test_injection_trigger_boundaries(plugin, text, contexts, expected):
    from astrbot.api.provider import ProviderRequest

    request = ProviderRequest(prompt=text, contexts=contexts, system_prompt="原有提示")
    event = _Event(text, group="g1")
    asyncio.run(plugin.on_llm_request(event, request))
    assert (KNOWLEDGE_MARKER in _knowledge_text(request)) is expected
    assert request.system_prompt == "原有提示"
    if not expected:
        assert request.extra_user_content_parts == []
        assert plugin._llm_knowledge_prompt is None
    assert request.prompt == text
    assert request.contexts == contexts
    assert plugin._store is None
    assert not event.stopped


def test_knowledge_part_supports_make_as_temp_alias(plugin, monkeypatch):
    import main as plugin_main
    from astrbot.api.provider import ProviderRequest

    class MakeAsTempPart:
        def __init__(self, text):
            self.text = text
            self._no_save = False

        def make_as_temp(self):
            self._no_save = True
            return self

    monkeypatch.setattr(plugin_main, "TextPart", MakeAsTempPart)
    request = ProviderRequest(prompt="课表怎么导入？")
    asyncio.run(plugin.on_llm_request(_Event(), request))
    assert len(request.extra_user_content_parts) == 1
    assert request.extra_user_content_parts[0]._no_save is True
    assert request.system_prompt == ""


def test_disabling_knowledge_keeps_original_command_path(plugin):
    plugin.config["llm_knowledge_enabled"] = False
    event = _Event("/课表 提醒 怎么设置", group="g1")
    output = asyncio.run(_collect(plugin.cmd_schedule(event)))
    assert output
    assert event.stopped


def test_release_package_contains_knowledge_and_manual():
    root = Path(__file__).resolve().parents[1]
    build = runpy.run_path(str(root / ".github" / "build_zip.py"))
    packaged = {p.relative_to(root).as_posix() for p in build["collect_files"](root)}
    assert {"main.py", "_conf_schema.json", "docs/help.md", "schedule_lite_core/knowledge.py"} <= packaged
