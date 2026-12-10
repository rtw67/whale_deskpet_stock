# -*- coding: utf-8 -*-
"""RSI(14) 超买超卖：低于 30 是买点，高于 70 是卖点。"""

NAME = "rsi"
TITLE = "RSI 超买超卖"
SCOPE = "watch"
PERIOD = "tier"
WEIGHT = 1                        # 综合打分时的分量
LOW, HIGH = 30, 70


def check(s):
    r = s.rsi(14)
    if r is None:
        return None
    if r < LOW:
        return s.buy("RSI 超卖 %.0f" % r)
    if r > HIGH:
        return s.sell("RSI 超买 %.0f" % r)
    return None
