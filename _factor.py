# -*- coding: utf-8 -*-
"""量价因子打分：今日关注（稳健池）+ 避雷。

回测（全 A 2017~2026 的日 K，A 股量价因子的老结论在这十年每一年都成立）：
最近涨得猛、有大阳线、放量、量价同步、波动大、上影线多的票（「过热」），之后两周平均跑输同池等权约 1%；
这些因子挑「该躲的」很准，挑「该买的」很弱——综合分最好的那批只比平均好一点，换手一高成本就吃光了。
所以这里出两样东西：
- 避雷：选股范围里综合分最差的 10%。自选股掉进去冒气泡。
- 稳健池：综合分前 POOL_N 只，昨天在池里、今天还在前 70% 的留着不换。回测（大盘 800，每 10 天调仓，扣成本）：
  年化 2017~2021 +5.0%、2022~2026 +3.9%，同期大盘股等权 -0.3%、-10.2%；最大回撤 -26% 对 -46%。
  偏防守：大盘跌的年份也亏（2018 -16%、2022 -10%），涨得猛的年份会落后（2021 +2% 对 +12%、2025 +9% 对 +26%）。
  前排单看只比平均好一点，好处主要来自躲开过热票和少换手；只作参考。
择时（均线、宽度、量能、RSRS、波动率目标等，2017~2021 选参数、2022 后验证）没有稳定有效的，叠在稳健池上反而变差，没加。

八个因子（都用最近的日 K 算；方向：-1 = 越小越好）：
    ivol20      -1  特质波动：日收益扣掉大盘（池子等权）部分后，20 日标准差
    pvcorr20    -1  量价相关：20 日收盘价和成交量的相关系数
    max20       -1  20 日里最大的单日涨幅
    intraday20  -1  20 日平均日内涨幅（收盘 / 开盘）
    mom20       -1  20 日涨幅
    amt5_60     -1  近 5 日成交额 / 近 60 日
    ushadow20   -1  20 日平均上影线
    overnight20 +1  20 日平均隔夜涨幅（开盘 / 昨收）
每个因子在选股范围里排百分位，乘方向加起来 = 综合分，再排一次百分位分成 10 档（10 最好，1 最差）。
"""

import bisect
import math
import time

import _market as market
from _common import pmap
from deskpet.util import data_path, load_json, save_json

FACTORS = (("ivol20", -1, "波动大"), ("pvcorr20", -1, "量价同步"), ("max20", -1, "有大阳线"),
           ("intraday20", -1, "日内拉升多"), ("mom20", -1, "近期涨多"), ("amt5_60", -1, "放量"),
           ("ushadow20", -1, "上影线多"), ("overnight20", 1, "隔夜弱"))
BARS = 90                     # 每只拉多少根日 K（ivol 要 60 日 beta + 20 日残差）
POOL_N = 50                   # 稳健池多少只
KEEP = 0.7                    # 昨天在池里的，综合分还在前 70% 就留着
AVOID = 0.1                   # 最差的 10% 算避雷
FILE = "stock_factor.json"    # 最近一次打分（盘面显示自选的因子分、稳健池留谁）


# ---------------------------------------------------------------------- 计算
def _mean(xs):
    return sum(xs) / len(xs)


def _std(xs):
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _corr(a, b):
    ma, mb = _mean(a), _mean(b)
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if not va or not vb:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def raw(bars, mkt):
    """一只票的八个因子。bars = [(日期, 开, 收, 高, 低, 量)]，mkt = {日期: 池子等权日收益}。数据不够返回 None。"""
    if len(bars) < 65 or any(b[5] is None for b in bars[-60:]):
        return None
    d = [b[0] for b in bars]
    o = [b[1] for b in bars]
    c = [b[2] for b in bars]
    h = [b[3] for b in bars]
    v = [b[5] for b in bars]
    r = [c[i] / c[i - 1] - 1 for i in range(1, len(c))]          # r[i-1] 是第 i 根的收益
    last20 = range(len(c) - 20, len(c))
    pairs = [(r[i - 1], mkt[d[i]]) for i in range(len(c) - 60, len(c)) if d[i] in mkt]
    if len(pairs) < 40:
        return None
    xs, ms = [p[0] for p in pairs], [p[1] for p in pairs]
    mm = _mean(ms)
    var = sum((x - mm) ** 2 for x in ms)
    beta = sum((x - _mean(xs)) * (y - mm) for x, y in zip(xs, ms)) / var if var else 0.0
    resid = [r[i - 1] - beta * mkt[d[i]] for i in last20 if d[i] in mkt]
    pv = _corr([c[i] for i in last20], [v[i] for i in last20])
    amt60 = _mean([v[i] * c[i] for i in range(len(c) - 60, len(c))])
    if pv is None or not amt60 or len(resid) < 15:
        return None
    return {"ivol20": _std(resid), "pvcorr20": pv, "max20": max(r[i - 1] for i in last20),
            "intraday20": _mean([c[i] / o[i] - 1 for i in last20]), "mom20": c[-1] / c[-21] - 1,
            "amt5_60": _mean([v[i] * c[i] for i in range(len(c) - 5, len(c))]) / amt60,
            "ushadow20": _mean([(h[i] - max(o[i], c[i])) / c[i] for i in last20]),
            "overnight20": _mean([o[i] / c[i - 1] - 1 for i in last20])}


def _pct(sorted_vals, x):
    """x 在一组数里的百分位（0~1，相等的算一半）。"""
    lo, hi = bisect.bisect_left(sorted_vals, x), bisect.bisect_right(sorted_vals, x)
    return (lo + hi) / 2.0 / len(sorted_vals)


def score(pool, extra=None):
    """pool / extra: {代码: 因子 dict}。分位按 pool 算（extra 是池子外的自选股，拿池子的分布去比）。
    -> {代码: {"p": 综合分位 0~1, "d": 档 1~10, "bad": [拖分最多的至多 3 个因子说明]}}"""
    sorted_by = {k: sorted(f[k] for f in pool.values()) for k, _, _ in FACTORS}

    def parts(f):
        return {k: (_pct(sorted_by[k], f[k]) if s > 0 else 1 - _pct(sorted_by[k], f[k])) for k, s, _ in FACTORS}

    every = dict(pool, **(extra or {}))
    good = {code: parts(f) for code, f in every.items()}
    total = {code: sum(g.values()) for code, g in good.items()}
    ref = sorted(total[c] for c in pool)
    out = {}
    for code, t in total.items():
        p = _pct(ref, t)
        bad = [label for k, _, label in sorted(FACTORS, key=lambda x: good[code][x[0]]) if good[code][k] <= 0.2][:3]
        out[code] = {"p": round(p, 4), "d": min(10, int(p * 10) + 1), "bad": bad}
    return out


def _limit_up(code6, pct):
    return pct is not None and pct >= (19.5 if code6.startswith(("300", "301", "688")) else 9.5)


# ---------------------------------------------------------------------- 跑一次
def run(proxy, scope, watch_codes, log=None):
    """在选股范围里打分 -> 结果 dict（也存到 data/stock_factor.json）。
    scope：config 的 screen_universe；all（全市场）太多，按 A500 算。watch_codes：自选股（六位或带前缀）。"""
    t0 = time.time()
    keep = market.universe(proxy, scope if scope and str(scope).lower() != "all" else "A500")
    rows = {market._code6(c)[2:]: (n, p) for c, n, p, _, _ in market.fetch_market_rows(proxy) if market._code6(c)}
    names = {c: n for c, (n, _) in rows.items()}
    pool_codes = [c for c in (keep or []) if c in rows and "ST" not in (names.get(c) or "")]
    mine = []
    for c in watch_codes:
        a = market.a_share(c)
        if a and not a.startswith("bj"):
            mine.append(a[2:])
    want = sorted(set(pool_codes) | set(mine))

    def one(c6):
        try:
            return c6, market.day_ohlc(proxy, market._code6(c6), BARS)
        except OSError:
            return c6, None
    bars = dict(pmap(one, want, workers=8))
    got = {c: b for c, b in bars.items() if b}
    if len([c for c in pool_codes if c in got]) < 100:
        raise OSError("日 K 只拉到 %d 只，不够打分" % len(got))
    # 池子等权日收益（算 beta / 特质波动用）
    acc = {}
    for c in pool_codes:
        b = got.get(c) or []
        for i in range(1, len(b)):
            acc.setdefault(b[i][0], []).append(b[i][2] / b[i - 1][2] - 1)
    mkt = {d: _mean(x) for d, x in acc.items() if len(x) >= 50}
    fac = {c: raw(got[c], mkt) for c in got}
    pool = {c: fac[c] for c in pool_codes if fac.get(c)}
    extra = {c: fac[c] for c in mine if c not in pool and fac.get(c)}
    sc = score(pool, extra)
    # 稳健池：昨天的留下还在前 KEEP 的，再从高到低补满；今天涨停买不到的不进
    old = load_json(data_path(FILE), {}) or {}
    today = time.strftime("%Y%m%d")
    prev = old.get("pool_prev" if old.get("day") == today else "pool") or []
    ok = [c for c in pool if not _limit_up(c, rows[c][1])]
    kept = [c for c in prev if c in pool and sc[c]["p"] >= 1 - KEEP]
    fresh = [c for c in sorted(ok, key=lambda c: -sc[c]["p"]) if c not in kept][:max(POOL_N - len(kept), 0)]
    picks = sorted(kept + fresh, key=lambda c: -sc[c]["p"])
    avoid = sorted((c for c in pool if sc[c]["p"] < AVOID), key=lambda c: sc[c]["p"])
    res = {"day": today, "at": time.time(), "scope": scope if keep is not None and str(scope).lower() != "all" else "A500",
           "total": len(pool), "missing": len(pool_codes) - len(pool),
           "pool": picks, "pool_prev": prev, "kept": kept, "avoid": avoid,
           "scores": {c: sc[c] for c in sc}, "names": {c: names.get(c) or c for c in sc},
           "pct": {c: rows[c][1] for c in sc if c in rows}, "mine": [c for c in mine if c in sc]}
    save_json(data_path(FILE), res)
    if log:
        log("因子打分：%d 只（缺 %d），%.0f 秒" % (len(pool), res["missing"], time.time() - t0))
    return res


def latest():
    """最近一次打分（盘面看自选的因子分）。"""
    return load_json(data_path(FILE), {}) or {}


# ---------------------------------------------------------------------- 报告
def report(res, top_avoid=30):
    """-> (标题, markdown, 气泡文字)。"""
    now = time.strftime("%Y-%m-%d %H:%M")
    head = "⭐ %s 今日关注（%s）" % (now, res["scope"])
    sc, nm, pct = res["scores"], res["names"], res["pct"]

    def fp(c):
        return "%+.2f%%" % pct[c] if pct.get(c) is not None else "-"
    mine_avoid = [c for c in res["mine"] if sc[c]["p"] < AVOID]
    md = ["# " + head, "",
          "> %s %d 只按 8 个量价因子打分（%s）。" % (res["scope"], res["total"], "、".join(x[2] for x in FACTORS)),
          "> 回测（全 A 2017~2026）：综合分最差 10% 之后两周平均跑输约 1%，每年都成立——**避雷可信**；"
          "稳健池（少换手）扣成本年化约 +4~5%，同期大盘股等权 -0.3% / -10%，偏防守：大盘跌的年份也会亏、"
          "大涨的年份会落后——**稳健池只作参考**。不是投资建议。", ""]
    md += ["## 自选", ""]
    if res["mine"]:
        md += ["| 代码 | 名称 | 涨跌 | 因子分 | 拖分的 |", "|---|---|---|---|---|"]
        for c in sorted(res["mine"], key=lambda c: sc[c]["p"]):
            md.append("| %s | %s | %s | %d/10%s | %s |" % (c, nm[c], fp(c), sc[c]["d"], " ⚠ 避雷" if c in mine_avoid else "",
                                                     "、".join(sc[c]["bad"]) or "-"))
    else:
        md.append("没有能打分的自选（港股、北交所不算）。")
    md += ["", "## 避雷（综合分最差的 10%%，%d 只，列最差 %d 只）" % (len(res["avoid"]), min(top_avoid, len(res["avoid"]))), "",
           "| 代码 | 名称 | 涨跌 | 拖分的 |", "|---|---|---|---|"]
    for c in res["avoid"][:top_avoid]:
        md.append("| %s | %s | %s | %s |" % (c, nm[c], fp(c), "、".join(sc[c]["bad"]) or "-"))
    kept = set(res["kept"])
    md += ["", "## 稳健池（%d 只；「留」= 昨天就在，没跌出前 %d%% 就不换）" % (len(res["pool"]), KEEP * 100), "",
           "| 代码 | 名称 | 涨跌 | 分位 | |", "|---|---|---|---|---|"]
    for c in res["pool"]:
        md.append("| %s | %s | %s | %.0f%% | %s |" % (c, nm[c], fp(c), sc[c]["p"] * 100, "留" if c in kept else "新"))
    if res.get("missing"):
        md += ["", "> 有 %d 只日 K 没拉到，没参与打分。" % res["missing"]]
    bubble = "今日关注：避雷 %d 只，稳健池 %d 只（新进 %d）" % (len(res["avoid"]), len(res["pool"]),
                                                    len(res["pool"]) - len(kept & set(res["pool"])))
    if mine_avoid:
        bubble += "\n⚠ 自选「%s」近期过热（%s），历史上之后两周平均跑输约 1%%" % (
            "、".join(nm[c] for c in mine_avoid[:3]), "、".join(sc[mine_avoid[0]]["bad"][:3]) or "因子分垫底")
    return head, "\n".join(md), bubble + "\n点我看报告"
