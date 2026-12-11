# -*- coding: utf-8 -*-
"""全市场选股：放量突破 20 日新高。

今天涨幅 3% 以上的票里，收盘价站上前 20 个交易日的最高价、站在 20 日线之上，而且放量（量比 ≥ 1.5）。
数据源没给成交量时不看量。
照着改一个就是自己的策略：复制到 config 的 stock.strategy_dirs 里，改 NAME / TITLE / 条件。
"""

NAME = "breakout20"
TITLE = "放量突破新高"
SCOPE = "market"
PERIOD = "day"
WEIGHT = 2
LABEL = "新高"
ICON = "newhigh"
TIP = "放量突破"
# SCHEDULE = "14:50"              # 想每个交易日自动跑一次就打开这行


def prefilter(row):
    return row["pct"] is not None and row["pct"] >= 3


def check(s):
    high20 = s.highest(20)
    ma20 = s.ma(20)
    if high20 is None or ma20 is None:
        return None
    if s.closes[-1] <= high20 or s.closes[-1] <= ma20:
        return None
    vr = s.vol_ratio(5)
    if vr is not None and vr < 1.5:
        return None
    return s.buy("突破 20 日新高 %.2f" % high20 + ("，量比 %.1f" % vr if vr else ""))
