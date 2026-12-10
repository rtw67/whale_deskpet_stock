# -*- coding: utf-8 -*-
"""KDJ(9,3,3) 的 J 值：低于 0 过低（买点），高于 100 过高（卖点）。"""

NAME = "kdj"
TITLE = "KDJ J 值"
SCOPE = "watch"
PERIOD = "tier"
WEIGHT = 1                        # 综合打分时的分量


def check(s):
    got = s.kdj(9)
    if got is None:
        return None
    j = got[2]
    if j < 0:
        return s.buy("KDJ J 值过低 %.0f" % j)
    if j > 100:
        return s.sell("KDJ J 值过高 %.0f" % j)
    return None
