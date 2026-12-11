# -*- coding: utf-8 -*-
"""全市场选股：底部放量。

股价在 60 日低位区（离 60 日最低价不到 15%、比 60 日最高价低 20% 以上），今天大涨 4% 以上而且放倍量（量比 ≥ 2），
跌久了有资金进场的迹象。
"""

NAME = "bottom_volume"
TITLE = "底部放量"
SCOPE = "market"
PERIOD = "day"
WEIGHT = 1
LABEL = "底量"
ICON = "bottom"
TIP = "底部放量"


def prefilter(row):
    return row["pct"] is not None and row["pct"] >= 4


def check(s):
    low60, high60 = s.lowest(60), s.highest(60)
    if low60 is None or high60 is None:
        return None
    c = s.closes[-1]
    if c > low60 * 1.15 or c > high60 * 0.8:
        return None
    vr = s.vol_ratio(5)
    if vr is None or vr < 2:
        return None
    return s.buy("底部放量（离 60 日低点 +%.0f%%，量比 %.1f）" % ((c / low60 - 1) * 100, vr))
