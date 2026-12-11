# -*- coding: utf-8 -*-
"""盘中做 T 提示：看自选股今天的分时，价格离分时均价线（成交额加权的平均价）远了、而且开始掉头时提醒。

    高抛：现价比均价高出 dev% 以上，在今天振幅的上沿，而且从最近 5 分钟的高点回落了（冲高乏力）
    低吸：现价比均价低 dev% 以上，在今天振幅的下沿，而且从最近 5 分钟的低点回升了（止跌）

dev 按这只票最近 10 天的平均振幅自动定（振幅的 0.35 倍，夹在 1%~4% 之间）：大盘股 1% 就算远，妖股要 3%~4%。
开盘 15 分钟内均价线还没稳、14:55 以后来不及反向操作，都不提示；离涨跌停不到 1.5% 的也不提示（封板 / 压板不是做 T 的时机）。

光有上面这些（「候选」）成功率不高。拿 A500 全部、21 个交易日（2026-11 ~ 12）的 5 分钟 K 回测
（成功 = 之后先朝提示方向走出 max(1%, dev/2)，没先反着走这么多）：全部候选 3382 次只有 26% 成功、收盘平均亏 0.7%——
主要输在大盘带着走的时候（大盘拉升日一大片票同时「高抛」，几乎全错）。再要求下面四条都满足（judge）：

    大盘不同向：对应指数（上证 / 深成 / 创业板 / 科创 50）在它自己均价线的另一边——高抛时大盘在均价线下方
                （大盘已经走弱、这只票还在冲），低吸反过来。偏离是这只票自己的，不是大盘带的
    到了关键位或分时 MACD 背离：关键位 = 高抛在昨日高点 / 20 日高点附近（压力），低吸在昨日低点 / 20 日低点 /
                20 日线附近（支撑）；背离 = 价格新高 DIF 没新高（顶背离）/ 价格新低 DIF 没新低（底背离）
    顺着日线 MA5：高抛时现价在 5 日线上方（短线涨多了），低吸时在下方；逆着 MA5 做的明显差
    这只票今天不是单边：10:30 以后 85% 以上的时间都在均价线同一侧算单边，逆着单边做容易卖飞 / 接刀

各条单独看（全部 3382 次候选）：大盘同向偏离 0.6% 以上的 20% 成功、反向的 56%；分时 MACD 背离把高抛从 26% 提到 36%、
低吸从 25% 提到 40%；高抛时离 MA5 越远越好（MA5 下方 22%、高出 7% 以上 48%）。
四条都满足的 59 次：71% 成功、收盘平均赚 1.0%，分散在 15 个交易日里；股票分成两半分别看是 80% 和 62%。
代价是少：一只票平均一个多月一次。这段时间大盘偏弱，低吸的样本只有几次，说不准；高抛的结论更可靠。
样本就几十次，71% 和 66% 这种差别分不出高低，别当成精确数字。
回测里看不出用处的（缩量、顺 20 日线趋势、偏离分时均价特别大、大盘同步掉头）没放进来。
都是纯计算，不联网；盯盘（_watch.py）负责拉数据、去重和冒气泡。
"""

import _indicators as ind

START, END = "0945", "1455"
EDGE = 0.25                      # 「上沿 / 下沿」：今天振幅最上面 / 最下面的这么多
TURN = 0.003                     # 从最近 5 分钟的高点回落 / 低点回升至少 0.3% 才算掉头
ONE_SIDE = 0.85                  # 这么多时间在均价线同一侧算单边
INDEX_SAME = 0.0                 # 大盘同方向离均价线超过这么多（%）就算大盘带的（0 = 大盘得在均价线另一边）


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
    return above / n if n and mins[-1][0] >= "1030" else None      # 10:30 以前时间太短，谈不上单边


def day_context(bars, day):
    """日 K（_bars 的格式）-> 这一天之前的日线背景：昨日高低、20 日线、20 日高低、前 4 天收盘（算带今天的 MA5）。"""
    prev = [b for b in bars if b[0] < day]
    if len(prev) < 20:
        return {}
    last20 = prev[-20:]
    return {"prev_high": prev[-1][2], "prev_low": prev[-1][3], "ma20": sum(b[1] for b in last20) / 20,
            "high20": max(b[2] for b in last20), "low20": min(b[3] for b in last20),
            "closes4": [b[1] for b in prev[-4:]]}


def macd_divergence(mins, kind, warm=None):
    """分时 MACD 背离：高抛看顶背离（最近 15 分钟的高点不低于前面的高点，DIF 却比那时低），低吸看底背离。
    两个高 / 低点之间至少隔 15 分钟，而且中间回调 / 反弹过 0.5% 以上（是两个波峰，不是一路涨）。
    warm：前一天的分时，接在前面给 MACD 预热（不然开盘那会儿 DIF 不准）。"""
    if not mins:
        return False
    allp = [p for _, p, _ in (warm or [])] + [p for _, p, _ in mins]
    dif = ind.macd(allp)[0][len(allp) - len(mins):]
    times = [_tmin(t) for t, _, _ in mins]
    prices = [p for _, p, _ in mins]
    end = times[-1]
    recent = [i for i, t in enumerate(times) if t >= end - 15]
    early = [i for i, t in enumerate(times) if _tmin(START) - 15 <= t <= end - 30]
    if not recent or not early:
        return False
    pick = max if kind == "high" else min
    p1 = pick(early, key=lambda i: prices[i])
    p2 = pick(recent, key=lambda i: prices[i])
    between = prices[p1 + 1:recent[0]]
    if not between:
        return False
    if kind == "high":
        return (prices[p2] >= prices[p1] * 0.999 and dif[p2] < dif[p1]
                and min(between) <= prices[p1] * 0.995)
    return (prices[p2] <= prices[p1] * 1.001 and dif[p2] > dif[p1]
            and max(between) >= prices[p1] * 1.005)


def index_for(code):
    """这只票看哪个指数：创业板看创业板指、科创板看科创 50，其余沪市看上证、深市看深证成指。"""
    c = code[2:]
    if c.startswith(("300", "301")):
        return "sz399006"
    if c.startswith("688"):
        return "sh000688"
    return "sh000001" if code.startswith("sh") else "sz399001"


def t_signal(mins, dev, pct=None, limit=10.0):
    """候选信号 -> {"kind": "high" / "low", "price", "avg", "off": 偏离 %, "side": 均价线上方时间占比或 None} 或 None。"""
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
    return {"kind": kind, "price": price, "avg": avg, "off": off, "side": one_side(mins)}


def judge(sig, ctx, index_mins, div=False):
    """候选信号够不够格提示 -> (够格, [满足的理由], [差的条件])。四条见模块说明，都满足才够格。
    div：有没有分时 MACD 背离（macd_divergence 算，要前一天的分时预热，所以由调用方算好传进来）。"""
    high = sig["kind"] == "high"
    price = sig["price"]
    ok, miss = [], []
    iavg = avg_price(index_mins) if index_mins else None
    if iavg:
        ioff = (index_mins[-1][1] / iavg - 1) * 100
        if ioff * (1 if high else -1) < INDEX_SAME:
            ok.append("大盘%s" % ("在走弱" if high else "在走强"))
        else:
            miss.append("大盘也在%s（离均价 %+.2f%%）" % ("冲高" if high else "下跌", ioff))
    else:
        miss.append("大盘分时拉不到")
    if not ctx:
        miss.append("日线拉不到")
    elif high and price >= ctx["prev_high"] * 0.995:
        ok.append("到昨日高点 %.2f" % ctx["prev_high"])
    elif high and price >= ctx["high20"] * 0.99:
        ok.append("到 20 日高点 %.2f" % ctx["high20"])
    elif not high and price <= ctx["prev_low"] * 1.005:
        ok.append("到昨日低点 %.2f" % ctx["prev_low"])
    elif not high and price <= ctx["low20"] * 1.01:
        ok.append("到 20 日低点 %.2f" % ctx["low20"])
    elif not high and abs(price / ctx["ma20"] - 1) <= 0.01:
        ok.append("到 20 日线 %.2f" % ctx["ma20"])
    elif div:
        pass
    else:
        miss.append("没到关键位、也没背离")
    if div:
        ok.append("分时 MACD %s背离" % ("顶" if high else "底"))
    if ctx and len(ctx.get("closes4") or []) == 4:
        ma5 = (sum(ctx["closes4"]) + price) / 5
        off5 = (price / ma5 - 1) * 100
        if off5 * (1 if high else -1) >= 0:
            ok.append("%s 5 日线 %.1f%%" % ("高出" if high else "低于", abs(off5)))
        else:
            miss.append("在 5 日线%s（%+.1f%%），逆着短线趋势" % ("下方" if high else "上方", off5))
    side = sig.get("side")
    if side is not None and (side >= ONE_SIDE if high else side <= 1 - ONE_SIDE):
        miss.append("今天单边%s" % ("上涨" if high else "下跌"))
    elif side is not None and 0.3 <= side <= 0.7:
        ok.append("今天震荡")
    return not miss, ok, miss
