# -*- coding: utf-8 -*-
"""盯盘：盘中每隔一会儿看一眼大盘指数、行业板块和国家队常买的宽基 ETF，有异动就让她冒气泡。

数据从哪来见 _market.py（东财 -> 同花顺 -> 腾讯 -> 新浪）。联网都在后台线程里做，桌宠主线程只处理结果、冒气泡，不会卡。

什么时候盯：工作日 9:30~11:30、13:00~15:00。节假日不靠日历判断 ——
看指数行情的时间是不是今天，不开盘它就不更新，自动跳过。

会提醒的异动（阈值都能在 config 的 stock 段里调，见 stock.py 开头）：
    指数当天涨跌跨过 ±1% / ±2% / ±3% 关口（跨过几个只报最高的）  watch_levels
    指数 5 分钟内急涨 / 急跌                                     watch_5min_pct
    行业板块当天涨到 +4% 且主力净流入够大                        watch_sector_pct / watch_sector_inflow
    行业板块 5 分钟内拉升 / 跳水                                 watch_sector_5min_pct
    （板块太小的不看：成交额不够 watch_sector_min_amount 的不报、盘面也不列，免得全是细分小行业）
    两市比昨天同一时刻放量 20% / 40% / 60%                       watch_volume_levels
    国家队 ETF 5 分钟急放量、全天放量                            watch_etf_*
    自选股 5 分钟急涨急跌、量比放大、涨停跌停                    watch_stock_*
    全市场接近严重异常波动标准（10 日偏离 ±100%/-50%、30 日 ±200%/-70%）  watch_extreme_margin
    自选股买卖点（均线 / MACD / RSI / 20 日线 / KDJ）：日标的每 30 分钟，周标的天 K 每天 14:50，
    月标的周 K 每周五 14:50                                                  watch_signals / watch_signal_at
    自选股盘中做 T：离分时均价线远了、开始掉头时提示高抛 / 低吸（算法见 _tsignal.py）  watch_t_*
同一个对象 10 分钟内不重复提醒（watch_quiet_minutes）。
"""

import time
from collections import deque

from deskpet import net

import _dsa as dsa
import _market as market
import _strategy as strategy
import _tsignal as tsignal
from _common import Poller, fmt_amount, fmt_inflow, fmt_points, in_session, pmap

MAIN_IDX = ("上证指数", "深证成指", "创业板指")     # 异动只报这三条，其余只在盘面窗口看
FIVE_MIN = 4.5 * 60                               # 历史至少有这么长，才算得出「5 分钟」的变化


class Watcher(Poller):
    THREAD = "stock-watch"
    FAIL = "盯盘：拉数据失败 %s"

    def __init__(self, pet):
        Poller.__init__(self, pet)
        self.forced_off = False                # 菜单里点「盯盘」手动关掉
        self.idx_hist = deque(maxlen=12)       # [(t, {code: pct})]
        self.board_hist = deque(maxlen=12)     # [(t, {name: pct})]，换了数据源就清掉
        self.quiet = {}                        # key -> 下次可提醒的时间
        self.crossed = set()                   # 当天已经报过的关口
        self.today = ""
        self.source = ""                       # 板块数据来自哪（东财 / 新浪）
        self.idx_source = ""                   # 指数来自哪（东财 / 同花顺 / 腾讯 / 新浪）
        self.idx = []                          # 最近一次快照（给盘面窗口看）
        self.world = []                        # 外盘：港股、日韩、纳指期货（只在盘面看）
        self.world_source = ""
        self.boards = []
        self.low_boards = []
        self.flow_in = []                      # 主力净流入最多 / 流出最多的行业板块（只有东财有）
        self.flow_out = []
        self.flow_source = ""                  # 东财（主力净流入）/ 新浪（全部成交的净流入）
        self.volume = None
        self.market = None                     # 全市场涨跌家数、分布、涨跌停（盘面看，不提醒）
        self.market_at = 0.0
        self.etfs = []                         # 国家队 ETF 的最近一次快照
        self.stocks = {}                       # 自选股实时行情 {sh603893 / hk00883: {...}}
        self.stock_hist = deque(maxlen=12)     # [(t, {代码: 涨跌幅})]，算 5 分钟急涨急跌
        self.extremes = []                     # 自选股里接近严重异常波动标准的（盘面看 + 提醒）
        self.ext_at = 0.0
        self.board_seen = 0.0                  # 盘面窗口上次画的时间（全市场涨跌统计只在盘面开着时拉）
        self.sig30_slot = ""                   # 30 分 K 已经算到哪个时间点（每 30 分钟一次）
        self.sig_day = ""                      # 日 K 买卖点今天算过没有
        self.sig_week = ""                     # 周 K 买卖点这周算过没有
        self.sig_seen = set()                  # 当天已经报过的信号，免得 30 分 K 反复刷
        self.profile = None                    # 量能用的前几天分时，一天拉一次
        self.profile_day = ""
        self.updated = ""
        self.alerts = deque(maxlen=50)         # [(时间, 文字)]
        self.t_day = {}                        # 做 T：代码 -> (日期, 偏离阈值 %, 日线背景, 前一天分时)，一天一次（只在后台线程里读写）
        self.t_done = {}                       # 做 T：(代码, high/low) -> [(HH:MM, 价格)]，当天提示过的
        self.t_open = {}                       # 做 T：代码 -> 还没接回的那一笔 {kind, price, avg, at}

    @property
    def enabled(self):
        return not self.forced_off and bool(self.cfg.get("watch", True))

    def status(self):
        if not in_session():
            return "休市"
        return "盯盘中" if self.enabled else "已暂停"

    def quote_today(self):
        """最近一次拉到的指数行情是不是今天的（节假日、周末不是：自动跑的东西就别跑了）。"""
        at = self.idx[0].get("at") if self.idx else None
        return bool(at) and time.strftime("%Y-%m-%d", time.localtime(at)) == time.strftime("%Y-%m-%d")

    def due(self, now):
        return self.enabled and in_session()

    def interval(self):
        return max(float(self.cfg.get("watch_interval", 120)), 30)

    # ------------------------------------------------------------------ 后台线程：只联网，不碰界面
    def _work(self, cfg):
        proxy = cfg.get("proxy") or ""
        res = {}
        res["idx"], res["idx_src"] = market.fetch_indexes(proxy)
        try:
            res["world"], res["world_src"] = market.fetch_global(proxy)
        except net.ERRORS:
            pass                                                   # 拉不到就先用上一次的
        res["boards"], res["source"] = market.fetch_boards(proxy, limit=50)
        if cfg.get("watch_concepts"):
            res["boards"] += market.fetch_boards(proxy, limit=30, concept=True)[0]
        try:
            res["low"] = market.fetch_boards(proxy, limit=10, desc=False)[0]
        except net.ERRORS:
            res["low"] = []
        try:
            res["flow_in"], res["flow_src"] = market.fetch_boards(proxy, limit=40, by="inflow")
            res["flow_out"] = market.fetch_boards(proxy, limit=40, desc=False, by="inflow")[0]
        except net.ERRORS:
            res["flow_in"] = res["flow_out"] = []
        etfs = market.etf_list(cfg)
        if etfs:                                                   # 配成空的就是不盯 ETF
            res["etfs"] = market.fetch_etfs(proxy, etfs)
        # 全市场涨跌统计只在盘面上看：盘面开着（最近 10 分钟画过）才拉，全市场要翻 50 多页
        if time.time() - self.market_at >= float(cfg.get("watch_market_seconds", 300)) and \
                time.time() - self.board_seen < 600:
            try:
                res["market"] = market.fetch_market_stats(proxy)
            except net.ERRORS:
                pass                                                   # 拉不到就先用上一次的
        if cfg.get("watch_stocks", True):
            codes = dsa.watchlist(cfg)
            if codes:
                try:
                    res["stocks"] = market.fetch_stock_quotes(proxy, codes)
                except net.ERRORS:
                    pass
                today = time.strftime("%Y-%m-%d")
                idx = res.get("idx") or []
                quote_day = time.strftime("%Y-%m-%d", time.localtime(idx[0]["at"])) \
                    if idx and idx[0].get("at") else ""
                if cfg.get("watch_signals", True) and quote_day == today:
                    plans = self._signal_plans(time.time(), cfg)
                    if plans:                                      # 自定策略（strategies/*.py）里盯自选的那些
                        res["signals"] = strategy.run_watch(
                            proxy, codes, res.get("stocks") or self.stocks,
                            {period for period, _ in plans}, cfg, self.pet.log)
                        res["signals_done"] = [key for _, key in plans]
        if cfg.get("watch_extremes", True) and \
                time.time() - self.ext_at >= float(cfg.get("watch_stock_seconds", 300)):
            try:
                if cfg.get("watch_extreme_calc"):          # 自己算：全市场快照 + 候选逐只拉日 K，贵
                    margin = cfg.get("watch_extreme_margin")
                    res["extremes"] = market.fetch_market_extremes(
                        proxy, float(margin) if margin is not None else None,
                        float(cfg.get("watch_extreme_prefilter", 60)),
                        int(cfg.get("watch_extreme_cap", 150)))
                else:                                      # 默认：东财算好的预测列表，一个请求
                    res["extremes"] = market.fetch_anomalies(proxy)
            except net.ERRORS:
                pass
        if cfg.get("watch_t", True) and tsignal.START <= time.strftime("%H%M") <= tsignal.END:
            res["t"] = self._t_data(proxy, cfg)
        day = time.strftime("%Y-%m-%d")
        if self.profile_day != day:
            try:
                res["profile"] = market.fetch_volume_profile(proxy)
                res["profile_day"] = day
            except net.ERRORS:
                pass
        return res

    # ------------------------------------------------------------------ 主线程：处理结果
    def _apply(self, res, now):
        if res.get("profile"):
            self.profile, self.profile_day = res["profile"], res["profile_day"]
        day = time.strftime("%Y-%m-%d")
        if day != self.today:                                      # 新的一天：关口重新算，过期的静默也清掉
            self.today, self.crossed = day, set()
            self.sig_seen.clear()
            self.t_done = {}
            self.t_open = {}
            self.quiet = {k: t for k, t in self.quiet.items() if t > now}
            self.idx_hist.clear()
            self.board_hist.clear()
        idx = res.get("idx") or []
        self.idx, self.boards, self.low_boards = idx, res.get("boards") or [], res.get("low") or []
        if res.get("world"):
            self.world, self.world_source = res["world"], res["world_src"]
        self.flow_in, self.flow_out = res.get("flow_in") or [], res.get("flow_out") or []
        self.flow_source = res.get("flow_src") or ""
        if res.get("market"):
            self.market, self.market_at = res["market"], res["market"]["at"]
        self.idx_source = res.get("idx_src") or ""
        self.volume = market.volume_view(idx, self.profile, now) if idx else None
        self.etfs = res.get("etfs") or []
        if "stocks" in res:
            self.stocks = res.get("stocks") or {}
        if "extremes" in res:
            self.extremes, self.ext_at = res["extremes"], time.time()
        if res.get("signals") is not None:
            for key in res.get("signals_done") or []:
                if key.startswith("30:"):
                    self.sig30_slot = time.strftime("%Y-%m-%d") + key[3:]
                elif key == "day":
                    self.sig_day = time.strftime("%Y-%m-%d")
                elif key == "week":
                    self.sig_week = time.strftime("%G-%V")
            self._emit_signals(res["signals"], now)
        self.updated = time.strftime("%H:%M:%S")
        if res.get("source") != self.source:                       # 换了数据源：板块名对不上，历史作废
            if self.source:
                self.pet.log("盯盘：板块数据换成%s" % res.get("source"))
            self.source = res.get("source") or ""
            self.board_hist.clear()
        # 行情时间不是今天（没开盘 / 节假日）或不在盘中：只更新窗口，不提醒
        quote_day = time.strftime("%Y-%m-%d", time.localtime(idx[0]["at"])) if idx and idx[0].get("at") else ""
        if quote_day != day or not in_session() or not self.enabled:
            return
        self._check_index(idx, now)
        self._check_boards(self.boards + self.low_boards, now)
        self._check_volume(now)
        self._check_etfs(idx, now)
        self._check_stocks(now)
        self._check_t(res.get("t"), now)
        self._check_extremes(now)

    # ------------------------------------------------------------------ 大盘放量
    def _check_volume(self, now):
        """两市成交额比昨天同一时刻多出 watch_volume_levels 里的百分比：每档每天报一次，跨过几档只报最高的。
        开盘 15 分钟内基数太小，不报。"""
        v = self.volume
        if not v or v.get("vs") is None or time.strftime("%H%M") < "0945":
            return
        lv = self._cross(("vol",), v["vs"], self._levels("watch_volume_levels", [20, 40, 60]))
        if lv is None:
            return
        text = "两市放量：比昨天同一时刻多 %.0f%%，现在 %s" % (v["vs"], fmt_amount(v["now"]))
        if v.get("pred"):
            text += "\n预计全天 %s（昨天 %s）" % (fmt_amount(v["pred"]), fmt_amount(v.get("yday")))
        self._alert("vol:%s" % lv, now, text, urgent=True)

    # ------------------------------------------------------------------ 国家队 ETF
    def _check_etfs(self, idx, now):
        """宽基 ETF 突然大额成交，多半是大资金（国家队）在买：
            急放量  最近 5 分钟成交额是前几天同一时段的 watch_etf_burst 倍以上，且超过 watch_etf_min_amount
            全天    到现在的累计成交额是前几天同一时刻的 watch_etf_day_levels 倍（每档每天报一次）
        同一个指数的几只 ETF 常常一起放量，所以一轮里的合成一个气泡，最多列 watch_etf_max_alerts 只。
        大盘（上证）在跌的时候放量，提示一句可能是护盘。"""
        if time.strftime("%H%M") < "0935":
            return
        burst = float(self.cfg.get("watch_etf_burst", 3))
        min_amt = float(self.cfg.get("watch_etf_min_amount", 3e8))
        levels = self._levels("watch_etf_day_levels", [2, 3])
        lines = []                                                 # [(排序用的倍数, 一行字)]
        for e in self.etfs:
            if e.get("error") or e.get("price") is None:
                continue
            head = "%s %+.2f%%" % (e["name"], e["pct"]) if e.get("pct") is not None else e["name"]
            if ((e.get("burst") or 0) >= burst and (e.get("burst_amt") or 0) >= min_amt
                    and self._unmute("etf5:%s" % e["code"], now)):
                lines.append((e["burst"], "%s：5 分钟成交 %s，平时的 %.1f 倍" % (
                    head, fmt_amount(e["burst_amt"]), e["burst"])))
                continue
            r = e.get("ratio") or 0
            if self._cross(("etf", e["code"]), r, levels) is not None:
                lines.append((r, "%s：今天已成交 %s，平时同一时刻的 %.1f 倍" % (head, fmt_amount(e["amount"]), r)))
        if not lines:
            return
        lines.sort(key=lambda x: -x[0])
        cap = int(self.cfg.get("watch_etf_max_alerts", 4))
        text = "国家队 ETF 放量\n" + "\n".join(t for _, t in lines[:cap])
        if len(lines) > cap:
            text += "\n…还有 %d 只" % (len(lines) - cap)
        sh = next((i.get("pct") for i in idx if i.get("name") == "上证指数"), None)
        if isinstance(sh, (int, float)) and sh <= -0.5:
            text += "\n大盘在跌（上证 %+.2f%%），可能是护盘资金" % sh
        self._emit(now, text, urgent=True, seconds=15)

    # ------------------------------------------------------------------ 自选股
    def _check_stocks(self, now):
        """自选股：5 分钟急涨急跌、量比突然放大、涨停跌停。同类 10 分钟内不重复；
        涨停跌停、量比每天只说一次。"""
        if not self.cfg.get("watch_stocks", True) or not self.stocks:
            return
        self.stock_hist.append((now, {c: q.get("pct") for c, q in self.stocks.items()
                                      if isinstance(q.get("pct"), (int, float))}))
        old = self._five_min_ago(self.stock_hist)
        th = float(self.cfg.get("watch_stock_5min_pct", 2.0))
        vr = float(self.cfg.get("watch_stock_volume_ratio", 3.0))
        for code, q in self.stocks.items():
            name, pct, ratio = q.get("name") or code[2:], q.get("pct"), q.get("ratio")
            if not isinstance(pct, (int, float)):
                continue
            lim = 999 if code.startswith("hk") else market._stock_limit(code, name)   # 港股没有涨跌停
            if pct >= lim - 0.3 and ("stock-lim", code, "u") not in self.crossed:
                self.crossed.add(("stock-lim", code, "u"))
                self._alert("stock-lim:%s" % code, now, "自选「%s」涨停 %+.2f%%" % (name, pct), urgent=True)
                continue
            if pct <= -(lim - 0.3) and ("stock-lim", code, "d") not in self.crossed:
                self.crossed.add(("stock-lim", code, "d"))
                self._alert("stock-lim:%s" % code, now, "自选「%s」跌停 %+.2f%%" % (name, pct), urgent=True)
                continue
            if isinstance(ratio, (int, float)) and ratio >= vr and ("stock-vr", code) not in self.crossed:
                self.crossed.add(("stock-vr", code))
                self._alert("stock-vr:%s" % code, now,
                            "自选「%s」量比 %.1f，现 %+.2f%%" % (name, ratio, pct), urgent=True)
            if old and code in old:
                d = pct - old[code]
                if abs(d) >= th:
                    self._alert("stock5:%s" % code, now, "自选「%s」5 分钟%s %.2f%%（现 %+.2f%%）" % (
                        name, "急涨" if d > 0 else "急跌", abs(d), pct), urgent=abs(d) >= th * 2)

    # 30 分 K 的检查点：每 30 分钟的整点/半点（14:50 是最后一次，赶在收盘前把尾巴也看一下）
    SIG30 = ("1000", "1030", "1100", "1130", "1330", "1400", "1430", "1450")

    def _signal_plans(self, now, cfg):
        """这会儿该算哪些买卖点 -> [(周期, 标记)]。

        30 分 K：每 30 分钟一次（日标的）；日 K：每天 watch_signal_at（默认 14:50，周标的）；
        周 K：每周五 watch_signal_at（月标的）。算过的不再重复算。
        """
        t = time.localtime(now)
        if t.tm_wday >= 5:
            return []
        today = time.strftime("%Y-%m-%d", t)
        hm = time.strftime("%H:%M", t)
        at = cfg.get("watch_signal_at", "14:50")
        plans = []
        slot = next((b for b in reversed(self.SIG30) if hm >= "%s:%s" % (b[:2], b[2:])), "")
        if slot and self.sig30_slot != today + slot:
            plans.append(("30m", "30:" + slot))
        if hm >= at and self.sig_day != today:
            plans.append(("day", "day"))
        if t.tm_wday == 4 and hm >= at and self.sig_week != time.strftime("%G-%V", t):
            plans.append(("week", "week"))
        return plans

    def _sig_new(self, day, code, period, text):
        """同一个信号每天只报一次：30 分 K 每半小时都会算出「RSI 超卖」这类持续状态，别一直刷。"""
        head = text.split()[0] if text.startswith(("RSI", "KDJ")) else text
        key = (day, code, period, head)
        if key in self.sig_seen:
            return False
        self.sig_seen.add(key)
        return True

    def _emit_signals(self, signals, now):
        """自选买卖点：去掉当天报过的，剩下的合成一条气泡，也记进盘面「最近的异动」。"""
        day = time.strftime("%Y-%m-%d")
        fresh = []
        for s in signals:
            buy = [x for x in s["buy"] if self._sig_new(day, s["code"], s.get("period"), x)]
            sell = [x for x in s["sell"] if self._sig_new(day, s["code"], s.get("period"), x)]
            info = [x for x in s.get("info") or [] if self._sig_new(day, s["code"], s.get("period"), x)]
            if buy or sell or info:
                fresh.append(dict(s, buy=buy, sell=sell, info=info))
        if not fresh:
            self.pet.log("自选买卖点：没有新信号")
            return
        lines = []
        for s in fresh[:6]:
            parts = []
            score = "（%+g）" % s["score"] if s.get("score") else ""
            if s["buy"]:
                parts.append("买点%s " % score + "、".join(s["buy"]))
            if s["sell"]:
                parts.append("卖点%s " % score + "、".join(s["sell"]))
            if s["info"]:
                parts.append("、".join(s["info"]))
            period = market.PERIOD_NAME.get(s.get("period"), "")
            lines.append("「%s」%s%s" % (s["name"], period + "：" if period else "", "；".join(parts)))
        text = "自选买卖点（%s）\n%s" % (time.strftime("%H:%M"), "\n".join(lines))
        if len(fresh) > 6:
            text += "\n…还有 %d 只" % (len(fresh) - 6)
        self.alerts.appendleft((time.strftime("%H:%M", time.localtime(now)), text))
        self.pet.log("盯盘：%s" % text.replace("\n", " "))
        self.pet.say(text, 20)
        self.pet.cheer(1.5)

    # ------------------------------------------------------------------ 做 T
    def _t_data(self, proxy, cfg):
        """后台线程：做 T 要看的自选股今天的分时、日线背景，和它们对应指数的分时
        -> {"stocks": [(代码, 昨收, 分时, 偏离阈值, 日线背景, 前一天分时)], "index": {指数代码: 分时}}。"""
        codes = cfg.get("watch_t_codes") or dsa.watchlist(cfg)
        codes = [c for c in (market.a_share(x) for x in codes) if c and not c.startswith("bj")]
        today = time.strftime("%Y%m%d")

        def one(code):
            try:
                pre, mins, _ = market.today_minutes(proxy, code)
            except net.ERRORS:
                return None
            hit = self.t_day.get(code)
            if not hit or hit[0] != today:
                try:
                    bars = market._bars(proxy, code, "day", 40)
                    prev = [b for b in bars if b[0] < today]
                    hit = (today, tsignal.auto_dev(prev[-15:]), tsignal.day_context(bars, today))
                except net.ERRORS:
                    hit = (today, 1.5, {})
                try:                                       # 前一天的分时：给分时 MACD 预热
                    hist = market.history_days(proxy, code, 1)
                    hit += (hist[0][1] if hist else None,)
                except net.ERRORS:
                    hit += (None,)
                if hit[2]:
                    self.t_day[code] = hit
            dev = cfg.get("watch_t_dev")
            return code, pre, mins, float(dev if dev is not None else hit[1]), hit[2], hit[3]

        def index(code):
            try:
                return code, market.today_minutes(proxy, code)[1]
            except net.ERRORS:
                return code, None
        stocks = [r for r in pmap(one, codes) if r and r[2]]
        idx = dict(pmap(index, sorted({tsignal.index_for(r[0]) for r in stocks}))) if stocks else {}
        return {"stocks": stocks, "index": idx}

    def _check_t(self, data, now):
        """做 T 提示：候选信号（tsignal.t_signal）还要过 tsignal.judge 的几条（见 _tsignal.py）才提示；
        watch_t_strict 设成 false 就候选都提示（回测成功率只有两三成，不建议）。
        同一只票同方向 watch_t_gap_minutes（默认 30）分钟内不重复、每天最多 watch_t_max（默认 2）次，
        第二次要比第一次再远一个阈值（更高才再提示高抛、更低才再提示低吸）。做过反方向的话顺带说一下差价。
        提示过的那一笔记着，再提示什么时候接回（见 _check_t_close）。"""
        if not data:
            return
        gap = float(self.cfg.get("watch_t_gap_minutes", 30)) * 60
        most = int(self.cfg.get("watch_t_max", 2))
        strict = self.cfg.get("watch_t_strict", True)
        hm = time.strftime("%H:%M", time.localtime(now))
        for code, pre, mins, dev, ctx, warm in data["stocks"]:
            q = self.stocks.get(code) or {}
            name = q.get("name") or code[2:]
            if self._check_t_close(code, name, mins, hm, now):
                continue
            pct = (mins[-1][1] / pre - 1) * 100 if pre else q.get("pct")
            sig = tsignal.t_signal(mins, dev, pct, market._stock_limit(code, name))
            if not sig:
                continue
            div = tsignal.macd_divergence(mins, sig["kind"], warm)
            good, why, miss = tsignal.judge(sig, ctx, data["index"].get(tsignal.index_for(code)), div)
            kind, price = sig["kind"], sig["price"]
            seen = ("t-cand", code, kind, hm)
            if strict and not good:
                if seen not in self.crossed:               # 同一分钟只记一次
                    self.crossed.add(seen)
                    self.pet.log("做 T：%s %s %s %.2f 是候选，没提示（%s）" % (
                        hm, name, "高抛" if kind == "high" else "低吸", price, "、".join(miss)))
                continue
            done = self.t_done.setdefault((code, kind), [])
            if done:
                last_t, last_p = done[-1]
                farther = (price / last_p - 1) * 100 * (1 if kind == "high" else -1)
                if len(done) >= most or now - last_t < gap or farther < dev:
                    continue
            done.append((now, price))
            high = kind == "high"
            text = "做 T「%s」%s %.2f：比均价 %.2f %s %.1f%%，%s" % (
                name, "高抛" if high else "低吸", price, sig["avg"], "高" if high else "低", abs(sig["off"]),
                "冲高回落" if high else "止跌回升")
            other = self.t_done.get((code, "low" if high else "high"))
            if other:
                t0, p0 = other[-1]
                text += "（%s %s %.2f，差价 %+.1f%%）" % (
                    time.strftime("%H:%M", time.localtime(t0)), "低吸" if high else "高抛", p0,
                    (price / p0 - 1) * 100 * (1 if high else -1))
            if good:
                text += "\n" + "、".join(why)
            else:
                text += "\n把握不大：" + "、".join(miss)
            o = self.t_open.get(code)
            if o and o["kind"] != kind:                    # 反方向的这一下正好把上一笔接回来了
                del self.t_open[code]
            else:
                text += "\n回到均价 %.2f 附近%s，没回到 14:50 提醒你尾盘%s" % (
                    sig["avg"], "可以接回" if high else "可以卖出", "接回" if high else "卖出")
                self.t_open[code] = {"kind": kind, "price": price, "avg": sig["avg"], "at": now}
            self.pet.log("做 T：%s %s 偏离 %+.1f%%（阈值 %.1f%%）%s" % (
                hm, name, sig["off"], dev, "" if good else "，不够格：" + "、".join(miss)))
            self._emit(now, text, urgent=True, seconds=15)

    def _check_t_close(self, code, name, mins, hm, now):
        """提示过高抛 / 低吸的那一笔什么时候反向做回来：价格回到提示时的分时均价就提示；一直没回到，14:50 提示尾盘做回来。
        回测（够格的 59 次）：回到均价就接 平均 +0.80%、43 次赚钱；一直拿到 14:50 平均 +0.95%、39 次赚钱；
        到目标幅度就接 +0.55%；加止损反而更差（+0.5% 左右），所以不提示止损。提示了返回 True。"""
        o = self.t_open.get(code)
        if not o or not mins:
            return False
        price = mins[-1][1]
        high = o["kind"] == "high"
        back = price <= o["avg"] if high else price >= o["avg"]
        if not back and hm < "14:50":
            return False
        del self.t_open[code]
        gain = (o["price"] - price if high else price - o["price"]) / o["price"] * 100
        text = "做 T「%s」%s %.2f（%s）：%s %s %.2f，差价 %+.1f%%" % (
            name, "可以接回" if high else "可以卖出", price, "回到均价" if back else "尾盘",
            time.strftime("%H:%M", time.localtime(o["at"])), "高抛" if high else "低吸", o["price"], gain)
        if not high:
            text += "\n（卖的是底仓里等量的老股，今天买的明天才能卖）"
        self.pet.log("做 T：%s %s %s，差价 %+.1f%%" % (hm, name, "回到均价" if back else "尾盘", gain))
        self._emit(now, text, urgent=True, seconds=15)
        return True

    def _check_extremes(self, now):
        """全市场严重异常波动（只看上涨）的提醒，已经触发的只在盘面里看：
            10 日偏离 +100% / 30 日 +200%：今天还差的在涨停幅度以内才报（今天够得着）
            10 日内多次上涨异常波动（主板 4 次、创业板科创板 3 次）：只差一次（卡在门口）就报，附带当前窗口还差多少
        每只每条每天只说一次，每轮最多几条。"""
        cap = int(self.cfg.get("watch_extreme_max_alerts", 3))
        sent = 0
        for e in self.extremes:
            if sent >= cap:
                break
            for r in e["rules"]:
                if r["need"] <= 0 or r["need"] > e.get("limit", 10):   # 已经触发 / 今天涨停也够不着：只在盘面看
                    continue
                key = ("extreme", e["code"], r["label"])
                if key in self.crossed:
                    continue
                self.crossed.add(key)
                if r["rule"] == "triple":
                    text = "「%s」10 日内已 %d 次上涨异常波动（%s），再一次即严重异常波动；当前窗口差 %.1f%%" % (
                        e["name"], int(r["dev"]), "、".join(d[4:6] + "-" + d[6:8] for d in r["dates"]),
                        r["need"])
                elif r["rule"] == "times":                 # 东财的预测：只差最后一次异常波动
                    text = "「%s」%s只差最后一次，今天再涨 %.1f%% 就触发严重异常波动" % (e["name"], r["label"], r["need"])
                else:
                    text = "「%s」%s偏离 %+.1f%%，今天再涨 %.1f%% 就触发严重异常波动" % (
                        e["name"], r["label"], r["dev"], r["need"])
                self._alert("extreme:%s:%s" % (e["code"], r["label"]), now, text, urgent=True)
                sent += 1
                if sent >= cap:
                    break

    # ------------------------------------------------------------------ 指数
    def _check_index(self, idx, now):
        self.idx_hist.append((now, {i["code"]: i["pct"] for i in idx if isinstance(i.get("pct"), (int, float))}))
        old = self._five_min_ago(self.idx_hist)
        levels = self._levels("watch_levels", [1, 2, 3])
        th = float(self.cfg.get("watch_5min_pct", 0.5))
        for i in idx:
            name, pct = i.get("name") or "", i.get("pct")
            if name not in MAIN_IDX or not isinstance(pct, (int, float)):
                continue
            pts = fmt_points(i.get("price"))
            pts = pts + " " if pts else ""
            lv = self._cross((name, "u" if pct >= 0 else "d"), abs(pct), levels)
            if lv is not None:
                self._alert("idx-lv:%s:%s" % (name, lv), now, "%s %s%+.2f%%" % (name, pts, pct), urgent=True)
            if old and i["code"] in old:                           # 5 分钟急涨急跌
                d = pct - old[i["code"]]
                if abs(d) >= th:
                    self._alert("idx-5m:%s" % name, now, "%s 5 分钟%s %.2f%%（现在 %s%+.2f%%）" % (
                        name, "拉" if d > 0 else "跳", abs(d), pts, pct), urgent=True)

    # ------------------------------------------------------------------ 板块
    def _check_boards(self, boards, now):
        self.board_hist.append((now, {b["name"]: b["pct"] for b in boards
                                      if isinstance(b.get("pct"), (int, float))}))
        old = self._five_min_ago(self.board_hist)
        lvl = float(self.cfg.get("watch_sector_pct", 4.0))
        inflow = float(self.cfg.get("watch_sector_inflow", 3e8))
        d5 = float(self.cfg.get("watch_sector_5min_pct", 1.2))
        min_amt = float(self.cfg.get("watch_sector_min_amount", 5e9))
        cap = int(self.cfg.get("watch_max_alerts", 2))             # 每轮最多冒几条，免得刷屏
        strong, fast, seen = {}, {}, set()
        for b in boards:
            pct, name = b.get("pct"), b.get("name") or ""
            if not isinstance(pct, (int, float)) or name in seen:
                continue
            seen.add(name)
            amt = b.get("amount")
            if isinstance(amt, (int, float)) and amt < min_amt:      # 细分小行业：不报（新浪没成交额，不筛）
                continue
            base = market.norm_name(name)                          # 「IT服务Ⅲ」「IT服务Ⅱ」算同一个
            flow = b.get("inflow")
            if pct >= lvl and (not isinstance(flow, (int, float)) or flow >= inflow):
                if base not in strong or pct > strong[base][0]:
                    strong[base] = (pct, flow)
            if old and name in old and abs(pct - old[name]) >= d5:
                d = pct - old[name]
                if base not in fast or abs(d) > abs(fast[base][0]):
                    fast[base] = (d, pct)
        for base, (pct, flow) in sorted(strong.items(), key=lambda x: -x[1][0])[:cap]:
            f = fmt_inflow(flow)
            self._alert("sec:%s" % base, now, "板块「%s」%+.2f%%%s" % (base, pct, "，" + f if f else ""))
        for base, (d, pct) in sorted(fast.items(), key=lambda x: -abs(x[1][0]))[:cap]:
            self._alert("sec5:%s" % base, now, "板块「%s」5 分钟%s %.2f%%（现在 %+.2f%%）" % (
                base, "拉升" if d > 0 else "跳水", abs(d), pct))

    @staticmethod
    def _five_min_ago(hist):
        if len(hist) < 2 or hist[-1][0] - hist[0][0] < FIVE_MIN:
            return None
        target = hist[-1][0] - 300
        return min(hist, key=lambda h: abs(h[0] - target))[1]

    # ------------------------------------------------------------------ 关口 / 提醒
    def _levels(self, key, default):
        return sorted(float(x) for x in self.cfg.get(key) or default)

    def _cross(self, key, value, levels):
        """value 跨过了 levels 里今天还没报过的档：够得着的档都记成报过，返回其中最高的那档；没有新的返回 None。"""
        hit = [lv for lv in levels if value >= lv and key + (lv,) not in self.crossed]
        if not hit:
            return None
        self.crossed.update(key + (lv,) for lv in levels if value >= lv)
        return hit[-1]

    def _unmute(self, key, now):
        """同一个对象 watch_quiet_minutes 内只报一次：能报就记下时间、返回 True。"""
        if now < self.quiet.get(key, 0):
            return False
        self.quiet[key] = now + float(self.cfg.get("watch_quiet_minutes", 10)) * 60
        return True

    def _alert(self, key, now, text, urgent=False):
        if self._unmute(key, now):
            self._emit(now, text, urgent)

    def _emit(self, now, text, urgent=False, seconds=None):
        """记到盘面窗口的「最近的异动」、写日志、让她说出来；急的还举手。"""
        self.alerts.appendleft((time.strftime("%H:%M", time.localtime(now)), text))
        self.pet.log("盯盘：%s" % text.replace("\n", " "))
        self.pet.say(text, seconds or (12 if urgent else 8), fun=not urgent)
        if urgent:
            self.pet.cheer(1.5)
