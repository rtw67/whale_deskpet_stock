# -*- coding: utf-8 -*-
"""全市场选股：缩量回踩 20 日线。

20 日线还在往上走（比 5 天前高），今天最低价碰到 20 日线附近（1.5% 以内）、收盘站在线上，
而且缩量（量比 ≤ 0.8）——上升趋势里的回调洗盘，不是放量破位。
"""

NAME = "pullback_ma20"
TITLE = "缩量回踩均线"
SCOPE = "market"
PERIOD = "day"
WEIGHT = 1
LABEL = "回踩"
ICON = "pullback"
TIP = "缩量回踩"
MAX_CHECK = 500                   # 涨跌都不大的票多，名额放宽


def prefilter(row):
    return row["pct"] is not None and -3 <= row["pct"] <= 2.5


def check(s):
    ma20 = s.ma_series(20)
    if len(ma20) < 26 or ma20[-6] is None:
        return None
    m = ma20[-1]
    if m <= ma20[-6] or s.closes[-1] < m or s.lows[-1] > m * 1.015:
        return None
    if s.closes[-2] < ma20[-2]:                       # 昨天就在线下 = 不是回踩，是在线附近磨
        return None
    vr = s.vol_ratio(5)
    if vr is None or vr > 0.8:
        return None
    return s.buy("缩量回踩 20 日线 %.2f，量比 %.1f" % (m, vr))
