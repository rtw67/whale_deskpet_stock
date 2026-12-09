# -*- coding: utf-8 -*-
"""技术指标：给策略（strategies/*.py）用，也给框架自己用。都是纯计算，不联网。

输入都是「旧的在前」的序列；返回同样长度的序列（算不出来的位置是 None），或者最后一个值。
"""


def ma(vals, n):
    """简单移动平均序列。前 n-1 个是 None。"""
    out, s = [], 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def ema(vals, n):
    """指数移动平均序列（第一个值当起点）。"""
    if not vals:
        return []
    out, k, e = [], 2.0 / (n + 1), vals[0]
    for i, v in enumerate(vals):
        if i:
            e = v * k + e * (1 - k)
        out.append(e)
    return out


def macd(closes, fast=12, slow=26, signal=9):
    """MACD -> (DIF 序列, DEA 序列, 柱 序列)。柱 = 2 * (DIF - DEA)，和行情软件一致。"""
    dif = [a - b for a, b in zip(ema(closes, fast), ema(closes, slow))]
    dea = ema(dif, signal)
    return dif, dea, [2 * (a - b) for a, b in zip(dif, dea)]


def rsi(closes, n=14):
    """RSI（Wilder 平滑）最后一个值；数据不够返回 None。"""
    if len(closes) <= n:
        return None
    gains = sum(max(closes[i] - closes[i - 1], 0) for i in range(1, n + 1)) / n
    losses = sum(max(closes[i - 1] - closes[i], 0) for i in range(1, n + 1)) / n
    for i in range(n + 1, len(closes)):
        g = max(closes[i] - closes[i - 1], 0)
        l = max(closes[i - 1] - closes[i], 0)
        gains = (gains * (n - 1) + g) / n
        losses = (losses * (n - 1) + l) / n
    if losses == 0:
        return 100.0
    return 100.0 - 100.0 / (1 + gains / losses)


def kdj(closes, highs, lows, n=9):
    """KDJ(n,3,3) 最后一组 (K, D, J)，整段递推。"""
    k = d = 50.0
    for i, close in enumerate(closes):
        hi = max(highs[max(0, i - n + 1):i + 1])
        lo = min(lows[max(0, i - n + 1):i + 1])
        rsv = (close - lo) / (hi - lo) * 100 if hi > lo else 50.0
        k = 2.0 / 3 * k + 1.0 / 3 * rsv
        d = 2.0 / 3 * d + 1.0 / 3 * k
    return k, d, 3 * k - 2 * d


def cross_up(a, b):
    """a 在最后一根上穿 b（上一根 a<=b，这一根 a>b）。a、b 可以是序列或数（数当水平线）。"""
    a0, a1, b0, b1 = _last2(a) + _last2(b)
    return None not in (a0, a1, b0, b1) and a0 <= b0 and a1 > b1


def cross_down(a, b):
    """a 在最后一根下穿 b。"""
    a0, a1, b0, b1 = _last2(a) + _last2(b)
    return None not in (a0, a1, b0, b1) and a0 >= b0 and a1 < b1


def _last2(x):
    if isinstance(x, (int, float)):
        return (x, x)
    if len(x) < 2:
        return (None, None)
    return (x[-2], x[-1])
