# -*- coding: utf-8 -*-
"""全市场选股：均线多头排列刚形成。

MA5 > MA10 > MA20 > MA60 今天刚成立（昨天还不是），趋势转强的确认信号。
"""

NAME = "ma_bull"
TITLE = "均线多头排列"
SCOPE = "market"
PERIOD = "day"
WEIGHT = 1
LABEL = "多头"
ICON = "bull"
TIP = "多头排列"


def prefilter(row):
    return row["pct"] is not None and row["pct"] > 0


def _bull(s, i):
    vals = [s.ma_series(n)[i] for n in (5, 10, 20, 60)]
    return None not in vals and vals[0] > vals[1] > vals[2] > vals[3]


def check(s):
    if len(s.closes) < 62:
        return None
    if _bull(s, -1) and not _bull(s, -2):
        return s.buy("均线多头排列")
    return None
