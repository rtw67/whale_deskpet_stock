# -*- coding: utf-8 -*-
"""上穿 / 跌破 20 均线（收盘价和这个周期 K 线的 MA20 比：日 K 是 20 日线，周 K 是 20 周线，
30 分 K 是 20 根 30 分钟 K 线的均线）。"""

NAME = "ma20"
TITLE = "20 均线"
SCOPE = "watch"
PERIOD = "tier"
WEIGHT = 1                        # 综合打分时的分量
LINE = {"day": "20 日线", "week": "20 周线"}            # 30 分 K 就叫 MA20（提醒里前面有「30 分 K：」）


def check(s):
    if len(s.closes) < 21:
        return None
    ma20 = s.ma_series(20)
    line = LINE.get(s.period, "MA20")
    if s.cross_up(s.closes, ma20):
        return s.buy("上穿 " + line)
    if s.cross_down(s.closes, ma20):
        return s.sell("跌破 " + line)
    return None
