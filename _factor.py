# -*- coding: utf-8 -*-
"""量价因子打分：给自选股打「过热」分，掉进避雷区就提醒；聊天时她拿这个分给买入建议。

回测（全 A 2017~2026 的日 K，A 股量价因子的老结论在这十年每一年都成立）：
最近涨得猛、有大阳线、放量、量价同步、波动大、上影线多的票（「过热」），之后两周平均跑输同池等权约 1%——**避雷可信**。
反过来挑「该买的」很弱：综合分前 10% 每 10 天只比平均好约 0.3%，越往顶端越不稳（前 2% 只好 0.07%，一半年份为负），
所以不出全市场的买入提示。少换手地拿前排（每 10 天调仓，已持有的还在前 70% 就不换）回测年化 2017~2021 +5.0%、
2022~2026 +3.9%，同期大盘股等权 -0.3%、-10.2%，但偏防守、大涨年份会落后，只当背景知识。
择时（均线、宽度、量能、RSRS、波动率目标等，2017~2021 选参数、2022 后验证）没有稳定有效的，没加。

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
import os
import time

import _market as market
from _common import pmap
from deskpet.util import data_path, load_json, save_json

FACTORS = (("ivol20", -1, "波动大"), ("pvcorr20", -1, "量价同步"), ("max20", -1, "有大阳线"),
           ("intraday20", -1, "日内拉升多"), ("mom20", -1, "近期涨多"), ("amt5_60", -1, "放量"),
           ("ushadow20", -1, "上影线多"), ("overnight20", 1, "隔夜弱"))
BARS = 90                     # 每只拉多少根日 K（ivol 要 60 日 beta + 20 日残差）
AVOID = 0.1                   # 最差的 10% 算避雷
FILE = "stock_factor.json"    # 最近一次打分（盘面显示自选的因子分、聊天时查）
# 稳健池：Qlib 的 TopkDropoutStrategy（microsoft/qlib 回测示例的默认策略）。持有 POOL_TOPK 只，
# 每 POOL_EVERY 个交易日调一次：卖掉持仓里打分最差的 POOL_DROP 只，再按分数从高往低补满。
# 打分 =「防守综合」：低 60 日波动 + 低 60 日贝塔 + 8 因子综合分，三者在池子里的百分位相加。
# 回测（大盘 800，月度调仓，扣成本）：2017~2021 年化 +5.0%、夏普 0.23、最大回撤 -25%；
# 2022~2026 年化 +4.7%、夏普 0.23、回撤 -18%（同期大盘股等权 -6.8%、回撤 -50%）。偏防守，大盘跌的年份也会亏。
POOL_FILE = "stock_pool.json"
POOL_TOPK, POOL_DROP, POOL_EVERY = 50, 5, 20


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
            "overnight20": _mean([o[i] / c[i - 1] - 1 for i in last20]),
            # 下面两个不进综合分，给稳健池的「防守」打分用
            "vol60": _std(r[-60:]), "beta60": beta}


def _pct(sorted_vals, x):
    """x 在一组数里的百分位（0~1，相等的算一半）。"""
    lo, hi = bisect.bisect_left(sorted_vals, x), bisect.bisect_right(sorted_vals, x)
    return (lo + hi) / 2.0 / len(sorted_vals)


def _good(f, dist):
    """每个因子在池子分布里的「好」分位（0~1，方向已经乘进去）。"""
    return {k: (_pct(dist[k], f[k]) if s > 0 else 1 - _pct(dist[k], f[k])) for k, s, _ in FACTORS}


def _grade(good, ref):
    """-> {"p": 综合分位 0~1, "d": 档 1~10, "bad": [拖分最多的至多 3 个因子说明]}"""
    p = _pct(ref, sum(good.values()))
    bad = [label for k, _, label in sorted(FACTORS, key=lambda x: good[x[0]]) if good[k] <= 0.2][:3]
    return {"p": round(p, 4), "d": min(10, int(p * 10) + 1), "bad": bad}


def score(pool, extra=None):
    """pool / extra: {代码: 因子 dict}。分位按 pool 算（extra 是池子外的自选股，拿池子的分布去比）。
    -> ({代码: _grade 的结果}, 各因子的池子分布, 池子综合分的分布)"""
    dist = {k: sorted(f[k] for f in pool.values()) for k, _, _ in FACTORS}
    good = {code: _good(f, dist) for code, f in dict(pool, **(extra or {})).items()}
    ref = sorted(sum(good[c].values()) for c in pool)
    return {code: _grade(g, ref) for code, g in good.items()}, dist, ref


def score_one(proxy, code6):
    """池子外的一只（聊天时问到的）：拉它的日 K，拿最近一次打分存下的池子分布去比。网络慢，在后台线程里调。"""
    last = latest()
    if not last.get("dist"):
        raise OSError("还没打过分（每个交易日 14:40 打，或者菜单「选股 → 关注」）")
    f = raw(market.day_ohlc(proxy, market._code6(code6), BARS), last.get("mkt") or {})
    if not f:
        raise OSError("日 K 不够（新股？）")
    return _grade(_good(f, last["dist"]), last["ref"])


# 港股不打分：港股通 550 只十年回测，A 股这 8 个因子的避雷不成立（最差组 10 年里只有 4 年跑输）；
# 按港股自己的规律重选（只用 2017~2021 选）只剩「隔夜涨幅」一个，10 天勉强、20 天不成立，太弱，不上线。
HK_NOTE = "港股不适用（港股通回测里避雷信号太弱）"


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
    sc, dist, ref = score(pool, extra)
    res = {"day": time.strftime("%Y%m%d"), "at": time.time(),
           "scope": scope if keep is not None and str(scope).lower() != "all" else "A500",
           "total": len(pool), "missing": len(pool_codes) - len(pool),
           "scores": sc, "names": {c: names.get(c) or c for c in sc},
           "dist": dist, "ref": ref, "mkt": mkt,                      # 池子外的票临时打分用（score_one）
           "pct": {c: rows[c][1] for c in sc if c in rows}, "mine": [c for c in mine if c in sc]}
    save_json(data_path(FILE), res)
    if log:
        log("因子打分：%d 只（缺 %d），%.0f 秒" % (len(pool), res["missing"], time.time() - t0))
    try:
        update_pool(defense(pool, sc), {c: rows[c][1] for c in pool if c in rows}, res["names"], log)
    except (OSError, ValueError, KeyError) as exc:
        if log:
            log("稳健池没更新：%s" % exc)
    return res


# ---------------------------------------------------------------------- 稳健池（Qlib TopkDropout）
def defense(pool, sc):
    """防守综合分：低 vol60 + 低 beta60 + 8 因子综合分位，各自在池子里的百分位相加（0~3，越大越好）。"""
    vs = sorted(f["vol60"] for f in pool.values())
    bs = sorted(f["beta60"] for f in pool.values())
    return {c: (1 - _pct(vs, f["vol60"])) + (1 - _pct(bs, f["beta60"])) + sc[c]["p"] for c, f in pool.items()}


def _limit_up(code6, pct):
    return pct is not None and pct >= (19.5 if code6.startswith(("300", "301", "302", "688", "689")) else 9.5)


def update_pool(score_of, pct_of, names, log=None):
    """每次打分后调：离上次调仓满 POOL_EVERY 次（交易日）或者还没建池，就按 TopkDropout 调一次。
    卖：持仓里打分最差的 POOL_DROP 只（掉出选股范围的算最差）；买：没持有的按分数从高往低补满 POOL_TOPK，
    今天涨停的不买（实际明天开盘多半买不到）。存在 data/stock_pool.json。"""
    st = load_json(data_path(POOL_FILE), {}) or {}
    held = st.get("holdings") or []
    runs = int(st.get("runs", 0)) + 1
    if held and runs < POOL_EVERY:
        st["runs"] = runs
        save_json(data_path(POOL_FILE), st)
        return st
    rank = sorted(score_of, key=lambda c: -score_of[c])
    sell = sorted(held, key=lambda c: score_of.get(c, -1))[:POOL_DROP] if held else []
    keep = [c for c in held if c not in sell]
    buy = [c for c in rank if c not in keep and c not in sell and not _limit_up(c, pct_of.get(c))]
    buy = buy[:max(POOL_TOPK - len(keep), 0)]
    st = {"day": time.strftime("%Y%m%d"), "runs": 0, "holdings": keep + buy, "added": buy, "dropped": sell,
          "names": {c: names.get(c, c) for c in keep + buy + sell},
          "score": {c: round(score_of.get(c, 0), 3) for c in keep + buy}}
    save_json(data_path(POOL_FILE), st)
    if log:
        log("稳健池调仓：卖 %d 只、买 %d 只（持有 %d 只）" % (len(sell), len(buy), len(st["holdings"])))
    return st


def pool_state():
    return load_json(data_path(POOL_FILE), {}) or {}


_latest = {"mtime": None, "data": {}}


def latest():
    """最近一次打分（盘面看自选的因子分）。文件 200KB 上下，盘面每次重画都要用：文件没变就用内存里的。"""
    path = data_path(FILE)
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    if mtime != _latest["mtime"]:
        _latest.update(mtime=mtime, data=load_json(path, {}) or {})
    return _latest["data"]


def describe(code6, f=None):
    """一只票的因子分说明（聊天、报告用）：「因子分 1/10（避雷：波动大、放量——…）」。不在最近一次打分里返回空。"""
    f = f or (latest().get("scores") or {}).get(code6)
    if not f:
        return ""
    if f["p"] < AVOID:
        return "因子分 %d/10（避雷：%s——近期过热，回测之后两周平均跑输约 1%%）" % (f["d"], "、".join(f["bad"]) or "综合垫底")
    return "因子分 %d/10%s" % (f["d"], "（偏弱的：%s）" % "、".join(f["bad"]) if f["bad"] else "")


# ---------------------------------------------------------------------- 报告
def report(res):
    """-> (标题, markdown, 气泡文字)。只看自选；自选没掉进避雷区时气泡为空（安静存档）。"""
    now = time.strftime("%Y-%m-%d %H:%M")
    head = "⭐ %s 今日关注（自选因子分）" % now
    sc, nm, pct = res["scores"], res["names"], res["pct"]
    mine_avoid = [c for c in res["mine"] if sc[c]["p"] < AVOID]
    md = ["# " + head, "",
          "> 在 %s %d 只里按 8 个量价因子排位（%s），分 10 档，10 最好。" % (
              res["scope"], res["total"], "、".join(x[2] for x in FACTORS)),
          "> 回测（全 A 2017~2026）：1 档（最差 10%%，避雷）之后两周平均跑输约 1%%，每年都成立；"
          "其他档位之间差别不大，高分不代表能涨。不是投资建议。", ""]
    if res["mine"]:
        md += ["| 代码 | 名称 | 涨跌 | 因子分 | 偏弱的 |", "|---|---|---|---|---|"]
        for c in sorted(res["mine"], key=lambda c: sc[c]["p"]):
            md.append("| %s | %s | %s | %d/10%s | %s |" % (
                c, nm[c], "%+.2f%%" % pct[c] if pct.get(c) is not None else "-", sc[c]["d"],
                " ⚠ 避雷" if c in mine_avoid else "", "、".join(sc[c]["bad"]) or "-"))
    else:
        md.append("没有能打分的自选（港股、北交所不算）。")
    if res.get("missing"):
        md += ["", "> 有 %d 只日 K 没拉到，没参与排位。" % res["missing"]]
    bubble = ""
    if mine_avoid:
        bubble = "⚠ 自选「%s」近期过热（%s），历史上之后两周平均跑输约 1%%\n点我看报告" % (
            "、".join(nm[c] for c in mine_avoid[:3]), "、".join(sc[mine_avoid[0]]["bad"]) or "因子分垫底")
    return head, "\n".join(md), bubble
