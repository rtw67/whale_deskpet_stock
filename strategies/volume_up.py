# -*- coding: utf-8 -*-
"""全市场选股 · 加分项：放量上涨。

今天涨 2% 以上、量比 ≥ 1.5（盘中按已过去的交易时间折算成全天量）。有资金推的上涨，
单独选中只有 +1，和金叉、突破撞在一起才显出分量。
"""

NAME = "volume_up"
TITLE = "放量上涨"
SCOPE = "market"
PERIOD = "day"
WEIGHT = 1
LABEL = "放量"
TIP = "放量上涨"
MENU = False                      # 加分项：不进菜单，只参与今日关注


def prefilter(row):
    return row["pct"] is not None and row["pct"] >= 2


def check(s):
    vr = s.vol_ratio(5)
    if vr is not None and vr >= 1.5:
        return s.buy("放量上涨，量比 %.1f" % vr)
    return None
