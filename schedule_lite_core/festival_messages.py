"""节日卡片的短祝福和放学寄语。同一张卡只送一句。"""

import re

from .holiday import FESTIVAL_NAMES


# 页眉空间有限，短句可在无课日使用，不预设放学或放假。
CARD_GREETINGS = {
    "start_of_spring": "立春安好，愿你心里的种子发芽。",
    "rain_water": "雨水润春，愿你一路有伞有伴。",
    "awakening": "惊蛰春雷响，愿你鼓起新的勇气。",
    "spring_equinox": "春分正好，愿你忙闲有度。",
    "qingming": "清明时节，愿你和家人平安。",
    "grain_rain": "谷雨润物，愿你的努力都有回音。",
    "start_of_summer": "立夏了，愿你一路有绿荫。",
    "grain_buds": "小满正好，愿你收获小小欢喜。",
    "grain_in_ear": "芒种时节，愿你忙有所获。",
    "summer_solstice": "夏至日长，愿你有空看一场晚霞。",
    "minor_heat": "小暑来了，愿你窗边有清风。",
    "major_heat": "大暑天热，愿你有冰西瓜和好心情。",
    "start_of_autumn": "立秋了，愿晚风吹散你的疲惫。",
    "end_of_heat": "处暑渐凉，愿你夜夜好眠。",
    "white_dew": "白露微凉，愿你身暖心安。",
    "autumn_equinox": "秋分时节，愿你满载而归。",
    "cold_dew": "寒露风起，愿你晚归有灯。",
    "frost_descent": "霜降了，愿你的日子像柿子一样甜。",
    "start_of_winter": "立冬安好，愿你回家有热饭。",
    "minor_snow": "小雪天寒，愿你口袋里有暖意。",
    "major_snow": "大雪时节，愿你围坐有暖。",
    "winter_solstice": "冬至安好，愿你碗里有热汤圆。",
    "minor_cold": "小寒料峭，愿你一路暖和。",
    "major_cold": "大寒将尽，愿你心里已有春意。",
    "new_year": "元旦快乐，愿新岁常有好消息！",
    "lunar_new_year": "新春快乐，愿你和家人岁岁相聚！",
    "lantern": "元宵快乐，愿灯火照亮你的心愿！",
    "labor_day": "劳动节快乐，愿每份付出都有收获！",
    "dragon_boat": "端午安康，愿你家中常有粽香。",
    "qixi": "七夕快乐，愿你抬头有星光。",
    "mid_autumn": "中秋快乐，愿你与惦念的人共赏月。",
    "national_day": "国庆快乐，愿你一路好风景！",
    "double_ninth": "重阳安好，愿家人岁岁康健。",
}


def card_greeting(key: str, name: str, upcoming: bool) -> str:
    if name == "除夕":
        return "除夕安好，愿团圆的灯火等你回家。"
    if key == "new_year" and upcoming:
        return "预祝元旦快乐，愿新岁常有好消息！"
    return CARD_GREETINGS.get(key, "愿你平安顺遂，常有好心情。")


def greeting_prompt(name: str, upcoming: bool) -> str:
    occasion = name + ("将至" if upcoming else "")
    tone = {"清明": "语气平和，寄托思念与平安。", "端午": "祝福平安康健。"}.get(name, "")
    return (
        f"为学生写一句{occasion}的简体中文祝福。{tone}只返回以“愿”开头的短句，含愿字共 6 到 13 个汉字。"
        "不要节名、日期、标点、表情、解释或课程与放假安排。"
    )


def validated_wish(response: str) -> str:
    """只保留可直接排入页眉的祝愿。节名、日期及课程安排由插件提供。"""
    if not isinstance(response, str) or len(response) > 64:
        return ""
    wish = response.strip().rstrip("。！!")
    if not re.fullmatch(r"愿[\u4e00-\u9fff]{5,12}", wish):
        return ""
    if any(name in wish for name in FESTIVAL_NAMES.values()):
        return ""
    if re.search(r"除夕|新春|放假|休假|假期|停课|没课|无课|上课|下课|补课|调休|调课|补班|请假|今天|明天|后天|快乐", wish):
        return ""
    return wish


def with_generated_wish(local: str, wish: str) -> str:
    if not wish:
        return local
    prefix = re.split(r"[，！。]", local, maxsplit=1)[0]
    greeting = f"{prefix}，{wish}。"
    return greeting if len(greeting) <= 21 else local


DISMISSAL_GREETINGS = {
    "start_of_spring": "立春了，愿你放学的路上，遇见第一抹新绿。",
    "rain_water": "雨水润春，放学记得带伞，愿你一路平安。",
    "awakening": "惊蛰春雷响，愿你心里的小计划也悄悄发芽。",
    "spring_equinox": "春分昼夜平，愿你把时间分给喜欢的事，也分给自己。",
    "qingming": "清明时节，愿你与家人平安，出行多留心。",
    "grain_rain": "谷雨时节，愿你种下的每份努力，都有回音。",
    "start_of_summer": "立夏了，愿你放学时有树荫，回家时有凉风。",
    "grain_buds": "小满正好，愿你有小小收获，也有慢慢长大的从容。",
    "grain_in_ear": "芒种时节，愿你忙有所获，也记得好好吃饭。",
    "summer_solstice": "夏至日长，愿你合上书，还有一段明亮的傍晚。",
    "minor_heat": "小暑来了，记得喝水，愿你一路都有清风。",
    "major_heat": "大暑天热，愿你放学后有冰西瓜，也有好心情。",
    "start_of_autumn": "立秋了，愿第一缕秋风，吹散一天的疲惫。",
    "end_of_heat": "处暑渐凉，愿你卸下书包，也卸下一天的忙碌。",
    "white_dew": "白露微凉，晚归记得添件衣，愿你一路安稳。",
    "autumn_equinox": "秋分时节，愿你收获踏实，也留点时间看夕阳。",
    "cold_dew": "寒露风起，愿你回去的路上有暖光相伴。",
    "frost_descent": "霜降了，愿你像枝头的柿子，越过风霜越甜。",
    "start_of_winter": "立冬了，愿你回去有热饭，入夜有好梦。",
    "minor_snow": "小雪天寒，愿你口袋里有暖意，脚下有坦途。",
    "major_snow": "大雪时节，愿你晚归有灯，围坐有暖。",
    "winter_solstice": "冬至安好，愿你吃上一碗热汤圆，往后的白昼越来越长。",
    "minor_cold": "小寒料峭，放学别忘了围巾，愿你一路暖和。",
    "major_cold": "大寒将尽，愿你在寒冬里也能攒下一份春意。",
    "new_year": "元旦快乐！愿新一年有好消息，也有睡到自然醒的早晨。",
    "lunar_new_year": "新春快乐！愿你归途顺利，和家人吃顿团圆饭。",
    "lantern": "元宵快乐！愿团圆的灯火和汤圆，都暖到心里。",
    "labor_day": "劳动节快乐！今天辛苦了，愿你自在休息，尽兴出发。",
    "dragon_boat": "端午安康，愿你一路顺风，回家有粽香。",
    "qixi": "七夕快乐！愿你抬头有星光，身边有知己。",
    "mid_autumn": "中秋快乐！愿你和惦念的人，共赏一轮明月。",
    "national_day": "国庆快乐！愿你出发一路顺风，归来满载好心情。",
    "double_ninth": "重阳安好，愿家人康健，今天也记得给家里打个电话。",
}
