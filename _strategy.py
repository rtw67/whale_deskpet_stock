# -*- coding: utf-8 -*-
"""自定股票策略：一个策略一个 .py，同一套写法既能盯自选（盘中定时）、也能全市场选股（出报告）。

策略放在哪：扩展自己的 strategies/ 目录（内置的几条），以及 config 的 stock.strategy_dirs 里的目录
（自己写的放这里，升级扩展不会被覆盖）。文件名以 _ 开头的不加载。改了文件下一次运行自动重新加载，不用重启。

一个策略长这样（strategies/rsi.py）：

    NAME = "rsi"                    # 唯一的名字；config 的 stock.strategies 里按它开关：{"rsi": false}
    TITLE = "RSI 超买超卖"           # 提醒、报告里显示的名字
    SCOPE = "watch"                 # watch：盯自选；market：全市场选股；两个都要写 ("watch", "market")
    PERIOD = "tier"                 # K 线：30m / day / week；tier = 跟着自选分级（日标的 30m、周标的 day、月标的 week）
    WEIGHT = 1                      # 可选：盯自选时这条信号的分量（默认 1）。同一只票的买点加分、卖点减分，
                                    # 合计到 ±watch_signal_min_score（默认 2）才提醒买 / 卖，不会又买又卖

    def check(s):                   # s 是一只股票（见下面的 Stock），返回 None / s.buy(..) / s.sell(..) / s.info(..) / 列表
        r = s.rsi(14)
        if r is not None and r < 30:
            return s.buy("RSI 超卖 %.0f" % r)

全市场选股（SCOPE 含 market）还可以写：
    def prefilter(row):             # 先用全市场快照粗筛，只有通过的才拉 K 线精算（5000 多只逐个拉太慢）
        return row["pct"] >= 5       # row: code（六位）、name、pct（今日涨跌幅）、change60（60 日涨跌幅，可能 None）、price
    LABEL = "强势"                   # 「选股」菜单泡泡上的字（2~3 个字），默认取 TITLE 前两个字
    TIP = "强势选股"                 # 悬停说明（最多 4 个字），默认取 TITLE 前四个字
    SCHEDULE = "15:10"              # 可选：每个交易日这个点之后自动跑一次（不写就只在菜单里手动跑）
    MAX_CHECK = 200                 # 可选：最多精算几只（默认 200）
    MENU = False                    # 可选：不进「选股 → 技术」菜单，只参与「今日关注」（单独跑没意义的加分项）

「今日关注」：所有全市场策略各跑一遍，同一只票被几个策略选中就把 WEIGHT 加起来，合计 ≥ 2 的按分数排。
事件型信号（金叉、突破）WEIGHT 给 2，状态型的加分项（趋势向上、放量上涨）给 1——单独命中加分项进不了单子。

什么时候跑（盯自选）：按 K 线周期——30m 每半小时（10:00 … 14:30，14:50 再来一次）、day 每天 14:50、
week 每周五 14:50（时间见 config 的 watch_signal_at）。同一个信号每天只提醒一次。
"""

import glob
import importlib.util
import os
import sys
import time
import traceback

from deskpet import net

import _indicators as ind
import _market as market
from _common import pmap

HERE = os.path.dirname(os.path.abspath(__file__))
BUILTIN_DIR = os.path.join(HERE, "strategies")
PERIODS = ("30m", "day", "week")
MARKET_DEFAULT = 300               # 全市场策略没写 prefilter 时：按今日涨幅取前这么多只
MAX_CHECK = 200

_loaded = {}                       # 路径 -> (mtime, 模块)


# ---------------------------------------------------------------------- 加载
def strategy_dirs(cfg):
    return [BUILTIN_DIR] + [d for d in (cfg.get("strategy_dirs") or []) if d]


def load(cfg, log=None):
    """所有启用的策略模块（按文件名排）。改过的文件重新加载；出错的记日志跳过。"""
    mods, seen = [], set()
    for d in strategy_dirs(cfg):
        for path in sorted(glob.glob(os.path.join(d, "*.py"))):
            if os.path.basename(path).startswith("_"):
                continue
            try:
                mtime = os.path.getmtime(path)
                hit = _loaded.get(path)
                if hit and hit[0] == mtime:
                    mod = hit[1]
                else:
                    name = "deskpet_stock_strategy_" + os.path.splitext(os.path.basename(path))[0]
                    spec = importlib.util.spec_from_file_location(name, path)
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[name] = mod
                    spec.loader.exec_module(mod)
                    _loaded[path] = (mtime, mod)
            except Exception:                                      # noqa: BLE001
                if log:
                    log("策略加载失败 %s:\n%s" % (path, traceback.format_exc()))
                continue
            name = getattr(mod, "NAME", None)
            if not name or not callable(getattr(mod, "check", None)) or name in seen:
                continue
            seen.add(name)
            if (cfg.get("strategies") or {}).get(name, getattr(mod, "ENABLED", True)):
                mods.append(mod)
    return mods


def scopes(mod):
    s = getattr(mod, "SCOPE", "watch")
    return (s,) if isinstance(s, str) else tuple(s)


def title(mod):
    return getattr(mod, "TITLE", mod.NAME)


def label(mod):
    return getattr(mod, "LABEL", None) or title(mod)[:2]


def tip(mod):
    return getattr(mod, "TIP", None) or title(mod)[:4]


# ---------------------------------------------------------------------- 给策略的一只股票
class Stock:
    """check(s) 拿到的东西。

    行情：s.code（sh600000）、s.code6（600000）、s.name、s.price、s.pct（今日涨跌幅 %）、s.period（这次用的 K 线）
    K 线：s.bars [(时间, 收盘, 最高, 最低, 成交量)]，旧的在前，最后一根是正在走的（用实时价更新过）
          s.closes / s.highs / s.lows / s.volumes（成交量可能是 None：数据源没给）
    指标：s.ma(n) / s.ema(n) 最后一个值；s.ma_series(n) / s.ema_series(n) 整个序列
          s.macd() -> (DIF, DEA, 柱) 三个序列；s.rsi(n=14)；s.kdj(n=9) -> (K, D, J)
          s.highest(n) / s.lowest(n)：最近 n 根（不含最后一根）的最高 / 最低价
          s.vol_ratio(n=5)：最后一根的量 / 前 n 根的平均量（日 K 盘中按已过去的交易时间折算成全天量）；
                            没有量的数据返回 None
          s.cross_up(a, b) / s.cross_down(a, b)：a 在最后一根上穿 / 下穿 b（序列或数）
    结果：s.buy(文字) / s.sell(文字) / s.info(文字)
    """

    def __init__(self, code, name, price, pct, period, bars, row=None):
        self.code, self.code6, self.name = code, code[2:], name
        self.price, self.pct, self.period, self.bars = price, pct, period, bars
        self.row = row or {}
        self.closes = [b[1] for b in bars]
        self.highs = [b[2] for b in bars]
        self.lows = [b[3] for b in bars]
        self.volumes = [b[4] if len(b) > 4 else None for b in bars]

    # 指标
    def ma_series(self, n):
        return ind.ma(self.closes, n)

    def ema_series(self, n):
        return ind.ema(self.closes, n)

    def ma(self, n):
        return self.ma_series(n)[-1] if len(self.closes) >= n else None

    def ema(self, n):
        return self.ema_series(n)[-1] if self.closes else None

    def macd(self, fast=12, slow=26, signal=9):
        return ind.macd(self.closes, fast, slow, signal)

    def rsi(self, n=14):
        return ind.rsi(self.closes, n)

    def kdj(self, n=9):
        return ind.kdj(self.closes, self.highs, self.lows, n) if len(self.closes) >= n else None

    def highest(self, n):
        return max(self.highs[-n - 1:-1]) if len(self.highs) > n else None

    def lowest(self, n):
        return min(self.lows[-n - 1:-1]) if len(self.lows) > n else None

    def vol_ratio(self, n=5):
        vols = self.volumes
        if len(vols) <= n or vols[-1] is None:
            return None
        prev = [v for v in vols[-n - 1:-1] if v]
        if len(prev) < n:
            return None
        return vols[-1] * self._day_scale() / (sum(prev) / len(prev))

    def _day_scale(self):
        """日 K 盘中最后一根的量还没走完：按已经过去的交易时间折算成全天（至少按半小时算，免得开盘时放大太多）。"""
        if self.period != "day" or not self.bars or self.bars[-1][0] != time.strftime("%Y%m%d"):
            return 1.0
        t = time.localtime()
        m = t.tm_hour * 60 + t.tm_min
        done = min(max(m - 570, 0), 120) + min(max(m - 780, 0), 120)      # 9:30-11:30、13:00-15:00
        return 240.0 / max(done, 30) if done < 240 else 1.0

    cross_up = staticmethod(ind.cross_up)
    cross_down = staticmethod(ind.cross_down)

    # 结果
    def buy(self, text):
        return {"kind": "buy", "text": text}

    def sell(self, text):
        return {"kind": "sell", "text": text}

    def info(self, text):
        return {"kind": "info", "text": text}


def _results(got):
    if not got:
        return []
    if isinstance(got, dict):
        got = [got]
    return [g for g in got if isinstance(g, dict) and g.get("text")]


def _call(mod, s, log):
    try:
        return _results(mod.check(s))
    except Exception:                                              # noqa: BLE001
        if log:
            log("策略 %s 出错（%s）:\n%s" % (mod.NAME, s.code, traceback.format_exc()))
        return []


# ---------------------------------------------------------------------- 盯自选
def combine(signals, min_score=2):
    """同一只票、同一种 K 线上各个策略的信号合成一个结论，不出现「又买又卖」：
    signals = [(kind, 文字, 权重)]；买点加权重、卖点减权重，合计 ≥ min_score 是买点、≤ -min_score 是卖点，
    中间的算「观望」（指标打架，或者只有一个弱信号）不提醒。info 类的照常带上。
    -> (结论 buy / sell / None, 合计分, 支持结论的那几条文字, info 文字)"""
    score = sum(w if k == "buy" else -w for k, _, w in signals if k in ("buy", "sell"))
    info = [t for k, t, _ in signals if k == "info"]
    if score >= min_score:
        return "buy", score, [t for k, t, _ in signals if k == "buy"], info
    if score <= -min_score:
        return "sell", score, [t for k, t, _ in signals if k == "sell"], info
    return None, score, [], info


def run_watch(proxy, codes, quotes, due, cfg, log=None):
    """盯自选：due 是这会儿到点的 K 线周期（{"30m", "day", ...}）。
    同一只票同一种 K 线上的信号先合成一个结论（见 combine），所以不会出现又买又卖。
    -> [{code, name, period, buy, sell, info, score}]，只返回有结论（或 info）的。"""
    mods = [m for m in load(cfg, log) if "watch" in scopes(m)]
    if not mods or not due:
        return []
    today = time.strftime("%Y%m%d")
    periods = cfg.get("watch_signal_periods")
    out = []
    for c in codes:
        code = market.a_share(c)
        if not code or code.startswith("bj"):
            continue
        q = quotes.get(code) or {}
        tier_period, _ = market.signal_period_for(code, periods)
        bars_by = {}
        found = {}
        for mod in mods:
            p = getattr(mod, "PERIOD", "tier")
            p = tier_period if p == "tier" else p
            if p not in due or p not in PERIODS:
                continue
            if p not in bars_by:
                try:
                    bars = market._bars(proxy, code, p, n=90 if p == "30m" else 70)
                    bars_by[p] = market._update_live_bar(bars, p, today, q.get("price"), q.get("high"), q.get("low"))
                except net.ERRORS:
                    bars_by[p] = None
            if not bars_by[p]:
                continue
            s = Stock(code, q.get("name") or code[2:], q.get("price"), q.get("pct"), p, bars_by[p])
            weight = float(getattr(mod, "WEIGHT", 1))
            for r in _call(mod, s, log):
                found.setdefault(p, []).append((r["kind"], r["text"], weight))
        for p, sig in found.items():
            verdict, score, reasons, info = combine(sig, float(cfg.get("watch_signal_min_score", 2)))
            if verdict is None and log and any(k != "info" for k, _, _ in sig):
                log("自选买卖点：%s %s 观望（%s，合计 %+g）" % (
                    q.get("name") or code, p, "、".join(t for _, t, _ in sig), score))
            if verdict or info:
                out.append({"code": code, "name": q.get("name") or code[2:], "period": p, "score": score,
                            "buy": reasons if verdict == "buy" else [],
                            "sell": reasons if verdict == "sell" else [], "info": info})
    return out


# ---------------------------------------------------------------------- 全市场选股
def _universe_rows(proxy, scope):
    """全市场快照里在选股范围内的那些 -> ([row...], 范围说明)。scope：A500 / 沪深300 / … / all。"""
    rows = market.fetch_market_rows(proxy)
    allrows = [{"code": c, "name": n, "pct": p if isinstance(p, (int, float)) else None,
                "change60": m60 if isinstance(m60, (int, float)) else None,
                "price": px if isinstance(px, (int, float)) else None}
               for c, n, p, m60, px in rows if market._code6(c)]
    keep = market.universe(proxy, scope)
    if keep is None:
        return allrows, "全市场"
    return [r for r in allrows if r["code"] in keep], scope


def run_market(proxy, mod, log=None, scope="all"):
    """在选股范围里跑一个策略 -> {"title", "scope", "total", "checked", "hits": [{code, name, price, pct, signals}]}。
    策略自己写了 UNIVERSE 就用它的范围（比如 "all"），不然用 scope（config 的 screen_universe）。"""
    allrows, scope_name = _universe_rows(proxy, getattr(mod, "UNIVERSE", None) or scope)
    pre = getattr(mod, "prefilter", None)
    if pre:
        cand = []
        for r in allrows:
            try:
                if pre(r):
                    cand.append(r)
            except Exception:                                      # noqa: BLE001
                continue
    else:
        cand = sorted((r for r in allrows if r["pct"] is not None), key=lambda r: -r["pct"])[:MARKET_DEFAULT]
    cand.sort(key=lambda r: -(r["pct"] if r["pct"] is not None else -999))   # 精算名额先给今天涨得多的
    cand = cand[:int(getattr(mod, "MAX_CHECK", MAX_CHECK))]
    period = getattr(mod, "PERIOD", "day")
    period = period if period in PERIODS else "day"
    today = time.strftime("%Y%m%d")

    def one(r):
        code = market._code6(r["code"])
        try:
            bars = market._bars(proxy, code, period, n=90 if period == "30m" else 70)
        except net.ERRORS:
            return None
        price = r["price"]
        if price is None and r["pct"] is not None:
            prev = [b for b in bars if b[0][:8] < today]
            price = prev[-1][1] * (1 + r["pct"] / 100.0) if prev else None
        bars = market._update_live_bar(bars, period, today, price, None, None)
        got = _call(mod, Stock(code, r["name"], price, r["pct"], period, bars, r), log)
        if not got:
            return None
        return {"code": code, "name": r["name"], "price": price, "pct": r["pct"], "signals": got}

    hits = [h for h in pmap(one, cand, workers=8) if h]
    hits.sort(key=lambda h: -(h["pct"] or 0))
    return {"title": title(mod), "scope": scope_name, "total": len(allrows), "checked": len(cand), "hits": hits,
            "period": period}


def market_report(res):
    """全市场选股结果 -> (标题, markdown, 气泡文字)。"""
    now = time.strftime("%Y-%m-%d %H:%M")
    head = "🔎 %s 选股 · %s" % (now, res["title"])
    md = ["# " + head, "",
          "> %s %d 只 → 初筛 %d 只 → 入选 %d 只（%s）" % (
              res.get("scope") or "全市场", res["total"], res["checked"], len(res["hits"]),
              market.PERIOD_NAME.get(res["period"], "")),
          "> 自定策略算出来的技术信号，只是参考，不是投资建议。", ""]
    if res["hits"]:
        md += ["| 代码 | 名称 | 现价 | 涨跌 | 信号 |", "|---|---|---|---|---|"]
        for h in res["hits"]:
            md.append("| %s | %s | %s | %s | %s |" % (
                h["code"][2:], h["name"], "%.2f" % h["price"] if h["price"] else "-",
                "%+.2f%%" % h["pct"] if h["pct"] is not None else "-",
                "；".join(("买 " if s["kind"] == "buy" else "卖 " if s["kind"] == "sell" else "") + s["text"]
                         for s in h["signals"])))
    else:
        md.append("今天没有符合条件的。")
    bubble = "选股「%s」：入选 %d 只" % (res["title"], len(res["hits"]))
    if res["hits"]:
        bubble += "\n" + "、".join(h["name"] for h in res["hits"][:4]) + ("…" if len(res["hits"]) > 4 else "")
    return head, "\n".join(md), bubble + "\n点我看报告"


def run_daily_pick(proxy, mods, scope, log=None, min_score=2):
    """「今日关注」：所有全市场策略在选股范围里各跑一遍，合成一张单子。
    同一只票被几个策略选中就把权重加起来（买点加、卖点减），按合计分、再按选中它的策略数排。
    -> {"scope", "total", "strategies": [标题...], "picks": [{code, name, price, pct, score, hits: [(策略, 信号)]}]}"""
    picks, total, scope_name, titles = {}, 0, scope, []
    for mod in mods:
        try:
            res = run_market(proxy, mod, log, scope)
        except net.ERRORS as exc:
            if log:
                log("今日关注：%s 没跑成 %s" % (mod.NAME, exc))
            continue
        total, scope_name = res["total"], res["scope"]
        titles.append(title(mod))
        w = float(getattr(mod, "WEIGHT", 1))
        for h in res["hits"]:
            p = picks.setdefault(h["code"], {"code": h["code"], "name": h["name"], "price": h["price"],
                                             "pct": h["pct"], "score": 0.0, "hits": []})
            for sig in h["signals"]:
                p["score"] += w if sig["kind"] == "buy" else -w if sig["kind"] == "sell" else 0
                p["hits"].append((title(mod), sig))
    out = sorted(picks.values(), key=lambda p: (-p["score"], -len(p["hits"]), -(p["pct"] or 0)))
    return {"scope": scope_name, "total": total, "strategies": titles,
            "picks": [p for p in out if p["score"] >= min_score]}


def daily_pick_report(res, top=20):
    """今日关注 -> (标题, markdown, 气泡文字)。"""
    now = time.strftime("%Y-%m-%d %H:%M")
    head = "⭐ %s 今日关注（%s）" % (now, res["scope"])
    picks = res["picks"]
    md = ["# " + head, "",
          "> %s %d 只，跑了 %d 个策略（%s），入选 %d 只；被几个策略同时选中的排前面。" % (
              res["scope"], res["total"], len(res["strategies"]), "、".join(res["strategies"]) or "无", len(picks)),
          "> 自定策略算出来的技术信号，只是参考，不是投资建议。", ""]
    if picks:
        md += ["| 代码 | 名称 | 现价 | 涨跌 | 合计分 | 信号 |", "|---|---|---|---|---|---|"]
        for p in picks[:top]:
            md.append("| %s | %s | %s | %s | %+g | %s |" % (
                p["code"][2:], p["name"], "%.2f" % p["price"] if p["price"] else "-",
                "%+.2f%%" % p["pct"] if p["pct"] is not None else "-", p["score"],
                "；".join("%s：%s" % (t, s["text"]) for t, s in p["hits"])))
        if len(picks) > top:
            md += ["", "…还有 %d 只分数低一些的没列出来。" % (len(picks) - top)]
    else:
        md.append("今天没有值得关注的。")
    bubble = "今日关注（%s）：%d 只" % (res["scope"], len(picks))
    if picks:
        bubble += "\n" + "、".join("%s %+g" % (p["name"], p["score"]) for p in picks[:5]) + \
            ("…" if len(picks) > 5 else "")
    return head, "\n".join(md), bubble + "\n点我看报告"


class MarketRunner:
    """全市场策略：菜单里手动跑；写了 SCHEDULE 的每个交易日到点自动跑一次；
    每天 screen_at（默认 14:40）把所有全市场策略合成一张「今日关注」。一次只跑一个。"""

    def __init__(self, pet, report):
        self.pet, self.report = pet, report        # report(标题, markdown, 气泡)
        self.running = None                        # 正在跑的策略名
        self.done_day = {}                         # 策略名 -> 今天自动跑过没有

    def run(self, mod, proxy, said=True):
        if self.running:
            self.pet.say("「%s」还在跑，等它跑完～" % self.running, 3, fun=True)
            return
        self.running = title(mod)
        if said:
            self.pet.say("好，全市场找找「%s」～" % self.running, 3, fun=True)
        self.pet.log("选股：跑自定策略 %s" % mod.NAME)

        def done(res, exc):
            self.running = None
            if exc is not None:
                self.pet.log("选股：%s 失败 %s" % (mod.NAME, exc))
                self.pet.say("选股没跑成…（%s）" % str(exc)[:40], 5)
                return
            self.report(*market_report(res))
        scope = self.pet.ext_cfg("stock").get("screen_universe", "all")
        self.pet.run_bg(lambda: run_market(proxy, mod, self.pet.log, scope), done)

    def run_daily(self, cfg, mods, said=True):
        """今日关注：所有全市场策略合成一张单子。"""
        if self.running:
            if said:
                self.pet.say("「%s」还在跑，等它跑完～" % self.running, 3, fun=True)
            return
        mods = [m for m in mods if "market" in scopes(m)]
        if not mods:
            return
        self.running = "今日关注"
        scope = cfg.get("screen_universe", "all")
        if said:
            self.pet.say("好，%s里找找今天值得关注的～" % ("全市场" if scope == "all" else scope), 3, fun=True)
        self.pet.log("选股：今日关注（%s，%d 个策略）" % (scope, len(mods)))

        def done(res, exc):
            self.running = None
            if exc is not None:
                self.pet.log("选股：今日关注失败 %s" % exc)
                return
            self.report(*daily_pick_report(res))
        self.pet.run_bg(lambda: run_daily_pick(cfg.get("proxy") or "", mods, scope, self.pet.log), done)

    def tick(self, cfg, mods, quote_today):
        """poll 里调：交易日 screen_at 跑今日关注；写了 SCHEDULE 的策略到点各跑一次。"""
        if not quote_today or self.running:
            return
        today, hm = time.strftime("%Y-%m-%d"), time.strftime("%H:%M")
        at = cfg.get("screen_at", "14:40")
        if at and hm >= at and self.done_day.get("__daily__") != today:
            self.done_day["__daily__"] = today
            self.run_daily(cfg, mods, said=False)
            return
        for mod in mods:
            at = getattr(mod, "SCHEDULE", None)
            if "market" in scopes(mod) and at and hm >= at and self.done_day.get(mod.NAME) != today:
                self.done_day[mod.NAME] = today
                self.run(mod, cfg.get("proxy") or "", said=False)
                return
