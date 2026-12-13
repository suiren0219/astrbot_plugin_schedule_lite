"""课表 Lite · 明天有早八吗？六幕离线动画，按旁白时间合成 1080p 成片。"""

from __future__ import annotations

import argparse
import math
import re
import subprocess
import sys
import tempfile
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build" / "promo-v2"
sys.path.insert(0, str(HERE.parents[1]))
from schedule_lite_core import render
from schedule_lite_core.knowledge import should_inject_knowledge

if __package__:
    from .promo_v2_audio import FPS, build_audio
else:
    from promo_v2_audio import FPS, build_audio

W, H = 1920, 1080
INK, PAPER, WHITE = "#101F40", "#FFF9E9", "#FFFFFF"
BLUE, MINT, LIME, GOLD, PINK = "#234BEA", "#7BEBD6", "#D8FB69", "#FFD156", "#FFA899"
PALETTE = [BLUE, PAPER, MINT, INK, PAPER, BLUE, GOLD, MINT, BLUE, PAPER, INK, BLUE]
FONT_DIR = Path("C:/Windows/Fonts")


def load_script():
    text = (HERE / "promo-v2-script.md").read_text(encoding="utf-8-sig")
    blocks = re.split(r"(?m)^## (\d{2}) ([^\r\n]+)$", text)
    headings, lines = [], []
    for index, number in enumerate(blocks[1::3], 1):
        cues = [s.strip() for s in blocks[3 * index].splitlines() if s.strip()]
        if int(number) != index or len(cues) != 2:
            raise ValueError(f"第 {index} 幕应按顺序编号，包含两句旁白")
        headings.append(blocks[3 * index - 1].strip())
        lines.extend(cues)
    if len(headings) != 6:
        raise ValueError("分镜稿需要六幕，每幕两句")
    return headings, lines


@lru_cache(maxsize=48)
def font(size, latin=False):
    candidates = ("Rubik-Bold.ttf", "arialbd.ttf") if latin else ("HarmonyOS_Sans_SC_Bold.ttf", "msyhbd.ttc")
    for name in candidates:
        if (FONT_DIR / name).is_file():
            return ImageFont.truetype(str(FONT_DIR / name), size)
    raise RuntimeError("请安装中文黑体和 Arial 或 Rubik 字体")


def label(d, pos, s, size, fill=INK, anchor="lm", *, width=None, latin=False):
    f = font(size, latin)
    while width and f.getlength(s) > width and size > 22:
        size -= 1
        f = font(size, latin)
    d.text(pos, s, font=f, fill=fill, anchor=anchor)


def sheet(w, h):
    im = Image.new("RGBA", (w, h))
    return im, ImageDraw.Draw(im)


def panel(d, box, fill, r=36, stroke=6, shift=12):
    x, y, right, bottom = box
    if shift:
        d.rounded_rectangle((x + shift, y + shift, right + shift, bottom + shift), r, fill=INK)
    d.rounded_rectangle(box, r, fill, outline=INK, width=stroke)


def star(d, x, y, r, fill):
    d.polygon([(x, y-r), (x+r*.28, y-r*.28), (x+r, y), (x+r*.28, y+r*.28),
               (x, y+r), (x-r*.28, y+r*.28), (x-r, y), (x-r*.28, y-r*.28)], fill=fill)


def ease(x):
    return 1 - (1 - min(1, max(0, x))) ** 3


def paste(frame, im, x, y, scale=1.0, angle=0):
    if scale <= 0.01:
        return
    if abs(scale - 1) > .002:
        im = im.resize((round(im.width * scale), round(im.height * scale)), Image.Resampling.BICUBIC)
    if angle:
        im = im.rotate(angle, Image.Resampling.BICUBIC, expand=True)
    frame.paste(im, (round(x - im.width/2), round(y - im.height/2)), im)


def pop(frame, im, x, y, t, delay=0, angle=0):
    u = min(1, max(0, (t - delay) / .53))
    if not u:
        return
    scale = 1 + 2.45 * (u-1)**3 + 1.45 * (u-1)**2
    paste(frame, im, x, y + 74*(1-u)**2, scale, angle + (1-u)**2 * 9)


@lru_cache(maxsize=16)
def clock(blink=False, wink=False):
    """画一只有表针、铃铛和运动鞋的小闹钟，透明层绕中心摆动。"""
    im, d = sheet(810, 760)
    for x in (305, 502):
        shift = -45 if x == 305 else 45
        d.line((x, 550, x+shift, 684), fill=INK, width=28)
        panel(d, (x+shift-78, 652, x+shift+78, 717), PAPER, 34, 10, 0)
    d.arc((305, 33, 505, 246), 180, 360, fill=INK, width=20)
    for x, sign in ((189, -1), (621, 1)):
        d.line((x, 147, x-sign*67, 234), fill=INK, width=26)
        bell, bd = sheet(238, 150)
        bd.pieslice((10, 12, 228, 228), 180, 360, fill=PINK, outline=INK, width=11)
        bd.rounded_rectangle((0, 101, 237, 136), 16, GOLD, outline=INK, width=9)
        paste(im, bell, x, 149, angle=-sign*34)
        for k in (0, 1):
            a = x + sign*(120 + k*41)
            d.line((a, 205 - k*51, a-sign*42, 230-k*47), fill=INK, width=13)
    d.ellipse((122, 101, 688, 667), fill=INK)
    d.ellipse((120, 80, 690, 650), fill=GOLD, outline=INK, width=13)
    d.ellipse((164, 124, 646, 606), fill=PAPER, outline=INK, width=10)
    for n in range(12):
        a = n * math.pi / 6
        d.line([(405 + r*math.cos(a), 365 + r*math.sin(a)) for r in (196, 220)], fill=INK, width=10)
    for x in (320, 490):
        if blink or (wink and x == 490):
            d.arc((x-26, 330, x+26, 364), 185, 355, fill=INK, width=10)
        else:
            d.rounded_rectangle((x-16, 306, x+16, 372), 16, fill=INK)
            d.ellipse((x-7, 314, x+5, 326), fill=WHITE)
    d.arc((347, 351, 463, 449), 18, 162, fill=INK, width=12)
    for x in (266, 544):
        d.ellipse((x-29, 386, x+29, 413), fill=PINK)
    d.line((405, 265, 405, 208), fill=INK, width=15)
    d.line((405, 266, 360, 244), fill=INK, width=15)
    d.ellipse((392, 253, 418, 279), fill=BLUE)
    return im


@lru_cache(maxsize=24)
def ticket(text, fill=LIME, size=57):
    w = min(780, int(font(size).getlength(text)) + 144)
    im, d = sheet(w+20, 134)
    panel(d, (2, 2, w, 113), fill, 30, 6, 11)
    label(d, (34, 57), text, size, width=w-127)
    x = w-62
    d.ellipse((x-31, 26, x+31, 88), fill=INK)
    d.line((x-12, 57, x+12, 57), fill=WHITE, width=6)
    d.line((x+1, 44, x+14, 57, x+1, 70), fill=WHITE, width=6)
    return im


def bubble(text, fill, width, second=""):
    h = 193 if second else 132
    im, d = sheet(width+20, h+18)
    panel(d, (2, 2, width, h), fill, 42, 6, 10)
    label(d, (46, 66), text, 48, width=width-92)
    if second:
        label(d, (46, 132), second, 39, BLUE, width=width-92)
    return im


def cards():
    """始终调用当前插件渲染器，避免旧版素材缓存掩盖展示变化。"""
    names = ("阿青", "夏禾", "小川", "小满", "林一", "安然")
    states = [(6, "请假中", "今天请假", ""), (1, "进行中", "高等数学", "剩 40 分钟"),
              (1, "进行中", "大学英语", "剩 40 分钟"), (3, "下一节", "数据结构", "10:00 开始"),
              (3, "下一节", "线性代数", "10:00 开始"), (3, "下一节", "大学物理", "10:00 开始")]
    people = [dict(name=name, type=i, label=status, main=subject, sub=detail)
              for name, (i, status, subject, detail) in zip(names, states)]
    day = [dict(name=name, time=hours) for name, hours in (
        ("高等数学", "08:00-09:40"), ("大学英语", "10:00-11:40"),
        ("数据结构", "13:30-15:10"), ("体育", "15:30-17:10"))]
    rank = [dict(name=name + ("（你）" if i == 3 else ""), sub=f"{hours:.1f} 小时", badge=f"#{i}",
                 badge_kind="mine" if i == 3 else "rank", highlight="mine" if i == 3 else "")
            for i, (name, hours) in enumerate(zip(names, (22, 20.5, 18, 16.5, 15, 12)), 1)]
    options = dict(width=650, font_path=str(FONT_DIR / "msyh.ttc"), dark=False)
    result = {}
    with tempfile.TemporaryDirectory(dir=BUILD) as output:
        pages = {
            1: render.render_day_card(day, output, title="明日课表", subtitle="11/17 周二 · 第 11 周", **options),
            4: render.render_everyone(people, output, subtitle="11/16 周一 · 09:00 · 共 6 人", **options),
            5: render.render_grid_card(rank, output, title="本群本周课程时长榜", subtitle="11/16 – 11/22 · 共 6 人",
                                       footer_note="本周课时 · 示例数据", file_prefix="weekly", **options),
        }
        for key, paths in pages.items():
            if not paths:
                raise RuntimeError("卡片生成失败，请检查 Pillow 和中文字体")
            with Image.open(paths[0]) as source:
                w = 1040
                h = round(source.height * w / source.width)
                im, d = sheet(w+45, h+45)
                panel(d, (2, 2, w+22, h+22), WHITE, 40, 7, 15)
                page = source.convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
                mask = Image.new("L", (w, h))
                ImageDraw.Draw(mask).rounded_rectangle((0, 0, w-1, h-1), 30, 255)
                im.paste(page, (12, 12), mask)
                result[key] = im
    return result


def props():
    items = cards()
    im, d = sheet(560, 625)
    panel(d, (10, 10, 525, 588), WHITE, 39, 9, 20)
    d.polygon([(362, 15), (519, 166), (362, 166)], fill=GOLD, outline=INK, width=8)
    label(d, (51, 143), ".ics", 121, BLUE, latin=True)
    for row, (name, time) in enumerate((("高等数学", "08:00"), ("大学英语", "10:00"), ("数据结构", "13:30"))):
        y = 286 + row*94
        d.line((46, y-45, 484, y-45), fill="#CBD2E0", width=3)
        label(d, (49, y), time, 43, BLUE, latin=True)
        label(d, (256, y), name, 47)
    items[2] = im
    im, d = sheet(760, 556)
    panel(d, (7, 7, 727, 522), WHITE, 47, 8, 18)
    label(d, (61, 87), "早点出门，别迟到", 49)
    label(d, (55, 230), "07:45", 144, BLUE, latin=True)
    label(d, (66, 353), "高等数学", 62)
    label(d, (66, 448), "08:00 上课", 44)
    star(d, 620, 226, 74, GOLD)
    items[6] = im
    im, d = sheet(669, 578)
    panel(d, (9, 62, 629, 543), PAPER, 45, 9, 18)
    d.rounded_rectangle((18, 70, 620, 218), 34, fill=PINK)
    d.rectangle((18, 161, 620, 210), fill=PINK)
    d.line((16, 214, 621, 214), fill=INK, width=8)
    for x in (133, 505):
        d.rounded_rectangle((x-21, 12, x+21, 120), 18, WHITE, outline=INK, width=8)
    label(d, (318, 153), "明天", 61, anchor="mm")
    label(d, (318, 378), "校庆", 161, anchor="mm")
    items[7] = im
    items[8] = bubble("课表放假会影响全群吗？", LIME, 661)
    items[9] = bubble("只对你自己生效。", WHITE, 745, "群友的课表不变，早八也不会提醒你。")
    for key, text in (("ask", "课表放假会影响全群吗？"), ("chat", "今晚吃什么？")):
        hit = should_inject_knowledge(text)
        items[key] = bubble(text, LIME if hit else WHITE, 784, "参考课表手册" if hit else "普通聊天，不附加手册")
    return items


@lru_cache(maxsize=12)
def backdrop(k):
    """每幕共用一张带细网格、纸张切角和章节标记的底图。"""
    bg = PALETTE[k]
    dark = bg in (INK, BLUE)
    fg = PAPER if dark else INK
    im = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(im, "RGBA")
    faint = (255, 255, 255, 23) if dark else (31, 55, 102, 23)
    for x in range(10, W, 54):
        for y in range(15, H, 54):
            d.ellipse((x, y, x+3, y+3), fill=faint)
    # 右侧不规则纸片衬底，给示例卡片留出完整的阅读区域。
    if k != 11:
        d.polygon([(1040, 0), (1920, 0), (1920, 1080), (875, 1080), (958, 540)], fill=faint)
        d.arc((810, -76, 2060, 1134), 270, 127, fill=faint, width=3)
    d.rounded_rectangle((96, 58, 157, 117), 14, fill=LIME if dark else BLUE)
    d.line((109, 81, 143, 81), fill=INK if dark else WHITE, width=6)
    for x in (112, 135):
        d.rectangle((x, 92, x+6, 100), fill=INK if dark else WHITE)
    label(d, (179, 86), "课表 Lite", 42, fg)
    label(d, (421, 87), "AstrBot", 32, fg, latin=True)
    label(d, (1820, 87), ("示例课表", "导入演示", "示例数据", "设置演示", "AI 问答示意", "开始使用")[k//2], 34, fg, "rm")
    return im


# 两个相邻镜头共用一幕。每个镜头的标题、操作和结果依次入场。
SHOTS = [
    ("明天有", "早八吗？", "/课表 明天", "群里发给机器人"),
    ("明天的课", "排好了。", "/课表 明天", "从早八看到下午"),
    ("把日历文件", "发给机器人", "秋季课表.ics", "从课表应用导出"),
    ("分享口令", "也能导入", "/课表 导入 <口令>", "不用提供教务账号密码"),
    ("谁还在", "上课？", "/课表 在上", "先绑定自己的课表"),
    ("这周谁的", "课最多？", "/课表 排行", "本周课时按时长排序"),
    ("上课前", "提醒我", "/课表 提醒 15", "先绑定，再私聊设置"),
    ("明天校庆", "给自己放假", "/课表 放假 明天 校庆", "只改自己的安排"),
    ("不确定？", "直接问。", "", "开启 AI 对话，按原方式唤醒"),
    ("换个话题", "接着聊", "", "只在相关提问时附加手册"),
    ("课表 Lite", "从今天开始", "/课表", "在 AstrBot 启用插件后导入课表"),
    ("", "", "/课表 帮助", ""),
]


@lru_cache(maxsize=36)
def lettering(text, size, color, width, latin=False):
    f = font(size, latin)
    while f.getlength(text) > width:
        size -= 1
        f = font(size, latin)
    x0, y0, x1, y1 = f.getbbox(text)
    im, d = sheet(x1-x0+12, y1-y0+12)
    d.text((6-x0, 6-y0), text, font=f, fill=color)
    return im


def shot(k, local, length, items):
    im = backdrop(k).copy()
    d = ImageDraw.Draw(im)
    dark = PALETTE[k] in (BLUE, INK)
    fg, accent = (WHITE, LIME) if dark else (INK, BLUE)
    u = min(1, max(0, local/length))
    bob = 9 * math.sin(local*3.14)
    title, emphasis, command, hint = SHOTS[k]
    for x, y, dt in ((905, 198, 0), (1792, 852, .5), (1715, 210, 1)):
        star(d, x, y, 32 + 10*math.sin(local*4+dt*4), accent)
    if k != 11:
        for row, text in enumerate((title, emphasis)):
            line = lettering(text, 144 if k not in (1, 4, 5) else 132, accent if row else fg, 680)
            x = 102 - round((1-ease((local-.09*row+.18)/.58))*156)
            y = 343 + row*170
            im.paste(line, (x, y-line.height//2), line)
        # 用短划笔迹引出命令。
        l = round(322 * ease((local-.32)/.76))
        if l:
            d.line((115, 610, 115+l, 594), fill=accent, width=10)
            d.line((137, 620, 137+int(l*.74), 610), fill=accent, width=5)
        if command:
            tag = ticket(command, LIME if dark else WHITE, 55)
            pop(im, tag, 100+tag.width/2, 734, local, min(.77, length*.15))
        label(d, (109, 854 if command else 738), hint, 39, fg, width=686)
    if k in (0, 10, 11):
        cx = 1378 if k != 11 else 1460
        cy = 503 if k != 11 else 529
        ring = math.sin(local * 29) * max(0, 1-local/1.1) * 11
        d.ellipse((cx-309, 839, cx+309, 889), fill="#1237B9" if k != 10 else "#07132A")
        mascot = clock(1.85 < local % 3.3 < 2.01, k == 11 and local > 1.6)
        angle = ring + 3*math.sin(local*2.4)
        paste(im, mascot, cx, cy + bob - 45*math.sin(math.pi*ease(local/.67)), .91, angle)
        if k == 10:
            pop(im, ticket("今天的课", MINT, 43), 1150, 792, local, 2.0, -5)
        if k == 11:
            label(d, (111, 307), "课表 Lite", 165, PAPER)
            label(d, (118, 462), "更多指令，随时查。", 66, WHITE)
            pop(im, ticket(command, LIME, 72), 392, 640, local, .15, -2)
            label(d, (119, 803), "GitHub", 33, LIME, latin=True)
            label(d, (118, 855), "suiren0219/astrbot_plugin_schedule_lite", 37, WHITE, width=877, latin=True)
    elif k in (1, 4, 5):
        card = items[k]
        y = 508 + bob + round(68*(1-ease(local/.53)))
        paste(im, card, 1293, y)
        # 用轮廓圈出第一节、进行中的同学和自己的榜单名次。
        scale = 1040 / 650
        x0 = round(1293 - card.width/2 + 12 + (331 if k == 4 else 28)*scale)
        y0 = round(y - card.height/2 + 12 + (220 if k == 5 else 150)*scale)
        if 0.9 < local < length-.22:
            progress = ease((local-.9)/.4)
            d.rounded_rectangle((x0-3, y0-3, x0+round(468*progress)+3, y0+103), 21, outline=BLUE, width=5)
        note = {1: "08:00  高等数学", 4: "夏禾正在上高等数学", 5: "小川（你）    #3     18.0 小时"}[k]
        pop(im, ticket(note, GOLD if k != 5 else LIME, 38), 1365, 824, local, length*.52, -2)
    elif k == 2:
        paste(im, items[2], 1280, 528 + bob, 1, -7 + 2*math.sin(local*2))
        progress = ease((u-.16)/.76)
        x, y = 884+877*progress, 785-502*progress+112*math.sin(2*math.pi*progress)
        for j in range(0, int(progress*100), 3):
            v = j/100
            a, b = 884+877*v, 785-502*v+112*math.sin(2*math.pi*v)
            d.ellipse((a-5,b-5,a+5,b+5), fill=BLUE)
        d.polygon([(x-68,y-23), (x+78,y-83), (x+21,y+55), (x-9,y+7)], fill=BLUE, outline=INK, width=5)
        d.line((x-9,y+7,x+65,y-72), fill=WHITE, width=5)
    elif k == 3:
        for j, (name, caption, fill) in enumerate((("Nexio", "分享课表，生成口令", GOLD), ("WakeUp", "在线分享，复制口令", MINT))):
            pop(im, bubble(name, fill, 686, caption), 1289 + j*85, 365 + j*254 + bob, local, .16+j*.55, 4-8*j)
        pop(im, ticket("发送给机器人", PAPER, 46), 1310, 805, local, length*.58)
    elif k in (6, 7):
        paste(im, items[k], 1345, 485 + bob, 1, math.sin(local*2)*2)
        text = "提前 15 分钟" if k == 6 else "只对自己生效"
        pop(im, ticket(text, MINT if k == 6 else GOLD, 48), 1355, 796, local, .9, -4)
    elif k == 8:
        pop(im, items[8], 1425, 341, local, .38)
        if local < length*.53:
            for j in range(3):
                y = 549 + 8*math.sin(local*7-j*1.1)
                d.ellipse((1034+j*48, y-13, 1060+j*48, y+13), fill=PAPER)
        pop(im, items[9], 1295, 620, local, length*.53)
    elif k == 9:
        for j, key in enumerate(("ask", "chat")):
            pop(im, items[key], 1330, 356 + j*277, local, j*length*.41)
    return im


def timecode(t):
    seconds, ms = divmod(round(t*1000), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


def compose(t, lines, spans, edges, starts, items):
    k = bisect_right(starts, t) - 1
    local = t - starts[k]
    im = shot(k, local, starts[k+1]-starts[k], items)
    d = ImageDraw.Draw(im)
    # 每幕末尾的纸张转场在旁白间隔内完成，不遮挡字幕。
    if k % 2 and k < 11 and t > starts[k+1]-.26:
        fraction = ((t - starts[k+1]+.26)/.26)**2
        x = W - int((W+225)*fraction)
        d.polygon([(x, H), (x+190,0), (W+220,0), (W+220,H)], fill=PALETTE[k+1])
        d.line((x,H,x+190,0), fill=LIME, width=19)
    a, b = spans[k]
    if a <= t < b:
        text = lettering(lines[k], 42, WHITE, 1660)
        y = 978
        d.rounded_rectangle((W//2-text.width//2-34, y-44, W//2+text.width//2+34, y+44), 31, fill="#08132D")
        paste(im, text, W//2, y)
    for i in range(6):
        x = 101 + i*288
        p = min(1, max(0, (t-edges[i])/(edges[i+1]-edges[i])))
        d.rectangle((x, 1044, x+272, 1050), fill="#5975A2" if PALETTE[k] in (BLUE, INK) else "#ABAD9E")
        if p > 0:
            d.rectangle((x, 1044, x+round(272*p), 1050), fill=LIME if PALETTE[k] in (BLUE, INK) else BLUE)
    return im


def encode(output, audio, duration, frame):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    args = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0", "-i", str(audio), "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-crf", "17", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-b:a", "192k", "-movflags", "+faststart", "-metadata", "title=课表 Lite · 明天有早八吗？"]
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        movie = Path(tmp) / "render.mp4"
        with subprocess.Popen(args+[str(movie)], stdin=subprocess.PIPE) as proc:
            for n in range(round(duration*FPS)):
                proc.stdin.write(frame(n/FPS).tobytes())
            proc.stdin.close()
            if proc.wait():
                raise RuntimeError("FFmpeg 未完成编码")
        movie.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--voice", default="Microsoft Huihui Desktop")
    parser.add_argument("--preview", action="store_true", help="只做音频、字幕和分镜预览")
    parser.add_argument("--output", type=Path, default=BUILD / "promo-v2.mp4")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.suffix.lower() != ".mp4" or output in {HERE / "promo.mp4", HERE / "promo-silent.mp4"}:
        parser.error("请指定新的 MP4 文件名，保留旧版宣传片")
    output.parent.mkdir(parents=True, exist_ok=True)
    _, lines = load_script()
    audio, spans, edges = build_audio(lines, BUILD / "audio", args.voice)
    starts = [s for i in range(6) for s in (edges[i], spans[2*i+1][0]-.12)] + [edges[-1]]
    if not all(starts[k] <= a < b <= starts[k+1] for k, (a, b) in enumerate(spans)):
        raise ValueError("字幕超出镜头范围")
    objects = props()

    def frame(t):
        return compose(t, lines, spans, edges, starts, objects)

    srt = "\n\n".join(f"{i+1}\n{timecode(a)} --> {timecode(b)}\n{lines[i]}" for i, (a, b) in enumerate(spans))
    output.with_suffix(".srt").write_text(srt + "\n", encoding="utf-8-sig")
    preview = Image.new("RGB", (3*576, 4*324))
    for i, (a, b) in enumerate(spans):
        preview.paste(frame(a + .72*(b-a)).resize((576, 324), Image.Resampling.LANCZOS), (i%3*576, i//3*324))
    preview.save(output.with_name(output.stem+"-preview.jpg"), quality=95)
    shot(0, 3.0, starts[1], objects).save(output.with_name(output.stem+"-cover.png"))
    print(f"共 {edges[-1]} 秒，{round(edges[-1]*FPS)} 帧，分幕 {edges}", flush=True)
    if not args.preview:
        encode(output, audio, edges[-1], frame)
        print(f"{output} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
