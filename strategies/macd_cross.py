# -*- coding: utf-8 -*-
"""MACD(12,26,9) 金叉 / 死叉：DIF 上穿 DEA 是买点，下穿是卖点。"""

NAME = "macd_cross"
TITLE = "MACD 金叉死叉"
SCOPE = "watch"
PERIOD = "tier"


def check(s):
    if len(s.closes) < 35:
        return None
    dif, dea, _ = s.macd()
    if s.cross_up(dif, dea):
        return s.buy("MACD 金叉")
    if s.cross_down(dif, dea):
        return s.sell("MACD 死叉")
    return None
