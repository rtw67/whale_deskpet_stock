# -*- coding: utf-8 -*-
"""全市场选股 · 加分项：趋势向上。

收盘 > 20 日线 > 60 日线，而且 20 日线还在往上走（比 5 天前高）。单独选中只有 +1，
主要是给金叉、突破这类信号加分——同样是金叉，趋势里的比下跌途中反抽的靠谱。
"""

NAME = "trend_up"
TITLE = "趋势向上"
SCOPE = "market"
PERIOD = "day"
WEIGHT = 1
LABEL = "趋势"
TIP = "趋势向上"
MENU = False                      # 加分项：不进菜单，只参与今日关注
MAX_CHECK = 500


def prefilter(row):
    return row["pct"] is not None and row["pct"] > 0


def check(s):
    ma20, ma60 = s.ma_series(20), s.ma_series(60)
    if len(s.closes) < 66 or ma60[-1] is None or ma20[-6] is None:
        return None
    if s.closes[-1] > ma20[-1] > ma60[-1] and ma20[-1] > ma20[-6]:
        return s.buy("趋势向上（站上 20、60 日线）")
    return None
