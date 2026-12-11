# -*- coding: utf-8 -*-
"""MACD(12,26,9) 金叉 / 死叉：DIF 上穿 DEA 是买点，下穿是卖点。
全市场选股时只看今天涨的票，零轴上方的金叉（趋势里的再启动）更可靠，文字里标出来。"""

NAME = "macd_cross"
TITLE = "MACD 金叉死叉"
SCOPE = ("watch", "market")
PERIOD = "tier"
WEIGHT = 2                        # 综合打分时的分量（趋势信号，分量重）
LABEL = "MACD"
ICON = "macd"
TIP = "MACD金叉"


def prefilter(row):
    return row["pct"] is not None and row["pct"] > 1


def check(s):
    if len(s.closes) < 35:
        return None
    dif, dea, _ = s.macd()
    if s.cross_up(dif, dea):
        return s.buy("MACD 金叉" + ("（零轴上）" if dif[-1] > 0 else ""))
    if s.cross_down(dif, dea):
        return s.sell("MACD 死叉")
    return None
