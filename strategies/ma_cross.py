# -*- coding: utf-8 -*-
"""均线金叉 / 死叉：MA5 上穿 MA20 是买点，下穿是卖点。"""

NAME = "ma_cross"
TITLE = "均线金叉死叉"
SCOPE = ("watch", "market")
PERIOD = "tier"
WEIGHT = 2                        # 综合打分时的分量（趋势信号，分量重）
LABEL = "金叉"
ICON = "cross"


def prefilter(row):
    # 全市场选股时：今天涨的才看金叉（跌的票金叉概率很小，省得一只只拉 K 线）
    return row["pct"] is not None and row["pct"] > 2


def check(s):
    if len(s.closes) < 21:
        return None
    ma5, ma20 = s.ma_series(5), s.ma_series(20)
    if s.cross_up(ma5, ma20):
        return s.buy("均线金叉")
    if s.cross_down(ma5, ma20):
        return s.sell("均线死叉")
    return None
