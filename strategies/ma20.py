# -*- coding: utf-8 -*-
"""上穿 / 跌破 20 日线（收盘价和 MA20 比）。"""

NAME = "ma20"
TITLE = "20 日线"
SCOPE = "watch"
PERIOD = "tier"


def check(s):
    if len(s.closes) < 21:
        return None
    ma20 = s.ma_series(20)
    if s.cross_up(s.closes, ma20):
        return s.buy("上穿 20 日线")
    if s.cross_down(s.closes, ma20):
        return s.sell("跌破 20 日线")
    return None
