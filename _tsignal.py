# -*- coding: utf-8 -*-
"""盘中做 T 提示：看自选股今天的分时，价格离分时均价线（成交额加权的平均价）远了、而且开始掉头时提醒。

    高抛：现价比均价高出 dev% 以上，在今天振幅的上沿，而且从最近 5 分钟的高点回落了（冲高乏力）
    低吸：现价比均价低 dev% 以上，在今天振幅的下沿，而且从最近 5 分钟的低点回升了（止跌）

dev 按这只票最近 10 天的平均振幅自动定（振幅的 0.35 倍，夹在 1%~4% 之间）：大盘股 1% 就算远，妖股要 3%~4%。
开盘 15 分钟内均价线还没稳、14:55 以后来不及反向操作，都不提示；离涨跌停不到 1.5% 的也不提示（封板 / 压板不是做 T 的时机）；
单边行情（9:45 以后 85% 以上的时间都在均价线上方 / 下方）时逆着走的高抛 / 低吸照样提示，但标出来：
单边日做反 T 容易卖飞 / 接刀（回放过：硬过滤会把「涨了一上午突然跳水」这种最该高抛的也滤掉）。
都是纯计算，不联网；盯盘（_watch.py）负责拉数据、去重和冒气泡。
"""

START, END = "0945", "1455"
EDGE = 0.25                      # 「上沿 / 下沿」：今天振幅最上面 / 最下面的这么多
TURN = 0.003                     # 从最近 5 分钟的高点回落 / 低点回升至少 0.3% 才算掉头
ONE_SIDE = 0.85                  # 这么多时间在均价线同一侧算单边


def _tmin(hhmm):
    """HHMM -> 开盘后第几个交易分钟（午休不算）。"""
    m = int(hhmm[:2]) * 60 + int(hhmm[2:])
    return m - 570 if m <= 690 else 120 if m < 780 else m - 660


def avg_price(mins):
    """分时均价线（成交额加权）。mins: [(HHMM, 价格, 这段时间的成交额)]。"""
    w = sum(a for _, _, a in mins if a)
    return sum(p * a for _, p, a in mins if a) / w if w else None


def auto_dev(bars, n=10):
    """最近 n 天平均振幅（%）的 0.35 倍，夹在 1~4。bars: _bars() 的日 K（今天那根不算）。"""
    amps = [(b[2] - b[3]) / a[1] * 100 for a, b in zip(bars, bars[1:]) if a[1]][-n:]
    if not amps:
        return 1.5
    return min(max(sum(amps) / len(amps) * 0.35, 1.0), 4.0)


def one_side(mins):
    """9:45 以后有多少比例的分钟在（当时的）均价线上方 -> 0~1；不到 10:30 返回 None。"""
    w = pw = 0.0
    above = n = 0
    for t, p, a in mins:
        if a:
            w, pw = w + a, pw + p * a
        if t >= START and w:
            n += 1
            above += p > pw / w
    return above / n if n >= 45 else None             # 10:30 以前时间太短，谈不上单边


def t_signal(mins, dev, pct=None, limit=10.0):
    """-> {"kind": "high" / "low", "price", "avg", "off": 偏离 %, "against": 是不是逆着单边行情} 或 None。"""
    if not mins or not (START <= mins[-1][0] <= END):
        return None
    if pct is not None and abs(pct) >= limit - 1.5:
        return None
    avg = avg_price(mins)
    if not avg:
        return None
    prices = [p for _, p, _ in mins]
    price, hi, lo = prices[-1], max(prices), min(prices)
    end = _tmin(mins[-1][0])
    recent = [p for t, p, _ in mins if end - 5 <= _tmin(t) <= end]
    off = (price / avg - 1) * 100
    span = hi - lo
    if off >= dev and price >= hi - span * EDGE and price <= max(recent) * (1 - TURN):
        kind = "high"
    elif off <= -dev and price <= lo + span * EDGE and price >= min(recent) * (1 + TURN):
        kind = "low"
    else:
        return None
    side = one_side(mins)
    against = side is not None and (side >= ONE_SIDE if kind == "high" else side <= 1 - ONE_SIDE)
    return {"kind": kind, "price": price, "avg": avg, "off": off, "against": against}
